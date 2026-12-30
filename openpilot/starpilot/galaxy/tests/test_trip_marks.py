"""Marked moments: a press is saved once or not at all and says so, and the trip log finds it again in the recording."""

from datetime import date, datetime
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest import mock
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy import trip_log, trip_marks
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.recording_library import PRESERVE_ATTR
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests.test_trip_log import ROUTE, WALL, drive, name, trip, write_segment
from openpilot.starpilot.galaxy.tests.test_truck_live import can_event
from openpilot.starpilot.galaxy.trip_log import TripLog, TripStore, view
from openpilot.starpilot.galaxy.trip_marks import MARK_VERSION, MarkStore, NotRecording, TripMarks, parse_mark
from openpilot.starpilot.galaxy.trip_reader import Work, read_drive
from openpilot.starpilot.galaxy.trip_summary import TripSummary
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.system.loggerd import deleter
from openpilot.system.loggerd.storage_roots import recording_roots

BOOT = 5_000_000_000_000


class MarksCase(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name) / 'realdata'
    self.root.mkdir()
    self.path = Path(folder.name) / 'galaxy' / 'trip-marks.jsonl'
    self.route, self.now = ROUTE, BOOT
    self.marks = self.owner()
    self.number = 0
    sleep = mock.patch.object(trip_marks.time, 'sleep')
    self.slept = sleep.start()
    self.addCleanup(sleep.stop)

  def owner(self):
    return TripMarks(lambda: self.route, self.root, self.path, clock=lambda: WALL, boottime=lambda: self.now)

  def record(self, segment, *, route=ROUTE, open_=True):
    folder = self.root / f'{route}--{segment}'
    folder.mkdir(exist_ok=True)
    for lock in self.root.glob('*/rlog.lock'):
      lock.unlink()
    if open_:
      (folder / 'rlog.lock').touch()
    return folder

  def press(self, ago=0, **changes):
    self.number += 1
    return {'press': f'{self.number:016x}', 'agoMs': ago} | changes


class PressTest(MarksCase):
  def test_a_press_is_on_the_disk_with_the_recordings_clock_and_its_minute_is_kept(self):
    self.record(6)
    folder = self.record(7)
    with mock.patch.object(trip_marks.cloudlog, 'event') as logged:
      self.assertEqual(self.marks.mark(self.press()), {'saved': True, 'id': f'{ROUTE}:{BOOT}', 'kept': True})
    logged.assert_called_once_with('trip mark', id=f'{ROUTE}:{BOOT}')
    self.assertEqual(os.getxattr(folder, 'user.preserve'), b'1')
    self.assertNotIn('user.preserve', os.listxattr(self.root / f'{ROUTE}--6'))
    self.assertEqual(MarkStore(self.path).records, {f'{ROUTE}:{BOOT}': {
      'id': f'{ROUTE}:{BOOT}', 'routeId': ROUTE, 'monoNs': BOOT, 'source': 'phone', 'wallTime': WALL, 'press': f'{1:016x}', 'word': ''}})
    self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

  def test_a_repeated_press_counts_once_and_at_its_own_time(self):
    self.record(0)
    press = self.press(ago=3500)
    first = self.marks.mark(press)
    self.assertEqual(first['id'], f'{ROUTE}:{BOOT - 3_500_000_000}')
    self.now += 2_000_000_000
    self.assertEqual(self.marks.mark(press | {'agoMs': 5500})['id'], first['id'])
    self.assertEqual(self.owner().mark(press)['id'], first['id'])  # also after Galaxy started again
    self.assertEqual(len(self.path.read_text().splitlines()), 1)

  def test_two_phones_at_once_lose_nothing(self):
    self.record(0)
    presses, results, start = [self.press(ago=index) for index in range(40)], [], threading.Barrier(4)
    def phone(own):
      start.wait()
      for press in own:
        results.append(self.marks.mark(press)['id'])
        results.append(self.marks.mark(press)['id'])
    threads = [threading.Thread(target=phone, args=(presses[index::4],)) for index in range(4)]
    for thread in threads:
      thread.start()
    for thread in threads:
      thread.join()
    self.assertEqual((len(results), len(set(results)), len(MarkStore(self.path).records)), (80, 40, 40))

  def test_a_press_repeated_while_the_first_one_hangs_in_the_storage_counts_once(self):
    self.record(0)
    writing, release, results = threading.Event(), threading.Event(), []
    def stalled(_):
      writing.set()
      release.wait(5)
    threads = [threading.Thread(target=lambda ago=ago: results.append(self.marks.mark({'press': 'a' * 16, 'agoMs': ago})['id'])) for ago in (0, 2500)]
    with mock.patch.object(trip_log.os, 'fsync', side_effect=stalled):
      threads[0].start()
      self.assertTrue(writing.wait(5))
      threads[1].start()
      threads[1].join(.2)
      self.assertEqual(results, [])
      release.set()
      for thread in threads:
        thread.join(5)
    self.assertEqual((results, len(self.path.read_text().splitlines())), ([f'{ROUTE}:{BOOT}'] * 2, 1))

  def test_without_a_running_recording_nothing_is_saved(self):
    folder = self.record(0, open_=False)
    for self.route in (None, '', ROUTE, 'x/../y', name(9)):
      with self.assertRaises(NotRecording):
        self.marks.mark(self.press())
    self.assertFalse(self.path.exists())
    self.assertEqual(os.listxattr(folder), [])
    # Between two minutes the lock is missing for a moment.
    self.route = ROUTE
    self.slept.side_effect = lambda seconds: (folder / 'rlog.lock').touch()
    self.assertTrue(self.marks.mark(self.press())['saved'])

  def test_a_full_disk_is_no_saved_mark_and_the_next_one_works(self):
    self.record(0)
    self.marks.mark(self.press())
    press = self.press(ago=10)
    for target, error in (('fsync', OSError(28, 'No space left on device')), ('open', OSError(30, 'Read-only file system'))):
      with mock.patch.object(trip_log.os, target, side_effect=error), mock.patch.object(trip_marks.cloudlog, 'event') as logged, self.assertRaises(OSError):
        self.marks.mark(press)
      logged.assert_not_called()
      self.assertEqual(len(self.marks.records()), 1)
    self.assertTrue(self.marks.mark(press)['saved'])
    self.assertEqual(set(MarkStore(self.path).records), set(self.marks.records()))

  def test_a_minute_that_cannot_be_kept_costs_only_that(self):
    self.record(0)
    with mock.patch.object(trip_marks.os, 'setxattr', side_effect=OSError):
      self.assertEqual(self.marks.mark(self.press())['kept'], False)
    self.assertEqual(len(MarkStore(self.path).records), 1)

  def test_only_a_plain_press_is_accepted_and_not_without_end(self):
    self.record(0)
    for payload in (None, [], {}, {'press': 'a' * 16}, *(self.press(ago=ago) for ago in (-1, 60_001, 1.5, True, None)),
                    *(self.press(press=press) for press in ('A' * 16, 7, 'a' * 17, '')), self.press(word='hello')):
      with self.assertRaises(ValueError):
        self.marks.mark(payload)
    for ago in range(trip_marks.MAX_MARKS_PER_DRIVE):
      self.marks.mark(self.press(ago=ago))
    with self.assertRaises(NotRecording):
      self.marks.mark(self.press(ago=1000))
    self.route = name(43)
    self.record(0, route=self.route)
    self.assertTrue(self.marks.mark(self.press())['saved'])

  def drive(self, number, marked=(), swiped=()):
    """Forty minutes. Returns what the presses said about keeping."""
    self.route, said = name(number), []
    for minute in range(40):
      folder = self.record(minute, route=self.route)
      (folder / 'qlog.zst').write_bytes(b'x')
      if minute in swiped:
        os.setxattr(folder, PRESERVE_ATTR, b'1')
      if minute in marked:
        self.now += 60_000_000_000
        said += [self.marks.mark(self.press())['kept'], self.marks.mark(self.press(ago=5))['kept']]  # twice in one minute is one minute
    return said

  def protected(self):
    with mock.patch.object(deleter, '_logger_routes', return_value=(self.route, 60)):
      found = deleter._directories_by_age(recording_roots(str(self.root))[:1])
    kept, unreadable = deleter._preserved_directories(found)
    self.assertFalse(unreadable)
    return {(folder.rpartition('--')[0], int(folder.rpartition('--')[2])) for _, folder in kept}

  def test_the_deleter_keeps_two_marked_minutes_of_a_drive_and_two_before_each(self):
    said = self.drive(43, marked=(2, 8, 14, 20, 26, 32, 38))
    self.assertEqual(said, [True] * 4 + [False] * 10)
    self.assertEqual(self.protected(), {(name(43), minute - back) for minute in (2, 8) for back in range(3)})
    self.assertEqual(len(MarkStore(self.path).records), 14, 'the marks themselves are all there')

  def test_a_drive_full_of_marks_takes_the_protection_off_nothing_older(self):
    for number in (40, 41, 42):
      self.drive(number, swiped=(10,))
    before = self.protected()
    self.assertEqual(len(before), 9)
    self.drive(43, marked=range(3, 40, 4))
    self.assertEqual(self.protected(), before | {(name(43), minute - back) for minute in (3, 7) for back in range(3)})

  def test_a_swipe_on_the_comma_counts_as_one_of_the_two(self):
    self.assertEqual(self.drive(43, swiped=(5, 20), marked=(9, 30)), [True] * 2 + [False] * 2)


class WordTest(MarksCase):
  def test_a_word_can_be_added_changed_and_taken_away(self):
    self.record(0)
    mark = self.marks.mark(self.press())['id']
    for word in ('jerky', ' too close to the truck ahead ', 'zu früh gebremst', ''):
      self.marks.word({'id': mark, 'word': word}, lambda _: False)
      stored = MarkStore(self.path).records[mark]
      self.assertEqual((stored['word'], stored['source'], stored['wallTime'], stored['press']), (word.strip(), 'phone', WALL, f'{1:016x}'))

  def test_a_swipe_on_the_comma_gets_its_word_here_too(self):
    swipe = f'{ROUTE}:123456'
    with self.assertRaises(ValueError):
      self.marks.word({'id': swipe, 'word': 'good'}, lambda _: False)
    self.marks.word({'id': swipe, 'word': 'good'}, lambda identifier: identifier == swipe)
    self.assertEqual((self.marks.records()[swipe]['word'], self.marks.records()[swipe]['source'], self.marks.times(ROUTE)), ('good', 'screen', []))

  def test_nothing_else_is_a_word(self):
    self.record(0)
    mark = self.marks.mark(self.press())['id']
    before = self.path.read_bytes()
    for payload in (None, {'id': mark}, *({'id': mark, 'word': word} for word in ('x' * 61, 'two\nlines', '\x1b[31m', 7, None)),
                    {'id': 7, 'word': 'good'}, {'id': '../x:1', 'word': 'good', 'more': 1}, {'id': f'{ROUTE}:1', 'word': 'good'}):
      with self.assertRaises(ValueError):
        self.marks.word(payload, lambda _: False)
    self.assertEqual(self.path.read_bytes(), before)

  def test_damaged_lines_cost_only_themselves(self):
    good = json.dumps({'id': f'{ROUTE}:5', 'version': MARK_VERSION + 7, 'source': 'phone', 'wallTime': WALL, 'press': 'a' * 16, 'word': 'good',
                       'later': [1]}).encode()
    self.assertEqual(parse_mark(good)['word'], 'good')
    for line in (b'', b'{', b'[]', b'{"id":5}', b'{"id":"no number:x"}', b'{"id":":5"}', b'\xff', good[:-5]):
      self.assertIsNone(parse_mark(line), line)
    odd = parse_mark(json.dumps({'id': f'{ROUTE}:5', 'source': 3, 'wallTime': 1e99, 'press': 'zz', 'word': 'a\nb'}).encode())
    self.assertEqual((odd['source'], odd['wallTime'], odd['press'], odd['word']), ('phone', None, None, ''))
    self.path.parent.mkdir()
    self.path.write_bytes(b'\0\0\0' + good[:20] + b'\n' + good + b'\n' + good[:30])
    self.assertEqual(list(MarkStore(self.path).records), [f'{ROUTE}:5'])


ME = {'steering': False, 'cruise': False}
OPENPILOT = {'steering': True, 'cruise': True}


def marked(moments, *, phone=(), swipes=(), start=100.0):
  summary = TripSummary([round((start + at) * 1e9) for at in phone])
  summary.segment = 0
  for item in drive(moments, start=start, bookmarks=swipes):
    summary.add(item.as_reader())
  return summary.result()['marks']


class RecordingTest(unittest.TestCase):
  def test_speed_and_who_drove_and_who_until_then(self):
    moments = [(20, ME | {'mph': 30}), (30, OPENPILOT | {'mph': 70}), (10, ME | {'mph': 55, 'steering': True}), (40, ME | {'mph': 20})]
    marks = marked(moments, phone=(10, 40, 55, 70))
    found = [[mark[key] for key in ('atSeconds', 'speedMph', 'driving', 'before')] + [mark['beforeSeconds'] and round(mark['beforeSeconds'])] for mark in marks]
    self.assertEqual([tuple(item) for item in found],
                     [(10, 30, [False, 'you'], None, None), (40, 70, [True, 'cruise'], [False, 'you'], 20), (55, 55, [True, 'you'], [True, 'cruise'], 5),
                      (70, 20, [False, 'you'], [True, 'you'], 10)])
    self.assertEqual({(mark['source'], mark['segment'], mark['second']) for mark in marks}, {('phone', 0, at) for at in (10, 40, 55, 70)})

  def test_openpilot_on_the_pedals_is_not_the_trucks_cruise(self):
    pedals = OPENPILOT | {'openpilot_speed': True}
    self.assertEqual(marked([(10, pedals)], phone=(5,))[0]['driving'], [True, 'openpilot'])
    self.assertEqual(marked([(10, pedals | {'steering': False})], phone=(5,))[0]['driving'], [False, 'openpilot'])
    self.assertEqual(marked([(10, pedals | {'cruise': False})], phone=(5,))[0]['driving'], [True, 'you'])
    first, late = marked([(20, OPENPILOT), (20, pedals), (20, OPENPILOT)], phone=(25, 45))
    self.assertEqual((first['driving'][1], first['before'][1], late['driving'][1], late['before'][1]), ('openpilot', 'cruise', 'cruise', 'openpilot'))

  def test_one_odd_frame_does_not_change_who_has_the_pedals(self):
    pedals = OPENPILOT | {'openpilot_speed': True}
    for usual, odd, who in ((OPENPILOT, pedals, 'cruise'), (pedals, OPENPILOT, 'openpilot')):
      for mark in marked([(20, usual), (.2, odd), (20, usual)], phone=(20.1, 20.2, 20.3, 21)):
        self.assertEqual((mark['driving'][1], mark['before']), (who, None))

  def test_the_trip_log_compares_the_cruise_frames_as_they_come(self):
    # The truck's copy comes first, the camera's a moment later: one comparison, not two. An old frame is none.
    camera, sent = (bytes((byte, 0, 0x30, 0, 0, 0, 4 << 4, 0)) for byte in (1, 2))
    summary = TripSummary()
    for stamp, frames in ((200, {(128, 0x1f4): sent}), (201, {(2, 0x1f4): camera}), (202, {(128, 0x1f4): sent}), (300, {(2, 0x1f4): camera})):
      summary.add(can_event(frames, stamp * 10**7).as_reader())
    self.assertEqual(list(summary.pedals.pairs), [(201 * 10**7, True)])

  def test_a_swipe_on_the_comma_is_found_in_the_recording(self):
    mark, = marked([(20, OPENPILOT), (20, ME)], swipes=(23,))
    self.assertEqual((mark['source'], mark['atSeconds'], mark['driving'], mark['before'], mark['beforeSeconds']),
                     ('screen', 23, [False, 'you'], [True, 'cruise'], 3))

  def test_flicker_and_what_is_long_past_are_not_who_drove_before(self):
    moments = [(20, OPENPILOT), (10, ME), (.5, ME | {'cruise': True}), (150, ME)]
    near, far = marked(moments, phone=(31, 175))
    self.assertEqual((near['before'], near['beforeSeconds']), ([True, 'cruise'], 11))
    self.assertIsNone(far['before'])

  def test_a_moment_that_was_not_recorded_has_no_invented_values(self):
    summary = TripSummary([round(at * 1e9) for at in (50, 300, 1010)])
    for start in (100, 1000):
      for item in drive([(20, OPENPILOT)], start=start):
        summary.add(item.as_reader())
    mark, = summary.result()['marks']
    self.assertEqual((mark['atSeconds'], mark['before']), (910, None))

  def test_who_drove_before_a_gap_in_the_recording_is_not_said(self):
    summary = TripSummary([185 * 10**9])
    for start, moment in ((100, ME), (180, OPENPILOT)):
      for item in drive([(20, moment)], start=start):
        summary.add(item.as_reader())
    mark, = summary.result()['marks']
    self.assertEqual((mark['driving'], mark['before']), ([True, 'cruise'], None))

  def test_the_place_in_the_recording_is_exact_across_minutes(self):
    with tempfile.TemporaryDirectory() as folder:
      root = Path(folder)
      for number in (2, 3, 4):
        write_segment(root, number, drive([(60, OPENPILOT)], start=60 * number, bookmarks=(7,) if number == 3 else ()))
      pressed = [round(at * 1e9) for at in (60 * 2 + 31.4, 60 * 3 - .04, 60 * 4 + .02, 60 * 4 + 59.9)]
      marks = read_drive(root, ROUTE, marks=pressed)['marks']
    self.assertEqual([(mark['source'], mark['segment'], mark['second']) for mark in marks],
                     [('phone', 2, 31.4), ('phone', 2, 60), ('screen', 3, 7), ('phone', 4, 0), ('phone', 4, 59.9)])


class ListTest(unittest.TestCase):
  zone, today = ZoneInfo('America/Boise'), date(2026, 12, 2)
  start = datetime(2026, 12, 1, 23, 50, tzinfo=zone).timestamp()

  def found(self, at=100, **changes):
    return {'monoNs': at * 10**9, 'atSeconds': at, 'source': 'phone', 'segment': 1, 'second': 40.0, 'speedMph': 68,
            'driving': [False, 'you'], 'before': [True, 'cruise'], 'beforeSeconds': 4.0} | changes

  def note(self, identifier, **changes):
    return {identifier: {'id': identifier, 'routeId': identifier.rpartition(':')[0], 'source': 'phone', 'wallTime': self.start + 5000,
                         'press': None, 'word': ''} | changes}

  def list(self, trips, notes=None, zone=None):
    return view(trips, zone or self.zone, self.today, notes or {})['marks']

  def test_marks_have_their_own_day_time_and_word(self):
    record = trip(name(1), startTime=self.start, marks=[self.found(100), self.found(900, source='screen')])
    notes = self.note(f'{name(1)}:{900 * 10**9}', source='screen', word='jerky')
    late, early = self.list([record], notes)
    self.assertEqual(early, {'id': f'{name(1)}:{100 * 10**9}', 'day': '2026-12-01', 'time': '23:51', 'source': 'phone', 'speedMph': 68,
                             'driving': [False, 'you'], 'before': [True, 'cruise'], 'beforeSeconds': 4.0, 'word': ''})
    self.assertEqual((late['day'], late['time'], late['source'], late['word']), ('2026-12-02', '00:05', 'screen', 'jerky'))
    self.assertEqual([item['time'] for item in self.list([record], zone=ZoneInfo('UTC'))], ['07:05', '06:51'])

  def test_a_press_shows_before_its_drive_is_read_and_only_once_after(self):
    identifier = f'{name(2)}:{100 * 10**9}'
    notes = self.note(identifier, word='good')
    waiting, = self.list([trip(name(1), startTime=self.start)], notes)
    self.assertEqual((waiting['id'], waiting['word'], waiting['speedMph'], waiting['driving'], waiting['time']), (identifier, 'good', None, None, '01:13'))
    read, = self.list([trip(name(1), startTime=self.start), trip(name(2), startTime=self.start + 4900, marks=[self.found(100)])], notes)
    self.assertEqual((read['id'], read['word'], read['speedMph']), (identifier, 'good', 68))
    # Its minute is missing in the recording: the press still counts.
    for later in ([], [trip(name(3), startTime=self.start + 90_000)]):  # and drives after it don't move it
      lost, = self.list([trip(name(2), startTime=self.start + 4900), *later], notes)
      self.assertEqual((lost['day'], lost['time'], lost['speedMph']), ('2026-12-02', '01:13', None))

  def test_a_clock_that_was_behind_names_no_time(self):
    for route in (name(1), name(2)):
      mark, = self.list([trip(name(1), startTime=self.start), trip(name(3), startTime=self.start + 90_000)],
                        self.note(f'{route}:5', wallTime=self.start - 60 * 86400))
      self.assertEqual((mark['day'], mark['time']), ('2026-12-01', None))

  def test_marks_survive_the_file_and_damage_costs_one(self):
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / 'trip-log.jsonl'
      good = self.found(100)
      bad = [None, 7, {}, good | {'monoNs': -1}, good | {'monoNs': 1.5}, good | {'atSeconds': None}]
      odd = good | {'monoNs': 7, 'driving': [1, 'you'], 'before': [True, 'nobody'], 'speedMph': 'fast'}
      TripStore(path).append(trip(name(1), startTime=self.start, marks=[good, *bad, odd]))
      record = TripStore(path).records[name(1)]
    self.assertEqual(record['marks'][0], good)
    self.assertEqual([(mark['monoNs'], mark['driving'], mark['before'], mark['speedMph']) for mark in record['marks'][1:]], [(7, None, None, None)])


PARKED = types.SimpleNamespace(look=lambda: None, driving=lambda: False, pace=lambda off, while_driving: 'parked' if off else 'stop')


class InProcess:
  """What the reader's process does, without the process."""

  def __init__(self, root, folder):
    self.answers = []
    self.work = Work(root, folder, self.answers.append)

  def turn(self, pace, live, old, marks):
    self.work.order(live, old, marks)
    while self.work.step():
      pass
    answers, self.answers[:] = list(self.answers), []
    return answers

  def unfinished(self):
    return set()

  def forget(self, route):
    pass

  def close(self):
    pass


class TogetherTest(MarksCase):
  def test_a_drive_read_before_there_were_marks_is_read_again(self):
    write_segment(self.root, 0, drive([(70, OPENPILOT)], start=100, bookmarks=(35,)))
    store = self.path.with_name('trip-log.jsonl')
    TripStore(store).append({key: value for key, value in trip(ROUTE, version=1, segments=1, seconds=70.0).items() if key != 'marks'})
    log = TripLog(lambda: FINGERPRINT, lambda: True, root=self.root, store=store, marks=self.marks, clock=lambda: WALL,
                  reader=InProcess(self.root, self.path.parent), road=PARKED)
    self.addCleanup(log.close)
    self.assertEqual(log.snapshot()['marks'], [])
    log.turn()
    self.assertEqual([mark['source'] for mark in log.snapshot()['marks']], ['screen'])

  def test_marks_of_a_shorter_look_join_those_of_the_longer_one(self):
    log = TripLog(lambda: FINGERPRINT, lambda: True, root=self.root, store=self.path.with_name('trip-log.jsonl'), marks=self.marks, clock=lambda: WALL,
                  reader=InProcess(self.root, self.path.parent), road=PARKED)
    self.addCleanup(log.close)
    marks = [{'monoNs': at, 'atSeconds': at, 'source': 'phone', 'speedMph': speed} for at, speed in ((5, 50), (9, 60), (7, None), (5, None))]
    log._keep(ROUTE, 2, {'miles': 5.0, 'seconds': 100.0, 'marks': marks[:2]})
    log._keep(ROUTE, 2, {'miles': 1.0, 'seconds': 10.0, 'marks': marks[2:]})
    kept = log.store.records[ROUTE]
    self.assertEqual((kept['miles'], [(mark['monoNs'], mark['speedMph']) for mark in kept['marks']]), (5.0, [(5, 50), (7, None), (9, 60)]))

  def test_pressed_recorded_read_and_named(self):
    write_segment(self.root, 0, [])
    (self.root / f'{ROUTE}--0' / 'rlog.lock').touch()
    self.now = 130 * 10**9
    pressed = self.marks.mark(self.press(ago=2000))['id']
    for file in (self.root / f'{ROUTE}--0').iterdir():
      file.unlink()
    (self.root / f'{ROUTE}--0').rmdir()
    write_segment(self.root, 0, drive([(20, OPENPILOT), (20, ME)], start=100, bookmarks=(35,)))
    log = TripLog(lambda: FINGERPRINT, lambda: True, root=self.root, store=self.path.with_name('trip-log.jsonl'), marks=self.marks, clock=lambda: WALL,
                  reader=InProcess(self.root, self.path.parent), road=PARKED)
    self.addCleanup(log.close)
    self.assertEqual([mark['driving'] for mark in log.snapshot()['marks']], [None])
    log.turn()
    swipe, press = log.snapshot()['marks']
    self.assertEqual((press['id'], press['speedMph'], press['before'], press['beforeSeconds'], swipe['source']), (pressed, 60, [True, 'cruise'], 8, 'screen'))
    self.assertTrue(log.marked_on_screen(swipe['id']))
    self.assertFalse(log.marked_on_screen(f'{ROUTE}:1') or log.marked_on_screen('') or log.marked_on_screen(name(9) + ':5'))
    self.marks.word({'id': swipe['id'], 'word': 'braked late'}, log.marked_on_screen)
    self.assertEqual([mark['word'] for mark in log.snapshot()['marks']], ['braked late', ''])


class HTTPTest(MarksCase):
  def test_the_phone_gets_an_honest_answer(self):
    self.record(3)
    offroad, live = [False], {'state': 'current', 'values': {'gear': 'D4'}}
    log = TripLog(lambda: FINGERPRINT, lambda: offroad[0], root=self.root, store=self.path.with_name('trip-log.jsonl'), marks=self.marks, clock=lambda: WALL)
    server = make_server(port=0, owner=GalaxyAccessOwner(self.path.parent), trips=log, truck=types.SimpleNamespace(snapshot=lambda: live, close=lambda: None))
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
    thread.start()
    origin, cookie = f'http://127.0.0.1:{server.server_port}', None
    def request(path, payload=None, origin=origin):
      nonlocal cookie
      connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
      try:
        headers = ({'Cookie': cookie} if cookie else {}) | ({'Origin': origin, 'Content-Type': 'application/json'} if payload is not None else {})
        connection.request('GET' if payload is None else 'POST', path, body=None if payload is None else json.dumps(payload), headers=headers)
        response = connection.getresponse()
        cookie = (response.getheader('Set-Cookie') or cookie or '').split(';', 1)[0]
        return response.status, json.loads(response.read() or b'null')
      finally:
        connection.close()
    try:
      self.assertEqual(request('/api/truck/marks', self.press())[0], 401)
      self.assertEqual(self.marks.records(), {})
      self.assertEqual(request('/api/auth/session')[0], 200)
      self.assertEqual(request('/api/truck/marks', self.press(), origin='http://elsewhere')[0], 403)
      status, saved = request('/api/truck/marks', self.press())
      self.assertEqual((status, saved['saved'], saved['kept'], len(MarkStore(self.path).records)), (200, True, True, 1))
      self.assertEqual(request('/api/truck/marks', {'press': 'no'})[0], 400)
      with mock.patch.object(trip_log.os, 'fsync', side_effect=OSError(28, 'No space left on device')):
        self.assertEqual(request('/api/truck/marks', self.press(ago=1)), (503, {'error': 'It could not be saved'}))
      word = {'id': saved['id'], 'word': 'too close'}
      self.assertEqual(request('/api/truck/marks/word', word)[0], 409)  # driving
      live['values'] = None
      self.assertEqual(request('/api/truck/marks/word', word)[0], 409)  # nobody knows
      live['values'] = {'gear': 'P'}
      self.assertEqual(request('/api/truck/marks/word', word), (200, {'saved': True}))
      live['values'], offroad[0] = None, True
      self.assertEqual(request('/api/truck/marks/word', word | {'word': 'good'})[0], 200)
      self.assertEqual(request('/api/truck/marks/word', word | {'id': 'x:1'})[0], 400)
      self.assertEqual([mark['word'] for mark in request('/api/truck/trips?timezone=UTC')[1]['marks']], ['good'])
      self.route = None
      self.assertEqual(request('/api/truck/marks', self.press()), (409, {'error': 'No drive is being recorded'}))
      self.assertNotEqual(request('/api/truck/marks')[0], 200)
    finally:
      server.shutdown()
      thread.join(5)
      server.server_close()


if __name__ == '__main__':
  unittest.main()
