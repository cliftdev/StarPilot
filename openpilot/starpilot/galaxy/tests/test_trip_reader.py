"""The process that reads a drive while it is driven: nothing lost or counted twice whenever the power goes, and it always gives way."""

import json
import os
from pathlib import Path
import random
import signal
from struct import Struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock

import zstandard

from openpilot.cereal import log
from openpilot.starpilot.galaxy import log_follow, trip_reader, trip_reader_start
from openpilot.starpilot.galaxy.log_follow import LogFollower, can_frames
from openpilot.starpilot.galaxy.tests.test_drive_report import DriveTest
from openpilot.starpilot.galaxy.tests.test_trip_log import ROUTE, drive, event, write_segment
from openpilot.starpilot.galaxy.trip_reader import DriveReader, ReaderProcess, Road, Work, read_drive, state_path
from openpilot.starpilot.galaxy.trip_summary import LOWEST_BYTES, RETAIN, WANTED, TripSummary
from openpilot.system.manager.process_config import managed_processes

OTHER = '0000002b--0123456789'


def pack(items, blocks=4096):
  """As the recorder writes it: every block can be read as soon as it is on the disk."""
  compressor, data = zstandard.ZstdCompressor(level=1).compressobj(), b''.join(item.to_bytes() for item in items)
  flush = zstandard.COMPRESSOBJ_FLUSH_BLOCK
  return [compressor.compress(data[at:at + blocks]) + compressor.flush(flush) for at in range(0, len(data), blocks)] + [compressor.flush()]


def everything(seconds):
  """A drive with every message there is a use for."""
  items = [*drive([(seconds * 2 / 3, {'steering': True}), (seconds / 3, {'mph': 40})]), *DriveTest.messages(seconds),
           *(event('selfdriveState', 100 + index / 100) for index in range(round(seconds * 100)))]
  return sorted(items, key=lambda item: item.logMonoTime)


def logs(seconds, *cuts):
  """The same in several logs. Each begins with the car's name."""
  items = everything(seconds)
  edges = [0, *cuts, seconds]
  for start, end in zip(edges[:-1], edges[1:], strict=True):
    name = list(drive([(0, {})], clock=False)) if start else []
    yield name + [item for item in items if start <= item.logMonoTime / 1e9 - 100 < end]


class FolderCase(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root, self.folder = Path(folder.name) / 'recordings', Path(folder.name) / 'states'
    self.root.mkdir()
    self.folder.mkdir()


class FollowerTest(FolderCase):
  def follow(self, path, **options):
    follower = LogFollower(path, RETAIN, **options)
    self.addCleanup(follower.close)
    return follower

  def test_it_reads_what_is_there_whenever_it_looks(self):
    items = everything(3)
    wanted = [(item.which(), item.to_bytes()) for item in items if item.which() in RETAIN]
    path, found = self.root / 'rlog.zst', []
    path.touch()
    follower = self.follow(path)
    self.assertIsNone(follower.read())
    with path.open('ab') as recorder:
      for block in pack(items, 700):
        for half in (block[:len(block) // 2], block[len(block) // 2:]):  # also in the middle of a block
          recorder.write(half)
          recorder.flush()
          while (part := follower.read()) is not None:
            found += part
          self.assertEqual(found, wanted[:len(found)])
    self.assertEqual((found == wanted, follower.ended, follower.count), (True, True, len(items)))
    self.assertIsNone(follower.read())
    self.assertLess(len(follower.rest), 1)

  def test_what_is_known_already_is_stepped_over(self):
    items = everything(1)
    path = self.root / 'rlog.zst'
    path.write_bytes(b''.join(pack(items)))
    for skip in (0, 1, 57, len(items) - 1, len(items), len(items) + 5):
      follower, found = self.follow(path, skip=skip), []
      while (part := follower.read()) is not None:
        found += part
      self.assertEqual([kind for kind, _ in found], [item.which() for item in items[skip:] if item.which() in RETAIN], skip)

  def test_what_is_no_log_ends_it_and_nothing_more(self):
    good, path = b''.join(pack(everything(1))[:-1]), self.root / 'rlog.zst'
    whole = zstandard.ZstdCompressor().compress
    for bad in (b'', b'\0' * 9000, b'\xff' * 9000, good + b'\xff' * 9000, whole(b'\xff' * 9000), whole(b'\0\0\0\0\xff\xff\xff\x7f' * 9), whole(b'\0' * 9000)):
      path.write_bytes(bad)
      follower = self.follow(path)
      for _ in range(100):
        if follower.read() is None:
          break
      self.assertIsNone(follower.read())
    link = self.root / 'link.zst'
    link.symlink_to(path)
    for path in (link, self.root, self.root / 'nothing'):
      with self.assertRaises(OSError):
        LogFollower(path, RETAIN)

  def test_messages_that_are_laid_out_in_another_way(self):
    builder = log.Event.new_message(num_first_segment_words=8)
    builder.logMonoTime = 5
    for slot, frame in enumerate(builder.init('can', 300)):
      frame.address, frame.src, frame.dat = 0x11c, 0, bytes((slot % 256,)) * 8
    raw = builder.to_bytes()
    self.assertGreater(int.from_bytes(raw[:4], 'little'), 0)  # several segments
    path = self.root / 'rlog.zst'
    path.write_bytes(zstandard.ZstdCompressor().compress(raw + event('clocks', 1).to_bytes()))
    self.assertEqual([kind for kind, _ in self.follow(path).read()], ['can', 'clocks'])
    self.assertEqual(can_frames(raw, LOWEST_BYTES, WANTED), (5, [((0, 0x11c), bytes((slot % 256,)) * 8) for slot in range(300)]))

  def test_a_message_whose_values_lie_farther_away(self):
    clocks, can = event('clocks', 1), event('can', 2, 50)
    clocks.clocks.wallTimeNanos = 1_800_000_000 * 10**9
    for frame in can.can:
      frame.address, frame.dat = 0x11c, bytes(8)
    usual = [clocks.to_bytes(), can.to_bytes()]
    self.assertEqual({raw[8:16] for raw in usual}, {log_follow.USUAL})
    # One more word, and the first one says: skip it. Everything behind it says only how far away something else is.
    far = [Struct('<IIi').pack(0, len(raw) // 8, 1 << 2) + raw[12:16] + bytes(8) + raw[16:] for raw in usual]
    path, trips = self.root / 'rlog.zst', []
    for raws in (usual, far):
      path.write_bytes(zstandard.ZstdCompressor().compress(b''.join(raws)))
      messages, trip = self.follow(path).read(), TripSummary()
      self.assertEqual(messages, list(zip(('clocks', 'can'), raws, strict=True)))
      for kind, raw in messages:
        trip.take(kind, raw)
      trips.append((trip.wall_offset_ns, trip.latest, trip.result()))
    self.assertEqual((trips[0], len(trips[0][1])), (trips[1], 1))
    self.assertIsNotNone(trips[0][0])

  def test_garbage_after_the_last_good_block_costs_only_itself(self):
    chance, items = random.Random(1), [event('can', 100 + index, 40) for index in range(60)]
    for item in items:
      for frame in item.can:
        frame.dat = chance.randbytes(32)
    packed = b''.join(pack(items))
    folder, counts, good = self.root / f'{ROUTE}--0', [], len(packed) // 4096 // 2 * 4096
    folder.mkdir()
    for end in (b'', chance.randbytes(9000)):  # the power went: nothing more, or whatever was there before
      (folder / 'rlog.zst').write_bytes(packed[:good] + end)
      follower = self.follow(folder / 'rlog.zst')
      counts.append(len(follower.read()))
    self.assertGreater(counts[0], 10)
    self.assertEqual(counts, [counts[0]] * 2)

  def test_a_file_that_unpacks_for_ever_ends(self):
    folder = self.root / f'{ROUTE}--0'
    folder.mkdir()
    (folder / 'rlog.zst').write_bytes(b''.join(pack(next(logs(9)))[:-1]))
    for limit, ended in ((1 << 30, False), (1 << 16, True)):
      with mock.patch.object(log_follow, 'MAX_LOG_BYTES', limit):
        follower = self.follow(folder / 'rlog.zst')
        follower.read()
      self.assertEqual(follower.ended, ended)

  def test_a_header_that_is_none_ends_the_log_at_once(self):
    folder = self.root / f'{ROUTE}--0'
    folder.mkdir()
    for header in (b'\xff\xff\xff\x00' + bytes(4), bytes(4) + b'\xff\xff\xff\x7f'):  # 16 million segments, 16 GB in one
      compressor = zstandard.ZstdCompressor(level=1).compressobj()
      (folder / 'rlog.zst').write_bytes(compressor.compress(header + bytes(1 << 16)) + compressor.flush(zstandard.COMPRESSOBJ_FLUSH_BLOCK))
      follower = self.follow(folder / 'rlog.zst')
      self.assertEqual((follower.read(), follower.ended), ([], True))  # instead of keeping everything that comes until it is complete

  def test_messages_in_several_segments(self):
    items = [event('can', 100 + index, count) for index, count in enumerate((3, 300, 700, 1200, 2000, 4000, 8000, 3))]
    for item in items:
      for frame in item.can:
        frame.dat = bytes(60)
    raws = [item.to_bytes() for item in items]
    more = {int.from_bytes(raw[:4], 'little') for raw in raws}
    self.assertTrue({0, 1} <= {count % 2 for count in more if count}, more)  # their table is filled up to eight bytes
    write_segment(self.root, 0, items)
    follower = LogFollower(self.root / f'{ROUTE}--0' / 'rlog.zst', ['can'])
    self.assertEqual([raw for _, raw in follower.read()], raws)
    follower.close()

  def test_can_is_read_as_cereal_reads_it(self):
    addresses = [address for _, address in WANTED] + [0x11d, 0, 0x7ff, 0x800 + 0x11c, 0x18da10f1]
    for count in (0, 1, 2, 50, 700):
      message = event('can', count + 1, count)
      for slot, frame in enumerate(message.can):
        frame.address, frame.src, frame.dat = addresses[slot * 7 % len(addresses)], (0, 2, 128, 1)[slot % 4], bytes(range(slot % 9))
        frame.deprecated.busTime = slot * 40503 % 65536  # between address and bus, and nobody's business
      expected = [((frame.src, frame.address), bytes(frame.dat)) for frame in message.can if (frame.src, frame.address) in WANTED]
      with mock.patch.object(log_follow, 'log', None if 0 < count < 700 else log):  # and without its help
        self.assertEqual(can_frames(message.to_bytes(), LOWEST_BYTES, WANTED), (message.logMonoTime, expected))


class PowerTest(FolderCase):
  """The power goes at every single step."""

  def setUp(self):
    super().setUp()
    for number, items in enumerate(parts := list(logs(36, 11, 24))):
      write_segment(self.root, number, items)
    last = self.root / f'{ROUTE}--2' / 'rlog.zst'
    blocks = pack(parts[-1])
    last.write_bytes(b''.join(blocks[:len(blocks) * 3 // 4]))  # and the last log is cut off
    patch = mock.patch.object(log_follow, 'PIECE_BYTES', 1 << 12)
    patch.start()
    self.addCleanup(patch.stop)
    self.whole = read_drive(self.root, ROUTE)

  def read(self, steps=None, *, marks=()):
    """Reads on from what was saved, and stops dead after so many steps."""
    reader = DriveReader(self.root, ROUTE, self.folder)
    self.addCleanup(reader.close)
    reader.trip.press(marks)
    while steps is None or steps > 0:
      if not reader.step():
        reader.finish()
        return reader.result()
      if steps is not None:
        steps -= 1
    return None

  def test_the_drive_is_the_same_wherever_it_was_cut(self):
    self.assertGreater(self.whole['report']['hands'] + self.whole['report']['gas'], 0)
    steps, reader = 0, DriveReader(self.root, ROUTE)
    while reader.step():
      steps += 1
    self.assertGreater(steps, 20)
    for cut in range(steps + 1):
      state_path(self.folder, ROUTE).unlink(missing_ok=True)
      self.read(cut)
      self.assertEqual(self.read(), self.whole, cut)
    state_path(self.folder, ROUTE).unlink()
    for _ in range(3 * steps):  # and again and again: every log is finished sooner or later
      if (result := self.read(steps // 3 + 1)) is not None:
        break
    self.assertEqual(self.read() if result is None else result, self.whole)

  def test_a_state_saved_in_the_middle_of_a_log_goes_on_from_there(self):
    reader = DriveReader(self.root, ROUTE, self.folder)
    seen = 0
    while reader.step():
      if reader.log is None:
        continue
      reader.save()
      seen += 1
      with mock.patch.object(trip_reader.TripSummary, 'take', autospec=True, side_effect=trip_reader.TripSummary.take) as take:
        other = DriveReader(self.root, ROUTE, self.folder)
        other.step()
      self.assertLess(take.call_count, 1500)  # what was read before isn't read again
      if seen % 5 == 0:
        self.assertEqual(self.read(), self.whole)
    self.assertGreater(seen, 15)

  def test_a_power_cut_while_saving_leaves_the_state_before(self):
    path = state_path(self.folder, ROUTE)
    for broken in ('write', 'fsync', 'replace'):
      path.unlink(missing_ok=True)
      reader = DriveReader(self.root, ROUTE, self.folder)
      while reader.files < 1:
        reader.step()
      before = path.read_bytes()
      if broken == 'write':
        patch = mock.patch.object(trip_reader.pickle, 'dumps', side_effect=KeyboardInterrupt)
      else:
        patch = mock.patch.object(trip_reader.os, broken, side_effect=KeyboardInterrupt)  # nothing after it happens
      with patch, self.assertRaises(KeyboardInterrupt):
        while reader.step():
          pass
      self.assertEqual(path.read_bytes(), before, broken)
      self.assertEqual(self.read(), self.whole, broken)

  def test_a_damaged_or_foreign_state_costs_only_time(self):
    self.read(25)
    path = state_path(self.folder, ROUTE)
    good = path.read_bytes()
    size = len(good)
    flipped = good[:100] + bytes((good[100] ^ 1,)) + good[101:]
    for bad in (b'', good[:40], good[:size // 2], good[:-1], flipped, b'\0' * size, good + b'\0', bytes(32) + good[32:]):
      path.write_bytes(bad)
      reader = DriveReader(self.root, ROUTE, self.folder)
      self.assertEqual((reader.files, reader.number), (0, -1))
      self.assertEqual(self.read(), self.whole)
    path.write_bytes(good)
    self.assertGreater(DriveReader(self.root, ROUTE, self.folder).files, 0)
    state_path(self.folder, OTHER).write_bytes(good)  # of another drive
    self.assertEqual(DriveReader(self.root, OTHER, self.folder).files, 0)

  def test_a_state_only_fits_the_program_that_wrote_it(self):
    self.assertEqual(trip_reader.PROGRAM, trip_reader.program())
    modules = {sys.modules[module].__file__ for module, _ in trip_reader.KNOWN if module.startswith('openpilot.')} | {log_follow.__file__, trip_reader.__file__}
    self.assertGreaterEqual(len(modules), 6)
    for file in modules:  # another version of any of them
      other = trip_reader.program(lambda path, file=file: path.read_bytes() + b' ' * (str(path) == file))
      self.assertNotEqual(other, trip_reader.PROGRAM, file)

  def test_only_numbers_can_be_in_a_state(self):
    class Bad:
      def __reduce__(self):
        return os.system, ('exit 1',)
    for bad in (Bad(), Path('/')):
      with self.assertRaises(trip_reader.pickle.UnpicklingError):
        trip_reader._Unpickler(trip_reader.io.BytesIO(trip_reader.pickle.dumps(bad))).load()

  def test_a_full_disk_changes_no_number_and_leaves_nothing_behind(self):
    with mock.patch.object(trip_reader.os, 'fsync', side_effect=OSError('No space left on device')):
      self.assertEqual(self.read(), self.whole)
    self.assertEqual(list(self.folder.iterdir()), [])
    self.folder.rmdir()
    self.assertEqual(self.read(), self.whole)

  def test_logs_that_are_deleted_meanwhile(self):
    reader = DriveReader(self.root, ROUTE, self.folder)
    while reader.files < 1:
      reader.step()
    for number in (0, 1):
      (self.root / f'{ROUTE}--{number}' / 'rlog.zst').unlink()
    result = self.read()
    self.assertLess(result['seconds'], self.whole['seconds'] - 10)
    self.assertEqual(result['startTime'], self.whole['startTime'])

  def test_a_press_that_arrives_late_is_put_where_it_belongs(self):
    pressed = 104_300_000_000
    expected = read_drive(self.root, ROUTE, marks=[pressed])['marks']
    self.assertEqual([mark['monoNs'] for mark in expected], [pressed])
    reader = DriveReader(self.root, ROUTE)
    while reader.trip.last is None or reader.trip.last < pressed + 4 * 10**9:
      reader.step()
    for _ in range(3):
      reader.trip.press([pressed])  # Galaxy sends all of them every time
      reader.step()
    while reader.step():
      pass
    self.assertEqual(reader.result()['marks'], expected)


class WorkTest(FolderCase):
  def setUp(self):
    super().setUp()
    self.told, self.now = [], 100.0
    self.work = Work(self.root, self.folder, self.told.append, boottime=lambda: self.now)
    folder = self.root / f'{ROUTE}--0'
    folder.mkdir()
    self.log, self.at = (folder / 'rlog.zst').open('ab'), 100.0
    self.addCleanup(self.log.close)
    self.compressor = zstandard.ZstdCompressor(level=1).compressobj()

  def record(self, seconds, **changes):
    """The recorder writes on, and the process has all the time it wants."""
    data = b''.join(item.to_bytes() for item in drive([(seconds, changes)], start=self.at))
    self.log.write(self.compressor.compress(data) + self.compressor.flush(zstandard.COMPRESSOBJ_FLUSH_BLOCK))
    self.log.flush()
    self.at += seconds
    self.now = self.at
    while self.work.step():
      pass
    kinds, self.told[:] = [answer['kind'] for answer in self.told], []
    return kinds

  def test_the_report_comes_before_park_and_once_in_park(self):
    self.work.order(ROUTE, [], {})
    self.assertEqual(self.record(60), [])
    self.assertEqual(self.record(3, mph=8), ['soon'])
    self.assertEqual(self.record(3, mph=5), [])
    self.assertEqual(self.record(30, mph=5), ['soon'])
    self.assertFalse(state_path(self.folder, ROUTE).exists())
    self.assertEqual(self.record(1, mph=0, gear=0), ['park'])
    self.assertTrue(state_path(self.folder, ROUTE).exists())  # the key may go off now
    self.assertEqual(DriveReader(self.root, ROUTE, self.folder).result()['parked'], True)
    self.assertEqual(self.record(60, mph=0, gear=0), [])  # not twice for the same
    for gear in (1, 2):  # reverse and neutral
      self.assertNotIn('park', self.record(30, mph=0, gear=gear))
    self.assertEqual(self.record(2, mph=0, gear=0), ['park'])

  def test_nothing_is_made_ready_for_leaving_the_driveway(self):
    self.work.order(ROUTE, [], {})
    self.assertEqual(self.record(60, mph=8), [])
    self.assertEqual(self.record(60, mph=8), ['soon'])  # a fifth of a mile

  def test_who_is_far_behind_says_nothing_yet(self):
    self.work.order(ROUTE, [], {})
    self.record(60)
    data = b''.join(item.to_bytes() for item in drive([(5, {'mph': 0, 'gear': 0})], start=self.at))
    self.log.write(self.compressor.compress(data) + self.compressor.flush(zstandard.COMPRESSOBJ_FLUSH_BLOCK))
    self.log.flush()
    self.now = self.at + 60
    while self.work.step():
      pass
    self.assertEqual(self.told, [])
    self.now = self.at + 6
    self.assertTrue(self.work.step())
    self.assertEqual([answer['kind'] for answer in self.told], ['park'])

  def test_the_drive_being_driven_goes_first_and_the_one_before_is_finished(self):
    write_segment(self.root, 0, drive([(20, {})]), route=OTHER)
    self.work.order(ROUTE, [OTHER], {})
    kinds = self.record(30)
    self.assertEqual(kinds, ['reading', 'done'])
    self.assertEqual(self.record(5, mph=0, gear=0), ['park'])
    self.work.order(None, [ROUTE], {})  # the drive is over
    while self.work.step():
      pass
    self.assertEqual([(answer['kind'], answer['route'], answer.get('files')) for answer in self.told], [('reading', ROUTE, None), ('done', ROUTE, 1)])
    self.assertAlmostEqual(self.told[-1]['summary']['seconds'], 35, delta=.3)
    self.assertFalse(self.work.step())

  def test_what_was_read_is_saved_when_the_drive_ends(self):
    self.work.order(ROUTE, [], {})
    self.record(30)
    self.assertFalse(state_path(self.folder, ROUTE).exists())  # in the middle of its first log
    self.work.order(None, [], {})
    reader = DriveReader(self.root, ROUTE, self.folder)
    self.assertEqual((reader.number, reader.files, reader.count > 0), (0, 0, True))
    self.assertAlmostEqual(reader.result()['seconds'], 30, delta=.3)

  def test_what_is_settled_is_worked_out_on_the_way(self):
    write_segment(self.root, 0, drive([(30, {})]), route=OTHER)
    with mock.patch.object(log_follow, 'PIECE_BYTES', 1 << 8), mock.patch.object(trip_reader.TripSummary, 'settle', autospec=True) as settle:
      read_drive(self.root, OTHER)
    self.assertGreater(settle.call_count, 5)  # or the whole drive stays in memory, and in every saved state

  def test_a_log_that_goes_away_costs_only_itself(self):
    for number, items in enumerate(logs(30, 10, 20)):
      write_segment(self.root, number, items, route=OTHER)
    (self.root / f'{OTHER}--1' / 'rlog.zst').unlink()
    (self.root / f'{OTHER}--1' / 'rlog.zst').mkdir()  # there when it is looked for, but it can't be opened
    reader = DriveReader(self.root, OTHER)
    while reader.step():
      pass
    self.assertEqual((reader.files, reader.number), (3, 2))
    self.assertAlmostEqual(reader.result()['seconds'], 20, delta=.5)

  def test_damaged_messages_cost_the_rest_of_their_log(self):
    parts = list(logs(60, 20, 40))
    whole, chance = b''.join(item.to_bytes() for item in parts[1]), random.Random(5)
    for number in (0, 2):
      write_segment(self.root, number, parts[number], route=OTHER)
    folder = self.root / f'{OTHER}--1'
    folder.mkdir()
    for _ in range(15):
      damaged = bytearray(whole)
      for _ in range(chance.choice((1, 20, 400))):
        damaged[chance.randrange(len(whole) // 4, len(whole))] = chance.randrange(256)
      (folder / 'rlog.zst').write_bytes(zstandard.ZstdCompressor(level=1).compress(bytes(damaged)))
      reader = DriveReader(self.root, OTHER)
      while reader.step():
        pass
      result = reader.result()
      self.assertEqual((reader.files, reader.number), (3, 2))
      self.assertTrue(44 < result['seconds'] < 60.5, result['seconds'])

  def test_a_log_without_the_name_of_the_car_is_not_trusted(self):
    write_segment(self.root, 0, [item for item in drive([(5, {})]) if item.which() != 'carParams'], route=OTHER)
    self.assertIsNone(read_drive(self.root, OTHER))

  def test_another_vehicle_is_left_alone(self):
    write_segment(self.root, 0, drive([(5, {})], fingerprint='TOYOTA_PRIUS'), route=OTHER)
    self.work.order(OTHER, [], {})
    for _ in range(9):
      self.work.step()
    self.assertEqual(self.told, [])
    self.work.order(None, [OTHER], {})
    while self.work.step():
      pass
    self.assertEqual(self.told, [])


@unittest.skipUnless(sys.platform == 'linux', 'how it gives way is how Linux does it')
class ProcessTest(FolderCase):
  """The real process."""

  def setUp(self):
    super().setUp()
    for number, items in enumerate(logs(36, 11, 24)):
      write_segment(self.root, number, items)
    self.reader = ReaderProcess(self.root, self.folder)
    self.addCleanup(self.reader.close)

  def wait(self, what, seconds=60):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
      if (value := what()):
        return value
      time.sleep(.01)
    self.fail('It took too long')

  def answers(self, kind, pace='parked', live=None, old=(ROUTE,)):
    return self.wait(lambda: next((answer for answer in self.reader.turn(pace, live, list(old), {}) if answer['kind'] == kind), None))

  @staticmethod
  def state(pid):
    try:
      return Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
      return None

  def test_it_reads_a_drive_and_takes_only_what_nobody_wants(self):
    self.reader.turn('slowly', None, [ROUTE], {})
    pid = self.reader.child.pid
    self.wait(lambda: self.reader.turn('slowly', None, [ROUTE], {}) or self.reader.at)
    self.assertEqual(os.sched_getscheduler(pid), os.SCHED_IDLE)
    self.assertLessEqual(os.sched_getaffinity(pid), {0, 1, 2})
    self.assertGreaterEqual(os.getpriority(os.PRIO_PROCESS, pid), trip_reader_start.NICE)
    self.assertEqual(Path(f'/proc/{pid}/oom_score_adj').read_text().strip(), '1000')
    self.assertFalse([path for path in Path(f'/proc/{pid}/maps').read_text().split() if 'msgq' in path])  # listens to nobody
    done = self.answers('done')
    self.assertEqual(done['summary'], json.loads(json.dumps(read_drive(self.root, ROUTE))))
    self.assertEqual((done['files'], self.reader.unfinished()), (3, {ROUTE}))
    self.reader.forget(ROUTE)
    self.assertEqual(self.reader.unfinished(), set())

  def test_it_stands_still_when_it_must(self):
    self.wait(lambda: self.reader.turn('parked', None, [ROUTE], {}) or self.reader.ready)
    pid = self.reader.child.pid
    self.assertEqual(self.reader.turn('stop', None, [ROUTE], {}), [])
    self.wait(lambda: self.state(pid) == 'T')
    before = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[11:13]
    time.sleep(.3)
    self.assertEqual(before, Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[11:13])
    self.answers('done')
    self.assertEqual(self.reader.child.pid, pid)

  def test_its_place_in_the_line_follows_the_gear(self):
    script = '\n'.join(('import sys', 'from pathlib import Path', 'from openpilot.starpilot.galaxy import trip_reader as reader',
                        'reader.give_way = lambda parked: print(parked, file=sys.stderr, flush=True)', 'reader.run(Path(sys.argv[1]), Path(sys.argv[2]))'))
    child = subprocess.Popen([sys.executable, '-c', script, str(self.root), str(self.folder)], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                             stderr=subprocess.PIPE, text=True)
    self.addCleanup(child.stderr.close)
    for parked in (True, False, True):
      child.stdin.write(json.dumps({'parked': parked, 'live': None, 'old': [], 'marks': {}}) + '\n')
      child.stdin.flush()
      self.assertEqual(child.stderr.readline(), f'{parked}\n')
    child.stdin.close()
    self.assertEqual(child.wait(timeout=30), 0)

  def test_what_is_known_of_a_deleted_drive_goes_with_it(self):
    for route in (ROUTE, OTHER):
      state_path(self.folder, route).write_bytes(b'')
    self.assertEqual(self.reader.unfinished(), {ROUTE})  # the other one has no recording
    self.assertEqual([path.name for path in self.folder.glob('*.state')], [f'{ROUTE}.state'])

  def test_after_every_failure_it_waits_longer_and_then_gives_up(self):
    now = [100.0]
    reader = ReaderProcess(self.root, self.folder, monotonic=lambda: now[0])
    with mock.patch.object(reader, '_start', side_effect=OSError) as start:
      for count, wait in enumerate((10, 20, 40, 80, 100000), 1):
        for later in (0, wait - 1):
          now[0] += later
          self.assertEqual(reader.turn('parked', None, [ROUTE], {}), [])
          self.assertEqual(start.call_count, count)
        now[0] += 1
      reader.turn('parked', None, [ROUTE], {})
      self.assertEqual(start.call_count, 5)

  def test_without_work_there_is_no_process(self):
    self.assertEqual(self.reader.turn('parked', None, [], {}), [])
    self.assertIsNone(self.reader.child)

  def test_it_ends_when_galaxy_lets_go_of_it(self):
    self.wait(lambda: self.reader.turn('parked', None, [ROUTE], {}) or self.reader.ready)
    self.reader.child.stdin.close()
    self.assertEqual(self.reader.child.wait(timeout=30), 0)

  def test_held_while_it_starts_it_goes_away_and_nothing_counts(self):
    self.reader.turn('slowly', None, [ROUTE], {})
    child = self.reader.child
    self.assertEqual(self.reader.turn('stop', None, [ROUTE], {}), [])
    self.assertEqual((self.reader.child, self.reader.failures, child.poll()), (None, 0, -signal.SIGKILL))
    self.answers('done')

  def test_killed_at_any_moment_it_costs_time_and_nothing_else(self):
    whole, killed, done = json.loads(json.dumps(read_drive(self.root, ROUTE))), 0, None
    with mock.patch.object(ReaderProcess, 'TRIES', 10**6):
      while done is None:
        self.reader.retry_at, self.reader.lost = 0, {}
        done = next((answer for answer in self.reader.turn('parked', None, [ROUTE], {}) if answer['kind'] == 'done'), None)
        if self.reader.child is not None and killed < 12 and not done:
          time.sleep(.05 * killed)
          self.reader.child.kill()
          self.reader.child.wait()
          killed += 1
    self.assertEqual((killed, done['summary']), (12, whole))

  def test_a_reader_that_keeps_dying_is_left_alone(self):
    clock = [0.0]
    self.reader.monotonic = lambda: clock[0]
    with mock.patch.object(trip_reader.sys, 'executable', '/bin/false'):
      for clock[0] in range(0, 9000, 3):
        self.assertEqual(self.reader.turn('parked', ROUTE, [OTHER], {}), [])
        if self.reader.child is not None:
          self.reader.child.wait()
    self.assertEqual((self.reader.failures, self.reader.child), (ReaderProcess.TRIES, None))
    for error in (OSError('Cannot allocate memory'), ValueError()):
      other = ReaderProcess(self.root, self.folder)
      with mock.patch.object(trip_reader.subprocess, 'Popen', side_effect=error):
        self.assertEqual(other.turn('parked', ROUTE, [], {}), [])
      self.assertEqual((other.failures, other.child), (1, None))

  def test_the_next_drive_has_all_its_tries_again(self):
    """The comma keeps its power between two drives, so Galaxy and this go on."""
    now = [100.0]
    self.reader.monotonic = lambda: now[0]
    with mock.patch.object(trip_reader.sys, 'executable', '/bin/false'):
      for now[0] in range(100, 9100, 3):
        self.reader.turn('parked', OTHER, [], {})
        if self.reader.child is not None:
          self.reader.child.wait()
    self.assertEqual((self.reader.failures, self.reader.child), (ReaderProcess.TRIES, None))
    self.reader.lost[OTHER] = 2
    self.assertEqual(self.reader.turn('stop', None, [], {}), [])  # the key is off
    self.assertEqual(self.reader.failures, ReaderProcess.TRIES)
    self.wait(lambda: self.reader.turn('parked', ROUTE, [], {}) or self.reader.ready, 20)
    self.assertEqual((self.reader.failures, self.reader.lost), (0, {}))

  def test_a_drive_it_dies_with_twice_does_not_keep_it_from_the_others(self):
    write_segment(self.root, 0, drive([(3, {})]), route=OTHER)
    for _ in range(2):
      self.reader.retry_at = 0
      self.reader.close()
      self.wait(lambda: self.reader.turn('slowly', None, [ROUTE, OTHER], {}) or self.reader.at == ROUTE)
      self.reader.child.kill()
      self.reader.child.wait()
      self.reader.turn('stop', None, [], {})
    self.assertEqual(self.reader.lost, {ROUTE: 2})
    self.reader.retry_at = 0
    self.assertEqual(self.answers('done', old=(ROUTE, OTHER))['route'], OTHER)

  GALAXY = '''
import sys, time
from pathlib import Path
from openpilot.starpilot.galaxy.trip_reader import ReaderProcess
reader = ReaderProcess(Path(sys.argv[1]), Path(sys.argv[2]))
while True:
  answers = reader.turn(sys.argv[3], sys.argv[4], [], {})
  if reader.ready:
    if sys.argv[3] == 'parked' and len(sys.argv) > 5:
      sys.argv[3] = 'stop'
    print(reader.child.pid, flush=True)
  time.sleep(.05)
'''

  def galaxy(self, *arguments):
    command = [sys.executable, '-c', self.GALAXY, str(self.root), str(self.folder), 'parked', ROUTE, *arguments]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, text=True)
    self.addCleanup(process.stdout.close)
    self.addCleanup(process.wait)
    self.addCleanup(process.kill)
    return process, int(process.stdout.readline())

  def test_it_never_outlives_galaxy_not_even_held(self):
    for held in ((), ('held',)):
      galaxy, child = self.galaxy(*held)
      if held:
        self.wait(lambda child=child: self.state(child) == 'T')
      else:
        self.assertIsNotNone(self.state(child))
      galaxy.kill()  # as a crash: nothing is cleaned up
      galaxy.wait()
      self.wait(lambda child=child: self.state(child) in (None, 'Z'), 5)

  def test_there_is_never_a_second_one(self):
    galaxy, first = self.galaxy()
    self.wait(lambda: (self.folder / f'{ROUTE}.state').exists())
    self.wait(lambda: self.reader.turn('parked', None, [ROUTE], {}) or self.reader.failures)
    self.assertEqual(self.reader.failures, 1)
    self.assertIsNotNone(self.state(first))
    galaxy.kill()
    galaxy.wait()
    self.reader.retry_at = 0
    self.answers('done')

  def test_openpilot_does_not_know_it(self):
    """So it can't miss it either: processNotRunning is about the manager's own processes."""
    self.assertFalse([name for name, process in managed_processes.items() if 'trip' in name or 'trip_reader' in getattr(process, 'module', '')])


class GiveWayTest(unittest.TestCase):
  def test_last_in_line_while_driving_and_like_others_in_park(self):
    for parked, policy in ((False, os.SCHED_IDLE), (True, os.SCHED_OTHER)):
      for trouble in (None, PermissionError):
        with mock.patch.object(trip_reader_start.os, 'sched_setscheduler', side_effect=trouble) as scheduler:
          trip_reader_start.give_way(parked)
        self.assertEqual(scheduler.call_args.args[:2], (0, policy))

  def test_a_quarter_of_a_core_while_driving(self):
    self.assertAlmostEqual(trip_reader.rest(True, False, .1), .3)
    self.assertEqual(trip_reader.rest(True, True, .1), 0)
    self.assertEqual([trip_reader.rest(False, parked, 0) for parked in (False, True)], [.25, .1])


class MeasureTest(unittest.TestCase):
  def test_it_reads_a_drive_like_while_driving_and_says_what_that_costs(self):
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(trip_reader, 'settle_down') as settle_down, mock.patch('builtins.print') as told, \
         mock.patch.object(trip_reader.time, 'sleep') as sleep:
      root, folder = Path(directory) / 'realdata', Path(directory) / 'new'
      root.mkdir()
      folder.mkdir()
      for number, items in enumerate(logs(9, 4)):
        write_segment(root, number, items)
      trip_reader.measure(root, folder, ROUTE)
      lines = ' '.join(call.args[0] for call in told.call_args_list)
      self.assertRegex(lines, r'^2 logs in .* processor time \d+\.\d\d s .* saving: [1-9]\d* kB, at most .* at the end: .* [1-9]\d+ bytes .*memory: \d+ MB')
      self.assertTrue(settle_down.called and sleep.called)


class RoadTest(unittest.TestCase):
  def setUp(self):
    self.now = 5000.0
    self.device = {'started': True, 'startedMonoTime': 4000 * 10**9, 'cpuUsagePercent': [60, 70, 65, 99, 99, 99, 99, 99]}
    self.car, self.state = {'gearShifter': 'drive', 'vEgo': 30.0}, {'alertSize': 'none'}
    self.silent, self.asked = set(), []
    self.road = Road(boottime=lambda: self.now if self.now > 5000 else 4050.0, receive=self.receive)
    self.road.boottime = lambda: self.now

  def receive(self, name):
    self.asked.append(name)
    if name in self.silent:
      return None
    message = event(name, self.now)
    for key, value in {'deviceState': self.device, 'carState': self.car, 'selfdriveState': self.state}[name].items():
      setattr(getattr(message, name), key, value)
    return message.as_reader()

  def pace(self, off=False, on=True, wait=0.0):
    self.now += wait
    self.road.look()
    return self.road.pace(off, on)

  def test_only_while_nothing_is_in_the_way(self):
    self.assertEqual(self.pace(), 'slowly')
    self.assertEqual(self.pace(on=False), 'stop')
    for what, bad in ((self.state, {'alertSize': 'small'}), (self.state, {'alertSize': 'full'}),
                      (self.device, {'cpuUsagePercent': [90, 85, 95, 0, 0, 0, 0, 0]}), (self.device, {'cpuUsagePercent': []})):
      good = dict(what)
      what.update(bad)
      self.assertEqual(self.pace(wait=.2), 'stop', bad)
      what.update(good)
      self.assertEqual(self.pace(wait=1.8), 'stop', bad)  # it doesn't jump in between two alerts
      self.assertEqual(self.pace(wait=.5), 'slowly', bad)
    for warm in ({'thermalStatus': 'overheated'}, {'maxTempC': 80.0}, {'cpuTempC': [60.0, 81.0, 60.0]}):
      device, self.device = self.device, self.device | warm
      self.assertEqual(self.pace(), 'stop', warm)
      self.device = device
      self.assertEqual(self.pace(), 'slowly')

  def test_not_while_everything_is_loading(self):
    self.device['startedMonoTime'] = int((self.now - 100) * 1e9)
    self.assertEqual(self.pace(), 'stop')
    self.car = {'gearShifter': 'park', 'vEgo': 0.0}
    self.assertEqual(self.pace(), 'stop')
    self.assertEqual(self.pace(wait=21), 'parked')
    self.now = 100.0
    self.assertEqual(Road(boottime=lambda: self.now, receive=self.receive).pace(True, True), 'stop')

  def test_park_is_park(self):
    self.state = {'alertSize': 'mid'}  # nobody drives
    for gear, speed, pace in (('park', 0.0, 'parked'), ('park', 2.0, 'stop'), ('reverse', 0.0, 'stop'), ('neutral', 0.0, 'stop'), ('drive', 0.0, 'stop')):
      self.car = {'gearShifter': gear, 'vEgo': speed}
      self.assertEqual((self.pace(wait=3), self.pace(on=False)), (pace, pace), gear)

  def test_silence_is_no_permission(self):
    for name in Road.SERVICES:
      self.silent = set()
      self.assertEqual(self.pace(wait=5), 'slowly')
      self.silent = {name}
      self.assertEqual(self.pace(wait=3.5), 'stop', name)
    self.silent = set(Road.SERVICES)
    self.assertEqual((self.pace(wait=9), self.road.driving(), self.pace(off=True)), ('stop', False, 'parked'))
    self.silent, self.device['started'] = set(), False
    self.assertEqual((self.pace(), self.road.driving()), ('stop', False))

  def test_a_galaxy_that_crashed_during_the_drive_takes_no_more_places(self):
    self.car = {'gearShifter': 'park', 'vEgo': 0.0}
    again = Road(boottime=lambda: self.now, receive=self.receive)  # 1000 seconds after this drive began
    for _ in range(3):
      again.look()
    self.assertEqual((set(self.asked), again.driving(), again.pace(False, True), again.pace(True, True)), ({'deviceState'}, True, 'stop', 'parked'))
    self.device['startedMonoTime'] = int((self.now + 5) * 1e9)  # the next drive
    self.now += 300
    again.look()
    self.assertEqual((set(self.asked), again.pace(False, True)), (set(Road.SERVICES), 'parked'))

  def test_nothing_but_the_comma_itself_is_asked_while_it_does_not_drive(self):
    self.device['started'] = False
    self.pace()
    self.assertEqual(set(self.asked), {'deviceState'})

  def test_it_listens_once_and_in_one_thread(self):
    subscribed = []
    device = event('deviceState', 0)
    device.deviceState.started, device.logMonoTime = True, time.clock_gettime_ns(time.CLOCK_BOOTTIME)
    device.deviceState.startedMonoTime = device.logMonoTime
    socket = types.SimpleNamespace(receive=lambda non_blocking: device.to_bytes())
    road, blocked = Road(), []
    def look():
      with mock.patch('openpilot.cereal.messaging.sub_sock', side_effect=lambda name, conflate: subscribed.append((name, conflate)) or socket):
        for _ in range(3):
          road.look()
      blocked.append(signal.SIGUSR2 in signal.pthread_sigmask(signal.SIG_BLOCK, []))
    thread = threading.Thread(target=look)
    thread.start()
    thread.join()
    self.assertEqual((subscribed, blocked), ([(name, True) for name in Road.SERVICES], [True]))


if __name__ == '__main__':
  unittest.main()
