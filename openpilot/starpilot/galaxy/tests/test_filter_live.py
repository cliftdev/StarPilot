"""The exhaust filter: what the truck's two messages say, the minutes from the drives' own logs, what one cleaning is, and when nothing may be said."""

from datetime import date, timedelta
from pathlib import Path
import random
import tempfile
import threading
import time
import unittest
from unittest import mock

import zstandard

from openpilot.cereal import messaging
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.galaxy import filter_live, trip_reader, truck_live
from openpilot.starpilot.galaxy.filter_live import CLEANING, ENGINE_MODE, FILTER, NONE, PAUSED, CleaningTime, FilterTruckLive, count, filter_cleanings, \
  load_of, look, state_of
from openpilot.starpilot.galaxy.tests.test_truck_live import can_event, sleeps
from openpilot.starpilot.galaxy.tests.test_truck_live import frames as truck_frames
from openpilot.starpilot.galaxy.truck_pages import filter_now

# Real frames, without anything of the drive in them.
FLUIDS = {CLEANING: bytes((0x50, 3, 0, 0, 0, 81, 0x9f, 0xff)), PAUSED: bytes((0, 3, 0, 0, 0, 81, 0x9f, 0xff)), NONE: bytes((0, 1, 0, 0, 0, 72, 0x9f, 0xff))}
MODES = {CLEANING: 0xc8, PAUSED: 0x60, NONE: 0x18}


def frames(state):
  return {FILTER: FLUIDS[state], ENGINE_MODE: bytes((0, MODES[state], 0, 0, 0, 0, 40, 0))}


def write(root, route, number, state, *, late=0):
  """A log that begins with that state. late: messages without the truck before it."""
  events = []
  for index in range(late + 60):
    items = {(0, 0x11c): bytes(8), (2, 0x212): bytes((0x50,) * 8)}
    if index >= late:
      items |= {key: data for key, data in frames(state).items() if key == ENGINE_MODE or index % 50 == 7} if state is not None else {}
    event = messaging.new_message('can', len(items), valid=True)
    event.logMonoTime = 10_000_000 * index
    for slot, ((bus, address), data) in zip(event.can, items.items(), strict=True):
      slot.src, slot.address, slot.dat = bus, address, data
    events.append(event.to_bytes())
  folder = root / f'{route}--{number}'
  folder.mkdir(parents=True)
  (folder / 'rlog.zst').write_bytes(zstandard.ZstdCompressor().compress(b''.join(events)))
  return folder / 'rlog.zst'


def name(number):
  return f'{number:08x}--0123456789'


class StateTest(unittest.TestCase):
  def test_the_two_messages(self):
    for state in (CLEANING, PAUSED, NONE):
      self.assertEqual(state_of(frames(state)), state)
    self.assertEqual([load_of(frames(state)) for state in (CLEANING, PAUSED, NONE)], [3, 3, 1])
    for mode in (0x10, 0x18, 0x60, 0x68, 0xc0, 0xc8):  # every value that was ever seen
      self.assertEqual(state_of(frames(NONE) | {ENGINE_MODE: bytes((0, mode, 0))}), PAUSED if mode & 0x40 else NONE)

  def test_what_was_never_seen_is_unknown(self):
    self.assertEqual((state_of({}), load_of({})), (None, None))
    for key in (FILTER, ENGINE_MODE):
      self.assertIsNone(state_of({other: data for other, data in frames(CLEANING).items() if other != key}))
      self.assertIsNone(state_of(frames(CLEANING) | {key: b'\xff' * 8}))
      self.assertIsNone(state_of(frames(CLEANING) | {key: b''}))
    self.assertIsNone(load_of({FILTER: b'\xff' * 8}))


@mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .01)
class LiveTest(unittest.TestCase):
  def setUp(self):
    prefix = OpenpilotPrefix()
    self.addCleanup(prefix.__exit__, None, None, None)
    prefix.__enter__()
    self.publisher, self.now = messaging.PubMaster(['can']), [100.0]
    self.truck = FilterTruckLive(lambda: truck_live.FINGERPRINT, clock=lambda: self.now[0])
    self.addCleanup(self.truck.close)

  def until(self, done, state=CLEANING, ask=True):
    end = time.monotonic() + 5
    while True:
      self.truck.snapshot()
      found = self.truck.exhaust_filter() if ask else self.truck.filter
      if done(found):
        return
      self.assertLess(time.monotonic(), end, found)
      if state is not None:
        self.publisher.send('can', can_event(truck_frames() | frames(state), truck_live.boot_ns()))
      time.sleep(.002)

  def test_only_while_somebody_asks(self):
    with mock.patch.object(filter_live, 'newest_frames', wraps=truck_live.newest_frames) as search, \
         mock.patch.object(filter_live, 'state_of', wraps=state_of) as work:
      self.until(lambda _: self.truck.values is not None and self.truck.last_sample, ask=False)
      time.sleep(.05)
      self.assertEqual((search.call_count, work.call_count, self.truck.filter), (0, 0, (None, None)))
      for state, load in ((CLEANING, 3), (PAUSED, 3), (NONE, 1)):
        self.until(lambda found, wanted=(load, state): found == wanted, state)
      self.assertEqual({call.args[2] == {FILTER: 6} for call in search.call_args_list}, {True})
      self.now[0] += truck_live.CLIENT_IDLE_S  # the phone went back to Drive
      self.until(lambda found: found == (None, None), ask=False)
      asked = search.call_count
      time.sleep(.05)
      self.assertEqual(search.call_count, asked)

  def test_the_other_values_stay_the_same(self):
    self.until(lambda found: found == (3, CLEANING))
    self.assertEqual(self.truck.snapshot()['values'], truck_live.decode(truck_frames() | frames(CLEANING)))

  def test_nothing_while_the_truck_is_silent_and_nothing_old_after_a_pause(self):
    self.until(lambda found: found == (3, CLEANING))
    with mock.patch.object(truck_live, 'VALUE_MAX_AGE_S', .05):
      self.until(lambda found: found == (None, None), None)
    self.until(lambda found: found == (3, CLEANING))
    self.now[0] += truck_live.CLIENT_IDLE_S
    sleeps(self, self.truck)
    self.assertIsNone(self.truck.snapshot()['values'])
    self.until(lambda _: self.truck.values is not None, ask=False)
    self.assertEqual(self.truck.filter, (None, None))

  def test_the_trip_logs_reader_does_not_depend_on_it(self):
    """A change here must not make the comma read a half-read drive again."""
    self.assertNotIn('filter_live', Path(trip_reader.__file__).read_text())
    for name in ('trip_summary', 'truck_live', 'drive_report', 'truck_facts', 'truck_course', 'log_follow'):
      path = Path(truck_live.__file__).with_name(f'{name}.py')
      self.assertNotIn('filter_live', path.read_text() if path.exists() else '')


class CleaningsTest(unittest.TestCase):
  """Each word is a drive: c cleans to the end, e ends in it, b 59 seconds only, . drives without, s stands without, ? doesn't know the filter."""

  def trips(self, letters):
    result = []
    for number, letter in enumerate(letters):
      own = letter in 'ceb'
      seconds = {'c': 300, 'e': 120, 'b': 59.9}.get(letter, 0)
      result.append({'day': date(2026, 10, 1) + timedelta(days=number), 'miles': 0.0 if letter == 's' else 10.0, 'counterStart': 1000 + 100 * number,
                     'facts': {'filterEnd': None if letter == '?' else 2, 'cleaningSeconds': None if letter == '?' else seconds,
                               'cleaningMiles': 4.4 if own else None, 'cleaningFrom': 5.0 if own else None,
                               'cleaningUntil': {'c': 9.9, 'e': 7.0, 'b': 6.0}.get(letter)}})
    return result

  def drives(self, letters):
    return [item['drives'] for item in filter_cleanings(self.trips(letters))]

  def test_what_belongs_to_one_cleaning(self):
    for letters, wanted in {'': [], '...': [], '.b.': [], '.e.': [1], 'cce': [3], 'c.e': [2], 'c..e': [2], 'c...e': [1, 1], 'c.b.b.e': [1, 1], 'c.s.s?s?e': [2],
                            '...ce......ccce...': [2, 4], 'e.e.e': [3]}.items():
      self.assertEqual(self.drives(letters), wanted, letters)

  def test_what_it_says_about_one(self):
    self.assertEqual(filter_cleanings(iter(self.trips('.c.e.'))), [
      {'first': date(2026, 10, 2), 'last': date(2026, 10, 4), 'seconds': 420, 'miles': 9, 'drives': 2, 'open': False, 'began': 1150.0, 'ended': 1370.0}])
    unknown = self.trips('e')
    unknown[0]['counterStart'] = None
    self.assertEqual([filter_cleanings(unknown)[0][key] for key in ('began', 'ended')], [None, None])

  def test_only_the_last_one_can_be_open(self):
    for letters, wanted in {'c': [True], 'e': [False], 'cs?s': [True], 'c.': [False], 'c...c': [False, True], 'c...e': [False, False]}.items():
      found = filter_cleanings(self.trips(letters))
      self.assertEqual([item['open'] for item in found], wanted, letters)
      self.assertEqual([item['ended'] is None for item in found], wanted, letters)


class CountTest(unittest.TestCase):
  def minutes(self, current, **drives):
    """Each drive is a word: c cleaning, p paused, - none, ? not readable, a space for a log that isn't there."""
    word = {'c': CLEANING, 'p': PAUSED, '-': NONE, '?': None}
    numbers = {name(int(key[1:], 16)): letters for key, letters in drives.items()}
    logs = {route: [index for index, letter in enumerate(letters) if letter != ' '] for route, letters in numbers.items()}
    asked = []
    def state(route, number):
      asked.append((route, number))
      return word[numbers[route][number]]
    result = count(logs, None if current is None else name(current), state)
    self.assertEqual(len(asked), len(set(asked)))
    self.asked = len(asked)
    return result

  def test_one_drive(self):
    self.assertEqual(self.minutes(5, d5='--ccc'), (3, True))
    self.assertEqual(self.minutes(5, d5='--'), (0, True))
    self.assertEqual(self.minutes(5, d5='--c?'), (1, True))  # the newest log has only just begun

  def test_over_several_drives_with_breaks_in_park(self):
    self.assertEqual(self.minutes(7, d5='--ccc', d6='pcppcc', d7='pcc'), (8, True))
    self.assertEqual(self.minutes(7, d5='--cc', d6='cc', d7='cc'), (5, True))  # the first log of a drive is half a minute
    self.assertEqual(self.minutes(7, d5='--cc?', d6='pp', d7='pc'), (3, True))  # a drive that stood, and an empty last log

  def test_the_cleaning_before_does_not_count(self):
    self.assertEqual(self.minutes(7, d5='cccc', d6='cc--', d7='--cc'), (2, True))
    self.assertEqual(self.asked, 3)  # and isn't even looked at
    self.assertEqual(self.minutes(7, d6='-c', d7='pc', d8='cccc'), (2, True))  # nor what comes after the drive that is on

  def test_at_least_when_a_part_is_missing(self):
    self.assertEqual(self.minutes(5, d5='-c cc'), (3, False))
    self.assertEqual(self.minutes(5, d4='-c', d5='  cc'), (3, False))  # the comma deleted the first ones
    self.assertEqual(self.minutes(5, d3='-cc', d5='pcc'), (4, False))  # a drive isn't here any more
    self.assertEqual(self.minutes(5, d4='-c????', d5='pcc'), (2, False))  # one without anything of the truck
    self.assertEqual(self.minutes(5, d5='cccc'), (3, False))  # nothing before it
    self.assertEqual(self.minutes(5, d5='?' * 400), (0, False))
    self.assertEqual(self.asked, 2)
    self.assertEqual(self.minutes(5, d5='c' * 1000), (filter_live.MAX_LOGS, False))
    self.assertEqual(self.minutes(None), (0, False))

  def test_made_up_cleanings_against_the_truth(self):
    """Any starts, stops, breaks and lengths of the logs before: within three minutes and a half, and not off to one side."""
    chance, off = random.Random(5), []
    for _ in range(300):
      logs, states, truth, second = {}, {}, 0, 0
      begin = chance.randrange(0, 600)
      for number in range(5, 5 + chance.randrange(1, 6)):
        length, wait = chance.randrange(200, 1500), chance.randrange(0, 200) if number > 5 else begin
        stop = chance.randrange(wait, length + 600)
        for second in range(length):
          on = wait <= second and not stop <= second < stop + 120
          truth += on
          if second % 60 == 0:
            logs.setdefault(name(number), []).append(second // 60)
            states[name(number), second // 60] = CLEANING if on else NONE if number == 5 and second < begin else PAUSED
        if begin >= length:
          break
      minutes, all_of_it = count(logs, name(max(logs and [int(route[:8], 16) for route in logs])), lambda route, at, states=states: states[route, at])
      if all_of_it:
        off.append(minutes - truth / 60)
    self.assertGreater(len(off), 200)
    self.assertLess(max(map(abs, off)), 3.5)
    self.assertLess(abs(sum(off) / len(off)), .6)


class LookTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)

  def test_the_first_second_of_a_log(self):
    for number, state in enumerate((CLEANING, PAUSED, NONE)):
      self.assertEqual(look(write(self.root, name(1), number, state)), state)
    self.assertEqual(look(write(self.root, name(1), 3, PAUSED, late=300)), PAUSED)

  def test_nothing_of_the_truck_or_nothing_to_read(self):
    path = write(self.root, name(1), 0, None)
    self.assertIsNone(look(path))
    self.assertIsNone(look(self.root / 'none' / 'rlog.zst'))
    self.assertIsNone(look(self.root))
    good = write(self.root, name(1), 1, CLEANING).read_bytes()
    for broken in (b'', good[:20], b'nonsense' * 100, good[:30] + b'\xff' * 200):
      path.write_bytes(broken)
      self.assertIsNone(look(path))

  def test_it_works_while_somebody_looks_and_then_ends(self):
    for number, state in enumerate((NONE, CLEANING, CLEANING)):
      write(self.root, name(5), number, state)
    (self.root / 'boot').mkdir()
    looks, now = mock.Mock(side_effect=look), [100.0]
    with mock.patch.multiple(filter_live, COUNT_EVERY_S=.02, REST_S=.001):
      owner = CleaningTime(self.root, lambda: name(5), looks, lambda: now[0])
      self.addCleanup(owner.close)
      for state in (NONE, None):  # nothing is read, and there is no thread
        self.assertIsNone(owner.ask(state))
      self.assertIsNone(owner.worker)
      self.assertIsNone(owner.ask(CLEANING))  # not counted yet
      self.until(lambda: owner.ask(CLEANING) == (2, True))
      worker = owner.worker
      write(self.root, name(5), 3, CLEANING)
      self.until(lambda: owner.ask(PAUSED) == (3, True))
      self.assertEqual(looks.call_count, 4)  # each log once
      self.assertIs(owner.worker, worker)
      self.assertIsNone(owner.ask(NONE))
      now[0] += filter_live.IDLE_S
      self.until(lambda: owner.worker is None)
      worker.join(2)
      self.assertFalse(worker.is_alive())
      self.assertIsNone(owner.ask(CLEANING))  # and begins again for the next one who looks
      self.until(lambda: owner.ask(CLEANING) == (3, True))

  def test_trouble_says_nothing_and_does_not_stay(self):
    write(self.root, name(5), 0, NONE)
    route = mock.Mock(side_effect=OSError)
    with mock.patch.multiple(filter_live, COUNT_EVERY_S=.02, REST_S=.001):
      owner = CleaningTime(self.root, route)
      self.addCleanup(owner.close)
      owner.ask(CLEANING)
      self.until(lambda: route.call_count > 2)
      self.assertIsNone(owner.ask(CLEANING))
      route.side_effect = None
      route.return_value = name(5)
      self.until(lambda: owner.ask(CLEANING) == (0, True))

  def test_closing_ends_it_at_once(self):
    write(self.root, name(5), 0, NONE)
    owner = CleaningTime(self.root, lambda: name(5))
    owner.ask(CLEANING)
    owner.close()
    self.until(lambda: not any(thread.name == 'galaxy-filter' for thread in threading.enumerate()))
    owner.ask(CLEANING)
    self.assertIsNone(owner.worker)

  def until(self, done):
    end = time.monotonic() + 5
    while not done():
      self.assertLess(time.monotonic(), end)
      time.sleep(.005)


class NowTest(unittest.TestCase):
  LAST = {'step': 0, 'ago': 100, 'cleanings': [{'seconds': 2621, 'open': False}, {'seconds': 3760, 'open': False}, {'seconds': 60, 'open': False}]}

  def test_while_cleaning(self):
    self.assertEqual(filter_now(3, CLEANING, (16, True), 5000.0, self.LAST, 4990),
                     {'load': 3, 'state': CLEANING, 'minutes': 16, 'least': False, 'usual': [44, 63], 'since': None})
    self.assertEqual(filter_now(3, PAUSED, (16, False), None, None, None),
                     {'load': 3, 'state': PAUSED, 'minutes': 16, 'least': True, 'usual': [], 'since': None})
    self.assertIsNone(filter_now(3, CLEANING, None, 5000.0, self.LAST, 4990)['minutes'])
    begun = {**self.LAST, 'cleanings': [{'seconds': 600, 'open': True}, *self.LAST['cleanings']]}
    self.assertEqual(filter_now(3, CLEANING, None, 5000.0, begun, 4990)['usual'], [44, 63])  # the one that is on isn't one to compare with

  def test_miles_since_the_last_one(self):
    since = lambda load=0, odometer=5000.4, last=self.LAST, driven=4990: filter_now(load, NONE, None, odometer, last, driven)['since']  # noqa: E731
    self.assertEqual(since(), 110)
    self.assertEqual(since(load=4), 110)
    for unknown in ({'odometer': None}, {'driven': None}, {'last': None}, {'odometer': 4980.0}, {'odometer': 5141.0}, {'last': {**self.LAST, 'ago': None}},
                    {'last': {**self.LAST, 'step': 3}}):  # the load fell: a cleaning hides in a drive that wasn't read yet
      self.assertIsNone(since(**unknown), unknown)

  def test_without_the_truck_there_is_nothing(self):
    self.assertIsNone(filter_now(None, NONE, None, 5000.0, self.LAST, 4990))
    self.assertIsNone(filter_now(0, None, None, 5000.0, self.LAST, 4990))


if __name__ == '__main__':
  unittest.main()
