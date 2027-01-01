"""Your year: made-up drives with known answers."""

from datetime import date, datetime
import json
from pathlib import Path
import tempfile
import types
import unittest
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy.filter_live import filter_cleanings
from openpilot.starpilot.galaxy.tests.test_trip_log import name, report, trip
from openpilot.starpilot.galaxy.tests.test_truck_pages import part, truck
from openpilot.starpilot.galaxy.trip_log import TripLog, parse_record
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import MAX_DRIVES, TruckPages, _fills, _filter, _money, _mpg, drives
from openpilot.starpilot.galaxy.truck_year import HILL_FEET, _cleanings, climbed, longest_stretch, overview

ZONE = ZoneInfo('America/Boise')


def at(month, number, hour=8.0, year=2026):
  return datetime(year, month, number, int(hour), round(hour % 1 * 60), tzinfo=ZONE).timestamp()


def heights(*feet):
  return {'step': .3, 'startFeet': feet[0], 'points': [[index + 1.0, value, 190, 160, 0] for index, value in enumerate(feet[1:])], 'peaks': {}, 'up': None,
          'down': None, 'climb': None, 'descent': None, 'stops': []}


def year(*items, missing=None, chosen=None, today=date(2026, 12, 31), prices=()):
  """Drives as (time, miles, changes), one after the other on the odometer. missing: miles nobody recorded before a drive."""
  lines, counter = [], 60_000
  for number, (when, miles, *changes) in enumerate(items):
    changes = dict(changes[0]) if changes else {}
    counter += (missing or {}).get(number, 0) * 10
    facts = truck(**{'whole': {'miles': miles}, 'gaugeStart': None, 'gaugeEnd': None} | changes.pop('truck', {}))
    lines.append(trip(name(number + 1), **{'startTime': when, 'miles': float(miles), 'seconds': miles * 60 + 300.0, 'idleSeconds': 300.0, 'gallons': miles / 15,
                                           'counterStart': counter, 'counterEnd': counter + miles * 10, 'truck': facts} | changes))
    counter += miles * 10
  records = [parse_record(json.dumps(line).encode()) for line in lines]
  return overview(records, chosen, ZONE, today, drives, mpg=_mpg, money=lambda own: _money(own, list(prices)), fills=_fills)


WEEK = tuple((at(11, number), 25) for number in range(2, 8))  # Monday to Saturday


class YearTest(unittest.TestCase):
  def test_what_the_odometer_knows_and_what_was_recorded(self):
    page = year((at(8, 11), 1), *WEEK, (at(11, 9), 10), missing={1: 1000, 7: 5})
    own = page['numbers']
    self.assertEqual((page['first'], page['last'], page['days'], page['recorded']), ('2026-08-11', '2026-11-09', 8, 161.0))
    self.assertEqual((own['miles'], own['recorded'], own['drives']), (1166, 161, 8))
    self.assertEqual(own['odometer'], {'start': 146000, 'end': 147166})
    # The days without the comma, and the miles that belong to all of them together. Five missing miles aren't worth a word.
    self.assertEqual(own['gaps'], [{'from': '2026-08-12', 'to': '2026-11-01', 'after': '2026-08-11', 'before': '2026-11-02', 'miles': 1000}])
    self.assertEqual(own['calendar'][:2], [{'day': '2026-08-11', 'miles': 1.0}, {'day': '2026-11-02', 'miles': 25.0}])

  def test_everything_recorded(self):
    own = year(*WEEK)['numbers']
    self.assertEqual((own['miles'], own['recorded'], own['gaps'], own['weekdays']), (150, 150, [], None))
    self.assertEqual((own['height'], own['openpilot'], own['tow'], own['marks'], own['cleanings']), (None, None, None, 0, 0))

  def test_too_little_yet(self):
    for items in (WEEK[:4], tuple((when, 16) for when, _ in WEEK), (WEEK[0],) * 8):  # four days; 96 miles; one long day
      page = year(*((when + index, miles) for index, (when, miles) in enumerate(items)))
      self.assertEqual((page['numbers'], page['years']), (None, [{'year': 2026, 'ready': False}]))
    self.assertEqual((page['days'], page['recorded']), (1, 200.0))
    self.assertIsNotNone(year(*((when, 20) for when, _ in WEEK))['numbers'])

  def test_the_next_year_begins_by_itself_and_the_last_one_stays(self):
    new_year = date(2027, 1, 1)
    page = year(*WEEK, today=new_year)
    self.assertEqual((page['year'], page['ongoing'], page['numbers']['miles']), (2026, False, 150))
    self.assertEqual(page['years'], [{'year': 2027, 'ready': False}, {'year': 2026, 'ready': True}])
    page = year(*WEEK, today=new_year, chosen=2027)
    self.assertEqual((page['year'], page['ongoing'], page['first'], page['days'], page['numbers']), (2027, True, None, 0, None))
    # 90 miles over New Year without the comma: they belong to neither year, and the days of each are marked in it.
    both = (*WEEK, *((at(1, number, year=2027), 30) for number in range(4, 10)))
    page = year(*both, missing={6: 90}, today=date(2027, 1, 9))
    self.assertEqual((page['year'], page['numbers']['miles'], page['numbers']['odometer']['start']), (2027, 180, 146240))
    self.assertEqual(page['numbers']['gaps'], [{'from': '2027-01-01', 'to': '2027-01-03', 'after': '2026-11-07', 'before': '2027-01-04', 'miles': None}])
    page = year(*both, missing={6: 90}, today=date(2027, 1, 9), chosen=2026)
    self.assertEqual((page['numbers']['miles'], page['numbers']['gaps'][0]['from'], page['numbers']['gaps'][0]['to']), (150, '2026-11-08', '2026-12-31'))
    with self.assertRaises(LookupError):
      year(*WEEK, chosen=2025)

  def test_a_wrong_clock_makes_no_year_of_its_own(self):
    page = year((at(1, 5, year=2024), 5), *WEEK)
    self.assertEqual([own['year'] for own in page['years']], [2026])
    # A clock that is behind doesn't take the year back.
    page = year(*WEEK, today=date(2025, 3, 1))
    self.assertEqual((page['year'], page['ongoing'], page['years']), (2026, True, [{'year': 2026, 'ready': True}]))

  def test_another_instrument_cluster(self):
    after = lambda apart: [(at(11, 9 + index), 25, {'counterStart': (start := -1_390_000 + (250 + apart) * index), 'counterEnd': start + 250})  # noqa: E731
                           for index in range(2)]
    own = year(*WEEK, *after(0))['numbers']
    self.assertEqual((own['miles'], own['recorded'], own['odometer'], own['gaps']), (200, 200, None, []))
    own = year(*WEEK, *after(600))['numbers']
    self.assertEqual((own['miles'], [gap['miles'] for gap in own['gaps']]), (260, [60]))  # with the new one it goes on

  def test_days_weekdays_and_the_night(self):
    more = [(at(11, 9, 0.5), 5), (at(11, 9, 5.5), 40), (at(11, 9, 22.25), 30), (at(11, 10, 23), 1), *((at(11, number), 2) for number in range(11, 19))]
    own = year(*WEEK, *more)['numbers']
    self.assertEqual(own['longest'], {'day': '2026-11-09', 'miles': 75.0, 'drives': 3})
    self.assertEqual(own['weekdays'][:3], [2.0, 102.0, 28.0])  # Sunday first
    self.assertEqual((own['early'], own['late']), ({'day': '2026-11-09', 'time': '05:30'}, {'day': '2026-11-09', 'time': '00:30'}))
    # Miles the comma missed between two drives of a day are that day's, but not those of a drive with a wrong clock.
    self.assertEqual(year(*WEEK, (at(11, 9), 40), (at(11, 9, 12), 40), missing={7: 3})['numbers']['longest']['miles'], 83.0)
    self.assertEqual(year(*WEEK, (at(11, 9), 40), (at(11, 9, 12), 40), missing={7: 900})['numbers']['longest']['miles'], 80.0)

  def test_the_highest_and_the_day_it_was(self):
    changes = [{'horsepowerMax': 300 + 10 * (number % 4), 'outsideMinF': 40 - number, 'outsideMaxF': 50 + number,
                'truck': {'whole': {'miles': 25, 'coolantMaxF': 200 + number, 'transmissionMaxF': None}}} for number in range(6)]
    own = year(*((*item, change) for item, change in zip(WEEK, changes, strict=True)))['numbers']
    self.assertEqual(own['pull']['horsepower'], {'value': 330, 'day': '2026-11-05'})
    self.assertEqual(own['pull']['torque'], {'value': 700, 'day': '2026-11-07'})  # the newest of several
    self.assertEqual(own['heat'], {'coolant': {'value': 205, 'day': '2026-11-07'}, 'transmission': None, 'cold': {'value': 35, 'day': '2026-11-07'},
                                   'warm': {'value': 55, 'day': '2026-11-07'}})

  def test_diesel(self):
    down, up, flat = heights(6000, 5000, 4000), heights(4000, 6000), heights(4000, 4200, 4000)
    items = [(*WEEK[0], {'gallons': 1.0, 'truck': {'course': down}}), (*WEEK[1], {'gallons': 2.5, 'truck': {'course': up, 'cleaningSeconds': 400}}),
             (*WEEK[2], {'gallons': 2.0, 'truck': {'course': flat, 'gaugeStart': 10.0, 'gaugeEnd': 8.0}}),
             (*WEEK[3], {'truck': {'gaugeStart': 28.0}}), *WEEK[4:], (at(11, 9), 2, {'gallons': .01})]  # two miles downhill are no best drive
    own = year(*items, prices=[(date(2026, 1, 1), 4.0)])['numbers']['fuel']
    self.assertEqual((own['fills'], own['filled'], own['gallons'], own['cost']), (1, 20, 10.5, 42.04))
    self.assertEqual(own['best'], {'day': '2026-11-02', 'miles': 25.0, 'mpg': 25.0, 'feet': -2000, 'tow': False, 'cleaning': False})
    self.assertEqual(own['worst'], {'day': '2026-11-03', 'miles': 25.0, 'mpg': 10.0, 'feet': 2000, 'tow': False, 'cleaning': True})
    # What would explain the opposite isn't said: uphill on the best drive, downhill on the worst.
    other = [(*WEEK[0], {'gallons': 1.0, 'truck': {'course': up}}), (*WEEK[1], {'gallons': 2.5, 'truck': {'course': down}}), *WEEK[2:]]
    own = year(*other)['numbers']['fuel']
    self.assertEqual((own['best']['feet'], own['worst']['feet'], own['cost']), (None, None, None))
    unknown = year(*((*item, {'gallons': None}) for item in WEEK))['numbers']['fuel']
    self.assertEqual([unknown[key] for key in ('gallons', 'mpg', 'cost', 'best', 'worst')], [None] * 5)

  def test_hills(self):
    self.assertEqual(climbed([4000, 4100, 4050, 4200]), 250)
    self.assertEqual(climbed([4000, 4010, 4000, 4012, 3995, 4012]), 0)  # GPS wanders by that much
    self.assertEqual(climbed([4000, 4100, 4100 - HILL_FEET + 1, 4150]), 150)  # not enough down to end the hill
    self.assertEqual((climbed([5000]), climbed([5000, 4000, 3000])), (0, 0))
    own = year(*((*item, {'truck': {'course': heights(4000, 5000 + index, 4500)}}) for index, item in enumerate(WEEK)))['numbers']['height']
    self.assertEqual(own, {'high': {'value': 5005, 'day': '2026-11-07'}, 'climb': 6015, 'miles': 150})
    # With the height of too few miles there is nothing to say.
    self.assertIsNone(year((*WEEK[0], {'truck': {'course': heights(4000, 5000)}}), *WEEK[1:])['numbers']['height'])

  def test_the_longest_stretch_steered(self):
    self.assertEqual(longest_stretch(report()), 6.0)
    # 100 s at 60 mph, 100 s at 30, a break, 200 s at 60, a break, 50 s at 60. The strip says seconds, the miles are the report's.
    own = report(strip=[[0, 0, 100], [2, 1, 200], [1, 1, 50], [2, 0, 50], [2, 1, 150], [0, 0, 50], [2, 1, 50]],
                 speed=[60] * 10 + [60] * 10 + [30] * 10 + [60] * 35, miles={'steering': 8.0, 'slow': 1.0, 'openpilot': 1.0, 'cruise': 5.0})
    self.assertAlmostEqual(longest_stretch(own), 8.0 * 200 * 60 / (100 * 60 + 100 * 30 + 200 * 60 + 50 * 60))
    self.assertEqual(longest_stretch(own | {'strip': [[0, 0, 650]]}), 0.0)
    items = [(*item, {'report': own if index == 2 else report() if index else None}) for index, item in enumerate(WEEK)]
    page = year(*items)['numbers']['openpilot']
    self.assertEqual(page, {'miles': 32.0, 'percent': 26, 'longest': {'value': 6.0, 'day': '2026-11-07'}, 'cruise': 26.0})

  def test_small_things(self):
    mark = {'monoNs': 7, 'source': 'phone', 'atSeconds': 3.0, 'speedMph': 50.0, 'driving': [False, 'you'], 'before': None, 'beforeSeconds': None}
    towed = {'towMiles': 12.0, 'truck': {'tow': part(12.0)}}
    cleaning = {'truck': {'cleaningSeconds': 90}}
    own = year((*WEEK[0], towed), (WEEK[0][0] + 9000, 12, towed), (*WEEK[1], {'marks': [mark]}), (*WEEK[2], cleaning), WEEK[3], (*WEEK[4], cleaning), WEEK[5],
               *((at(11, number), 5) for number in (9, 10)), (at(11, 11), 5, cleaning))['numbers']
    self.assertEqual((own['tow'], own['marks'], own['cleanings']), ({'miles': 24.0, 'days': 1}, 1, 2))
    self.assertEqual((own['drivingSeconds'], own['idleSeconds']), (60 * 177, 300 * 10))

  def test_as_many_cleanings_as_on_truck_health(self):
    for pattern in ('100100010', '1', '0', '1001', '10001', '0110011000100', '000'):
      items = [(at(11, 1 + index), 5, {'truck': {'cleaningSeconds': 90 * int(on)}}) for index, on in enumerate(pattern)]
      records = [parse_record(json.dumps(trip(name(index + 1), startTime=when, miles=5.0, truck=truck(**own['truck']))).encode())
                 for index, (when, _, own) in enumerate(items)]
      trips = drives(records, ZONE)
      done = [item for item in filter_cleanings(trips) if not item['open']]
      self.assertEqual(_cleanings(trips, [], [], 2026), len(done), pattern)
      self.assertEqual(len(done), sum(not item['open'] for item in _filter(trips)['cleanings']), pattern)

  def test_a_cleaning_over_new_year_counts_once_where_it_was_finished(self):
    def drive(day, on, until=5.0):
      facts = {'cleaningSeconds': 90 * on, 'cleaningMiles': 1.0, 'filterEnd': 1, 'cleaningUntil': until, 'cleaningFrom': 1.0}
      return {'day': day, 'miles': 5.0, 'counterStart': None, 'facts': facts}
    old = [drive(date(2026, 12, 20), 1), *[drive(date(2026, 12, 30), 0)] * 3, drive(date(2026, 12, 31), 1)]
    on, off = drive(date(2027, 1, 1), 1), drive(date(2027, 1, 2), 0)
    count = lambda new: (_cleanings(old, [], new, 2026), _cleanings(new, old, [], 2027))  # noqa: E731
    self.assertEqual(count([]), (1, 0))  # the second one is still going on
    self.assertEqual(count([on]), (1, 0))
    self.assertEqual(count([on, off]), (1, 1))  # finished in the new year
    self.assertEqual(count([off]), (2, 0))  # it was finished with the last drive of the old one

  def test_a_cleaning_over_new_year_on_the_whole_page(self):
    on, off = {'truck': {'cleaningSeconds': 90}}, {}
    late = lambda day, hour=12: datetime(2026, 12, day, hour, tzinfo=ZONE).timestamp()  # noqa: E731
    new = lambda day: datetime(2027, 1, day, 12, tzinfo=ZONE).timestamp()  # noqa: E731
    items = [*((late(day), 25, off) for day in range(20, 27)), (late(31), 25, on), (new(1), 25, on), *((new(day), 25, off) for day in range(2, 9))]
    shown = [year(*items, chosen=chosen, today=date(2027, 1, 9))['numbers']['cleanings'] for chosen in (2026, 2027)]
    self.assertEqual(shown, [0, 1])

  def test_nothing_private_and_nothing_that_nags(self):
    text = json.dumps(year(*((*item, {'report': report(), 'truck': {'course': heights(4000, 5000)}}) for item in WEEK))).lower()
    for word in ('speed', 'rpm', 'hard', 'brak', 'hands', 'takeover', 'attention', 'latitude', 'place', name(1)):
      self.assertNotIn(word, text)


class PageTest(unittest.TestCase):
  def test_the_page_answers_and_no_drive_of_a_year_is_forgotten(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    history = types.SimpleNamespace(root=Path(folder.name), snapshot=lambda: {'routes': []})
    log = TripLog(lambda: FINGERPRINT, lambda: True, store=Path(folder.name) / 'trip-log.jsonl', history=history, clock=lambda: at(12, 31))
    pages = TruckPages(log, Path(folder.name) / 'fuel-prices.jsonl', clock=lambda: at(12, 31))
    self.assertIsNone(pages.page('year')['year'])
    records = [parse_record(json.dumps(trip(name(number), startTime=at(1, 1) + number * 9000, miles=2.0, seconds=300.0, counterStart=number * 20,
                                            counterEnd=number * 20 + 20)).encode()) for number in range(MAX_DRIVES + 200)]
    log.store.records.update({record['routeId']: record for record in records})
    log.kept += 1
    own = pages.page('year', 'America/Boise')['year']
    self.assertEqual((own['numbers']['drives'], own['numbers']['miles']), (MAX_DRIVES + 200, 2 * (MAX_DRIVES + 200)))
    self.assertEqual(pages.page('year', 'America/Boise', year='2026')['year'], own)
    pages.price({'price': 4.0, 'timezone': 'America/Boise'})
    self.assertEqual(pages.page('year', 'America/Boise')['year']['numbers']['fuel']['cost'], 4.0 * (MAX_DRIVES + 200))
    for options, error in (({'year': '2020'}, LookupError), ({'year': '20'}, ValueError), ({'year': '²⁰²⁶'}, ValueError), ({'year': ''}, ValueError)):
      with self.assertRaises(error):
        pages.page('year', **options)
    with self.assertRaises(KeyError):
      pages.page('fuel', year='2026')
