"""Hills: made-up roads with known answers, from the messages to the page."""

import ast
import json
import math
import os
from pathlib import Path
import pickle
import random
import shutil
import subprocess
import tempfile
import types
import unittest
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy import hills, truck_hills
from openpilot.starpilot.galaxy.hills import AGAIN, KEYS, LISTED, overview, parse_hills, same
from openpilot.starpilot.galaxy.tests.test_trip_log import MPH, drive, event, name, word
from openpilot.starpilot.galaxy.tests.test_truck_facts import more
from openpilot.starpilot.galaxy.tests.test_truck_pages import day, line, ready
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.trip_summary import TripSummary
from openpilot.starpilot.galaxy.truck_course import FEET, TOO_STEEP, Course
from openpilot.starpilot.galaxy.truck_hills import LEAST_FEET, MOST, SIZE, STEPS, Hills, find, largest
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT, SPEED
from openpilot.starpilot.galaxy.truck_pages import TruckPages

ZONE = ZoneInfo('America/Boise')
CELL = 528  # feet of way in one


def profile(*parts):
  """Feet at every tenth of a mile, out of (miles, percent)."""
  result = [4000.0]
  for miles, percent in parts:
    result += [result[-1] + percent / 100 * CELL * (index + 1) for index in range(round(miles * 10))]
  return result


def road(*parts, gps=True, lean=0.0):
  """One drive, as the log has it: (miles, percent, changes). In changes what frames() knows, slow: the slow messages, pressure and pedal: the brakes."""
  trip, feet, at = TripSummary(), 4000.0, 0
  moments, percents = [], []
  for miles, percent, *own in parts:
    changes = {'mph': 60} | (own[0] if own else {})
    slow, pressure, pedal = changes.pop('slow', {}), changes.pop('pressure', 0), changes.pop('pedal', 0)
    seconds = changes.pop('seconds', None) or round(miles / changes['mph'] * 3600, 1)
    brakes = (SPEED, (*word(pressure), *word(pedal), *word(changes['mph'] * MPH), 0, 0))
    extra = (*more(**{'liters_per_hour': changes.get('liters_per_hour', 20)} | slow), brakes)
    moments.append((seconds, changes | {'extra': extra}))
    percents += [(percent, changes['mph'])] * round(seconds * 10)
  for item in drive(moments):
    kind = item.which()
    if kind == 'carControl':
      percent, mph = percents[at]
      feet += percent / 100 * mph / 36000 * FEET
      item.carControl.orientationNED = [0.0, math.asin((percent + lean) / 100 + TOO_STEEP), 0.0]
      if gps and at % 10 == 0:
        fix = event('gpsLocationExternal', 100 + at / 10)
        fix.gpsLocationExternal.altitude, fix.gpsLocationExternal.verticalAccuracy, fix.gpsLocationExternal.hasFix = feet / 3.28084, 4.0, True
        trip.add(fix.as_reader())
      at += 1
    trip.add(item.as_reader())
  return trip


def found(*parts, **options):
  return road(*parts, **options).result()['truck']['hills']


class RuleTest(unittest.TestCase):
  def ends(self, *parts, sign=1):
    return [(low / 10, high / 10) for low, high in find(profile(*parts), sign)]

  def test_a_climb_begins_and_ends_where_the_road_does(self):
    self.assertEqual(self.ends((2, 0), (2, 3), (2, 0)), [(2, 4)])
    self.assertEqual(self.ends((2, 0), (2, -3), (2, 0), sign=-1), [(2, 4)])
    self.assertEqual((self.ends((2, 0), (2, -3), (2, 0)), self.ends((2, 0), (2, 3), (2, 0), sign=-1)), ([], []))

  def test_a_gentle_slope_is_no_hill_however_long(self):
    self.assertEqual(self.ends((20, .9)), [])
    self.assertEqual(self.ends((5, .9), (1, 4), (5, .9)), [(5, 6)])

  def test_from_120_feet_on(self):
    self.assertEqual(LEAST_FEET, 120)
    self.assertEqual(self.ends((1, 0), (1, 119 / 52.8), (1, 0)), [])
    self.assertEqual(self.ends((1, 0), (1, 120.5 / 52.8), (1, 0)), [(1, 2)])

  def test_a_dip_does_not_cut_it_and_a_valley_does(self):
    self.assertEqual(self.ends((1, 3), (.2, -1), (1, 3)), [(0, 2.2)])  # 21 feet against the gentle slope
    self.assertEqual(self.ends((1, 3), (.5, -2), (1, 3)), [(0, 1), (1.5, 2.5)])
    self.assertEqual(self.ends((10, 4), (.5, -2), (10, 4)), [(0, 20.5)])  # the same valley in a mountain: 15% of it aren't reached

  def test_up_and_down_again(self):
    there = profile((1, 0), (3, 5), (2, -6), (1, 0))
    self.assertEqual((find(there, 1), find(there, -1)), ([(10, 40)], [(40, 60)]))

  def test_nothing_goes_across_a_place_without_a_grade(self):
    way = profile((4, 3))
    way[20] = None
    self.assertEqual(find(way, 1), [(0, 19), (21, 40)])
    self.assertEqual((find([], 1), find([None], 1), find([None] * 9, 1), find([5.0], 1)), ([], [], [], []))

  def test_any_road_gives_hills_that_hold_what_they_promise(self):
    pick = random.Random(3)
    for _ in range(300):
      way = profile(*((pick.uniform(.1, 3), pick.uniform(-7, 7)) for _ in range(12)))
      for sign in (1, -1):
        ends = find(way, sign)
        self.assertTrue(all(before[1] <= after[0] for before, after in zip(ends, ends[1:], strict=False)))
        for low, high in ends:
          self.assertGreaterEqual(sign * (way[high] - way[low]), max(LEAST_FEET, (high - low) * CELL * .01))

  def test_of_a_day_in_the_mountains_the_largest_stay(self):
    sizes = (500, 2, 5), (900, 5, 4), (400, 9, 2), (300, 1, 8), (800, 4, 4), (700, 3, 4)
    own = [{'feet': feet, 'miles': miles, 'steepest': steep} for feet, miles, steep in sizes]
    self.assertEqual([hill['feet'] for hill in largest(own)], [900, 400, 300])
    self.assertEqual([hill['feet'] for hill in largest(own[:2])], [900, 500])
    one = {'feet': 950, 'miles': 12, 'steepest': 9}  # the first in everything, so the next two go by their feet
    self.assertEqual([hill['feet'] for hill in largest([*own, one])], [950, 900, 800])
    self.assertEqual(([hill['feet'] for hill in largest([{**hill, 'feet': -hill['feet']} for hill in own])], largest([])), ([-900, -400, -300], []))


class DriveTest(unittest.TestCase):
  def test_a_climb_with_everything(self):
    up = {'mph': 50, 'rpm': 1900, 'coolant_c': 100, 'slow': {'gear': 5, 'oil_c': 110, 'gearbox_c': 90}}
    [hill] = (result := found((2, 0), (.3, 4, {'mph': 50}), (.7, 4, up), (1, 6, up), (2, 0)))['hills']
    self.assertAlmostEqual(result['miles'], 6, delta=.15)
    self.assertEqual((result['towMiles'], hill['tow'], hill['mph'][0], hill['rpm'], hill['standing']), (0, 0, 50, 1900, 0))
    self.assertAlmostEqual(hill['feet'], 528, delta=6)
    self.assertAlmostEqual(hill['miles'], 2, delta=.15)
    self.assertAlmostEqual(hill['steepest'], 6, delta=.1)
    self.assertAlmostEqual(hill['at'], 120, delta=8)
    self.assertAlmostEqual(hill['seconds'], 144, delta=8)
    self.assertAlmostEqual(hill['gears'][4], 122, delta=8)
    self.assertEqual([index for index, seconds in enumerate(hill['gears']) if seconds > 9], [4, 5])
    self.assertEqual([hill[name] for name in ('coolantF', 'oilF', 'transmissionF')], [[194, 212], [194, 230], [158, 194]])
    feet, mph, transmission = hill['line']
    self.assertEqual((len(feet), len(mph), len(transmission), feet[-1]), (STEPS, STEPS, STEPS, hill['feet']))
    self.assertEqual((sorted(feet), {round(value) for value in mph[1:]}, set(transmission[2:])), (feet, {50}, {194}))
    self.assertLess(feet[5], .45 * feet[-1])  # the second half is steeper

  def test_what_held_the_speed(self):
    flat = {'cruise': False}
    for changes, expected in (({'pedal': 600, 'pressure': 600, 'cruise': False}, (1, 0, 0, 0, 0)), ({'pressure': 400}, (0, 1, 0, 0, 1)),
                              ({'pedal': 600, 'pressure': 600}, (1, 0, 0, 0, 1)),  # the foot, also while the cruise still says it's on
                              ({'pressure': 400, 'cruise': False}, (0, 0, 0, 0, 0)), ({}, (0, 0, 0, 0, 1)),
                              ({'liters_per_hour': 0, 'torque_nm': -90, 'cruise': False}, (0, 0, 0, 1, 0)),
                              ({'liters_per_hour': 0, 'torque_nm': -250, 'exhaust_brake': True, 'cruise': False}, (0, 0, 1, 1, 0)),
                              ({'pressure': 9, 'pedal': 4}, (0, 0, 0, 0, 1))):
      with self.subTest(changes):
        [hill] = found((2, 0, flat), (1, -5, changes), (2, 0, flat))['hills']
        self.assertAlmostEqual(hill['feet'], -264, delta=6)
        self.assertEqual([round(seconds / hill['seconds'], 1) > .8 for seconds in hill['slowed']], [part == 1 for part in expected])
        self.assertEqual([seconds < 3 for seconds in hill['slowed']], [part == 0 for part in expected])

  def test_a_tenth_of_a_mile_knows_its_lowest_and_highest(self):
    own = Hills()
    for speed, rpm, degrees in ((60.0, 1600, 180), (42.0, 1200, 190), (71.0, 2300, 205), (55.0, 1800, 199)):
      own.fast(.1, speed, .001, {'engineRpm': rpm, 'cruise': 'active'}, False, 0)
      own.slow(1, speed, 6, True, {'coolantF': degrees, 'oilF': None, 'transmissionF': degrees - 30})
    own.fast(.1, None, None, {'engineRpm': None, 'cruise': None}, False, 1)
    self.assertEqual(list(own.cells[truck_hills.LOWEST:truck_hills.GEAR]), [42, 71, 2300])
    self.assertEqual([own.cells[first + index] for first in (truck_hills.LAST, truck_hills.HOTTEST) for index in (0, 2)], [199, 169, 205, 175])
    self.assertTrue(math.isnan(own.cells[truck_hills.HOTTEST + 1]))
    self.assertEqual(own.open[truck_hills.LAST], 199)  # the next one begins as warm as this one ended
    self.assertTrue(math.isnan(own.open[truck_hills.HIGHEST]))

  def test_standing_at_a_light_is_not_driving(self):
    stop = {'mph': 0, 'seconds': 60, 'liters_per_hour': 0, 'rpm': 700, 'torque_nm': 50, 'cruise': False, 'pedal': 900, 'pressure': 900}
    [hill] = found((2, 0), (.5, 5, {'cruise': False}), (0, 0, stop), (.5, 5, {'cruise': False}), (2, 0))['hills']
    self.assertAlmostEqual(hill['standing'], 60, delta=2)
    self.assertAlmostEqual(hill['seconds'], 120, delta=4)
    self.assertEqual(hill['mph'], [0, 60])
    self.assertAlmostEqual(sum(hill['gears']), 60, delta=6)
    self.assertLess(hill['slowed'][0], 2)  # a foot on the brake in front of a light holds no speed
    self.assertLess(hill['slowed'][3], 2)  # and an engine that is off there rolls nowhere

  def test_tow_haul_counts_when_it_was_on_for_most_of_it(self):
    for share, tow in ((.4, 0), (.7, 1)):
      [hill] = (result := found((2, 0), (1 - share, 4), (share, 4, {'tow': True}), (2, 0)))['hills']
      self.assertEqual(hill['tow'], tow, share)
      self.assertAlmostEqual(result['towMiles'], share, delta=.11)

  def test_what_never_came_is_unknown_and_never_zero(self):
    without = {'extra': (), 'without': (0x2a8, 0x178, 0x2a0, 0x180, 0x1f4)}
    trip = TripSummary()
    feet, at = 4000.0, 0
    for item in drive([(360, {'mph': 60} | without)]):
      if item.which() == 'carControl':
        percent = 4 if 1200 < at < 2400 else 0
        feet += percent / 100 * 60 / 36000 * FEET
        item.carControl.orientationNED = [0.0, math.asin(percent / 100 + TOO_STEEP), 0.0]
        if at % 10 == 0:
          trip.facts and trip.first and trip.facts.course.height(feet)
        at += 1
      trip.add(item.as_reader())
    [hill] = trip.result()['truck']['hills']['hills']
    self.assertAlmostEqual(hill['feet'], 422, delta=8)
    self.assertEqual([hill[name] for name in ('gears', 'coolantF', 'oilF', 'transmissionF')], [None, [None, None], [None, None], [None, None]])
    self.assertEqual(hill['slowed'][1:], [None, 0, None, None])
    self.assertEqual(set(hill['line'][2]), {None})
    self.assertIsNotNone(parse_hills({'miles': 1, 'towMiles': 0, 'hills': [hill]})['hills'][0])
    json.dumps(hill, allow_nan=False)

  def test_without_gps_there_is_no_hill_and_it_says_so(self):
    self.assertEqual(found((2, 0), (2, 5), (2, 0), gps=False), {'miles': 0, 'towMiles': 0, 'hills': []})
    course, own = Course(), Hills()
    self.assertEqual(own.result(course, course._way()), {'miles': 0, 'towMiles': 0, 'hills': []})

  def test_each_hill_has_its_own_numbers_and_none_of_its_neighbour(self):
    facts = road((1, 0), (1, 3), (.1, -7.5), (1, 8), (2, 0)).facts  # the second begins a few hundred feet after the first
    first, second = facts.result()['hills']['hills']
    self.assertAlmostEqual(first['steepest'], 3, delta=.3)  # a half mile across the dip would be steeper
    self.assertAlmostEqual(second['steepest'], 8, delta=.3)
    self.assertEqual([one['line'][0][-1] for one in (first, second)], [first['feet'], second['feet']])
    way, line = facts.course._way(), facts.hills.cells
    place = next(index for index in range(len(line) // SIZE) if round(facts.course.cells[index - 1][0]) == second['at'])
    line[(place - 1) * SIZE + truck_hills.LAST] = 111  # what the coolant had at the end of the tenth before it
    self.assertEqual(facts.hills.result(facts.course, way)['hills'][1]['coolantF'][0], 111)

  def against(self, facts, *changes, last=None):
    """The same drive, but GPS says other heights: changes are (from cell, to cell, feet more, None for no height at all)."""
    course = facts.course
    way, keep = course._way(), course.cells
    course.cells = [(*cell[:2], None if any(more is None and low <= index < high for low, high, more in changes) else
                     cell[2] + sum(more for low, high, more in changes if more is not None and low <= index < high), *cell[3:])
                    for index, cell in enumerate(keep)]
    result = facts.hills.result(course, way)['hills']
    course.cells = keep
    return result

  def test_the_feet_are_those_gps_sees_between_both_ends(self):
    """The line alone picks its own faults: a real one of 33 feet was 127."""
    facts = road((2, 0), (1, 5), (2, 0)).facts  # 264 feet, from cell 20 to 30
    [plain] = self.against(facts)
    self.assertAlmostEqual(plain['feet'], 264, delta=3)
    [less] = self.against(facts, (25, 60, -60))
    self.assertAlmostEqual(less['feet'], plain['feet'] - 60, delta=3)
    self.assertAlmostEqual(less['steepest'], plain['steepest'] - 60 / 52.8, delta=.11)  # the steepest half mile has its share, half of it
    self.assertEqual(less['line'][0][-1], less['feet'])
    self.assertAlmostEqual(less['line'][0][4], plain['line'][0][4] - 30, delta=6)
    self.assertEqual([less[key] for key in ('miles', 'at', 'seconds', 'gears')], [plain[key] for key in ('miles', 'at', 'seconds', 'gears')])
    [more] = self.against(facts, (25, 60, 40))
    self.assertAlmostEqual(more['feet'], plain['feet'] + 40, delta=3)
    self.assertEqual([len(self.against(facts, (25, 60, feet))) for feet in (-130, -140, -156, -300)], [1, 1, 0, 0])
    self.assertEqual(len(self.against(facts, (0, 60, -300))), 1)  # all of it lower is the same hill
    down = road((2, 0), (1, -5), (2, 0)).facts
    [flatter] = self.against(down, (25, 60, 60))
    self.assertEqual(round(flatter['feet'], -1), -200)
    self.assertAlmostEqual(flatter['steepest'], self.against(down)[0]['steepest'] - 60 / 52.8, delta=.11)
    self.assertEqual(self.against(down, (25, 60, 156)), [])

  def test_a_comma_that_leans_says_the_same_feet(self):
    for lean in (1.5, -1):
      [hill] = road((3, 0), (1, 5), (3, 0), lean=lean).result()['truck']['hills']['hills']
      self.assertAlmostEqual(hill['feet'], 264, delta=8, msg=str(lean))

  def test_one_that_the_line_does_not_see_stays_out_too(self):
    facts = road((2, 0), (1, 2), (2, 0)).facts  # 106 feet
    self.assertEqual(self.against(facts, (25, 60, 60)), [])

  def test_a_long_gentle_one_has_to_stay_above_one_in_a_hundred(self):
    facts = road((1, 0), (4, 1.4), (1, 0)).facts
    self.assertEqual([len(self.against(facts, (30, 70, feet))) for feet in (0, -70, -100)], [1, 1, 0])  # 296, 226 and 196 feet of 211

  def test_without_gps_near_an_end_it_is_looked_for_a_mile_around_but_never_past_the_middle(self):
    long, short = road((2, 0), (2.4, 4), (2, 0)).facts, road((2, 0), (.8, 5), (2, 0)).facts
    for low, high, number in ((19, 21, 1), (17, 23, 1), (11, 29, 1), (10, 30, 0)):
      self.assertEqual(len(self.against(long, (low, high, None))), number, (low, high))
    for low, high, number in ((19, 21, 1), (17, 23, 0)):
      self.assertEqual(len(self.against(short, (low, high, None))), number, (low, high))
    self.assertAlmostEqual(self.against(long, (40, 90, -50), (41, 47, None))[0]['feet'], 507 - 50, delta=6)
    mountain = road((3, 0), (5, 4), (2, 0)).facts
    self.assertEqual([len(self.against(mountain, (low, high, None))) for low, high in ((21, 39), (19, 41))], [1, 0])  # and never farther, however long

  def test_a_height_that_jumps_is_not_believed(self):
    facts = road((2, 0), (1, 5), (2, 0)).facts
    self.assertAlmostEqual(self.against(facts, (29, 31, 900))[0]['feet'], 264, delta=6)

  def test_what_a_short_hill_loses_its_half_mile_loses_too_and_no_more(self):
    facts = road((2, 0), (.3, 10), (2, 0)).facts
    [plain], [less] = self.against(facts), self.against(facts, (22, 60, -30))
    self.assertAlmostEqual((plain['steepest'] - less['steepest']) * 26.4, plain['feet'] - less['feet'], delta=3)
    self.assertLess(less['feet'], plain['feet'] - 20)

  def test_a_drive_whose_slope_was_often_unseen_has_no_hills(self):
    own = road((2, 0), (1, 5), (2, 0)).facts
    for share, number in ((0, 1), (.09, 1), (.11, 0)):
      own.course.missing = share * own.course.miles
      self.assertEqual(len(own.result()['hills']['hills']), number, share)

  def test_a_short_steep_one_has_a_steepest_half_mile_around_it(self):
    [hill] = found((2, 0), (.3, 8), (2, 0))['hills']
    self.assertAlmostEqual(hill['feet'], 127, delta=8)
    self.assertAlmostEqual(hill['steepest'], .3 * 8 / .5, delta=.3)

  def test_it_ends_with_the_drive_and_begins_with_it(self):
    for parts in (((2, 5), (2, 0)), ((2, 0), (2, 5)), ((6, 5),)):
      result = found(*parts)
      self.assertEqual(len(result['hills']), 1, parts)
      self.assertGreater(result['hills'][0]['feet'], 480)
      self.assertEqual(result['hills'][0]['at'] == 0, parts[0][1] == 5)

  def test_the_saved_state_goes_on_where_it_was(self):
    whole = road((2, 0), (1, 5), (2, 0))
    again = pickle.loads(pickle.dumps(whole.facts))
    self.assertEqual(again.result()['hills'], whole.facts.result()['hills'])
    self.assertEqual(len(again.hills.cells), len(again.course.cells) * SIZE)

  def test_a_day_in_the_mountains_stays_small_and_a_usual_drive_smaller(self):
    course, own, feet = Course(), Hills(), 4000.0
    values = {'engineRpm': 2000, 'cruise': 'active'}
    for mile in range(300):
      for _ in range(600):
        percent = 6 if mile % 4 < 2 else -6
        feet += percent / 100 / 600 * FEET
        course.pose(math.asin(percent / 100 + TOO_STEEP))
        course.height(feet)
        course.fast(.1, 1 / 600, 'D', False)
        own.brakes(bytes(8))
        own.fast(.1, 60.0, .001, values, False, len(course.cells))
      own.slow(60, 60.0, 6, True, {'coolantF': 200, 'oilF': 210, 'transmissionF': 180})
    result = own.result(course, course._way())
    self.assertEqual((len(result['hills']), sum(hill['feet'] > 0 for hill in result['hills'])), (2 * MOST, MOST))
    self.assertLess(len(json.dumps(result, separators=(',', ':'))), 3000)
    self.assertLess(len(json.dumps(found((6, 1)), separators=(',', ':'))), 60)
    self.assertLess(len(own.cells) * own.cells.itemsize, 300_000)


def hill(feet=300, miles=2.0, steepest=4.0, **changes):
  sign, size = (1 if feet > 0 else -1), abs(feet)
  return {'feet': feet, 'miles': miles, 'steepest': steepest, 'at': 600, 'seconds': 120, 'standing': 0, 'mph': [50, 70], 'rpm': 2000,
          'gears': [0, 0, 0, 0, 30, 90], 'coolantF': [190, 201], 'oilF': [195, 210], 'transmissionF': [160, 171], 'tow': 0, 'slowed': [0, 5, 10, 20, 100],
          'line': [[sign * round(size * part / 12) for part in range(1, 13)], [60] * 12, [165] * 12]} | changes


def trips(*days):
  """One drive a day, each with these hills."""
  return ready(*(line(number, changes={'hills': {'miles': 9.0, 'towMiles': 0.0, 'hills': list(own)}}) for number, own in enumerate(days)))


class PageTest(unittest.TestCase):
  def test_one_hill(self):
    [row] = overview(trips([hill()]), ZONE)['hills']
    self.assertEqual({key: row[key] for key in ('day', 'time', 'feet', 'miles', 'average', 'mph', 'gear', 'times', 'again', 'tow', 'trailer', 'speeds')},
                     {'day': '2026-10-05', 'time': '08:10', 'feet': 300, 'miles': 2.0, 'average': 2.8, 'mph': 60, 'gear': 6, 'times': 1, 'again': [],
                      'tow': False, 'trailer': None, 'speeds': [50, 70]})
    self.assertEqual(row['slowed'], {'foot': 0, 'cruiseBrakes': 5, 'exhaust': 10, 'noFuel': 20, 'cruise': 100})
    self.assertEqual((row['line'][0][1:], row['line'][-1]), ([25, 60, 165], [2.0, 300, 60, 165]))
    self.assertEqual([point[0] for point in row['line']], sorted(point[0] for point in row['line']))
    [row] = overview(trips([hill(seconds=180, standing=60)]), ZONE)['hills']
    self.assertEqual(row['mph'], 60)
    [row] = overview(trips([hill(seconds=60, standing=60)]), ZONE)['hills']
    self.assertIsNone(row['mph'])

  def test_the_same_hill_driven_daily_is_one_line(self):
    usual = [hill(300 + number % 5 * 4, 2.0 + number % 3 * .1) for number in range(30)]
    body = overview(trips(*([one] for one in usual), [hill(900, 5.0)]), ZONE)
    self.assertEqual((body['count'], [(row['feet'], row['times']) for row in body['hills']]), (31, [(900, 1), (316, 30)]))
    self.assertEqual((body['hills'][1]['day'], len(body['hills'][1]['again']), body['hills'][1]['again'][0]['day']), ('2026-11-03', AGAIN, '2026-11-02'))

  def test_what_is_the_same(self):
    bent = [[round(300 * (part / 12) ** 3) for part in range(1, 13)], [60] * 12, [165] * 12]
    parsed = lambda value: parse_hills({'miles': 1, 'towMiles': 0, 'hills': [value]})['hills'][0]  # noqa: E731
    for other, expected in ((hill(329), True), (hill(331), False), (hill(271), True), (hill(300, 2.3), True), (hill(300, 2.4), False), (hill(-300), False),
                            (hill(300, 1.8, tow=1, steepest=9), True), (hill(300, 1.6), False), (hill(line=bent), False)):
      self.assertEqual(same(parsed(hill()), parsed(other)), expected, other)
    short = hill(300, line=[[100, 200, 300], [60] * 3, [None] * 3])
    self.assertTrue(same(parsed(hill()), parsed(short)))
    self.assertTrue(same(parsed(short), parsed(hill())))
    curve = lambda steps: [[round(300 * (1 - (1 - part / steps) ** 3)) for part in range(1, steps + 1)], [60] * steps, [165] * steps]  # noqa: E731
    self.assertTrue(same(parsed(hill(line=curve(12))), parsed(hill(line=curve(3)))))  # one line with fewer points

  def test_with_and_without_a_trailer_stay_apart_and_know_each_other(self):
    own = trips([hill()], [hill(tow=1, transmissionF=[170, 205])], [hill(310)])
    body = overview(own, ZONE, lambda trip: 'Boat')
    self.assertEqual([(row['tow'], row['trailer'], row['feet'], row['times']) for row in body['hills']], [(False, None, 310, 3), (True, 'Boat', 300, 3)])
    others = [(other['tow'], other['trailer'], other['transmissionF']) for other in body['hills'][0]['again']]
    self.assertEqual(others, [(True, 'Boat', 205), (False, None, 171)])
    self.assertEqual([drive_['tow'] for drive_ in body['hills'][1]['again']], [False, False])

  def test_the_best_of_each_order_are_sent_however_many_there_are(self):
    pick = random.Random(5)
    size = lambda number: (round(120 * 1.13 ** (number % 24)), round(1 + number % 17 * 1.3, 1), round(2 + number % 11 * .7, 1))  # noqa: E731
    many = []
    for number in range(900):
      feet, miles, steepest = size(number)
      many.append([hill(pick.choice((1, -1)) * feet, miles, steepest, tow=number % 5 == 0)])
    own = trips(*many)
    body = overview(own, ZONE)
    self.assertEqual(body['count'], 900)
    for up in (True, False):
      for tow in (True, False):
        rows = [row for row in body['hills'] if row['tow'] == tow and (row['feet'] > 0) == up]
        self.assertLessEqual(len(rows), 3 * LISTED)
        everything = [one for [one] in many if one['tow'] == tow and (one['feet'] > 0) == up]
        for key in KEYS:  # the newest drive stands for a hill, so the record itself can be a little larger
          self.assertGreaterEqual(max(abs(row[key]) for row in rows), .85 * max(abs(one[key]) for one in everything))
    self.assertLess(len(json.dumps(body)), 300_000)
    large = [[hill(round(500 * 1.12 ** number), 5.0, 3.0)] for number in range(LISTED + 5)]  # a long one and a steep one behind all of these
    sent = [(row['feet'], row['miles'], row['steepest']) for row in overview(trips(*large, [hill(130, 12.0, 2.0)], [hill(140, 1.0, 9.0)]), ZONE)['hills']]
    self.assertTrue({(130, 12.0, 2.0), (140, 1.0, 9.0)} <= set(sent), sent)

  def test_days_and_times_are_those_of_the_hill(self):
    late = line(0, startTime=day(0, 23), changes={'hills': {'miles': 9.0, 'towMiles': 0.0, 'hills': [hill(at=4200)]}})
    [row] = overview(ready(late), ZONE)['hills']
    self.assertEqual((row['day'], row['time']), ('2026-10-06', '00:10'))
    untimed = line(1, startTime=None, changes={'hills': {'miles': 9.0, 'towMiles': 0.0, 'hills': [hill()]}})
    [row] = overview(ready(untimed, line(2)), ZONE)['hills']
    self.assertEqual((row['day'], row['time']), ('2026-10-07', None))

  def test_drives_from_before_and_flat_ones(self):
    body = overview(ready(line(0), line(1, truck=None), line(2, changes={'hills': {'miles': 8.5, 'towMiles': 3.0, 'hills': []}}),
                          line(3, changes={'hills': {'miles': 0.0, 'towMiles': 0.0, 'hills': []}})), ZONE)
    self.assertEqual(body, {'limits': {'feet': 120, 'half': .5}, 'count': 0, 'hills': [], 'seen': {'drives': 1, 'miles': 8.5, 'towMiles': 3.0}, 'miles': 40.0})

  def test_nothing_of_a_damaged_line_becomes_a_hill(self):
    whole = {'miles': 9.0, 'towMiles': 0.0, 'hills': [hill()]}
    self.assertEqual(len(parse_hills(whole)['hills']), 1)
    for wrong in (None, [], {}, 'x', 7, whole | {'miles': None}, whole | {'towMiles': 'x'}, whole | {'hills': None}, whole | {'hills': [hill()] * 21}):
      self.assertIsNone(parse_hills(wrong), wrong)
    for key in hill():
      for wrong in (None, 'x', [], {}, math.nan, 1e300, -1e300, True, [None], [[1]], [1, 2, 'x'], [[], [], []]):
        if (key, wrong) == ('tow', True):
          continue  # that is a 1
        for one in parse_hills(whole | {'hills': [hill() | {key: wrong}]})['hills']:
          self.assertTrue(one == parse_hills(whole)['hills'][0] | {key: one[key]} and one[key] != wrong or wrong is None and one[key] is None, (key, wrong))
          json.dumps(overview(trips([hill() | {key: wrong}]), ZONE), allow_nan=False)
    self.assertEqual(parse_hills(whole | {'hills': [hill(feet=119), hill(), 5]})['hills'], parse_hills(whole)['hills'])
    holes = [[25, None, *range(75, 301, 25)], [60] * 12, [165] * 12]
    self.assertEqual(parse_hills(whole | {'hills': [hill(line=holes)]})['hills'], [])  # a height is never missing in the middle

  def test_the_servers_page_and_what_the_script_takes(self):
    node = shutil.which(os.environ.get('STARPILOT_NODE') or 'node')
    self.assertIsNotNone(node, 'Node.js is required')
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    history = types.SimpleNamespace(root=Path(folder.name), snapshot=lambda: {'routes': []})
    log = TripLog(lambda: FINGERPRINT, lambda: True, store=Path(folder.name) / 'trip-log.jsonl', history=history, clock=lambda: day(20))
    pages = TruckPages(log, Path(folder.name) / 'fuel-prices.jsonl', clock=lambda: day(20))
    self.assertIsNone(pages.page('hills')['hills'])
    tow = {'miles': 9.0, 'seconds': 600}
    real = found((2, 0), (.5, 5, {'mph': 40}), (.5, 2), (.6, -6), (2, 0))
    self.assertEqual([one['feet'] > 0 for one in real['hills']], [True, False])
    for number, own in enumerate(({'hills': {'miles': 9.0, 'towMiles': 9.0, 'hills': [hill(tow=1), hill(-250)]}, 'tow': tow}, {'hills': real}, {})):
      log.store.append(line(number, changes=own, towMiles=9.0 * ('tow' in own)))
    log.kept += 1
    boat = pages.trailer({'action': 'add', 'name': 'Boat'})['trailer']
    pages.trailer({'action': 'drives', 'drives': [name(0)], 'trailer': boat})
    answers = [pages.page('hills', 'America/Boise')]
    self.assertEqual([row['trailer'] for row in answers[0]['hills']['hills'] if row['tow']], ['Boat'])
    pages.trailer({'action': 'rename', 'trailer': boat, 'name': 'Camper'})
    answers.append(pages.page('hills', 'America/Boise'))
    self.assertEqual([row['trailer'] for row in answers[1]['hills']['hills'] if row['tow']], ['Camper'])
    self.assertEqual((answers[1]['hills']['count'], answers[1]['hills']['miles']), (4, 30.0))
    script = """import { readFileSync } from 'node:fs'
import { validHills } from './web/js/hills.js'
for (const answer of JSON.parse(readFileSync(0, 'utf8'))) if (!validHills(answer)) { console.log(JSON.stringify(answer)); process.exit(1) }"""
    result = subprocess.run([node, '--input-type=module', '-e', script], cwd=Path(hills.__file__).parent, input=json.dumps(answers, allow_nan=False),
                            capture_output=True, text=True, timeout=30, check=False)
    self.assertEqual(result.returncode, 0, result.stdout[:1500] + result.stderr[:1500])

  def test_no_place_no_sound_and_nothing_written(self):
    for module, allowed in ((hills, {'bisect', 'datetime', 'zoneinfo', 'openpilot.starpilot.galaxy.truck_course', 'openpilot.starpilot.galaxy.truck_hills'}),
                            (truck_hills, {'array', 'statistics', 'openpilot.starpilot.galaxy.truck_course'})):
      source = Path(module.__file__).read_text()
      self.assertEqual({node.module for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)}, allowed)
      for word_ in ('open(', 'latitude', 'longitude', 'bearing', 'startFeet', 'height('):
        self.assertNotIn(word_, source)
    body = overview(trips([hill()], [hill(-400, tow=1)]), ZONE, lambda trip: 'Boat')
    names = {key for row in body['hills'] for part in (row, *row['again']) for key in part} | set(body) | set(body['seen'])
    self.assertFalse([key for key in names for place in ('lat', 'lon', 'position', 'place', 'road', 'gps', 'height', 'street') if place in key.lower()])


if __name__ == '__main__':
  unittest.main()
