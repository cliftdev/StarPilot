"""The clips of marked moments that stay when the comma deletes the recording: made only in Park, whole or not at all, never deleted by themselves."""

import json
import math
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import trip_keep
from openpilot.starpilot.galaxy.tests.test_trip_clip import BEGIN, ROUTE, SECOND, DriveCase, HTTPCase, taken, watch
from openpilot.starpilot.galaxy.trip_clip import NoClip, TripClips
from openpilot.starpilot.galaxy.trip_keep import ABOUT, DELETED, LARGEST, MAKING, NUMBERS, READING, ROOM, UNDO_S, VIDEO, ClipKeeper, KeptClips
from openpilot.starpilot.galaxy.trip_reader import START
from openpilot.system.loggerd import deleter

GB = 1024 ** 3
PATIENCE_S = 20  # of the test itself


def mark(seconds):
  return f'{ROUTE}:{BEGIN + round(seconds * SECOND)}'


def disk(free, size=100 * GB):
  return types.SimpleNamespace(f_bavail=free // 4096, f_frsize=4096, f_blocks=size // 4096)


class KeepCase(DriveCase):
  def setUp(self):
    super().setUp()
    self.now, self.standing, self.free = 1000.0, True, 50 * GB
    self.store = self.root.parent / 'marked-clips'
    self.fresh()

  def fresh(self):
    """Galaxy was started again."""
    if hasattr(self, 'keeper'):
      self.keeper.close()
    self.kept = KeptClips(self.store, monotonic=lambda: self.now, disk=lambda _: disk(self.free))
    self.keeper = ClipKeeper(self.kept, self.root, lambda: self.standing, monotonic=lambda: self.now)
    self.addCleanup(self.keeper.close)

  def turn(self, *marks, live=None, may=True):
    self.now += .2
    return self.keeper.turn(may, lambda: marks, live)

  def make(self, *marks, live=None):
    """Until there is nothing more to do."""
    self.keeper.scan_at = self.keeper.next_at = -1
    until = time.monotonic() + PATIENCE_S
    while self.turn(*marks, live=live):
      self.assertLess(time.monotonic(), until)
      if self.keeper.work is not None:
        time.sleep(.02)

  def working(self, *marks, numbers=False, live=None):
    """Until a piece of work is under way."""
    until = time.monotonic() + PATIENCE_S
    while self.keeper.work is None or self.keeper.work.piece[1] is not numbers:
      self.assertLess(time.monotonic(), until)
      self.turn(*marks, live=live)
      time.sleep(.005)
    return self.keeper.work

  def files(self):
    return sorted(str(path.relative_to(self.store)) for path in self.store.rglob('*') if not path.is_dir())


class KeepTest(KeepCase):
  def test_a_kept_clip_is_the_same_one_after_the_recording_is_deleted(self):
    clips = TripClips(self.root, lambda _: True, self.kept)
    self.addCleanup(clips.close)
    before, numbers = clips.look(mark(66)), clips.numbers(mark(66))  # across the end of a minute
    pictures = self.film(self.find(66))
    self.assertEqual((before['state'], before['kept']), ('ready', False))
    self.assertIsNone(clips.video(mark(66)))
    self.make(mark(66))
    for minute in range(3):
      shutil.rmtree(self.folder(minute))
    for _ in range(2):
      self.assertEqual(clips.look(mark(66)), before | {'kept': True})
      self.assertEqual(clips.numbers(mark(66)), numbers)
      lease = clips.video(mark(66))
      self.assertEqual((lease.size, lease.source.current()), ((self.store / mark(66) / VIDEO).stat().st_size, True))
      lease.close()
      self.assertEqual(watch(self.store / mark(66) / VIDEO), pictures)
      self.fresh()  # and after a new start
      clips = TripClips(self.root, lambda _: True, self.kept)
    self.assertEqual(self.files(), [f'{mark(66)}/{name}' for name in (ABOUT, NUMBERS, VIDEO)])
    self.assertEqual([stat.S_IMODE(path.stat().st_mode) for path in (self.store, self.store / mark(66))], [0o700] * 2)
    self.assertEqual({stat.S_IMODE((self.store / name).stat().st_mode) for name in self.files()}, {0o600})

  def test_one_after_the_other_the_oldest_first_and_videos_before_numbers(self):
    started, start = [], self.keeper._start
    def seen(identifier, live, now):
      self.assertIsNone(self.keeper.work)
      started.append((self.keeper._piece(identifier), now))
      start(identifier, live, now)
    marks = [mark(150), mark(30), mark(66)]
    with mock.patch.object(self.keeper, '_start', seen):
      self.make(*marks)
    self.assertEqual([piece for piece, _ in started], [(mark(at), numbers) for numbers in (False, True) for at in (30, 66, 150)])
    self.assertGreaterEqual(min(after - before for (_, before), (_, after) in zip(started, started[1:], strict=False)), trip_keep.REST_S)
    with mock.patch.object(self.keeper, '_start', side_effect=AssertionError):  # and never twice
      self.make(*marks)
      self.fresh()
      with mock.patch.object(self.keeper, '_start', side_effect=AssertionError):
        self.make(*marks)

  def test_never_while_driving_and_what_was_begun_ends_at_once(self):
    for _ in range(5):
      self.assertFalse(self.turn(mark(30), may=False))
    self.standing = False  # put offroad by hand, but out of Park
    for _ in range(5):
      self.assertTrue(self.turn(mark(30)))
    self.assertEqual((self.keeper.work, self.store.exists()), (None, False))
    for numbers in (False, True):
      for may, standing in ((False, True), (True, False)):
        with self.subTest((numbers, may, standing)):
          self.standing = True
          work = self.working(mark(30), numbers=numbers)
          work.child.send_signal(signal.SIGSTOP)  # so that it can't be done already
          self.standing = standing
          self.turn(mark(30), may=may)
          self.assertEqual((self.keeper.work, work.child.returncode), (None, -signal.SIGKILL))
          self.assertEqual(self.files(), [f'{mark(30)}/{name}' for name in (ABOUT, VIDEO)] if numbers else [])
          self.assertFalse((self.store / MAKING).exists())
          self.keeper.scan_at = -1
    self.standing = True
    self.make(mark(30))  # that wasn't a failed try
    self.assertEqual(len(self.files()), 3)

  def test_half_a_clip_after_a_power_cut_is_thrown_away_and_made_again(self):
    whole = self.film(self.find(30))
    def cut_off(*_):
      raise KeyboardInterrupt
    for name in ('_write', '_sync'):  # the power goes before the clip got its name
      self.working(mark(30))
      with self.subTest(name), mock.patch.object(trip_keep, name, cut_off), self.assertRaises(KeyboardInterrupt), mock.patch.object(self.kept, 'discard'):
        self.make(mark(30))
      self.assertTrue((self.store / MAKING / VIDEO).exists())
      self.keeper.work = None
      self.fresh()
      self.assertEqual((self.kept.clips, self.kept.clip(MAKING)), ({}, None))
    (self.store / READING).write_bytes(b'{"half')
    (damaged := self.store / mark(30)).mkdir()  # never written like this, but a disk can break
    (damaged / VIDEO).write_bytes(b'x')
    for about in (b'', b'[]', b'{"schemaVersion":1}', b'{"schemaVersion":1,"segments":[["../x",1]],"start":1,"end":2,"pictures":3}',
                  b'{"schemaVersion":1,"segments":[["' + f'{ROUTE}--0'.encode() + b'",1]],"start":1,"end":0,"pictures":3}'):
      (damaged / ABOUT).write_bytes(about)
      self.fresh()
      self.assertEqual(self.kept.clips, {}, about)
    self.make(mark(30))
    self.assertEqual(self.files(), [f'{mark(30)}/{name}' for name in (ABOUT, NUMBERS, VIDEO)])
    self.assertEqual(watch(self.store / mark(30) / VIDEO), whole)

  def test_everything_is_on_the_disk_before_it_gets_its_name(self):
    done, rename, sync = [], os.rename, trip_keep._sync
    with mock.patch.object(trip_keep, '_sync', lambda path: (done.append(('sync', path.name)), sync(path))), \
         mock.patch.object(trip_keep.os, 'rename', lambda before, after: (done.append(('rename', after.name)), rename(before, after))):
      self.make(mark(30))
    self.assertEqual(done[:5], [('sync', VIDEO), ('sync', MAKING), ('rename', mark(30)), ('sync', 'marked-clips'), ('sync', mark(30))])

  def test_a_mark_at_the_very_end_of_a_drive(self):
    (self.folder(2) / 'rlog.lock').touch()
    self.make(mark(177), mark(115), live=ROUTE)  # its minute, and the one after it, are still being recorded
    self.assertEqual((self.kept.clips, self.files()), ({}, []))
    # The key went off. The next time the comma has power nobody records that drive any more, and its locks are removed.
    (self.folder(2) / 'rlog.lock').unlink()
    self.make(mark(177), mark(115), live='00000009--0123456789')
    self.assertEqual((self.kept.clip(mark(177)).end, self.kept.clip(mark(115)).end), (taken(3599), taken(2460)))
    self.assertEqual(watch(self.store / mark(177) / VIDEO)[0][-1], 3599)

  def test_between_two_minutes_it_waits_for_the_rest(self):
    kept_apart = self.root.parent / 'later'
    self.folder(2).rename(kept_apart)  # the second minute is finished, the third not begun
    self.make(mark(115), live=ROUTE)
    self.assertEqual(self.kept.clips, {})
    kept_apart.rename(self.folder(2))
    self.make(mark(115), live=ROUTE)
    self.assertEqual(self.kept.clip(mark(115)).end, taken(2460))

  def test_the_key_went_off_but_the_last_minute_is_not_closed_yet(self):
    (self.folder(2) / 'rlog.lock').touch()
    self.make(mark(115))  # nobody records that drive any more, and still its last minute is being written
    self.assertEqual((self.kept.clips, self.files()), ({}, []))
    look = trip_keep.find
    def closing(*where, **how):  # the recorder is done just after somebody looked
      try:
        return look(*where, **how)
      finally:
        (self.folder(2) / 'rlog.lock').unlink(missing_ok=True)
    with mock.patch.object(trip_keep, 'find', closing):
      self.keeper.scan_at = self.keeper.next_at = -math.inf
      self.turn(mark(115))
    self.assertEqual((self.keeper.work, self.files()), (None, []))
    self.make(mark(115))
    self.assertEqual(self.kept.clip(mark(115)).end, taken(2460))
    shutil.rmtree(self.folder(2))  # a drive that ends there, or whose next minute is gone, has nothing to wait for
    self.make(mark(114))
    self.assertEqual(self.kept.clip(mark(114)).end, taken(2399))

  def test_out_of_park_while_the_clip_is_looked_for(self):
    look = trip_keep.find
    def slow(*where, **how):
      self.standing = False
      return look(*where, **how)
    with mock.patch.object(trip_keep, 'find', slow), mock.patch.object(trip_keep.subprocess, 'Popen', side_effect=AssertionError):
      for _ in range(5):  # again and again: it is never a failed try
        self.standing = True
        for _ in range(3):
          self.assertTrue(self.turn(mark(30)))
        self.assertEqual((self.keeper.work, self.standing, self.store.exists()), (None, False, False))
    self.standing = True
    self.keeper.scan_at = -1
    self.turn(mark(30))  # back in Park it goes on where it was, also after the next look around
    self.assertEqual(self.keeper.work.piece, (mark(30), False))
    self.make(mark(30))
    self.assertEqual(len(self.files()), 3)

  def test_a_drive_the_driver_deletes_gets_no_more_clips(self):
    self.make(mark(30))
    before = self.files()
    self.keeper.scan_at = -1
    self.working(mark(30), mark(66), mark(100)).child.send_signal(signal.SIGSTOP)
    child = self.keeper.work.child
    self.assertEqual(self.keeper.missing, [mark(100)])  # the next one waits already
    with self.keeper.deleting() as delete:
      delete(ROUTE)
      with mock.patch.object(trip_keep, 'find', side_effect=AssertionError):  # nor is another one begun meanwhile
        self.assertEqual(self.keeper._missing([mark(30), mark(66), mark(150)]), [])
        child.send_signal(signal.SIGCONT)
        until = time.monotonic() + PATIENCE_S
        while self.keeper.work is not None or self.keeper.missing:
          self.assertLess(time.monotonic(), until)
          self.turn(mark(30), mark(66), mark(100))
          time.sleep(.01)
      for minute in range(3):
        shutil.rmtree(self.folder(minute))
    self.make(mark(30), mark(66), mark(100))
    self.assertEqual((self.files(), list(self.kept.clips)), (before, [mark(30)]))  # and the one that was kept stays

  def test_a_drive_that_could_not_be_deleted_gets_its_clips(self):
    self.working(mark(30)).child.send_signal(signal.SIGSTOP)
    with self.assertRaises(PermissionError), self.keeper.deleting() as delete:
      delete('0000000f--0123456789')  # this one went, the next one didn't
      delete(ROUTE)
      self.keeper.work.child.send_signal(signal.SIGCONT)
      until = time.monotonic() + PATIENCE_S
      while self.keeper.work is not None:
        self.assertLess(time.monotonic(), until)
        self.turn(mark(30))
        time.sleep(.01)
      self.assertEqual(self.files(), [])
      raise PermissionError
    self.assertEqual(self.kept.unwanted, {'0000000f--0123456789'})
    self.make(mark(30))
    self.assertEqual(len(self.files()), 3)

  def test_the_deleter_may_come_in_between(self):
    whole = self.film(self.find(66))
    self.working(mark(66)).child.send_signal(signal.SIGSTOP)
    for minute in range(3):
      shutil.rmtree(self.folder(minute))
    self.keeper.work.child.send_signal(signal.SIGCONT)
    self.make(mark(66))
    self.assertEqual(watch(self.store / mark(66) / VIDEO), whole)
    self.assertFalse(self.kept.clips[mark(66)].numbers)

  def test_old_marks_without_a_recording_cost_nothing(self):
    shutil.rmtree(self.folder(0))
    with mock.patch.object(trip_keep.subprocess, 'Popen', side_effect=AssertionError):
      self.make('00000001--0123456789:5', mark(30), mark(900))
      self.assertEqual((self.keeper.hopeless, self.store.exists()), ({mark(30), mark(900)}, False))
      with mock.patch.object(trip_keep, 'find', side_effect=AssertionError):
        self.make('00000001--0123456789:5', mark(30), mark(900))

  def test_what_does_not_work_is_tried_twice_and_the_video_stays_without_numbers(self):
    (self.folder(0) / 'rlog.zst').unlink()
    (self.folder(2) / 'qcamera.ts').write_bytes(b'no video' * 1000)
    started, start = [], self.keeper._start
    with mock.patch.object(self.keeper, '_start', lambda identifier, *more: (started.append(self.keeper._piece(identifier)), start(identifier, *more))):
      for _ in range(4):
        self.make(mark(30), mark(150))
    self.assertEqual((sorted(started), self.files()), (sorted([(mark(30), False), (mark(150), False), *[(mark(30), True), (mark(150), False)]] +
                                                              [(mark(30), True)]), [f'{mark(30)}/{name}' for name in (ABOUT, VIDEO)]))
    self.assertIsNone(self.kept.numbers(mark(30)))

  def test_one_that_hangs_is_given_up(self):
    work = self.working(mark(30))
    work.child.send_signal(signal.SIGSTOP)
    self.now += trip_keep.CUT_TIMEOUT_S
    self.turn(mark(30))
    self.assertEqual((work.child.returncode, self.keeper.work, self.kept.clips), (-signal.SIGKILL, None, {}))
    self.make(mark(30))
    self.assertEqual(len(self.files()), 3)


  def test_trouble_with_the_disk_ends_the_work_and_is_not_asked_for_all_the_time(self):
    work = self.working(mark(30))
    with mock.patch.object(self.keeper, '_finish', side_effect=OSError), self.assertRaises(OSError):
      self.now += trip_keep.CUT_TIMEOUT_S
      self.turn(mark(30))
    self.assertEqual((self.keeper.work, work.child.returncode is not None, (self.store / MAKING).exists()), (None, True, False))
    with mock.patch.object(self.keeper, '_missing', side_effect=OSError) as look:
      for _ in range(100):
        try:
          self.turn(mark(30))
        except OSError:
          pass
    self.assertLessEqual(look.call_count, 1)
    self.now += trip_keep.SCAN_S
    self.make(mark(30))
    self.assertEqual(len(self.files()), 3)


class RoomTest(KeepCase):
  def test_a_full_folder_says_so_and_deletes_nothing(self):
    self.assertEqual(self.keeper.state(), {'kept': 0, 'megabytes': 0, 'room': 300, 'why': None})
    self.make(mark(30))
    before = self.files()
    with mock.patch.object(trip_keep, 'ROOM', self.kept.used() + LARGEST - 1):
      with mock.patch.object(trip_keep.subprocess, 'Popen', side_effect=AssertionError):
        self.make(mark(30), mark(66))
      self.assertEqual((self.files(), self.keeper.state()['why'], self.keeper.state()['kept']), (before, 'full', 1))
      self.kept.delete(mark(30))
      self.make(mark(30), mark(66))
      self.assertEqual(self.keeper.state()['why'], 'full')  # it can still be brought back, so it still needs its room
      self.now += UNDO_S
      self.make(mark(30), mark(66))
      self.assertEqual((sorted(self.kept.clips), self.keeper.state()['why']), ([mark(66)], 'full'))
    self.assertIsNone(self.keeper.state()['why'])

  def test_what_the_whole_folder_holds_counts(self):
    self.make(mark(30))
    sizes = sum((self.store / name).stat().st_size for name in self.files())
    self.assertEqual(self.kept.used(), sizes)
    self.fresh()
    self.assertEqual(self.kept.used(), sizes)
    self.kept.delete(mark(30))
    self.assertEqual(self.kept.used(), sizes)
    self.fresh()
    self.assertEqual(self.kept.used(), sizes)
    self.make()
    self.assertEqual((self.kept.used(), self.files()), (0, []))
    self.assertEqual(ROOM, 300_000_000)

  def test_nothing_is_written_where_the_deleter_would_have_to_begin(self):
    for size, least in ((100 * GB, 10 * GB), (20 * GB, deleter.MIN_BYTES)):  # a tenth of the disk, or 5 GB
      with self.subTest(size):
        self.kept.disk = lambda _, size=size: disk(self.free, size)
        self.free = least + LARGEST - 4096
        with mock.patch.object(trip_keep.subprocess, 'Popen', side_effect=AssertionError):
          self.make(mark(30))
        self.assertEqual((self.keeper.state()['why'], self.store.exists()), ('disk', False))
        self.free = least + LARGEST + 4096
        self.assertIsNone(self.kept.room())
        # After the clip the deleter still sees enough.
        with mock.patch.object(deleter, 'get_available_bytes', lambda default: self.free - LARGEST), \
             mock.patch.object(deleter, 'get_available_percent', lambda default, size=size: 100 * (self.free - LARGEST) / size):
          self.assertEqual(deleter.deleter_step(), (False, None))
    self.make(mark(30))
    self.assertEqual((len(self.files()), self.keeper.state()['why']), (3, None))

  def test_the_numbers_of_a_clip_that_is_there_are_still_written(self):
    self.working(mark(30), numbers=True)
    self.free = 0
    self.keeper._stop()  # the power goes, and the next time there is no room
    self.fresh()
    self.make(mark(30))
    self.assertEqual((len(self.files()), self.keeper.state()['why']), (3, None))  # no clip waits for room
    (self.store / mark(30) / NUMBERS).unlink()
    self.fresh()
    self.make(mark(30), mark(66))
    self.assertEqual((self.files(), self.keeper.state()['why']), ([f'{mark(30)}/{name}' for name in (ABOUT, NUMBERS, VIDEO)], 'disk'))


class DeleteTest(KeepCase):
  def setUp(self):
    super().setUp()
    self.clips = TripClips(self.root, lambda _: True, self.kept)
    self.addCleanup(self.clips.close)

  def change(self, action, seconds=30.0):
    return self.clips.change({'mark': mark(seconds), 'action': action})

  def test_deleted_and_brought_back(self):
    self.clips.known(mark(30))  # somebody watched it before it was put away
    self.make(mark(30), mark(66))
    before, files = self.clips.look(mark(30)), self.files()
    lease = self.clips.video(mark(30))
    self.addCleanup(lease.close)
    self.assertEqual(self.change('delete'), {'schemaVersion': 1, 'state': 'deleted', 'undo': True})
    self.assertFalse(lease.source.current())  # a phone that is still loading it gets no more
    self.assertIsNone(self.clips.video(mark(30)))
    for ask in (self.clips.numbers, self.clips.known):  # also not out of the recording, which is still there
      with self.assertRaises(NoClip):
        ask(mark(30))
    self.make(mark(30), mark(66))
    self.assertEqual((list(self.kept.clips), len(self.files())), ([mark(66)], 6))
    self.assertEqual(self.change('restore'), before)
    self.assertEqual(self.files(), files)
    self.now += 10 * UNDO_S
    self.make(mark(30), mark(66))
    self.assertEqual(self.files(), files)  # brought back is brought back

  def test_after_ten_minutes_it_is_gone_for_good_and_not_made_again(self):
    self.make(mark(30))
    self.change('delete')
    self.now += UNDO_S - 1
    self.make(mark(30))
    self.assertTrue(self.kept.deleted(mark(30)))
    self.now += 1
    self.turn(may=False)
    self.assertEqual(len(self.files()), 3)  # nothing is done while driving
    self.make(mark(30))
    for _ in range(2):
      self.assertEqual((self.files(), self.clips.look(mark(30))), ([], {'schemaVersion': 1, 'state': 'deleted', 'undo': False}))
      with self.assertRaisesRegex(ValueError, 'Nothing to bring back'):
        self.change('restore')
      self.fresh()
      self.clips.kept = self.kept
      self.make(mark(30))

  def test_a_new_start_ends_the_ten_minutes_but_not_before_the_next_park(self):
    self.make(mark(30))
    self.change('delete')
    self.fresh()
    self.clips.kept = self.kept
    self.assertTrue(self.kept.deleted(mark(30)))
    self.make(mark(30))
    self.assertEqual((self.kept.deleted(mark(30)), self.files()), (False, []))

  def test_half_deleted_is_not_brought_back(self):
    self.make(mark(30))
    self.change('delete')
    self.now += UNDO_S
    with mock.patch.object(trip_keep.Path, 'unlink', autospec=True, side_effect=[None, OSError]) as unlink, self.assertRaises(OSError):
      self.kept.purge()
    self.assertEqual(unlink.call_args_list[0].args[0].name, ABOUT)
    (self.store / (mark(30) + DELETED) / ABOUT).unlink()
    self.fresh()
    self.assertFalse(self.kept.deleted(mark(30)))
    self.make(mark(30))
    self.assertEqual(self.files(), [])

  def test_only_what_makes_sense_is_changed(self):
    self.make(mark(30))
    for wrong in (None, {}, {'mark': mark(30)}, {'mark': mark(30), 'action': 'purge'}, {'mark': 5, 'action': 'delete'}, {'mark': '../x:5', 'action': 'delete'},
                  {'mark': mark(66), 'action': 'delete'}, {'mark': mark(30), 'action': 'restore'}, {'mark': mark(30), 'action': 'delete', 'more': 1}):
      with self.assertRaises(ValueError, msg=str(wrong)):
        self.clips.change(wrong)
    self.assertEqual(len(self.files()), 3)
    self.change('delete')
    with self.assertRaises(ValueError):
      self.change('delete')
    self.clips.marked = lambda _: False
    with self.assertRaises(LookupError):
      self.change('restore')
    self.assertTrue(self.kept.deleted(mark(30)))

  def test_deleted_while_its_numbers_are_read(self):
    self.working(mark(30), numbers=True)
    self.change('delete')
    self.make(mark(30))
    self.assertEqual(self.files(), [f'{mark(30)}{DELETED}/{name}' for name in (ABOUT, VIDEO)])
    self.change('restore')
    self.make(mark(30))
    self.assertEqual(len(self.files()), 3)


class ProcessTest(unittest.TestCase):
  def test_the_cut_stands_back_and_dies_with_galaxy(self):
    # Galaxy starts the cut, and the cut goes on as another program: a shell here, which says how it runs and stays.
    script = f"""
import os, subprocess, sys, time
subprocess.Popen([sys.executable, '-m', {START!r}, str(os.getpid()), 'cut', '/bin/sh', '-c', 'echo $$; nice; cat /proc/self/oom_score_adj; exec sleep 60'])
time.sleep(60)
"""
    galaxy = subprocess.Popen([sys.executable, '-c', script], stdout=subprocess.PIPE, text=True)
    self.addCleanup(galaxy.stdout.close)
    self.addCleanup(galaxy.kill)
    child, nice, first_to_go = (int(galaxy.stdout.readline()) for _ in range(3))
    self.assertGreaterEqual(nice, 10)
    self.assertEqual(first_to_go, 1000)
    os.kill(child, 0)
    galaxy.kill()
    galaxy.wait()
    def runs():
      try:
        return 'sleep' in Path(f'/proc/{child}/comm').read_text()
      except OSError:
        return False  # it went just now
    until = time.monotonic() + 10
    while runs():
      self.assertLess(time.monotonic(), until)
      time.sleep(.02)


class KeptHTTPTest(HTTPCase):
  def setUp(self):
    super().setUp()
    kept = KeptClips(self.root.parent / 'galaxy/marked-clips', disk=lambda _: disk(50 * GB))
    self.keeper = self.log.keeper = ClipKeeper(kept, self.root, lambda: True)
    until = time.monotonic() + PATIENCE_S
    while self.keeper.turn(True, self.log.marked, None):
      self.assertLess(time.monotonic(), until)
      self.keeper.next_at = 0
      time.sleep(.02)

  def change(self, action, **headers):
    return self.request('/api/truck/clip', method='POST', body=json.dumps({'mark': self.mark, 'action': action}),
                        **{'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{self.server.server_port}'} | headers)

  def test_a_kept_clip_on_the_phone(self):
    self.sign_in()
    self.assertEqual(set(self.keeper.kept.clips), {self.mark, self.swipe})  # both kinds of marks
    video, numbers = self.ask('/video')[1], self.ask('/numbers')[1]
    for minute in range(3):
      shutil.rmtree(self.folder(minute))
    self.assertEqual(self.ask()[1], {'schemaVersion': 1, 'state': 'ready', 'seconds': 20.05, 'mark': 12.0, 'kept': True})
    self.assertEqual((self.ask('/video')[:2], self.ask('/numbers')[1]), ((200, video), numbers))
    self.assertEqual(self.ask('/video', Range='bytes=100-199')[:2], (206, video[100:200]))
    self.assertEqual(self.ask('/video', method='HEAD')[0], 200)
    self.assertEqual((len(numbers['speedMph']), numbers['speedMph'][120]), (201, 60))
    clips = self.request('/api/truck/trips?timezone=UTC')[1]['clips']
    self.assertEqual(clips, {'kept': 2, 'megabytes': round(self.keeper.kept.used() / 1e6), 'room': 300, 'why': None})

  def test_deleting_the_whole_drive_on_the_phone(self):
    self.sign_in()
    self.assertEqual(self.request('/api/truck/clip/kept')[:2], (200, {'schemaVersion': 1, 'drives': {ROUTE: 2}}))
    self.live['values'] = {'gear': 'D4'}  # only a count, so the dialog can always say it
    self.assertEqual(self.request('/api/truck/clip/kept')[0], 200)
    self.assertEqual(self.request('/api/truck/clip/kept', **{'X-Forwarded-For': '1.2.3.4'})[0], 403)
    self.change('delete')
    other = f'{ROUTE}:{BEGIN + 100 * SECOND}'
    until = time.monotonic() + PATIENCE_S
    while self.keeper.work is None:
      self.assertLess(time.monotonic(), until)
      self.keeper.next_at = self.keeper.scan_at = 0
      self.keeper.turn(True, lambda: [other], None)
    self.keeper.work.child.send_signal(signal.SIGSTOP)
    result = self.request('/api/recordings/action', method='POST', body=json.dumps({'action': 'delete', 'routeId': ROUTE, 'confirmed': True}),
                          **{'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{self.server.server_port}'})
    self.assertEqual((result[:2], list(self.root.iterdir())), ((200, {'saved': True}), []))
    self.keeper.work.child.send_signal(signal.SIGCONT)
    until = time.monotonic() + PATIENCE_S
    while self.keeper.work is not None:
      self.assertLess(time.monotonic(), until)
      self.keeper.turn(True, lambda: [other], None)
      time.sleep(.01)
    self.assertEqual(set(self.keeper.kept.clips), {self.mark, self.swipe})
    self.cookie = None
    self.assertEqual(self.request('/api/truck/clip/kept')[0], 401)

  def test_deleting_on_the_phone(self):
    self.assertEqual(self.change('delete')[0], 401)
    self.sign_in()
    self.assertEqual(self.change('delete', **{'X-Forwarded-For': '1.2.3.4'})[:2],
                     (403, {'error': 'Routes require a local Galaxy connection', 'code': 'local_only'}))
    self.live['values'] = {'gear': 'D4'}
    self.assertEqual(self.change('delete')[:2], (409, {'error': 'Clips can be deleted while the truck is parked'}))
    self.assertEqual(self.ask('/video')[0], 409)
    self.live['values'] = {'gear': 'P'}
    self.assertEqual(set(self.keeper.kept.clips), {self.mark, self.swipe})
    self.assertEqual(self.change('delete')[:2], (200, {'schemaVersion': 1, 'state': 'deleted', 'undo': True}))
    self.assertEqual(([self.ask(part)[0] for part in ('/video', '/numbers')], self.ask()[1]['state']), ([404] * 2, 'deleted'))
    self.assertEqual(self.change('delete')[:2], (400, {'error': 'This clip was already deleted'}))
    self.assertEqual(self.change('restore')[1]['kept'], True)
    self.assertEqual((self.ask('/video')[0], self.ask()[1]['state']), (200, 'ready'))


if __name__ == '__main__':
  unittest.main()
