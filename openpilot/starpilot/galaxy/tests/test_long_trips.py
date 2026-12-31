"""Long trips: made-up journeys with known answers. There is no real one among the recorded drives, only ordinary days."""

import ast
import json
import math
from pathlib import Path
import pickle
import tempfile
import types
import unittest
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy.long_trips import MAX_TRIPS, _level, detail, find, longest_days, overview, parse_course
from openpilot.starpilot.galaxy.tests.test_trip_log import drive, event, name, report, trip
from openpilot.starpilot.galaxy.tests.test_truck_pages import day, part, truck
from openpilot.starpilot.galaxy.trip_log import TripLog, parse_record
from openpilot.starpilot.galaxy.trip_summary import TripSummary
from openpilot.starpilot.galaxy.truck_course import CELL_MILES, FEET, GENTLE, MAX_STOPS, POINTS, TOO_STEEP, Course, gentle
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages, _mpg, _split, drives

ZONE = ZoneInfo('America/Boise')
TOOLS = {'mpg': _mpg, 'money': lambda own: None, 'split': _split}


def road(*items, untimed=(), courses=None):
  """Drives as (day, hour, miles): at 60 mph, 15 mpg, with an odometer without gaps."""
  lines, counter = [], 90_000
  before = None
  for index, (number, hour, miles) in enumerate(items):
    start = day(number, 0) + hour * 3600
    parked = 700 if before is None else round((start - before) / 60)
    own = truck(whole={'miles': miles}, parkedMinutes=min(parked, 4080), gaugeStart=None, gaugeEnd=None)
    if courses and index in courses:
      own['course'] = courses[index]
    lines.append(trip(name(index + 1), startTime=None if index in untimed else start, miles=miles, seconds=miles * 60, idleSeconds=60, gallons=miles / 15,
                      counterStart=counter, counterEnd=counter + round(miles * 10), truck=own))
    counter += round(miles * 10)
    before = start + miles * 60
  return drives([parse_record(json.dumps(line).encode()) for line in lines], ZONE)


def spans(trips, **options):
  return [(first + 1, last + 1) for first, last in find(trips, **options)]


class RuleTest(unittest.TestCase):
  def test_ordinary_days_are_no_trip(self):
    week = [(number, hour, 12.6) for number in range(5) for hour in (6.5, 14)]
    self.assertEqual(spans(road(*week)), [])
    # The longest real day: 66 miles in seven drives, with stops of up to four hours.
    self.assertEqual(spans(road((0, 8.7, 4.1), (0, 9, 3.9), (0, 12.9, 11.4), (0, 13.3, 10.5), (0, 16.4, 8.5), (0, 17.7, 17), (0, 18.4, 10.5))), [])
    self.assertEqual(spans([]), [])

  def test_a_trip_with_stops_for_fuel(self):
    self.assertEqual(spans(road((0, 8, 90), (0, 10, 80), (0, 12, 60))), [(1, 3)])
    self.assertEqual(spans(road((0, 8, 100))), [(1, 1)])
    self.assertEqual(spans(road((0, 8, 99))), [])

  def test_the_commute_before_and_the_errand_after_are_not_part_of_it(self):
    self.assertEqual(spans(road((0, 6.5, 12.6), (0, 14, 12.6), (0, 17, 110), (0, 19, 100), (1, 9, 4))), [(3, 4)])

  def test_a_day_there_and_back(self):
    self.assertEqual(spans(road((0, 8, 60), (0, 14, 60))), [(1, 2)])

  def test_a_night_and_days_away_with_short_drives_and_the_way_back_are_one(self):
    self.assertEqual(spans(road((0, 8, 300), (1, 8, 250))), [(1, 2)])
    self.assertEqual(spans(road((0, 16, 200), (1, 9, 5), (1, 18, 7), (2, 10, 12), (3, 12, 200), (4, 7, 12.6))), [(1, 5)])

  def test_a_long_stay_makes_two(self):
    self.assertEqual(spans(road((0, 8, 200), (2, 9, 5), (9, 9, 200))), [(1, 1), (3, 3)])

  def test_what_it_gets_wrong(self):
    # Two trips from home within four days look like one. Two 45 mile days don't count at all.
    self.assertEqual(spans(road((0, 8, 120), (1, 7, 12.6), (2, 8, 120))), [(1, 3)])
    self.assertEqual(spans(road((0, 8, 45), (0, 13, 45), (1, 8, 45))), [])

  def test_without_a_clock_the_trucks_own_minutes_count(self):
    self.assertEqual(spans(road((0, 8, 60), (0, 9.5, 60), (1, 8, 5), untimed=(1,))), [(1, 2)])
    self.assertEqual(spans(road((0, 8, 30), (0, 13, 80), (1, 8, 5), untimed=(1,))), [])

  def test_the_longest_days_leave_out_the_trips(self):
    trips = road((0, 8, 30), (0, 15, 10), (1, 8, 15), (2, 8, 200), (3, 8, 25))
    self.assertEqual(find(trips), [(3, 3)])
    self.assertEqual(longest_days(trips, {3}), [(0, 1), (4, 4)])


class DetailTest(unittest.TestCase):
  def course(self, miles, *, feet=None, stops=(), peak=200, tow=0):
    count = int(miles / .5)
    return {'step': .5, 'startFeet': feet, 'points': [[30 * (index + 1), feet and feet + 10 * index, 190, 170, tow] for index in range(count)],
            'peaks': {'coolantF': [peak, miles / 2]}, 'up': [4.2, 3.0], 'down': [-5.1, 6.0], 'climb': [2.5, 3.6, 1.0], 'descent': [.6, -3.3, 2.0],
            'stops': [list(stop) for stop in stops]}

  def test_the_numbers_of_a_trip(self):
    waits = [(0, 0, 200), (20.0, 1500, 600), (60.0, 3500, 100)]
    trips = road((0, 8, 60), (0, 10, 90), (1, 9, 30), courses={0: self.course(60, stops=waits), 1: self.course(90, peak=211)})
    trips[1]['facts']['whole']['coolantMaxF'] = 211
    trips[0]['facts']['fill'] = {'gallons': 22.0, 'miles': 20.1, 'used': 1.0}
    trips[1]['facts']['gaugeEnd'], trips[2]['facts']['gaugeStart'] = 8.0, 29.0
    own = detail(trips, ZONE, **TOOLS)
    self.assertEqual([own[key] for key in ('miles', 'legs', 'gallons', 'mpg', 'cost', 'filled', 'missingMiles')], [180.0, 3, 12.0, 15.0, None, 43.0, 0.0])
    self.assertEqual(own['movingSeconds'], 180 * 60 - 3 * 60)
    self.assertEqual(own['standingSeconds'], round(25.5 * 3600 - own['movingSeconds']))
    first, second, third = own['rows']
    self.assertEqual([(stop['mile'], stop['seconds'], stop['filled'], stop['running']) for stop in first['stops']], [(20.0, 600, 22.0, True)])
    # An hour between two drives, and the wait in Park with the engine on before it.
    self.assertEqual((first['stop']['mile'], first['stop']['seconds'], first['stop']['time']), (60.0, 3700, '08:58'))
    self.assertEqual((second['stop']['filled'], third['stop']), (21.0, None))
    self.assertEqual(own['hottest']['coolant'], {'value': 211, 'mile': 105.0, 'from': 60.0, 'to': 150.0})
    self.assertEqual(own['hottest']['oil'], {'value': 205, 'mile': None, 'from': 0.0, 'to': 60.0})  # this drive doesn't say where
    self.assertEqual((own['road']['up'], own['road']['climb'], own['road']['descent'], own['road']['highFeet']), ([4.2, 3.0], [2.5, 3.6, 1.0], None, None))
    self.assertLessEqual(len(own['line']), 240)
    self.assertEqual((own['line'][-1][0], own['line'][0][2]), (150.0, 60))

  def test_drives_read_before_there_was_a_course(self):
    own = detail(road((0, 8, 60), (0, 10, 60)), ZONE, **TOOLS)
    self.assertEqual((own['miles'], own['line'], own['road']['up'], own['driver'], own['marks']), (120.0, [], None, None, []))
    self.assertEqual(own['rows'][0]['stop']['seconds'], 3600)

  def test_a_recording_that_began_anew_is_no_stop_and_moving_the_truck_is_no_leg(self):
    trips = road((0, 8, 60), (0, 9.02, 50), (0, 12, .1), (0, 13, 40))
    trips[1]['facts']['parkedMinutes'] = trips[0]['facts']['parkedMinutes']
    own = detail(trips, ZONE, **TOOLS)
    self.assertEqual([row['miles'] for row in own['rows']], [110.0, 40.0])
    self.assertEqual(own['rows'][0]['stop']['seconds'], round((13 - 9.02) * 3600 - 50 * 60))
    self.assertEqual(own['miles'], 150.1)

  def test_marks_and_who_drove(self):
    trips = road((0, 8, 120), courses={0: self.course(120)})
    trips[0]['marks'] = [{'monoNs': 1, 'atSeconds': 45.0}]
    trips[0]['report'] = json.dumps(report())
    own = detail(trips, ZONE, **TOOLS)
    self.assertEqual(own['marks'], [{'drive': name(1), 'mile': .8, 'time': '08:00'}])
    self.assertEqual(own['driver'], {'miles': 120.0, 'steering': 5, 'openpilot': 0, 'cruise': 4})

  def test_the_page(self):
    trips = road((0, 8, 200), (5, 8, 30), (9, 8, 30), (9, 9, 200))
    page = overview(trips, None, ZONE, **TOOLS)
    self.assertEqual([own['id'] for own in page['trips']], [name(3), name(1)])
    self.assertEqual(([own['id'] for own in page['days']], page['shown']['id']), ([name(2)], name(3)))
    self.assertEqual(overview(trips, name(2), ZONE, **TOOLS)['shown']['miles'], 30.0)
    with self.assertRaises(LookupError):
      overview(trips, name(4), ZONE, **TOOLS)
    self.assertIsNone(overview(road((0, 8, 5)), None, ZONE, **TOOLS)['shown'])
    many = road(*((number * 6, 8, 100) for number in range(MAX_TRIPS + 3)))
    self.assertEqual(len(overview(many, None, ZONE, **TOOLS)['trips']), MAX_TRIPS)

  def test_no_step_where_the_truck_stood(self):
    # Two drives of ten miles, flat. GPS says 4,000 feet at the end of the first and 4,140 at the start of the second.
    points = [[index + 1.0, 4000 + 140 * (index >= 10), 60] for index in range(20)]
    _level(points, {0: (4000, True), 10: (4140, True)})
    heights = [point[1] for point in points]
    self.assertLess(max(abs(after - before) for before, after in zip(heights, heights[1:], strict=False)), 28)
    self.assertTrue(4000 <= heights[0] < heights[-1] <= 4140)
    # After miles without a recording it is really somewhere else, and an unknown height is no zero.
    points = [[1.0, 4000, 60], [2.0, None, 60], [30.0, 6000, 60], [31.0, 6100, 60]]
    _level(points, {0: (4000, True), 2: (6000, False)})
    self.assertEqual([point[1] for point in points], [4000, None, 6000, 6100])
    _level([], {})

  def test_the_height_of_a_trip(self):
    first, second = self.course(60, feet=4000), self.course(60, feet=5300)
    own = detail(road((0, 8, 60), (0, 10, 60), courses={0: first, 1: second}), ZONE, **TOOLS)
    self.assertEqual(own['road']['lowFeet'], own['line'][0][1])
    heights = [point[1] for point in own['line']]
    self.assertLess(max(abs(after - before) for before, after in zip(heights, heights[1:], strict=False)), 40)
    self.assertAlmostEqual(own['road']['highFeet'], 5300 + 1190, delta=110)
    # With 30 miles nobody recorded in between, each drive keeps its own height.
    level = second | {'startFeet': 7000, 'points': [[point[0], 7000, *point[2:]] for point in second['points']]}
    apart = road((0, 8, 60), (0, 10, 60), courses={0: first, 1: level})
    for key in ('counterStart', 'counterEnd'):
      apart[1][key] += 300
    own = detail(apart, ZONE, **TOOLS)
    self.assertEqual((own['missingMiles'], own['road']['highFeet'], [point[1] for point in own['line'] if point[0] > 80][0]), (30.0, 7000, 7000))

  def test_a_damaged_course_is_none(self):
    good = self.course(10)
    self.assertEqual(parse_course(json.dumps({'course': good}))['points'], good['points'])
    for key, value in (('step', 0), ('step', None), ('points', None), ('points', [[1, 2]]), ('points', [['a', 1, 1, 1, 1]]), ('stops', [[1]]), ('peaks', [])):
      self.assertIsNone(parse_course(json.dumps({'course': good | {key: value}})), (key, value))
    self.assertIsNone(parse_course(json.dumps({'course': good | {'up': ['x', 1]}}))['up'])
    for nothing in (None, '', '{}', '{"course": 1}'):
      self.assertIsNone(parse_course(nothing))

  def test_the_pages_answer(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    history = types.SimpleNamespace(root=Path(folder.name), snapshot=lambda: {'routes': []})
    log = TripLog(lambda: FINGERPRINT, lambda: True, store=Path(folder.name) / 'trip-log.jsonl', history=history, clock=lambda: day(20))
    pages = TruckPages(log, Path(folder.name) / 'fuel-prices.jsonl', clock=lambda: day(20))
    self.assertIsNone(pages.page('longtrips')['longtrips'])
    log.store.append(trip(name(1), startTime=day(1), miles=150.0, counterStart=0, counterEnd=1500, gallons=10.0, truck=truck(whole=part(150.0))))
    log.kept += 1
    self.assertEqual([own['miles'] for own in pages.page('longtrips')['longtrips']['trips']], [150.0])
    self.assertEqual(pages.page('longtrips', trip=name(1))['longtrips']['shown']['cost'], None)
    pages.price({'price': 4.0, 'timezone': 'UTC'})
    self.assertEqual(pages.page('longtrips', trip=name(1))['longtrips']['shown']['cost'], 40.0)
    for options, error in (({'trip': name(2)}, LookupError), ({'timezone': 'Nowhere'}, ValueError)):
      with self.assertRaises(error):
        pages.page('longtrips', **options)
    with self.assertRaises(KeyError):
      pages.page('fuel', trip=name(1))


class CourseTest(unittest.TestCase):
  def drive(self, course, miles, *, percent=0.0, mph=60, tow=False, feet=None):
    step = .1
    for index in range(round(miles / mph * 3600 / step)):
      course.pose(math.asin(percent / 100 + TOO_STEEP))
      if feet is not None:
        course.height(feet(course.miles))
      course.fast(step, mph * step / 3600, 'D', tow)
      if index % 10 == 0:
        course.slow({'coolantF': 190, 'oilF': None, 'transmissionF': 160})

  def test_grades_and_climbs(self):
    course = Course()
    for miles, percent in ((2, 0), (3, 5), (.6, 1), (2, 6), (1, 0), (2, -4)):
      self.drive(course, miles, percent=percent)
    result = course.result()
    self.assertAlmostEqual(result['up'][0], 6, delta=.1)
    self.assertAlmostEqual(result['down'][0], -4, delta=.1)
    # A flat spot doesn't end the climb.
    self.assertAlmostEqual(result['climb'][0], 5.6, delta=.5)
    self.assertAlmostEqual(result['climb'][1], (15 + .6 + 12) / 5.6, delta=.4)
    self.assertAlmostEqual(result['climb'][2], 2, delta=.3)
    self.assertAlmostEqual(result['descent'][0], 2, delta=.3)
    self.assertIsNone(result['startFeet'])  # the pitch alone is no height
    self.assertTrue(all(point[1] is None for point in result['points']))

  def test_flat_and_without_a_pitch(self):
    course = Course()
    self.drive(course, 3, percent=1)
    self.assertEqual((course.result()['climb'], course.result()['descent']), (None, None))
    blind = Course()
    blind.fast(.1, 0.0, 'P', False)
    for _ in range(4000):
      blind.fast(.1, 60 * .1 / 3600, 'D', False)
    self.assertEqual((blind.result()['up'], blind.result()['down'], len(blind.result()['points'])), (None, None, 22))
    self.assertEqual(Course().result()['points'], [])

  def hill(self, wrong, miles=12):
    """Up at 4% for half of the way, then down. wrong: what GPS says at a mile, given the real height. None: no fix."""
    course = Course()
    real = lambda at: 4000 + (at if at < miles / 2 else miles - at) * .04 * FEET  # noqa: E731
    for _ in range(miles * 60):  # a second each, at 60 mph
      up = 4 if course.miles < miles / 2 else -4
      if (feet := wrong(course.miles, real(course.miles))) is not None:
        course.height(feet)
      for _step in range(10):
        course.pose(math.asin(up / 100 + TOO_STEEP + .002))  # and a little too much, as on every drive
        course.fast(.1, 1 / 600, 'D', False)
    heights = course.heights()
    errors = [abs(feet - real(min(miles, index * CELL_MILES))) for index, feet in enumerate(heights) if feet is not None]
    way = [0.0, *(cell[1] for cell in course.cells)]
    steps = [abs((heights[index + 1] - heights[index]) - (way[index + 1] - way[index])) / (CELL_MILES * FEET)
             for index in range(len(way) - 1) if None not in heights[index:index + 2]]
    return course.result(), errors, max(steps, default=0.0), heights

  def test_the_height_wanders_less_than_gps(self):
    result, errors, _, _ = self.hill(lambda at, real: real + 50 * math.sin(at * 9))
    self.assertLess(max(errors), 70)
    self.assertAlmostEqual(result['startFeet'], 4000, delta=60)
    self.assertAlmostEqual(max(point[1] for point in result['points']), 4000 + 6 * .04 * FEET, delta=90)

  def test_a_bad_gps_draws_no_cliff_and_changes_no_grade(self):
    expected, _, _, _ = self.hill(lambda at, real: None)
    self.assertIsNone(expected['startFeet'])
    for text, wrong, most in (
        ('a start that is wrong', lambda at, real: real + 1000 * (at < 1.5), 90),
        ('no fix at the start', lambda at, real: real if at > 4 else None, 90),
        ('a tunnel, and wrong after it', lambda at, real: None if 5 < at < 7 else real - 400 * (7 <= at < 7.5), 90),
        ('single moments', lambda at, real: real - 5000 * (round(at * 60) % 90 == 0), 90),
        ('wrong for miles', lambda at, real: real + 600 * (3 < at < 6.5), 90),
        ('jumps all the time', lambda at, real: real + 140 * (int(at) % 2), 200),
        ('slowly coming right', lambda at, real: real + 900 * math.exp(-at), 700)):
      with self.subTest(text):
        result, errors, steepest, heights = self.hill(wrong)
        self.assertLess(max(errors), most)
        self.assertLessEqual(steepest, GENTLE + 1e-6)
        self.assertNotIn(None, heights)
        self.assertEqual([result[key] for key in ('up', 'down', 'climb', 'descent')], [expected[key] for key in ('up', 'down', 'climb', 'descent')])

  def test_far_from_any_fix_the_height_is_unknown(self):
    result, _, _, heights = self.hill(lambda at, real: real if at < 3 else None)
    self.assertEqual([feet is not None for feet in (heights[0], heights[79], heights[82], heights[-1])], [True, True, False, False])
    self.assertIsNone(result['points'][-1][1])
    self.assertEqual(self.hill(lambda at, real: real if at < .3 else None)[0]['startFeet'], None)  # three cells prove nothing

  def test_gentle(self):
    self.assertEqual(gentle([0, 1, 2, 3], [5, 5, 5, 5], .1), [5, 5, 5, 5])
    steps = gentle([0, 10, 20, 30, 40], [0, 0, 100, 100, 100], 1)
    self.assertTrue(all(abs(after - before) <= 10 + 1e-9 for before, after in zip(steps, steps[1:], strict=False)), steps)
    self.assertEqual(gentle([], [], 1), [])

  def test_stops_in_park(self):
    course = Course()
    self.drive(course, 1)
    for seconds in (60, 300):  # one minute isn't a stop
      for _ in range(seconds):
        course.fast(1.0, 0.0, 'P', False)
      self.drive(course, 1)
    for _ in range(200):
      course.fast(1.0, 0.0, 'P', False)
    stops = course.result()['stops']
    self.assertEqual([(round(stop[0], 1), round(stop[2], -1)) for stop in stops], [(2.0, 300), (3.0, 200)])
    for _ in range(MAX_STOPS + 5):
      course.fast(130.0, 0.0, 'P', False)
      course.fast(130.0, 0.0, 'P', False)
      course.fast(.1, 0.0, 'D', False)
    self.assertLessEqual(len(course.result()['stops']), MAX_STOPS + 1)

  def test_where_it_was_hottest_and_a_very_long_drive_stays_small(self):
    course = Course()
    for index in range(9000):  # 900 miles
      course.fast(6.0, CELL_MILES, 'D', index < 6000)
      course.slow({'coolantF': 230 if index == 4000 else 200, 'oilF': 210, 'transmissionF': 180})
    result = course.result()
    self.assertAlmostEqual(result['peaks']['coolantF'][1], 400, delta=1)
    self.assertLessEqual(len(result['points']), POINTS)
    self.assertAlmostEqual(sum(point[4] for point in result['points']) / len(result['points']), 2 / 3, delta=.02)
    self.assertLess(len(json.dumps(result)), 6000)


class PlaceTest(unittest.TestCase):
  """Of the comma's GPS the height is read, and nothing that says where the truck is or where it heads."""

  @staticmethod
  def read(latitude, longitude, bearing, heading, altitude=1300.0):
    trip = TripSummary()
    for number, item in enumerate(drive([(120, {'mph': 60})])):
      if item.which() == 'carControl':
        item.carControl.orientationNED = [heading / 7, TOO_STEEP, heading]
      trip.take(item.which(), item.to_bytes())
      if number % 20 == 0:
        fix = event('gpsLocationExternal', 100 + number / 20)
        gps = fix.gpsLocationExternal
        gps.latitude, gps.longitude, gps.bearingDeg, gps.altitude = latitude, longitude, bearing, altitude
        gps.speed, gps.horizontalAccuracy, gps.verticalAccuracy, gps.hasFix, gps.vNED = 20.0, abs(bearing), 4.0, True, [heading, heading, 0.0]
        for _ in range(10):
          trip.take('gpsLocationExternal', fix.to_bytes())
    return json.dumps(trip.result(), sort_keys=True), pickle.dumps(trip)

  def test_another_place_gives_the_same_line_and_the_same_saved_state(self):
    here, there = self.read(1.25, 2.5, 10.0, .1), self.read(-55.75, 101.125, 275.0, 3.0)
    self.assertEqual(here, there)
    self.assertNotEqual(here[0], self.read(1.25, 2.5, 10.0, .1, altitude=1400.0)[0])
    self.assertEqual(json.loads(here[0])['truck']['course']['startFeet'], round(1300 * 3.28084))

  def test_nothing_else_of_the_message_is_touched(self):
    touched = set()

    class Watched:
      def __getattr__(self, field):
        touched.add(field)
        return {'hasFix': True, 'verticalAccuracy': 4.0, 'altitude': 1300.0}[field]

    trip = TripSummary()
    for item in drive([(5, {})]):
      trip.add(item.as_reader())
    trip.add(types.SimpleNamespace(which=lambda: 'gpsLocationExternal', logMonoTime=1, valid=True, gpsLocationExternal=Watched()))
    self.assertEqual(touched, {'hasFix', 'verticalAccuracy', 'altitude'})

  def test_no_program_around_the_trip_log_knows_a_place(self):
    folder = Path(__file__).resolve().parents[1]
    for file in ('trip_summary', 'truck_course', 'truck_facts', 'drive_report', 'drive_shares', 'trip_reader', 'trip_reader_start', 'log_follow', 'trip_log',
                 'trip_merge', 'long_trips', 'truck_pages'):
      names = {part for node in ast.walk(ast.parse((folder / f'{file}.py').read_text()))
               for part in (getattr(node, 'attr', None), getattr(node, 'id', None), getattr(node, 'arg', None),
                            node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) and '\n' not in node.value else None) if part}
      self.assertFalse([part for part in names for word in ('latitude', 'longitude', 'bearing', 'vned', 'horizontalaccuracy') if word in part.lower()], file)

  def test_a_height_without_a_good_fix_is_left_out(self):
    trip = TripSummary()
    for item in drive([(5, {})]):
      trip.add(item.as_reader())
    good = {'hasFix': True, 'verticalAccuracy': 4.0, 'altitude': 1300.0}
    for change in ({'hasFix': False}, {'verticalAccuracy': 0.0}, {'verticalAccuracy': 60.0}, {'altitude': 30_000.0}, {'altitude': math.nan},
                   {'verticalAccuracy': math.nan}):
      trip._height(types.SimpleNamespace(**good | change))
    self.assertEqual(trip.facts.course.open[1], 0)
    trip._height(types.SimpleNamespace(**good))
    self.assertEqual(trip.facts.course.open[1], 1)


if __name__ == '__main__':
  unittest.main()
