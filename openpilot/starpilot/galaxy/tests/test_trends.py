"""The page Trends: made-up years with known changes and known weather. Nothing here is a real drive."""

from datetime import date, timedelta
from functools import cache
import json
import math
from pathlib import Path
import random
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import trends
from openpilot.starpilot.galaxy.tests.test_truck_pages import line as drive, ready
from openpilot.starpilot.galaxy.trends import (ENTRIES, LINES, WANDERS, around, dots, in_order, overview, parse_rise, silent, slim, step_of, values, weather,
                                               week_scatter, windows)
from openpilot.starpilot.galaxy.truck_pages import COLD_COOLANT_F

START = date(2026, 10, 5)  # a Monday


def warm(day) -> float:
  return 50 - 25 * math.cos((day.timetuple().tm_yday - 20) / 365.25 * 2 * math.pi)


def made(days, change=lambda at: 0.0, per_degree=0.0, scatter=1.0, seed=1, every=2, level=100.0, outside=warm):
  """A value every other day. change: by how much it differs after so many days."""
  chance, points = random.Random(seed), []
  for number in range(0, days, every):
    day = START + timedelta(days=number)
    degrees = outside(day) + chance.gauss(0, 6)
    points.append((day, level + change(number) + per_degree * (degrees - trends.SAME_OUTSIDE_F) + chance.gauss(0, scatter), degrees, 100_000 + number * 20))
  return points


def line(points, name='cooler', until=None, work=()):
  """The page's own line of these values. until: the truck's last drive, if the last value isn't from it."""
  last = points[-1][0] if until is None else START + timedelta(days=until)
  driven = [START + timedelta(days=number) for number in range((last - START).days + 1)]
  return trends.line(name, points, 'month', list(work), driven, list(work))


def told(points, **options):
  found = line(points, **options)['compared']
  return found and found['verdict']


class CompareTest(unittest.TestCase):
  """The charge cooler's line: one point is the least it tells, and a week scatters by .9."""

  def test_nothing_changed(self):
    for days in (45, 90, 200, 365, 500, 1100):
      self.assertEqual({told(made(days, seed=seed)) for seed in range(30)}, {'same'}, days)

  def test_weather_is_no_change(self):
    """A value that only follows the weather, by more than any change that would be told: autumn against winter, and winter against summer."""
    for per_degree in (.15, -.15):
      for days in (45, 60, 90, 120, 180, 270, 365, 460, 800, 1100):
        self.assertEqual({told(made(days, per_degree=per_degree, seed=seed)) for seed in range(20)} - {None}, {'same'}, (per_degree, days))

  def test_weather_is_taken_out_and_not_added(self):
    """Two years with a value that is 7 points higher in summer: on the page every month is as if it were 45 F."""
    found = line(made(730, per_degree=.15, scatter=.5))
    self.assertAlmostEqual(found['perDegree'], .15, delta=.02)
    self.assertLess(max(abs(item[2] - 100) for item in found['dots']), 1.3)
    self.assertAlmostEqual(found['compared']['before'], 100, delta=.4)

  def test_colder_exactly_as_time_goes_by(self):
    """Then nobody can tell the two apart, and it isn't tried."""
    points = [(START + timedelta(days=number), 100 - number * .2, 70 - number * .5, None) for number in range(0, 80, 2)]
    self.assertEqual(weather(points), (0.0, math.inf))
    found = line(points)['compared']
    self.assertEqual((found['verdict'], found['takes'], found['shows'], found['weather']), ('same', None, None, True))

  def test_a_slow_change_next_to_the_weather(self):
    for days, total in ((365, 7), (500, 5), (1100, 4)):
      for sign, word in ((1, 'more'), (-1, 'less')):
        found = {told(made(days, lambda at, days=days, total=total, sign=sign: sign * total * at / days, .1, seed=seed)) for seed in range(15)}
        self.assertEqual(found, {word}, (days, sign))

  def test_a_fault_stays_told_for_years(self):
    """Also one that came in the first months: after a year or two it is there longer than it ever was not."""
    for begins, looks in ((60, (120, 200, 365, 730, 1100, 1800)), (150, (270, 365, 730, 1100, 1800)), (300, (450, 730, 1100, 1800))):
      for days in looks:
        self.assertEqual({told(made(days, lambda at, begins=begins: -6.0 * (at >= begins), .05, seed=seed)) for seed in range(6)}, {'less'}, (begins, days))

  def test_a_fault_that_was_repaired_is_told_no_more(self):
    for days in (700, 1100, 1800):
      self.assertEqual({told(made(days, lambda at: -6.0 * (60 <= at < 500), seed=seed)) for seed in range(6)}, {'same'}, days)

  def test_just_under_and_just_over_what_it_takes(self):
    """Three quiet years of each line, and how much a change has to be: the least worth a word, or what two such stretches differ by chance."""
    takes = {'oil': .8, 'coolant': 1.0, 'warmup': .005, 'economy': .51, 'turbo': .5, 'cooler': 1.0, 'rail': 40, 'filter': .03, 'line': 1.0, 'converter': 1.5,
             'battery': .1, 'shifting': .01}  # the two that wander have a test of their own
    for name, size in takes.items():
      quiet = lambda at, by, scatter=size / 1000, name=name: line(made(1095, lambda day: by * (day >= at), scatter=scatter, level=300), name)  # noqa: E731
      self.assertAlmostEqual(quiet(0, 0)['compared']['takes'], size, delta=size * .03, msg=name)
      self.assertEqual([quiet(900, by * size)['compared']['verdict'] for by in (.9, 1.1, -.9, -1.1)], ['same', 'more', 'same', 'less'], name)

  def test_a_line_that_scatters_more_takes_more(self):
    wild = lambda seed: line(made(1095, scatter=6.0, seed=seed))['compared']['takes']  # noqa: E731
    self.assertGreater(min(wild(seed) for seed in range(5)), 2.5)
    # what was told different already doesn't count as scatter
    self.assertLess(line(made(1095, lambda at: -9.0 * (at >= 600)))['compared']['takes'], 2.0)

  def test_what_would_show_is_told(self):
    """The size that the page names, in all of the last drives: told, up and down. And begun on the next day, in other drives, a good while later:
    nearly always."""
    missed = 0
    for days, later in ((48, 90), (200, 300), (420, 150), (1100, 150)):
      for seed in range(8):
        points = made(days + later, per_degree=.03, seed=seed)
        now = [point for point in points if (point[0] - START).days <= days]
        found = line(now)['compared']
        self.assertGreaterEqual(found['shows'], found['takes'] * 1.49)
        since = date.fromisoformat(found['last']['from'])
        for by, word in ((found['shows'] + .01, 'more'), (-found['shows'] - .01, 'less')):
          self.assertEqual(told([(day, value + by * (day >= since), *more) for day, value, *more in now]), word, (days, seed))
          missed += told([(day, value + by * (day > now[-1][0]), *more) for day, value, *more in points]) != word
    self.assertLessEqual(missed, 2)  # of 64

  def test_how_much_would_show_gets_less_with_time(self):
    shows = [line(made(days))['compared']['shows'] for days in (48, 120, 500)]
    self.assertGreater(shows[0], shows[1])
    self.assertGreater(shows[1], shows[2])

  def test_how_much_the_weeks_of_each_line_can_differ_by_chance(self):
    """Two against two weeks. For shift time that is more than the least change worth a word."""
    points = [(START + timedelta(days=number), .5, None, None) for number in range(13)]
    for name, takes in (('shifting', .0198), ('wheels', 1.65), ('shaft', 52.8), ('cooler', 2.97)):
      least, week, _ = LINES[name]
      self.assertAlmostEqual(trends.differ(points, points, least, week, 0.0)['takes'], takes, places=4, msg=name)

  def test_too_little_says_nothing(self):
    for points, until in (([], 10), (made(20), None), ([(START, 100.0, 50.0, None)] * 40, None), (made(400, every=50), None)):
      found = line(points, until=until)
      self.assertEqual((found['state'], found['compared']), ('early', None))

  def test_which_days_are_compared(self):
    for days, first, last in ((60, 20, 40), (400, 133, 309), (1100, 365, 1009), (3000, 365, 2909)):
      self.assertEqual(windows(START, START + timedelta(days=days)), (START + timedelta(days=first), START + timedelta(days=last)))

  def test_how_a_week_scatters(self):
    """Not more because of a slow change or a step."""
    still = week_scatter(made(700))
    self.assertAlmostEqual(still, .7, delta=.25)
    self.assertAlmostEqual(week_scatter(made(700, lambda at: at / 50)), still, delta=.1)
    self.assertAlmostEqual(week_scatter(made(700, lambda at: 20 * (at > 350))), still, delta=.1)
    self.assertEqual(week_scatter(made(30)), 0.0)  # too few weeks: then what the first seven weeks of this truck said counts

  def test_how_certain_the_weather_is(self):
    self.assertEqual(weather(made(40, per_degree=.02, scatter=2.0))[0], 0.0)
    slope, error = weather(made(500, lambda at: at / 200, per_degree=.1))
    self.assertAlmostEqual(slope, .1, delta=.02)
    self.assertLess(error, .06)
    self.assertEqual(weather(made(40, per_degree=.1, outside=lambda day: 50)[:8]), (0.0, math.inf))
    # It never finds weather where there is none, and the truth is always within what it leaves open.
    self.assertEqual({weather(made(days, seed=seed))[0] for days in (60, 200, 500) for seed in range(150)}, {0.0})
    for true in (.03, .1):
      for seed in range(60):
        slope, error = weather(made(300, per_degree=true, seed=seed))
        self.assertLessEqual(abs(slope - true), error, (true, seed))
        self.assertGreater(error, .01)

  def test_neither_wear_nor_a_fault_is_taken_for_weather(self):
    """A step in spring, and a year of wear while it got warmer."""
    for change in (lambda at: 8.0 * (at >= 190), lambda at: 8.0 * at / 300):
      self.assertEqual({weather(made(300, change, seed=seed))[0] for seed in range(30)}, {0.0})


class SilentTest(unittest.TestCase):
  def test_without_new_values_nothing_is_said_about_today(self):
    points = made(300)
    for until in (320, 345, 700, 1500):
      found = line(points, until=until)
      self.assertEqual((found['state'], found['compared'], found['newest']), ('silent', None, (START + timedelta(days=298)).isoformat()), until)
    self.assertEqual(line(points, until=310)['state'], 'compared')
    self.assertEqual(line([*points, *[(START + timedelta(days=700 + day), 100.0, 50.0, None) for day in (0, 1)]])['state'], 'few')  # it came back

  def test_the_last_drives_are_those_before_the_trucks_last_one(self):
    now = START + timedelta(days=330)
    first, last = trends.sides(made(300), now, 1.0, .9, 0.0)
    self.assertEqual((first[-1][0], last[0][0]), (START + timedelta(days=110), now - timedelta(days=90)))

  def test_a_value_that_is_always_rare_is_not_missed(self):
    rare = made(600, every=15)
    self.assertEqual([line(rare, until=until)['state'] for until in (611, 630, 670)], ['compared', 'silent', 'silent'])
    # However long it was away before: without one in the last three months nothing is compared.
    holes = [point for point in made(500) if not 100 < (point[0] - START).days < 400]
    self.assertEqual([line(holes, until=until)['state'] for until in (560, 620)], ['compared', 'silent'])
    driven = [START + timedelta(days=number) for number in range(630)]
    self.assertEqual([silent(rare, driven[:count], START) for count in (610, 616, 617, 630)], [False, False, True, True])


class AnewTest(unittest.TestCase):
  def entry(self, day, name='charge COOLER'):
    return [{'day': START + timedelta(days=day), 'name': name, 'miles': 120_000.0}]

  def test_an_entry_with_the_name_of_the_line(self):
    """A new part, five points better: only compared with itself, and when it gets worse that is told."""
    points = made(1000, lambda at: 5.0 * (at >= 600) - 4.0 * (at >= 850))
    self.assertEqual(told(points), 'same')
    found = line(points, work=self.entry(600))
    self.assertEqual((found['compared']['verdict'], found['anew']),
                     ('less', {'day': (START + timedelta(days=600)).isoformat(), 'name': 'charge COOLER', 'miles': 120_000.0}))
    self.assertGreater(found['compared']['first']['from'], found['anew']['day'])
    self.assertAlmostEqual(found['compared']['before'], 105, delta=.6)
    self.assertEqual(len(found['dots']), 33)  # what was before it stays on the page
    self.assertEqual(line(made(620), work=self.entry(600))['state'], 'early')
    self.assertEqual(line(points, work=[*self.entry(600), *self.entry(200)])['anew']['day'], found['anew']['day'])  # the newest one

  def test_an_entry_from_after_the_last_drive(self):
    """Written down in the garage: no drive since, so nothing is missed yet."""
    points = made(300)  # a value every other day, the last one on day 298, a drive every day
    for day, until in ((299, 299), (305, 299), (299, 300), (299, 310), (298, 310), (150, 298)):
      found = line(points, until=until, work=self.entry(day))
      self.assertEqual((found['state'] == 'silent', found['anew'] is not None), (False, True), (day, until))
    for day, until in ((299, 320), (299, 700), (250, 320)):  # but a value that really doesn't come any more is told
      self.assertEqual(line(points, until=until, work=self.entry(day))['state'], 'silent', (day, until))
    often = [line(points, until=until, work=self.entry(299))['state'] for until in range(299, 330)]
    self.assertEqual(often.index('silent'), 21)  # more than twenty drives without one since the entry
    rare = made(600, every=15)  # twice as long as ever before
    self.assertEqual([line(rare, until=until, work=self.entry(590))['state'] for until in (615, 620, 621, 700)], ['early', 'early', 'silent', 'silent'])

  def test_other_work_starts_nothing(self):
    points = made(500)
    for work in (self.entry(200, 'Engine oil and filter'), self.entry(200, 'Cooler'), self.entry(-50)):
      self.assertIsNone(line(points, work=work)['anew'])

  def test_the_page_names_the_entries(self):
    source = Path(trends.__file__).with_name('web').joinpath('js/trends.js').read_text()
    for name, entries in ENTRIES.items():
      self.assertRegex(source, rf'\n  {name}: {{ name: "[^"]+", entry: "{entries[0]}"', name)


  def test_an_entry_as_people_write_it(self):
    """What was done begins the line anew, whatever else stands there. Not what was only looked at, and nothing for the other lines."""
    lines = {
      'wheels': ('Tires balanced', 'New tires', '4 new tires', 'Tires replaced', 'Wheel shake', 'Tire balance', 'Wheels balanced', 'Rebalanced front left',
                 'Tires rotated and balanced', 'Balancing', 'Tires and driveshaft balanced'),
      'shaft': ('Driveshaft', 'U-joints', 'Driveshaft shake', 'U-joint', 'U joint, rear', 'Ujoints replaced', 'Drive shaft balanced', 'New universal joint',
                'U-joints greased, rear one replaced'),
      'shifting': ('Transmission', 'Shift time', 'Transmission fluid and filters', 'Transmission service', 'Trans fluid', 'Replaced transmission',
                   'New filters for the transmission', 'Transmission rebuilt')}
    for name, entries in lines.items():
      for entry in entries:
        others = {other for other in WANDERS | {'shifting': 0} if trends.begun_anew(other, self.entry(1, entry.upper()))}
        self.assertEqual(others, {'wheels', 'shaft'} if entry == 'Tires and driveshaft balanced' else {name}, entry)
    for entry in ('Tires rotated', 'Rotation', 'U-joints greased', 'Lubed the driveshaft', 'Driveshaft checked', 'Transmission fluid checked', 'Brake fluid',
                  'Transfer case fluid', 'Harmonic balancer', 'Tire pressure', 'New tire sensors', 'Transmission temperature', 'Joint', 'Shafts', ''):
      for name in ('wheels', 'shaft', 'shifting'):
        self.assertIsNone(trends.begun_anew(name, self.entry(1, entry)), (entry, name))

  def test_a_rotation_is_named_and_begins_nothing(self):
    work = [*self.entry(20, 'Tires rotated'), *self.entry(40, 'Rotated and balanced the tires'), *self.entry(60, 'New rotors')]
    answer = page(*[truck(number) for number in range(90)], work=work[:1])
    self.assertEqual((answer['rotated'], {line['id'] for line in answer['lines'] if line['anew']}), ((START + timedelta(days=20)).isoformat(), set()))
    answer = page(*[truck(number) for number in range(90)], work=work)
    self.assertEqual((answer['rotated'], {line['id'] for line in answer['lines'] if line['anew']}), ((START + timedelta(days=40)).isoformat(), {'wheels'}))
    self.assertIsNone(page(*[truck(number) for number in range(90)], work=work[2:])['rotated'])


def wandering(days, kept, offset, seed, scatter=.1, level=3.6):
  """Seven values a week around an offset that fades slowly: so much of it is left a week later."""
  chance, points, own = random.Random(seed), [], 0.0
  for number in range(days):
    if number % 7 == 0:
      own = kept * own + offset * math.sqrt(1 - kept * kept) * chance.gauss(0, 1) if number else offset * chance.gauss(0, 1)
    points.append((START + timedelta(days=number), level * math.exp(own + chance.gauss(0, scatter)), None, None))
  return points


class WandersTest(unittest.TestCase):
  """The two shakes: nothing is told that can be their own wandering."""

  def jump(self, by, days=700, scatter=0.0, name='wheels', level=3.6):
    return line(made(days, lambda at: level * by * (at >= 500), scatter=scatter, level=level), name=name)['compared']

  def test_a_third_more_is_needed_and_less_is_no_wear(self):
    for name, level in (('wheels', 36.0), ('shaft', 1400.0)):  # so large that only the share counts
      self.assertEqual([self.jump(by, name=name, level=level)['verdict'] for by in (.33, .37, -.37, -.9)], ['same', 'more', 'same', 'same'], name)
    self.assertEqual(set(WANDERS), {'wheels', 'shaft'})

  def test_nothing_before_it_is_known_how_far_it_wanders(self):
    jumped = made(300, lambda at: 3.6 * (at >= 150), scatter=.1, level=3.6)
    found = line([point for point in jumped if (point[0] - START).days < 273], name='wheels', until=272)
    self.assertEqual((found['state'], found['compared'], found['known']), ('early', None, (START + timedelta(days=273)).isoformat()))
    found = line(jumped, name='wheels', until=299)
    self.assertEqual((found['state'], found['compared']['verdict'], found['known']), ('compared', 'more', None))
    self.assertIsNone(line(jumped[:100])['known'])  # the other lines wait for nothing
    # An entry in the Service log doesn't make it wait again.
    work = [{'day': START + timedelta(days=150), 'name': 'Tires balanced', 'miles': None}]
    self.assertEqual(line(jumped, name='wheels', until=299, work=work)['state'], 'compared')

  def test_what_would_show_is_told(self):
    for seed in range(20):
      points = made(700, scatter=.5, level=3.6, seed=seed) if seed < 6 else wandering(360 + 40 * (seed % 5), .9, .12, seed)
      found = line(points, name='wheels')['compared']
      since, shows = found['last']['from'], found['shows']
      raised = [(day, value + shows * (day.isoformat() >= since), *more) for day, value, *more in points]
      self.assertEqual(told(raised, name='wheels'), 'more', seed)
      self.assertGreater(shows, .35 * found['before'])

  def test_how_far_it_wanders_is_measured(self):
    """Of weeks that know nothing of each other the longer stretches say the same as the weeks. Of slow ones they say more, and one step changes nothing."""
    alone, slow = ([trends.stretch_scatter(own) / week_scatter(own) for own in (wandering(1000, kept, .15, seed) for seed in range(20))] for kept in (0.0, .9))
    self.assertLess(sorted(alone)[10], 1.5)
    self.assertGreater(sorted(slow)[10], 3)
    points = wandering(1000, 0.0, .15, 1)
    stepped = [(day, value * (1.6 if (day - START).days >= 500 else 1), *more) for day, value, *more in points]
    self.assertLess(trends.stretch_scatter(stepped) / trends.stretch_scatter(points), 1.7)
    self.assertEqual([trends.stretch_scatter(wandering(days, .9, .15, 1)) > 0 for days in (0, 130, 180)], [False, False, True])

  def test_what_was_repaired_is_no_wandering(self):
    """Sixty percent more for twelve weeks, then balanced: how much would show after that is as if it never had been."""
    day = START + timedelta(days=400)
    found = []
    for by in (0.0, .6):
      points = [(at, value * (1 + by * (316 <= (at - START).days < 400)), *more) for at, value, *more in wandering(560, 0.0, .05, 3)]
      found.append(line(points, name='wheels', work=[{'day': day, 'name': 'Tires balanced', 'miles': None}])['compared'])
    self.assertEqual([item['verdict'] for item in found], ['same', 'same'])
    self.assertAlmostEqual(found[1]['takes'] / found[0]['takes'], 1, delta=.1)
    self.assertAlmostEqual(found[1]['shows'] / found[0]['shows'], 1, delta=.1)

  def test_a_slow_wander_is_rarely_told(self):
    told_ = sum(line(wandering(1000, .9, .25, seed), name='wheels')['compared']['verdict'] != 'same' for seed in range(60))
    with mock.patch.object(trends, 'stretch_scatter', return_value=0.0):
      without = sum(line(wandering(1000, .9, .25, seed), name='wheels')['compared']['verdict'] != 'same' for seed in range(60))
    self.assertLessEqual(told_, 3)
    self.assertGreater(without, 2 * told_)

  def test_before_and_after_a_repair_both_ways_are_told(self):
    for by, clear in ((-.22, False), (-.3, True), (.22, False), (.3, True)):
      points = made(400, lambda at, by=by: 36.0 * by * (at >= 300), scatter=0.0, level=36.0)
      work = [{'day': START + timedelta(days=300), 'name': 'Tires rotated', 'miles': None}]
      self.assertEqual(line(points, name='wheels', work=work)['around'][0], [36.0, round(36 * (1 + by), 3), clear])


class DotsTest(unittest.TestCase):
  def test_week_month_quarter(self):
    days = lambda count: [START, START + timedelta(days=count)]  # noqa: E731
    self.assertEqual([step_of(days(count)) for count in (0, 48, 112, 113, 1095, 1500)], ['week', 'week', 'week', 'month', 'month', 'quarter'])
    points = made(70, level=100.0, scatter=0.0, every=1)
    weeks = dots(points, 'week', 1)
    self.assertEqual((len(weeks), weeks[0]), (10, ['2026-10-08', 100_060, 100.0, 7]))
    self.assertEqual([item[3] for item in dots(points, 'month', 1)], [27, 30, 13])
    self.assertEqual([item[3] for item in dots(points, 'quarter', 1)], [70])

  def test_one_odd_drive_moves_nothing(self):
    points = made(70, scatter=0.0, every=1)
    points[10] = (points[10][0], 900.0, *points[10][2:])
    self.assertEqual({item[2] for item in dots(points, 'week', 1)}, {100.0})


class AroundTest(unittest.TestCase):
  def test_before_and_after_some_work(self):
    points = made(400, lambda at: 5.0 * (at >= 200), scatter=.5)
    before, after, clear = around(points, START + timedelta(days=200), .5, .6, 0.0)
    self.assertAlmostEqual(before, 100, delta=.5)
    self.assertAlmostEqual(after, 105, delta=.5)
    self.assertIs(clear, True)
    self.assertIs(around(points, START + timedelta(days=100), .5, .6, 0.0)[2], False)

  def test_the_day_itself_counts_as_after(self):
    points = [(START + timedelta(days=number), value, 45.0, None) for number, value in enumerate([0.0, 0, 0, 0, 0, 0, 9, 9, 9, 9, 9, 9, *[9] * 12])]
    self.assertEqual(around(points, START + timedelta(days=12), .5, .1, 0.0)[:2], [4.5, 9])
    self.assertEqual(around(points, START + timedelta(days=11), .5, .1, 0.0)[:2], [0, 9])

  def test_neither_chance_nor_the_weather_is_the_repair(self):
    points = [(START + timedelta(days=number), 1.0 * (number >= 30), 60.0 - 20 * (number >= 30), None) for number in range(60)]
    clear = lambda week, unsure: around(points, START + timedelta(days=30), .5, week, unsure)[2]  # noqa: E731
    self.assertEqual([clear(.1, 0.0), clear(1.0, 0.0), clear(.1, .1), clear(.1, .01), clear(.1, math.inf)], [True, False, False, True, False])

  def test_not_without_drives_on_both_sides(self):
    points = made(100)
    for day in (0, 4, 96, 100):
      self.assertIsNone(around(points, START + timedelta(days=day), .5, .6, 0.0), day)
    self.assertIsNone(around([], START, .5, .6, 0.0))


def ends_at(feet) -> dict:
  return {'step': .3, 'startFeet': 4000, 'points': [[600, feet, 190, 160, 0]], 'peaks': {}, 'stops': [], **dict.fromkeys(('up', 'down', 'climb', 'descent'))}


def truck(number, **changes):
  """One drive a day, each with everything a line needs."""
  facts = {'oilCruise': 87.0, 'oilF': 190.0, 'coolantF': 191.0, 'parkedMinutes': 1440, 'batteryStartV': 11.5, 'outsideStartF': 45, 'whole': {'outsideF': 45.0},
           'steady': [[0, 0]] * 4 + [[4.0, .2], [4.0, .2]], 'cleaningSeconds': 0, 'filterStart': 0, 'filterEnd': 0,
           'course': ends_at(4000),
           'engine': {'seconds': 900, 'systems': {'turbo': [94.8, 90], 'cooler': [89.0, 90], 'rail': [370, 90], 'filter': [.56, 90], 'line': [158.0, 90],
                                                  'converter': [5.0, 90]}},
           'shakes': {'stretches': 30, 'mph': 76.0, 'wheels': [3.6, 40.0], 'shaft': [140.0, 12.0]},
           'shifts': {'shifts': 20, 'wait': 102.0, 'pairs': [], 'ups': 25, 'raced': 0}} | changes
  return drive(number, changes=facts)


def page(*lines, work=()):
  return overview([slim(trip) for trip in ready(*lines)], list(work), COLD_COOLANT_F)


@cache
def years() -> dict:
  chance, lines = random.Random(7), []
  for number in range(0, 1095, 3):
    outside = warm(START + timedelta(days=number)) + chance.gauss(0, 6)
    near = lambda value, scatter: value + chance.gauss(0, scatter)  # noqa: E731
    systems = {'turbo': near(94.8 + .03 * (outside - 45), .2), 'cooler': near(89.0, .8), 'filter': near(.56, .02), 'line': near(158.0, .2),
               'converter': near(5.0, .2)}
    if number < 700:
      systems['rail'] = near(370, 30)
    lines.append(truck(number, oilCruise=near(87.0 - 2.0 * (number >= 200), .1), coolantF=near(191.0 + .09 * (outside - 45), .5), whole={'outsideF': outside},
                       batteryStartV=near(11.5 + .4 * (number >= 501), .03), outsideStartF=outside, cold=[300, 2.0, near(.3, .002)], hot=[900, 8.0, .4],
                       engine={'seconds': 900, 'systems': {name: [value, 90] for name, value in systems.items()}},
                       shakes={'stretches': 20, 'wheels': [near(3.6 * (1.6 if number >= 800 else 1), .5), 40.0], 'shaft': [near(140, 20), 12.0]},
                       shifts={'shifts': 20, 'wait': near(100, 2.5), 'ups': 25, 'raced': 0}))
  return page(*lines, work=[{'day': START + timedelta(days=501), 'name': 'battery', 'miles': None}])


class PageTest(unittest.TestCase):
  def value(self, name, **changes):
    own = changes.pop('drive', {})
    found = values([slim(trip) for trip in ready(truck(1, **changes) | own)], COLD_COOLANT_F)[name]
    return round(found[0][1], 3) if found else None

  def test_by_hand(self):
    self.assertEqual({name: self.value(name) for name in LINES if name not in ('warmup', 'cleanings')},
                     {'oil': 87.0, 'coolant': 191.0, 'economy': 20.0, 'turbo': 94.8, 'cooler': 89.0, 'rail': 370, 'filter': .56, 'line': 158.0,
                      'converter': 5.0, 'battery': 11.5, 'shifting': .51, 'wheels': 3.6, 'shaft': 140.0})
    self.assertEqual(self.value('oil', oilF=200.0), 87.22)  # thinner when hot
    self.assertEqual([self.value('oil', steady=[[0, 0]] * 4 + [[slow, .2], [fast, .2]]) for slow, fast in ((4.0, 0.0), (1.0, 3.0))], [87.4, 86.8])  # by the rpm
    self.assertEqual(self.value('coolant', whole={'outsideF': 65.0}), 189.2)
    self.assertEqual(self.value('battery', parkedMinutes=2880), 11.708)  # two days: it had fallen further by itself
    # 400 feet up in ten miles: 40 feet a mile, 17% more fuel than on a level road
    self.assertEqual(self.value('economy', course=ends_at(4400)), 23.44)
    self.assertEqual(self.value('economy', steady=[[0, 0]] * 3 + [[9.0, .1], [4.0, .2], [4.0, .2]]), 20.0)  # only 65 to 85 mph
    usual, faster = (self.value('warmup', cold=[300, 2.0, .3], hot=[900, 8.0, .4], drive={'seconds': seconds}) for seconds in (900.0, 720.0))  # 40 and 50 mph
    self.assertAlmostEqual(usual - faster, .005, places=3)

  def test_how_much_higher_it_ended(self):
    self.assertEqual(parse_rise(ends_at(4400)), 400)
    for wrong in (None, [], {}, ends_at(None), ends_at('4400'), ends_at(True), ends_at(1e9), ends_at(4400) | {'startFeet': None},
                  ends_at(4400) | {'points': []}, ends_at(4400) | {'points': {'a': 1}}, ends_at(4400) | {'points': [7]}, ends_at(4400) | {'points': [[1]]}):
      self.assertIsNone(parse_rise(wrong), wrong)

  def test_only_what_is_alike_counts(self):
    for name, changes in (('economy', {'cleaningSeconds': 30}), ('economy', {'steady': [[0, 0]] * 4 + [[1.0, .05], [1.0, .05]]}), ('economy', {'course': None}),
                          ('economy', {'steady': None}), ('battery', {'parkedMinutes': 300}), ('battery', {'parkedMinutes': 4080}),
                          ('battery', {'parkedMinutes': None}), ('battery', {'batteryStartV': 12.7}), ('filter', {'filterEnd': 1}),
                          ('filter', {'cleaningSeconds': 200}), ('oil', {'oilF': None}), ('coolant', {'whole': {'outsideF': None}}),
                          ('turbo', {'engine': {'seconds': 0}}), ('turbo', {'engine': None}), ('oil', {'oilCruise': None}),
                          ('oil', {'steady': None}), ('oil', {'steady': [[0, 0]] * 4 + [[.5, .05], [.4, .05]]}), ('coolant', {'drive': {'towMiles': 3.0}}),
                          ('warmup', {'drive': {'seconds': None}}), ('wheels', {'shakes': None}), ('shaft', {'shakes': None}), ('shifting', {'shifts': None}),
                          ('wheels', {'shakes': {'stretches': 7, 'wheels': [3.6, 40.0], 'shaft': [140.0, 12.0]}}),
                          ('shifting', {'shifts': {'shifts': 7, 'wait': 102.0, 'ups': 25, 'raced': 0}})):
      self.assertIsNone(self.value(name, **changes), (name, changes))

  def test_how_warm_it_was(self):
    """On the road, but for the battery where the truck stood."""
    found = values([slim(trip) for trip in ready(truck(1, whole={'outsideF': 60.0}, outsideStartF=30))], COLD_COOLANT_F)
    self.assertEqual((found['battery'][0][2], found['turbo'][0][2]), (30, 60.0))

  def test_racing(self):
    """Counted over all drives, also those with too few shifts for a time."""
    shifts = lambda raced, ups, count=20: {'shifts': {'shifts': count, 'wait': 100.0, 'pairs': [], 'ups': ups, 'raced': raced}}  # noqa: E731
    quiet = page(*[truck(number) for number in range(30)], truck(30, shifts=None))
    self.assertEqual(quiet['racing'], {'times': 0, 'shifts': 750, 'newest': None})
    some = page(*[truck(number, **shifts(2 if number in (3, 20) else 0, 10, count=2)) for number in range(30)])
    self.assertEqual(some['racing'], {'times': 4, 'shifts': 300, 'newest': (START + timedelta(days=20)).isoformat()})
    wrongs = None, {}, {'raced': 3, 'ups': 2}, {'raced': -1, 'ups': 2}, {'raced': True, 'ups': 2}, {'raced': 1.5, 'ups': 2}, {'raced': 0}
    self.assertIsNone(page(*[truck(number, shifts=wrong) for number, wrong in enumerate(wrongs)])['racing'])

  def test_between_two_cleanings(self):
    """A cleaning of two drives, then ten drives of ten miles without one, then the next."""
    cleaning = {'cleaningSeconds': 900, 'cleaningMiles': 10.0, 'cleaningFrom': 0.0, 'cleaningUntil': 10.0}
    lines = [truck(number, **(cleaning if number in (3, 4, 15, 16) else {})) for number in range(20)]
    found = values([slim(trip) for trip in ready(*lines)], COLD_COOLANT_F)['cleanings']
    self.assertEqual([round(item[1]) for item in found], [100])

  def test_the_page(self):
    work = [{'day': START + timedelta(days=days), 'name': name, 'miles': None} for days, name in ((-400, 'Long ago'), (100, 'Oil'), (900, 'Not yet'))]
    answer = page(*[truck(number) for number in range(200)], work=work)
    self.assertEqual([line['id'] for line in answer['lines']], list(LINES))
    self.assertEqual([item['name'] for item in answer['work']], ['Oil'])
    self.assertEqual({len(line['around']) for line in answer['lines']}, {1})
    self.assertEqual(answer['step'], 'month')
    self.assertEqual({line['compared']['verdict'] for line in answer['lines'] if line['compared']}, {'same'})
    json.dumps(answer, allow_nan=False)
    self.assertIsNone(page())

  def test_it_begins_where_drives_follow_each_other(self):
    """One drive weeks before all others would stretch the page over months without any."""
    answer = page(truck(0), truck(40), *[truck(number) for number in range(90, 140)])
    self.assertEqual((answer['from'], answer['step'], answer['drives']), ((START + timedelta(days=90)).isoformat(), 'week', 50))
    self.assertEqual(page(truck(0), truck(40))['from'], START.isoformat())  # nothing better yet
    self.assertEqual(page(*[truck(number) for number in range(50)], *[truck(number) for number in range(200, 240)])['from'], START.isoformat())

  def test_a_drive_with_a_wrong_clock_is_left_out(self):
    """Its day doesn't fit to the miles. Else the page would go on until the year of that clock, and no line had enough drives there, for good."""
    lines = [truck(number) for number in range(100)]
    right = page(*lines)
    for number, days in ((50, 1800), (50, -700), (50, -20_000), (99, -300)):
      wrong = [*lines[:number], lines[number] | {'startTime': lines[number]['startTime'] + days * 86400}, *lines[number + 1:]]
      found = page(*wrong)
      self.assertEqual((found['from'], found['drives'], {line['state'] for line in found['lines'] if line['id'] not in ('cleanings', *WANDERS)}),
                       (right['from'], 99, {'compared'}), (number, days))
    week = [item | {'startTime': item['startTime'] - 900 * 86400} if 40 <= number < 52 else item for number, item in enumerate(lines)]
    self.assertEqual((page(*week)['from'], page(*week)['drives']), (right['from'], 88))

  def test_the_newest_drive_can_be_years_ahead(self):
    trips = [slim(trip) for trip in ready(*[truck(number) for number in range(40)], truck(40) | {'startTime': truck(1800)['startTime']})]
    today = START + timedelta(days=41)
    self.assertEqual((len(in_order(trips)), len(in_order(trips, today)), len(in_order(trips[:-1], today))), (41, 40, 40))
    self.assertEqual(len(in_order(trips, START - timedelta(days=300))), 41)  # then it is the clock of now that is wrong
    unknown = [trip | {'counterStart': None} for trip in trips]
    self.assertEqual(len(in_order(unknown)), 41)
    self.assertEqual(len(in_order([trips[0] | {'counterStart': None, 'when': 0.0}, *trips[1:-2], trips[-2] | {'counterStart': None}])), 39)

  def test_a_truck_without_the_gauge(self):
    answer = page(*[truck(number, engine={'seconds': 0}) for number in range(60)])
    own = {line['id']: line['drives'] for line in answer['lines']}
    self.assertEqual({name for name, drives in own.items() if not drives}, {'turbo', 'cooler', 'rail', 'filter', 'line', 'converter', 'cleanings'})
    self.assertEqual({line['usual'] for line in answer['lines'] if not line['drives']}, {None})

  def test_years_through_the_whole_page(self):
    """Three years, a drive every third day, by the weather of each day. What was put in comes out, and only that."""
    answer = years()
    own = {line['id']: line for line in answer['lines']}
    self.assertEqual({name: line['compared'] and line['compared']['verdict'] for name, line in own.items()},
                     {'oil': 'less', 'coolant': 'same', 'warmup': 'same', 'economy': 'same', 'turbo': 'same', 'cooler': 'same', 'rail': None, 'filter': 'same',
                      'cleanings': None, 'line': 'same', 'converter': 'same', 'battery': 'same', 'shifting': 'same', 'wheels': 'more', 'shaft': 'same'})
    self.assertEqual((own['rail']['state'], own['rail']['newest']), ('silent', (START + timedelta(days=699)).isoformat()))
    self.assertEqual(own['battery']['anew'], {'day': (START + timedelta(days=501)).isoformat(), 'name': 'battery', 'miles': None})
    self.assertAlmostEqual(own['turbo']['perDegree'], .03, delta=.005)
    self.assertLess(max(abs(item[2] - 94.8) for item in own['turbo']['dots']), .3)
    self.assertEqual([line['around'][0][2] for line in answer['lines'] if line['around'][0]], [False] * 11 + [True] + [False] * 2)
    low, high = own['converter']['usual']  # of a month with 2.6 times its chance
    self.assertAlmostEqual(high - low, 2 * 2.6 * .3 / 2, delta=.02)

  def test_how_wide_the_band_is(self):
    points = made(100, scatter=0.0)
    for step, drives in (('week', 1), ('month', 4), ('quarter', 13)):
      low, high = trends.usual(points, None, 1.0, step)
      self.assertAlmostEqual(high - low, 5.2 / math.sqrt(drives))

  def test_it_only_looks(self):
    """Nothing here can send a message, and no position is read."""
    for module in ('trends', 'tow_engine'):
      source = Path(trends.__file__).with_name(f'{module}.py').read_text()
      for word in ('sendcan', 'PubMaster', 'new_message', 'latitude', 'longitude', 'gps', 'socket', 'subprocess'):
        self.assertNotIn(word, source, module)


if __name__ == '__main__':
  unittest.main()
