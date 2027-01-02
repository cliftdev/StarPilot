"""Trailers: which one was behind the truck, what its drives say, and that nobody but the phone ever sees a name."""

import http.client
import io
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from openpilot.common.swaglog import cloudlog
from openpilot.starpilot.galaxy import trailers as module
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests.test_trip_log import name
from openpilot.starpilot.galaxy.tests.test_truck_pages import PRICE, ZONE, day, line, part, parsed, ready
from openpilot.starpilot.galaxy.tests.test_truck_weight import alone as weighed_alone, sums as weighed_sums, towed as weighed_towed
from openpilot.starpilot.galaxy.trailers import MAX_TRAILERS, Trailers, against_alone, steady, valid_name, within
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.trip_summary import COUNTER_ZERO
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages, drives, trailers

SECRET = 'Zanzibar Kebab 9'  # a name that can't be anywhere by chance


def towed(number, *, miles=8.0, burned=.8, cleaning=0, **own):
  """Ten miles of drive number, eight of them towing at a steady 60, which is one mile for each tenth of a gallon."""
  return line(number, changes={'tow': part(miles=miles, gallons=miles / 10), 'cleaningSeconds': cleaning,
                               'steadyTow': [[0, 0], [0, 0], [0, 0], [miles, burned], [0, 0], [0, 0]]}, towMiles=miles, **own)


def odometer(number, miles=0.0):
  """What the truck shows so many miles into a drive."""
  return (number * 100 + COUNTER_ZERO) / 10 + miles


class NameTest(unittest.TestCase):
  def test_what_a_trailer_can_be_called(self):
    for given, kept in (('Boat', 'Boat'), ('  Big   Boat ', 'Big Boat'), ('Bäckerei', 'Bäckerei'), ('مقطورة', 'مقطورة'), ('🚤', '🚤'),
                        ('👨‍👩‍👧 camper', '👨‍👩‍👧 camper'),
                        ('a\tb\nc', 'a b c'), ('Bo\u202eat\u2066', 'Boat'),
                        ('\ufeffBoat\x00\x7f', 'Boat'), ('7x14', '7x14'), ('x' * 24, 'x' * 24), ('<b>&"\'', '<b>&"\'')):
      self.assertEqual(valid_name(given), kept)
    for wrong in ('', '   ', '\u200d', '\u200d\u200c', '\u202e', '\u0301', 'x' * 25, 'x' * 300, None, 7, True, ['Boat'], {'a': 1}, b'Boat'):
      with self.assertRaises(ValueError, msg=repr(wrong)) as caught:
        valid_name(wrong)
      self.assertEqual(str(caught.exception), 'Use 1 to 24 characters')


class StoreTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / 'trailers.jsonl'
    self.own = Trailers(self.path)

  def again(self):
    return Trailers(self.path)

  def test_adding_renaming_removing_and_bringing_back(self):
    boat, camper = self.own.add('Boat'), self.own.add('Camper')
    self.assertEqual((boat, camper, self.own.names()), (1, 2, {1: 'Boat', 2: 'Camper'}))
    for same in ('Boat', ' boat ', 'BOAT', 'Ｂoat'):
      with self.assertRaisesRegex(ValueError, 'already a trailer'):
        self.own.add(same)
      with self.assertRaisesRegex(ValueError, 'already a trailer'):
        self.own.rename(camper, same)
    with self.assertRaisesRegex(ValueError, 'no trailer'):
      self.own.add('none')
    self.own.rename(boat, 'BOAT')
    self.own.choose(boat, 100, None)
    self.own.remove(boat)
    self.assertEqual((self.own.names(), self.own.now()), ({2: 'Camper'}, None))
    for wrong in (boat, 99, 0, -1, None, True, '2', 2.0):
      for change in (self.own.remove, lambda item: self.own.rename(item, 'New'), *([] if wrong is None else [lambda item: self.own.choose(item, 1, None)])):
        with self.assertRaisesRegex(ValueError, 'already removed', msg=wrong):
          change(wrong)
    self.assertEqual(self.own.add('Flatbed'), 3)  # a number is never used again
    self.own.restore(boat)
    self.assertEqual((self.own.names(), self.own.now()), ({1: 'BOAT', 2: 'Camper', 3: 'Flatbed'}, boat))
    for wrong in (boat, 99, None):
      with self.assertRaisesRegex(ValueError, 'bring back'):
        self.own.restore(wrong)
    self.own.remove(boat)
    self.own.add('boat')
    with self.assertRaisesRegex(ValueError, 'already a trailer'):
      self.own.restore(boat)
    self.assertEqual((self.again().names(), self.again().now()), (self.own.names(), None))
    self.own.remove(4)
    self.assertEqual(self.own.add('boat'), 5)  # also if it was the newest one

  def test_there_is_an_end_to_them(self):
    for number in range(MAX_TRAILERS):
      self.own.add(f'Trailer {number}')
    with self.assertRaisesRegex(ValueError, 'room for 20'):
      self.own.add('One more')
    self.own.remove(3)
    self.own.add('One more')
    with self.assertRaisesRegex(ValueError, 'room for 20'):
      self.own.restore(3)

  def test_only_what_changes_something_is_written(self):
    boat = self.own.add('Boat')
    size = lambda: self.path.stat().st_size  # noqa: E731
    before = size()
    self.own.choose(None, 1, None)
    self.own.rename(boat, 'Boat')
    self.assertEqual(size(), before)
    self.own.choose(boat, 1, None)
    before = size()
    self.own.choose(boat, 2, None)
    self.assertEqual(size(), before)
    self.own.remove(boat)
    self.own.choose(None, 3, None)  # the page shows None already, but undoing the removal must not bring the choice back
    self.own.restore(boat)
    self.assertIsNone(self.own.now())

  def test_the_power_can_go_at_any_byte(self):
    boat = self.own.add('Boat')
    self.own.choose(boat, 1, 149338.4)
    self.own.give([name(1)], boat, {name(1)})
    whole = self.path.read_bytes()
    lines = whole.splitlines(keepends=True)
    for cut in range(len(whole)):
      self.path.write_bytes(whole[:cut])
      own, complete = self.again(), sum(len(b''.join(lines[:count + 1])) - 1 <= cut for count in range(3))
      self.assertEqual(len(own.store.records), complete, cut)
      own.add('Next')  # on a line of its own, whatever was cut off
      self.assertEqual(len(self.again().store.records), complete + 1, cut)

  def test_damaged_lines_and_ones_of_a_later_version(self):
    boat = self.own.add('Boat')
    self.own.choose(boat, 5, None)
    with self.path.open('ab') as target:
      wrong = [{'kind': 'trailer', 'trailer': trailer, 'name': own} for trailer, own in ((1, 7), (1, ''), (0, 'x'), ('1', 'x'), (True, 'x'), (None, 'x'))]
      wrong += [{'kind': 'now'} | own for own in ({'number': 9, 'trailer': 'x', 'time': 1}, {'number': 9, 'trailer': 1}, {'trailer': 1, 'time': 1})]
      wrong += [{'kind': 'drive', 'trailer': 1}, {'kind': 'drive', 'drive': '../x', 'trailer': 1}, {'kind': 'load', 'pounds': 7}, {'kind': ['now']}, [], 7]
      for record in wrong:
        target.write(json.dumps(record).encode() + b'\n')
      target.write(b'\xff\xfe\n{"kind":"now"\n\n')
      target.write(b'{"kind":"trailer","trailer":2,"name":"Camper","color":"red","version":2}\n')
    own = self.again()
    self.assertEqual((own.names(), own.now(), len(own.store.records)), ({1: 'Boat', 2: 'Camper'}, 1, 3))

  def test_a_folder_that_cannot_be_read_or_written(self):
    self.path.mkdir()
    own = self.again()
    self.assertEqual((own.names(), own.now(), own.behind([])), ({}, None, {}))
    with self.assertRaises(OSError):
      own.add('Boat')
    self.assertEqual(own.names(), {})


class BehindTest(unittest.TestCase):
  """Drives 10 and 11 with tow/haul, one a day at eight o'clock for twenty minutes. The odometer goes on without a gap between them."""
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.own = Trailers(Path(folder.name) / 'trailers.jsonl')
    self.boat, self.camper = self.own.add('Boat'), self.own.add('Camper')

  def behind(self, *choices, lines=None):
    with tempfile.TemporaryDirectory() as folder:
      own = Trailers(Path(folder) / 'trailers.jsonl')
      own.add('Boat')
      own.add('Camper')
      for trailer, when, miles in choices:
        own.choose(trailer, when, miles)
      return list(own.behind(ready(*(lines or [towed(10), towed(11)]))).values())

  def test_a_tap_counts_from_the_next_drive_on(self):
    boat, camper = self.boat, self.camper
    evening = day(10, 20)
    self.assertEqual(self.behind(), [None, None])
    self.assertEqual(self.behind((boat, evening, None)), [None, boat])                        # truck off: only the time is known
    self.assertEqual(self.behind((boat, evening, odometer(11))), [None, boat])                # in Park, before moving
    self.assertEqual(self.behind((boat, day(9), None)), [boat, boat])                         # stays until it is changed
    self.assertEqual(self.behind((boat, day(9), None), (camper, evening, None)), [boat, camper])
    self.assertEqual(self.behind((boat, day(9), None), (None, evening, None)), [boat, None])
    self.assertEqual(self.behind((boat, day(30), None)), [None, None])

  def test_a_tap_in_the_middle_of_a_drive(self):
    boat, camper, at = self.boat, self.camper, day(10, 8) + 600
    self.assertEqual(self.behind((boat, at, odometer(10, 4))), [boat, boat])                  # late, but it was on
    self.assertEqual(self.behind((boat, day(9), None), (None, at, odometer(10, 4))), [boat, None])  # and taken off on the way
    self.assertEqual(self.behind((boat, day(9), None), (camper, at, odometer(10, 4))), [boat, camper])  # the first one counts for the drive
    self.assertEqual(self.behind((boat, day(9), None), (camper, at, odometer(10, .3))), [camper, camper])  # just left: it was meant for this drive
    self.assertEqual(self.behind((boat, day(9), None), (camper, at, odometer(10, .7))), [boat, camper])
    self.assertEqual(self.behind((boat, day(9), None), (None, at, odometer(10, .3)), (camper, at, odometer(10, 5))), [camper, camper])

  def test_tapped_after_arriving_with_the_engine_running(self):
    boat, camper, arrived = self.boat, self.camper, day(10, 8) + 1190
    self.assertEqual(self.behind((boat, arrived, odometer(10, 10))), [None, boat])
    self.assertEqual(self.behind((boat, day(9), None), (camper, arrived, odometer(10, 9.9))), [boat, camper])
    self.assertEqual(self.behind((boat, arrived, odometer(10, 9.7))), [boat, boat])
    # Without the odometer the time has to do.
    self.assertEqual(self.behind((boat, arrived, None)), [boat, boat])
    self.assertEqual(self.behind((boat, day(10, 8) + 1210, None)), [None, boat])

  def test_a_clock_that_was_wrong(self):
    boat, camper = self.boat, self.camper
    # Ahead once: what was tapped later counts all the same.
    self.assertEqual(self.behind((boat, day(200), None), (camper, day(9), None)), [camper, camper])
    # The clock was a few hours behind or ahead, the odometer knows better.
    self.assertEqual(self.behind((boat, day(10, 3), odometer(11))), [None, boat])
    self.assertEqual(self.behind((boat, day(10, 20), odometer(10))), [boat, boat])
    self.assertEqual(self.behind((boat, day(30), odometer(11))), [None, boat])

  def test_after_another_instrument_cluster(self):
    lines = [towed(10), towed(11, counterStart=-1_400_000, counterEnd=-1_399_900), towed(12, counterStart=-1_399_900, counterEnd=-1_399_800)]
    shown = lambda counter: (counter + COUNTER_ZERO) / 10  # noqa: E731
    self.assertEqual(self.behind((self.boat, day(10, 20), odometer(11)), lines=lines), [None, self.boat, self.boat])
    self.assertEqual(self.behind((self.boat, day(11, 20), shown(-1_399_900)), lines=lines), [None, None, self.boat])
    self.assertEqual(self.behind((self.boat, day(11, 8) + 600, shown(-1_399_950)), lines=lines), [None, self.boat, self.boat])
    self.assertEqual(self.behind((self.boat, day(9), odometer(10)), lines=lines), [self.boat] * 3)
    self.assertEqual(self.behind((self.boat, day(11, 8) + 1190, shown(-1_399_900)), lines=lines), [None, None, self.boat])  # arrived, engine running

  def test_a_drive_without_its_odometer_goes_by_time(self):
    lines = [towed(10, counterStart=None, counterEnd=None), towed(11)]
    self.assertEqual(self.behind((self.boat, day(10, 7), 1.0), lines=lines), [self.boat, self.boat])
    self.assertEqual(self.behind((self.boat, day(10, 9), 1.0), lines=lines), [None, self.boat])

  def test_a_drive_of_its_own(self):
    trips = ready(towed(10), towed(11), line(12))
    known = {trip['id'] for trip in trips}
    self.own.choose(self.boat, day(1), None)
    self.own.give([name(10)], self.camper, known)
    self.own.give([name(11)], None, known)
    self.assertEqual(self.own.behind(trips[:2]), {name(10): self.camper, name(11): None})
    self.own.give([name(10), name(11), name(10)], self.boat, known)
    self.assertEqual(self.own.behind(trips[:2]), {name(10): self.boat, name(11): self.boat})
    self.own.remove(self.boat)
    self.assertEqual(self.own.behind(trips[:2]), {name(10): None, name(11): None})
    for wrong in ([], None, name(10), [name(99)], [None], [7], [name(10), name(99)], [name(10)] * 51):
      with self.assertRaisesRegex(ValueError, "aren't in the towing log", msg=wrong):
        self.own.give(wrong, self.camper, known)
    self.assertEqual(self.own.behind(trips[:2]), {name(10): None, name(11): None})  # nothing of a wrong list was written


class ComparedTest(unittest.TestCase):
  alone = [[0, 0], [0, 0], [0, 0], [400.0, 20.0], [200.0, 10.0], [0, 0]]  # 20 mpg

  def test_only_at_the_same_speeds_and_with_a_range(self):
    result = against_alone(ready(towed(1, burned=.52), towed(2, burned=.52)), self.alone)  # 16 miles on 1.04 gallons instead of .8
    self.assertEqual(result, {'steadyMiles': 16.0, 'otherMiles': 8.0, 'more': 30, 'low': 10, 'high': 49})
    thrifty = [*self.alone[:3], [400.0, 16.0], *self.alone[4:]]  # 25 mpg alone at this speed
    self.assertEqual(against_alone(ready(towed(1, burned=.52), towed(2, burned=.52)), thrifty)['more'], 62)
    fast = [[miles, gallons] for miles, gallons in self.alone]
    fast[3], fast[4] = [0, 0], [600.0, 30.0]
    self.assertEqual(against_alone(ready(towed(1), towed(2)), fast)['more'], None)  # the truck alone was never that slow
    self.assertEqual(against_alone(ready(towed(1), towed(2)), [[2.9, .1]] * 6)['more'], None)

  def test_nothing_for_a_few_miles_or_a_single_drive(self):
    for each, miles, others, known in (((4.9, 5.0), 9.9, 4.9, False), ((5.0, 5.0), 10.0, 5.0, True), ((60.0,), 60.0, 0, False), ((60.0, 1.2), 61.2, 1.2, False),
                                       ((60.0, 2.4, 2.5), 64.9, 4.9, False), ((2.5, 60.0, 2.5), 65.0, 5.0, True), ((), 0, 0, False)):
      result = against_alone(ready(*[towed(number, miles=own) for number, own in enumerate(each)]), self.alone)
      self.assertEqual((result['steadyMiles'], result['otherMiles']), (miles, others))
      self.assertEqual([result[key] is not None for key in ('more', 'low', 'high')], [known] * 3, miles)

  def test_a_drive_that_cleaned_the_filter_is_not_compared(self):
    trips = ready(towed(1), towed(2), towed(3, burned=9.0, cleaning=60), towed(4, cleaning=59))
    self.assertEqual(steady(trips, 'steadyTow')[3][0], 24.0)
    self.assertEqual(against_alone(trips, self.alone)['more'], 100)

  def test_the_range_gets_narrower_and_never_jumps(self):
    self.assertEqual([within(miles) for miles in (0, 10, 40, 60, 80, 120, 160, 5000)], [15, 15, 15, 13.5, 12, 10.5, 9, 9])
    steps = [within(miles / 10) for miles in range(100, 2000)]
    self.assertTrue(all(0 <= before - after < .02 for before, after in zip(steps, steps[1:], strict=False)))

  def test_a_trailer_that_makes_no_difference_is_inside_its_range(self):
    """Made-up drives that scatter as the recorded ones did, 12% each."""
    chance, right = random.Random(3), 0
    for _ in range(300):
      result = against_alone(ready(*[towed(number, miles=8.0, burned=.4 * chance.gauss(1, .12)) for number in range(4)]), self.alone)
      right += result['low'] <= 0 <= result['high']
    self.assertGreater(right, 285)


class PageTest(unittest.TestCase):
  def test_the_numbers_of_each_trailer(self):
    lines = [*[line(number) for number in range(20)], towed(20), towed(21, burned=1.0), towed(22), line(23, towMiles=3.0, truck=None)]
    trips = ready(*lines)
    behind = {name(20): 1, name(21): 1, name(22): None, name(23): 1}
    page = trailers(trips, PRICE, {1: 'Boat', 2: 'Camper'}, behind)
    boat, camper = page['trailers']
    self.assertEqual((boat['count'], boat['miles'], boat['mpg'], boat['gallons'], boat['cost'], boat['cents']), (3, 19.0, 10.0, 1.6, 6.4, 40))
    self.assertEqual((boat['first'], boat['last'], boat['usual']['coolantMaxF'], boat['averageMph']), ('2026-10-25', '2026-10-28', 200, 24))
    self.assertEqual((boat['steadyMiles'], boat['more'], boat['speeds'][3]), (16.0, 125, {'from': 55, 'to': 65, 'miles': 16.0, 'mpg': 8.9, 'alone': 20.0}))
    self.assertEqual({camper[key] for key in ('mpg', 'cost', 'cents', 'first', 'last', 'more', 'averageMph', 'brakingPer10', 'coolantMaxF', 'gallons')}, {None})
    self.assertEqual((camper['count'], camper['miles'], set(camper['usual'].values())), (0, 0, {None}))
    self.assertEqual((page['alone']['count'], page['alone']['miles'], page['alone']['mpg'], page['alone']['cents']), (20, 200.0, 14.3, 28))
    self.assertEqual([(drive['id'], drive['trailer'], drive['mpg'], drive['cost']) for drive in page['drives']],
                     [(name(23), 1, None, None), (name(21), 1, 10.0, 3.2), (name(20), 1, 10.0, 3.2)])

  def test_a_drive_that_does_not_know_its_fuel_spoils_no_price(self):
    lines = [towed(1), line(2, changes={'tow': part(miles=30.0, gallons=None)}, towMiles=30.0), line(3, changes={'tow': part(miles=None)}, towMiles=5.0)]
    boat = trailers(ready(*lines), PRICE, {1: 'Boat'}, {name(number): 1 for number in (1, 2, 3)})['trailers'][0]
    self.assertEqual((boat['count'], boat['cents'], boat['cost'], boat['mpg']), (3, 40, 3.2, 10.0))

  def test_exhaust_brake_and_the_usual_drive(self):
    lines = [line(number, changes={'tow': part(miles=5.0, brakingSeconds=20 * number, coolantMaxF=200 + number)}, towMiles=5.0) for number in (1, 2, 9)]
    boat = trailers(ready(*lines), [], {1: 'Boat'}, {name(number): 1 for number in (1, 2, 9)})['trailers'][0]
    self.assertEqual((boat['brakingPer10'], boat['usual']['coolantMaxF'], boat['coolantMaxF'], boat['cost'], boat['cents']), (160, 202, 209, None, None))


class PagesTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder, self.now = Path(folder.name), day(40, 12)
    history = types.SimpleNamespace(root=self.folder, snapshot=lambda: {'routes': []})
    self.log = TripLog(lambda: FINGERPRINT, lambda: True, store=self.folder / 'trip-log.jsonl', history=history, clock=lambda: self.now)

  def pages(self):
    return TruckPages(self.log, self.folder / 'fuel-prices.jsonl', clock=lambda: self.now)

  def add(self, *items):
    for item in items:
      self.log._keep(item['routeId'], 1, {key: value for key, value in item.items() if key not in ('routeId', 'version', 'segments')})

  def test_every_change_is_on_the_page_at_once(self):
    self.add(*[line(number) for number in range(10)], *[towed(number) for number in range(10, 14)])
    pages = self.pages()
    page = lambda key='towing': pages.page(key, 'America/Boise')[key]  # noqa: E731
    numbers = lambda: {key: value for key, value in page().items() if key not in ('drives', 'now', 'trailers')}  # noqa: E731
    before = numbers()
    self.assertEqual((page()['now'], page()['trailers'], {drive['trailer'] for drive in page()['drives']}), (None, [], {None}))
    self.assertEqual(pages.trailer({'action': 'add', 'name': 'Boat'}), {'saved': True, 'trailer': 1})
    self.assertEqual(pages.trailer({'action': 'now', 'trailer': 1}, 149338.4), {'saved': True})
    self.assertEqual((page()['now'], page()['trailers']), (1, [{'id': 1, 'name': 'Boat', 'count': 0, 'miles': 0, 'mpg': None, 'last': None}]))
    pages.trailer({'action': 'drives', 'trailer': 1, 'drives': [name(10), name(11)]})
    self.assertEqual(([drive['trailer'] for drive in page()['drives']], page()['trailers'][0]['count']), ([None, None, 1, 1], 2))
    self.assertEqual(page('trailers')['trailers'][0]['miles'], 16.0)
    pages.trailer({'action': 'rename', 'trailer': 1, 'name': 'Ski boat'})
    self.assertEqual((page()['trailers'][0]['name'], page('trailers')['trailers'][0]['name']), ('Ski boat', 'Ski boat'))
    kept = page('trailers')
    pages.trailer({'action': 'remove', 'trailer': 1})
    self.assertEqual((page()['now'], page()['trailers'], {drive['trailer'] for drive in page()['drives']}, page('trailers')['drives']), (None, [], {None}, []))
    pages.trailer({'action': 'restore', 'trailer': 1})
    self.assertEqual((page('trailers'), page()['now'], numbers()), (kept, 1, before))  # one tap undoes it, and no number ever changed
    pages.price({'price': 5.0, 'timezone': 'America/Boise'})
    self.assertEqual(page('trailers')['trailers'][0]['cost'], 8.0)
    self.add(towed(41))  # the next drive gets the trailer that is on
    self.assertEqual((page()['drives'][0]['trailer'], page()['trailers'][0]['count']), (1, 3))
    self.assertEqual(self.pages().page('towing', 'America/Boise')['towing'], page())  # after a restart

  def test_what_the_last_tow_weighs(self):
    self.add(*map(weighed_alone, range(9)), weighed_towed(9), weighed_towed(10, 14_300))
    pages = self.pages()
    for item in ('Boat', 'Camper'):
      pages.trailer({'action': 'add', 'name': item})
    pages.trailer({'action': 'drives', 'trailer': 1, 'drives': [name(9)]})
    last = pages.page('towing', 'America/Boise')['towing']
    self.assertEqual((last['weight']['trailer'], last['weight']['drives'], last['weight']['day']), (6000, 1, last['drives'][0]['day']))
    self.assertNotEqual(last['drives'][0]['day'], last['drives'][1]['day'])
    self.assertIsNone(last['weight']['behind'])  # nobody said which trailer that was
    rows = pages.page('trailers', 'America/Boise')['trailers']
    self.assertEqual([row['weight'] and row['weight']['trailer'] for row in rows['trailers']], [1400, None])
    pages.trailer({'action': 'now', 'trailer': 1})  # chosen now, but it wasn't behind the truck then
    self.assertEqual(pages.page('towing', 'America/Boise')['towing']['weight'], last['weight'])
    pages.trailer({'action': 'drives', 'trailer': 2, 'drives': [name(10)]})
    last, rows = pages.page('towing', 'America/Boise')['towing'], pages.page('trailers', 'America/Boise')['trailers']
    self.assertEqual((last['now'], last['weight']['behind'], last['weight']['trailer']), (1, 2, 6000))
    pages.trailer({'action': 'drives', 'trailer': 1, 'drives': [name(9), name(10)]})
    last, rows = pages.page('towing', 'America/Boise')['towing'], pages.page('trailers', 'America/Boise')['trailers']
    boat = rows['trailers'][0]['weight']
    self.assertEqual((boat['low'], boat['high'], boat['trailer'], boat['alone']), (1400, 6000, None, 8300))
    for broken in ('with_last', 'last_tow'):  # a mistake in it costs only itself
      with mock.patch(f'openpilot.starpilot.galaxy.truck_pages.{broken}', side_effect=ZeroDivisionError):
        pages = self.pages()
        self.assertEqual(pages.page('towing', 'America/Boise')['towing'], last | {'weight': None}, broken)
        self.assertEqual(pages.page('trailers', 'America/Boise')['trailers'], rows | {'trailers': [row | {'weight': None} for row in rows['trailers']]})

  def test_a_drive_that_was_partly_towed_is_not_the_truck_alone(self):
    partly = [line(number, towMiles=3.0, changes={'weight': {'alone': weighed_sums(20_000)}}) for number in range(14)]
    self.add(*partly, *map(weighed_alone, range(20, 29)), weighed_towed(40))
    pages = self.pages()
    pages.trailer({'action': 'add', 'name': 'Boat'})
    pages.trailer({'action': 'drives', 'trailer': 1, 'drives': [name(40)]})
    self.assertEqual(pages.page('towing', 'America/Boise')['towing']['weight']['alone'], 8300)
    self.assertEqual(pages.page('trailers', 'America/Boise')['trailers']['trailers'][0]['weight']['alone'], 8300)

  def test_a_tow_past_midnight_is_of_the_day_it_ended(self):
    self.add(*map(weighed_alone, range(9)), weighed_towed(9) | {'startTime': day(9, 23), 'seconds': 1800.0}, weighed_towed(10) | {'startTime': day(10, 1)})
    last = self.pages().page('towing', 'America/Boise')['towing']
    newest, before = (drive['day'] for drive in last['drives'])
    self.assertEqual((last['weight']['drives'], last['weight']['day'], before < newest), (2, newest, True))

  def test_wrong_changes_change_nothing(self):
    self.add(towed(1))
    pages = self.pages()
    pages.trailer({'action': 'add', 'name': 'Boat'})
    before = (self.folder / 'trailers.jsonl').read_bytes()
    for wrong in (None, [], 'add', {}, {'action': 'add'}, {'action': 'add', 'name': 'x', 'trailer': 1}, {'action': 'load', 'trailer': 1},
                  {'action': ['add'], 'name': 'x'}, {'action': 'now'}, {'action': 'now', 'trailer': 2}, {'action': 'now', 'trailer': '1'},
                  {'action': 'now', 'trailer': True}, {'action': 'now', 'trailer': 1, 'time': 5}, {'action': 'drives', 'trailer': 1},
                  {'action': 'drives', 'trailer': 1, 'drives': [name(9)]}, {'action': 'drives', 'trailer': 5, 'drives': [name(1)]},
                  {'action': 'rename', 'trailer': 1, 'name': ''}, {'action': 'remove', 'trailer': 5}, {'action': 'restore', 'trailer': 1}):
      with self.assertRaises(ValueError, msg=wrong):
        pages.trailer(wrong)
    self.assertEqual((self.folder / 'trailers.jsonl').read_bytes(), before)

  def test_a_clock_that_is_behind_does_not_put_a_tap_before_the_last_drive(self):
    self.add(towed(10), towed(11))
    pages = self.pages()
    pages.trailer({'action': 'add', 'name': 'Boat'})
    self.now = day(-300)
    pages.trailer({'action': 'now', 'trailer': 1})
    self.add(towed(12))
    self.assertEqual([drive['trailer'] for drive in pages.page('towing', 'America/Boise')['towing']['drives']], [1, None, None])

  def test_two_phones_at_once(self):
    self.add(*[towed(number) for number in range(1, 5)])
    pages, wrong = self.pages(), []
    for item in ('Boat', 'Camper'):
      pages.trailer({'action': 'add', 'name': item})
    def phone(trailer):
      try:
        for _ in range(25):
          pages.trailer({'action': 'now', 'trailer': trailer})
          pages.trailer({'action': 'drives', 'trailer': trailer, 'drives': [name(1), name(2)]})
          pages.page('towing', 'America/Boise')
      except Exception as error:
        wrong.append(error)
    threads = [threading.Thread(target=phone, args=(trailer,)) for trailer in (1, 2)]
    for thread in threads:
      thread.start()
    for thread in threads:
      thread.join()
    lines = (self.folder / 'trailers.jsonl').read_bytes().splitlines()
    self.assertEqual((wrong, [json.loads(item)['trailer'] for item in lines if b'"now"' in item][-1]), ([], pages.trailers.now()))
    numbers = [json.loads(item)['number'] for item in lines if b'"now"' in item]
    self.assertEqual(numbers, list(range(1, len(numbers) + 1)))
    seen = pages.page('towing', 'America/Boise')
    self.assertEqual(self.pages().page('towing', 'America/Boise'), seen)
    self.assertEqual(len({drive['trailer'] for drive in seen['towing']['drives'] if drive['id'] in (name(1), name(2))}), 1)

  def test_years_of_choices(self):
    own = Trailers(self.folder / 'trailers.jsonl')
    for number in range(1, 21):
      own.add(f'Trailer {number}')
    for number in range(500):
      own.store.records[f'now {number + 1}'] = {'key': f'now {number + 1}', 'kind': 'now', 'number': number + 1, 'trailer': number % 20 + 1,
                                                'time': day(number * 3, 20), 'odometer': None}
    trips = drives(parsed(*[towed(number) for number in range(1500)]), ZONE)
    behind = own.behind(trips)
    self.assertEqual([behind[name(number)] for number in (0, 1, 3, 4, 1499)], [None, 1, 1, 2, 20])

  def test_a_name_is_nowhere_but_on_the_page(self):
    """Not in what is logged or printed, not in an error, not in a crash report."""
    self.add(towed(1))
    pages, logged, printed, errors = self.pages(), [], io.StringIO(), []
    def attempt(payload):
      try:
        pages.trailer(payload)
      except (ValueError, OSError) as error:
        errors.append(repr(error) + str(error.__context__) + str(error.__notes__ if hasattr(error, '__notes__') else ''))
    collect = lambda *args, **kwargs: logged.append(repr((args, kwargs)))  # noqa: E731
    with redirect_stdout(printed), redirect_stderr(printed), \
         mock.patch.multiple(cloudlog, event=collect, _log=collect):
      for payload in ({'action': 'add', 'name': SECRET}, {'action': 'add', 'name': SECRET}, {'action': 'add', 'name': SECRET + 'x' * 30},
                      {'action': 'rename', 'trailer': 9, 'name': SECRET}, {'action': 'add', 'name': SECRET, 'extra': SECRET}, {'action': SECRET},
                      {'action': 'now', 'trailer': SECRET}, {'action': 'drives', 'trailer': 1, 'drives': [SECRET]},
                      {'action': 'remove', 'trailer': 1}, {'action': 'add', 'name': SECRET}, {'action': 'restore', 'trailer': 1}):
        attempt(payload)
      with mock.patch.object(module.TrailerStore, 'append', side_effect=OSError(28, 'No space left on device')):
        attempt({'action': 'rename', 'trailer': 2, 'name': SECRET + '!'})
    self.assertEqual(len(errors), 9)
    for text in (*errors, *logged, printed.getvalue()):
      self.assertNotIn('Zanzibar', text)
    self.assertIn('Zanzibar', json.dumps(pages.page('towing', 'UTC')))

  def test_the_page_script_takes_what_this_sends(self):
    node = shutil.which(os.environ.get('STARPILOT_NODE') or 'node')
    self.assertIsNotNone(node, 'Node.js is required')
    pages, answers = self.pages(), []
    ask = lambda: answers.extend([page, pages.page(page, 'America/Boise')] for page in ('towing', 'trailers'))  # noqa: E731
    ask()
    self.add(line(0, truck=None, towMiles=3.0, gallons=None))
    ask()
    pages.trailer({'action': 'add', 'name': '🚤 Boot <b>'})
    pages.trailer({'action': 'drives', 'trailer': 1, 'drives': [name(0)]})
    ask()
    self.add(*[line(number) for number in range(1, 20)], *[towed(number) for number in range(20, 26)])
    pages.trailer({'action': 'add', 'name': 'Camper'})
    pages.trailer({'action': 'drives', 'trailer': 1, 'drives': [name(number) for number in range(20, 26)]})
    ask()
    script = """
import { readFileSync } from 'node:fs'
import { validTowing } from './web/js/truck-pages.js'
import { validTrailers } from './web/js/trailers.js'
const check = { towing: validTowing, trailers: validTrailers }
for (const [name, answer] of JSON.parse(readFileSync(0, 'utf8'))) if (!check[name](answer)) { console.log(name, JSON.stringify(answer)); process.exit(1) }"""
    result = subprocess.run([node, '--input-type=module', '-e', script], cwd=Path(module.__file__).parent, input=json.dumps(answers, allow_nan=False),
                            capture_output=True, text=True, timeout=30, check=False)
    self.assertEqual(result.returncode, 0, result.stdout[:1500] + result.stderr[:1500])
    self.assertEqual((len(answers), answers[-1][1]['trailers']['trailers'][0]['count'], answers[-1][1]['trailers']['trailers'][0]['more']), (8, 7, 100))


class HTTPTest(unittest.TestCase):
  def test_who_may_change_something_and_when(self):
    with tempfile.TemporaryDirectory() as folder:
      off, truck = [False], {'state': 'current', 'values': {'gear': 'D', 'odometerMiles': 149338.4}}
      asked = []
      def snapshot():
        asked.append(1)
        return {'schemaVersion': 1, 'state': 'waiting', 'values': None} if len(asked) < 3 else truck
      history = types.SimpleNamespace(root=Path(folder), snapshot=lambda: {'routes': []})
      log = TripLog(lambda: FINGERPRINT, lambda: off[0], store=Path(folder) / 'trip-log.jsonl', history=history, clock=lambda: day(3))
      log.store.append(towed(1))
      pages = TruckPages(log, Path(folder) / 'fuel-prices.jsonl', clock=lambda: day(3))
      server = make_server(port=0, owner=GalaxyAccessOwner(Path(folder)), trips=log, truck=types.SimpleNamespace(snapshot=snapshot, close=lambda: None),
                           drive_stats=types.SimpleNamespace(snapshot=lambda: {'recentDrives': []}), truck_pages=pages)
      threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
      state = {'cookie': None}

      def request(path, method='GET', body=None, **headers):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=8)
        try:
          own = {'Cookie': state['cookie']} if state['cookie'] else {}
          if body is not None:
            own |= {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{server.server_port}'}
          connection.request(method, path, body=None if body is None else json.dumps(body), headers=headers | own)
          response = connection.getresponse()
          if response.getheader('Set-Cookie'):
            state['cookie'] = response.getheader('Set-Cookie').split(';', 1)[0]
          return response.status, json.loads(response.read() or b'null')
        finally:
          connection.close()
      address, boat = '/api/truck/trailers', {'action': 'add', 'name': SECRET}
      try:
        self.assertEqual(request(address, Forwarded='for=203.0.113.8')[0], 503)
        self.assertIn(request(address, 'POST', boat, Forwarded='for=203.0.113.8')[0], (401, 403, 503))
        self.assertIn(request(address, 'POST', boat)[0], (401, 403, 503))  # not signed in
        self.assertEqual((pages.trailers.names(), asked), ({}, []))
        self.assertEqual(request('/api/auth/session')[0], 200)
        truck['values']['gear'] = 'P'
        self.assertEqual(request(address, 'POST', boat), (200, {'saved': True, 'trailer': 1}))  # it waited for the truck's first values
        self.assertEqual(len(asked), 3)
        for engine_off, values, expected in ((False, {'gear': 'D'}, 409), (False, {'gear': 'R'}, 409), (False, {'gear': None}, 409), (False, None, 409),
                                             (True, {'gear': 'D'}, 409), (False, {'gear': 'P', 'odometerMiles': 149338.4}, 200), (True, None, 200)):
          off[0], truck['values'] = engine_off, values
          trailer = None if expected == 200 and pages.trailers.now() else 1
          before = pages.trailers.now()
          status, body = request(address, 'POST', {'action': 'now', 'trailer': trailer})
          self.assertEqual((status, pages.trailers.now()), (expected, trailer if expected == 200 else before), values)
        choices = [record for record in pages.trailers.store.records.values() if record['kind'] == 'now']
        self.assertEqual([choice['odometer'] for choice in choices], [149338.4, None])
        for wrong in (boat, boat | {'name': SECRET * 9}, {'action': 'now', 'trailer': 5}, {}, {'action': SECRET}):
          status, body = request(address, 'POST', wrong)
          self.assertEqual((status, 'Zanzibar' in json.dumps(body)), (400, False))
        with mock.patch.object(module.TrailerStore, 'append', side_effect=OSError(28, 'No space left on device')):
          self.assertEqual(request(address, 'POST', {'action': 'add', 'name': 'Camper'}), (503, {'error': 'It could not be saved'}))
        status, body = request(address + '?timezone=UTC')
        self.assertEqual((status, [item['name'] for item in body['trailers']['trailers']]), (200, [SECRET]))
        for query in ('timezone=Nowhere', 'trailer=1'):
          self.assertEqual(request(address + '?' + query)[0], 400)
      finally:
        server.shutdown()
        server.server_close()


class CrashReportTest(unittest.TestCase):
  def test_a_crash_report_has_no_variables(self):
    """This version sends none by itself. If that is ever switched on, the names on the way to the file must not go with it."""
    import importlib
    from openpilot.system import sentry
    sent = []
    sdk = sentry._load_sdk()
    real, transport_module = sdk.init, importlib.import_module('sentry_sdk.transport')

    class Kept(transport_module.Transport):
      def capture_envelope(self, envelope):
        sent.append(envelope)
    build = types.SimpleNamespace(version='0', git_origin='x', git_commit='a', is_dirty=False)
    metadata = types.SimpleNamespace(canonical='0', channel='x', openpilot=build)
    def init(**given):
      real(**given | {'dsn': 'https://test-key@errors.invalid/1', 'transport': Kept})
    with tempfile.TemporaryDirectory() as folder, mock.patch.object(sentry.reports, 'SENT_BY_ITSELF', True), mock.patch.object(sdk, 'init', init), \
         mock.patch.multiple(sentry, PC=False, sdk=None, _initialized_pid=None, get_build_metadata=lambda: metadata), \
         mock.patch.object(sentry.Paths, 'log_root', lambda: folder):
      self.assertTrue(sentry.init())
      own = Trailers(Path(folder) / 'trailers.jsonl')
      try:
        with mock.patch.object(module.TrailerStore, 'append', side_effect=RuntimeError('unexpected')):
          own.add(SECRET)
      except RuntimeError as error:
        sentry.capture_exception(error)
      real(dsn=None, default_integrations=False, auto_enabling_integrations=False)
      events = [envelope.get_event() for envelope in sent if envelope.get_event() is not None]
      self.assertEqual(len(events), 1)
      self.assertIn('trailers.py', json.dumps(events, default=str))
      self.assertNotIn('Zanzibar', json.dumps(events, default=str))
      self.assertNotIn('Zanzibar', ''.join(path.read_text() for path in (Path(folder) / 'crash').rglob('*') if path.is_file()))


if __name__ == '__main__':
  unittest.main()
