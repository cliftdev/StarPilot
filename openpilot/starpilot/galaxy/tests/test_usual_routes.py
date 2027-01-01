"""Usual routes: made-up ways with known answers, and that no place is ever in a file or an answer."""

from datetime import datetime, timedelta
import json
import math
from pathlib import Path
import random
import re
from statistics import mean
import tempfile
import types
import unittest
from unittest import mock

import zstandard

from openpilot.starpilot.galaxy import trip_merge, usual_routes, way_form
from openpilot.starpilot.galaxy.tests.test_trip_log import event, drive, name
from openpilot.starpilot.galaxy.tests.test_truck_direct import ask, comma
from openpilot.starpilot.galaxy.tests.test_truck_pages import FIRST, ZONE, line, ready
from openpilot.starpilot.galaxy.trip_log import TripLog, TripStore, WayStore
from openpilot.starpilot.galaxy.trip_reader import DriveReader, Work
from openpilot.starpilot.galaxy.trip_summary import TripSummary
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages, _mpg
from openpilot.starpilot.galaxy.usual_routes import LEAST_MILES, MIN_TRIPS, grouped, overview
from openpilot.starpilot.galaxy.way_form import MOST_POINTS, Way, apart, goes_back, joined, parse_way, step_of, toward

WORK = ((4, 90), (1.5, 0), (5, 90), (2, 180))  # miles, degrees
HOME = ((2, 0), (5, 270), (1.5, 180), (4, 270))
SHOP = ((2, 0), (3, 90))


def way(legs, *, yaw=0.0, drift=0.0, compass_from=.3, compass_until=999, jump=None, gear='D', step=.1, mph=60.0, parked=0.0, off=0.0):
  """A drive along these legs. yaw: where openpilot's heading began. drift: how far it turns by itself, radians a mile. compass_from: miles before GPS is there.
  jump: at so many miles openpilot's heading begins anew. off: degrees that GPS is wrong by."""
  form, at, wrong, headed = Way(), 0.0, yaw, legs[0][1]
  for _ in range(round(parked / step)):
    form.drive(step, 0.0, 'P')
  each = mph * step / 3600
  for miles, degrees in legs:
    while abs(left := math.remainder(degrees - headed, 360)) > 1e-6:  # no truck turns at once
      headed += max(-5, min(5, left))
      form.yaw = math.remainder(math.radians(headed) + wrong, math.tau)
      form.drive(0.0, 0.0, gear)
    for count in range(round(miles / each)):
      at, wrong = at + each, wrong + drift * each
      if jump is not None and at >= jump:
        jump, wrong = None, wrong + 2.0
      heading = math.radians(degrees) + wrong
      form.yaw = math.remainder(heading, math.tau)
      if compass_from <= at < compass_until and count % 10 == 0:
        form.compass(degrees + off)
      form.drive(step, each, gear)
  return form


def form(legs, **how):
  return parse_way(json.loads(json.dumps(way(legs, **how).result())))


def places(legs, step):
  """The true points of it, counted back from the end, and the start: miles east and north of the end."""
  track = [(0.0, 0.0, 0.0)]
  for miles, degrees in legs:
    at, east, north = track[-1]
    track.append((at + miles, east + miles * math.sin(math.radians(degrees)), north + miles * math.cos(math.radians(degrees))))
  total, *end = track[-1]
  def place(at):
    before, after = next(pair for pair in zip(track, track[1:], strict=False) if pair[1][0] >= at - 1e-9)
    share = (at - before[0]) / (after[0] - before[0])
    return [before[axis] + (after[axis] - before[axis]) * share - end[axis - 1] for axis in (1, 2)]
  return [place(total - count * step) for count in range(1, int(total / step) + 1)], place(0.0)


class FormTest(unittest.TestCase):
  def near(self, found, legs, miles=.08):
    points, start = places(legs, found['step'])
    self.assertEqual(len(points), len(found['points']))
    for got, true in zip([*found['points'], found['start']], [*points, start], strict=True):
      self.assertLess(math.hypot(got[0] / 10 - true[0], got[1] / 10 - true[1]), miles + .071)  # and the rounding

  def test_a_way_has_its_form_however_openpilots_heading_began(self):
    for how in ({}, {'yaw': 2.5}, {'yaw': -3.0, 'drift': .02}, {'yaw': 1.0, 'compass_from': 3.0}, {'yaw': .4, 'jump': 5.2},
                {'yaw': 3.1, 'jump': 9.0, 'drift': -.01}, {'yaw': 1.0, 'jump': 7.0, 'compass_until': 2.0}):
      found = form(WORK, **how)
      self.assertEqual((found['miles'], found['step'], found['seconds'], found['late']), (12.5, 1.0, 750, False), how)
      self.near(found, WORK, .15)
    self.near(form(SHOP), SHOP)

  def test_nothing_is_known_without_gps_or_of_no_way(self):
    self.assertIsNone(way(WORK, compass_from=99).result())
    self.assertIsNone(way(((.1, 0),), compass_from=0).result())
    self.assertIsNone(Way().result())
    endless = way(((1, 0),))
    endless.cells = endless.cells[:5] * (way_form.MAX_CELLS // 5)
    self.assertIsNone(endless.result())

  def test_backwards_goes_back_and_park_takes_no_time(self):
    there = way(((3, 90),), parked=300)
    for _ in range(600):
      there.drive(.1, 1 / 600, 'R')
    found = there.result()
    self.assertEqual((found['miles'], found['seconds'], found['start']), (4.0, 240, [-20, 0]))

  def test_a_hole_in_openpilots_heading_is_healed_by_gps(self):
    holed = Way()
    for legs, known in ((((2, 0), (1, 90)), True), (((3, 90),), False), (((2, 180),), True)):
      for miles, degrees in legs:
        for count in range(round(miles * 600)):
          holed.yaw = math.radians(degrees) + .7 if known else None
          if count % 10 == 0:
            holed.compass(degrees)
          holed.drive(.1, 1 / 600, 'D')
    self.near(parse_way(holed.result()), ((2, 0), (4, 90), (2, 180)), .25)

  def test_it_stays_small(self):
    for miles in (.2, 1, 4, 4.1, 16, 16.1, 130, 900):
      found = form(((miles, 45),), mph=90, step=1.0, compass_from=0)
      self.assertLessEqual(len(found['points']), MOST_POINTS)
      self.assertEqual(found['step'], step_of(miles))
      self.assertLess(len(json.dumps(found)), 420)

  def test_damage_is_no_way(self):
    good = form(WORK)
    self.assertEqual(parse_way(good), good)
    for key, wrong in (('miles', None), ('miles', .1), ('miles', 1e9), ('miles', math.nan), ('seconds', -1), ('seconds', 'x'), ('step', 2.0), ('step', None),
                       ('points', []), ('points', good['points'][1:]), ('points', [[1, 2, 3]] * 12), ('points', [[.5, 1]] * 12), ('points', [[True, 1]] * 12),
                       ('points', [[10**9, 1]] * 12), ('start', None), ('start', [1])):
      self.assertIsNone(parse_way(good | {key: wrong}), (key, wrong))
    for wrong in (None, [], 'x', 7, {}):
      self.assertIsNone(parse_way(wrong))
    self.assertTrue(parse_way({key: value for key, value in good.items() if key != 'late'})['late'])  # not known to be whole

  def test_the_same_way_and_others(self):
    usual = form(WORK)
    longer = form(((4.3, 90), *WORK[1:]))  # began a little farther away
    for same in (usual, form(WORK, yaw=2, drift=.01), form((*WORK[:-1], (2.1, 180))), longer, form(((3.8, 90), *WORK[1:]), yaw=1)):
      self.assertIsNotNone(apart(usual, same))
      self.assertAlmostEqual(apart(usual, same), apart(same, usual))
    self.assertEqual(apart(usual, usual), 0)
    for other in (HOME, SHOP, ((4.5, 90), *WORK[1:]), ((4, 90), (1.5, 0), (5, 90), (2, 0)),
                  ((3, 90), (1.5, 0), (6, 90), (2, 180)),  # the turn a mile earlier
                  ((1.5, 0), (9, 90), (2, 180)),  # starts and ends at the same places
                  ((.9, 0), (3.1, 90), (1.5, 0), (5, 90), (2, 180))):  # another start, as far away
      self.assertIsNone(apart(usual, form(other)), other)
    # All kept points at the same places, and the half mile before the first of them from the other side.
    self.assertIsNone(apart(form(((.5, 0), (12, 90))), form(((.5, 180), (12, 90)))))

  def test_short_ways_have_to_fit_better(self):
    bent = lambda miles, aside: ((miles / 2, 0), (aside, 90), (miles / 2 - aside, 0))  # noqa: E731
    for miles, aside, same in ((12, .3, True), (2.5, .3, False), (2.5, .15, True), (12, .45, False)):
      self.assertEqual(apart(form(((miles, 0),)), form(bent(miles, aside))) is not None, same, (miles, aside))

  def test_steps_of_different_length_are_compared_at_the_same_places(self):
    shorter, longer = form(((8, 90), (7.9, 0))), form(((8.2, 90), (7.9, 0)))
    self.assertEqual((shorter['step'], longer['step']), (1.0, 2.0))
    self.assertLess(apart(shorter, longer), .15)
    self.assertIsNone(apart(longer, form(((7.9, 90), (8, 180)))))

  def test_two_drives_as_one(self):
    for cut in (.3, 2.0, 4.0, 7.7, 11.4):  # not 11.9: a corner in the middle between two kept points is cut, and that costs 8% of the real ones
      parts, left = ([], []), cut
      for miles, degrees in WORK:
        first = min(miles, max(0.0, left))
        left -= miles
        parts[0].append((first, degrees))
        parts[1].append((miles - first, degrees))
      whole = joined([form([leg for leg in part if leg[0] > 1e-6], yaw=yaw, compass_from=0) for part, yaw in zip(parts, (1, -2), strict=True)])
      self.assertEqual((whole['miles'], parse_way(whole | {'late': False}) is not None), (12.5, True))
      self.assertIsNotNone(apart(form(WORK), whole), cut)
      self.assertAlmostEqual(whole['seconds'], 750, delta=1)

  def test_there_and_back(self):
    self.assertTrue(goes_back(form(WORK), form(HOME)))
    self.assertTrue(goes_back(form(WORK), form(((.5, 0), (9, 270)))))  # by another road
    self.assertFalse(goes_back(form(WORK), form(WORK)))
    self.assertFalse(goes_back(form(WORK), form(SHOP)))
    self.assertEqual([toward(form(legs)) for legs in (((3, 0),), ((3, 91),), ((3, 180),), ((3, 269),), ((3, 44),), ((3, 226),),
                                                          ((1, 0), (1, 90), (1, 180), (1, 270)), ((1, 0), (1, 90), (1, 180), (.7, 270)))],
                     ['north', 'east', 'south', 'west', 'northeast', 'southwest', None, None])


class GroupTest(unittest.TestCase):
  def test_many_ways_in_any_order(self):
    """Ten ways, each driven some times with another start, another heading and another parking place."""
    chance = random.Random(4)
    ways = [[(chance.uniform(.7, 4), chance.choice((0, 90, 180, 270)) + chance.uniform(-20, 20)) for _ in range(chance.randint(2, 6))] for _ in range(10)]
    forms, true = [], []
    for number, legs in enumerate(ways):
      for _ in range(chance.randint(1, 7)):
        moved = [(legs[0][0] + chance.uniform(-.15, .15), legs[0][1]), *legs[1:-1], (legs[-1][0] + chance.uniform(-.05, .05), legs[-1][1])]
        forms.append(form(moved, yaw=chance.uniform(-3, 3), drift=chance.uniform(-.01, .01), compass_from=chance.uniform(0, 2), step=.5))
        true.append(number)
    for _ in range(5):
      order = chance.sample(range(len(forms)), len(forms))
      found = grouped([forms[index] for index in order])
      self.assertEqual(sorted(sorted(order[index] for index in group) for group in found),
                       sorted([index for index, number in enumerate(true) if number == one] for one in set(true)))
      self.assertEqual([len(group) for group in found], sorted((len(group) for group in found), reverse=True))

  def test_of_two_that_fit_the_nearer_one(self):
    bent = [form(((6, 0), (aside, 90), (6 - aside, 0)) if aside else ((12, 0),)) for aside in (0, .45, .3)]
    self.assertIsNone(apart(bent[0], bent[1]))
    self.assertEqual([usual_routes._Examples(examples).nearest(bent[2]) for examples in ([bent[0], bent[1]], [bent[1], bent[0]], [bent[0]], [])],
                     [1, 0, 0, None])

  def test_only_ways_of_about_the_same_miles_are_compared_and_the_answer_stays(self):
    chance = random.Random(7)
    ways = [form([(chance.uniform(.5, 6), chance.choice((0, 90))) for _ in range(chance.randint(1, 4))], step=1.0) for _ in range(160)]
    ways += [way | {'miles': round(way['miles'] + change, 2)} for way in ways[:30] for change in (.4, -.4, .39, -.41, 0)]
    ways = [way for way in ways if parse_way(way) is not None]
    chance.shuffle(ways)
    examples, asked = usual_routes._Examples(ways), []
    for way in ways:  # as if every one were compared, also of two that are as near the first
      found = [(far, index) for index, example in enumerate(ways) if (far := apart(example, way)) is not None]
      self.assertEqual(examples.nearest(way), min(found)[1])
    with mock.patch.object(usual_routes, 'apart', side_effect=lambda one, other: asked.append(1) or apart(one, other)):
      grouped(ways)
    self.assertLess(len(asked), len(ways) ** 2 / 8)

  def test_the_first_look_at_the_starts_never_says_no_where_the_whole_look_says_yes(self):
    """Ways moved about as far as two may be: the shortcut in apart only saves time."""
    chance, yes = random.Random(11), 0
    for _ in range(4000):
      one = form(((4, 90), (1.5, 0), (5, 90)))
      pull = [[chance.randint(-2, 2) for _ in range(2)]] * len(one['points'])
      other = one | {'start': [value + chance.randint(-8, 8) for value in one['start']],
                     'points': [[value + more for value, more in zip(point, by, strict=True)] for point, by in zip(one['points'], pull, strict=True)]}
      moved = [(0, 0), *((here[0] - there[0], here[1] - there[1]) for here, there in zip(one['points'], other['points'], strict=True))]
      middle = [sum(move[axis] for move in moved) / len(moved) for axis in (0, 1)]
      start = math.hypot(*(one['start'][axis] - other['start'][axis] - middle[axis] for axis in (0, 1)))
      fits = max(math.dist(move, middle) for move in moved) <= 2.5 and start <= 5
      self.assertEqual(apart(one, other) is not None, fits)
      yes += fits
    self.assertGreater(yes, 100)

  def test_an_odd_first_trip_does_not_decide(self):
    """It began a third of a mile late. By itself it is too far from the longest ones."""
    late, usual, longer = form(((3.7, 90), *WORK[1:])), form(WORK), form(((4.25, 90), *WORK[1:]))
    self.assertIsNone(apart(late, longer))
    for ways in ([late, usual, usual, longer, longer], [longer, late, usual, usual, late]):
      self.assertEqual([len(group) for group in grouped(ways)], [5])
    odd, usual, other = (form(((6, 0), (aside, 90), (6 - aside, 0)) if aside else ((12, 0),)) for aside in (0, .22, .45))
    self.assertIsNone(apart(odd, other))
    self.assertEqual(grouped([odd, usual, usual, usual, other, other]), [[0, 1, 2, 3, 4, 5]])


WAYS = {legs: form(legs) for legs in (WORK, HOME, SHOP)}


class Days:
  """Made-up drives in the order they happened, with the odometer going on, and the forms of their ways."""

  def __init__(self):
    self.lines, self.ways, self.counter, self.at = [], {}, 1000, None

  def add(self, legs, day, hour=7, minutes=12.5, gallons=.8, gap=0, wait=None, known=True, late=False, **own):
    """gap: tenths of a mile nobody recorded before. wait: seconds after the drive before, instead of a day and an hour."""
    miles = round(sum(leg[0] for leg in legs), 2)
    start = self.at + wait if wait is not None else (datetime(FIRST.year, FIRST.month, FIRST.day, hour, tzinfo=ZONE) + timedelta(days=day)).timestamp()
    begin, self.at = self.counter + gap, start + minutes * 60
    self.counter = begin + round(miles * 10)
    drive = name(len(self.lines))
    self.lines.append(line(len(self.lines), startTime=start, miles=miles, seconds=minutes * 60, gallons=gallons, counterStart=begin,
                           counterEnd=self.counter) | own)
    if known:
      self.ways[drive] = (WAYS.get(legs) or form(legs)) | {'seconds': round(minutes * 60), 'late': late}
    return drive

  def page(self, names=()):
    return overview(ready(*self.lines), self.ways, list(names), _mpg)


class OverviewTest(unittest.TestCase):
  def test_a_route_from_the_third_trip_on(self):
    days = Days()
    first = days.add(WORK, 0, minutes=17, gallons=.8)
    days.add(SHOP, 0, hour=12)
    days.add(WORK, 1, minutes=15, gallons=.9)
    page = days.page()
    self.assertEqual((page['cards'], page['drives'], page['on'], page['twice'], page['once'], page['without']), ([], 3, 0, 1, 1, 0))
    last = days.add(WORK, 2, minutes=19, gallons=.7)
    page = days.page()
    [[route]] = page['cards']
    self.assertEqual((page['on'], page['twice'], page['once'], page['needed']), (3, 0, 1, MIN_TRIPS))
    self.assertEqual({key: route[key] for key in ('id', 'name', 'miles', 'toward', 'days', 'part', 'always', 'count', 'tow')},
                     {'id': first, 'name': None, 'miles': 12.5, 'toward': 'east', 'days': 'weekdays', 'part': 'mornings', 'always': True, 'count': 3,
                      'tow': None})
    self.assertEqual(route['plain'], {'count': 3, 'seconds': 1020, 'secondsTrips': 3, 'secondsBest': name(2), 'secondsWorst': last,
                                      'mpg': 15.6, 'mpgTrips': 3, 'mpgBest': last, 'mpgWorst': name(2), 'parts': []})
    self.assertEqual([(trip['id'], trip['day'], trip['time'], trip['seconds'], trip['mpg']) for trip in route['trips']],
                     [(last, '2026-10-07', '07:00', 1140, 17.9), (name(2), '2026-10-06', '07:00', 900, 13.9), (first, '2026-10-05', '07:00', 1020, 15.6)])

  def test_every_number_says_how_many_trips_know_it(self):
    days = Days()
    for day in range(4):
      days.add(WORK, day, gallons=.8 if day < 2 else None)
    plain = days.page()['cards'][0][0]['plain']
    self.assertEqual((plain['count'], plain['secondsTrips'], plain['mpg'], plain['mpgTrips'], plain['mpgBest'], plain['mpgWorst']), (4, 4, None, 0, None, None))

  def test_of_equal_trips_the_newest_is_the_best(self):
    days = Days()
    for day in range(5):
      days.add(WORK, day)
    plain = days.page()['cards'][0][0]['plain']
    self.assertEqual({plain[key] for key in ('secondsBest', 'secondsWorst', 'mpgBest', 'mpgWorst')}, {name(4)})

  def test_when_it_is_driven(self):
    for moments, expected in (([(0, 7), (1, 8), (2, 7)], ('weekdays', 'mornings', True)), ([(0, 7), (1, 8), (2, 7), (3, 14)], ('weekdays', 'mornings', False)),
                              ([(0, 7), (1, 14), (2, 18)], ('weekdays', None, True)), ([(0, 7), (1, 14), (2, 18), (5, 9)], ('weekdays', None, False)),
                              ([(5, 7), (6, 14), (12, 18)], ('weekends', None, True)), ([(0, 14), (5, 13), (2, 15), (6, 12)], (None, 'afternoons', True)),
                              ([(0, 7), (1, 14), (5, 14)], (None, None, False)), ([(0, 23), (1, 2), (2, 17)], ('weekdays', 'evenings', True))):
      days = Days()
      for number, (day, hour) in enumerate(moments):
        days.add(WORK, day + 14 * number, hour=hour)
      [[route]] = days.page()['cards']
      self.assertEqual((route['days'], route['part'], route['always']), expected, moments)
    self.assertEqual([usual_routes.part_of_day(time) for time in ('03:59', '04:00', '11:59', '12:00', '16:59', '17:00', '00:10', None)],
                     ['evenings', 'mornings', 'mornings', 'afternoons', 'afternoons', 'evenings', 'evenings', None])

  def test_a_day_that_is_only_a_guess_says_nothing(self):
    days = Days()
    for day in range(5):
      days.add(WORK, day, **({'startTime': None} if day in (1, 2) else {}))
    [[route]] = days.page()['cards']
    self.assertEqual((route['count'], route['days'], route['part'], route['always']), (5, None, None, False))
    self.assertEqual([trip['time'] is None for trip in route['trips']], [False, False, True, True, False])

  def test_a_long_cleaning_is_told_with_its_trip(self):
    days = Days()
    for day, seconds in enumerate((0, 290, 310, None)):
      days.add(WORK, day, truck=line(1, changes={'cleaningSeconds': seconds})['truck'])
    self.assertEqual([trip['cleaning'] for trip in days.page()['cards'][0][0]['trips']], [False, True, False, False])

  def test_by_time_of_day_only_with_enough_in_two_parts(self):
    days = Days()
    for day, hour in enumerate((7, 8, 7, 13, 14)):
      days.add(WORK, day, hour=hour, minutes=15 if hour < 12 else 20)
    self.assertEqual(days.page()['cards'][0][0]['plain']['parts'], [])
    days.add(WORK, 7, hour=13, minutes=21, gallons=.9)
    self.assertEqual(days.page()['cards'][0][0]['plain']['parts'],
                     [{'part': 'mornings', 'count': 3, 'seconds': 900, 'mpg': 15.6}, {'part': 'afternoons', 'count': 3, 'seconds': 1200, 'mpg': 15.6}])

  def test_tow_haul_is_kept_apart(self):
    days = Days()
    for day in range(3):
      days.add(WORK, day, minutes=15)
    for day in range(3, 5):
      days.add(WORK, day, minutes=25, gallons=1.5, towMiles=12.0)
    [[route]] = days.page()['cards']
    self.assertEqual((route['count'], route['plain']['count'], route['plain']['seconds'], route['plain']['secondsWorst']), (5, 3, 900, name(2)))
    self.assertEqual((route['tow']['count'], route['tow']['seconds'], route['tow']['mpg']), (2, None, None))
    days.add(WORK, 7, minutes=26, gallons=1.4, towMiles=12.0)
    days.add(WORK, 8, minutes=16, towMiles=.3)  # somebody touched the button
    [[route]] = days.page()['cards']
    self.assertEqual((route['plain']['count'], route['tow']['count'], route['tow']['seconds'], route['tow']['mpg']), (4, 3, 1500, 8.3))
    only = Days()
    for day in range(4):
      only.add(WORK, day, **({'towMiles': 12.0} if day else {}))
    [[route]] = only.page()['cards']
    self.assertEqual((route['plain']['count'], route['plain']['seconds'], route['tow']['seconds']), (1, None, 750))
    few = Days()
    for day in range(4):
      few.add(WORK, day, **({'towMiles': 12.0} if day % 2 else {}))
    self.assertEqual((few.page()['cards'], few.page()['twice']), ([], 1))  # two and two: no number would rest on three

  def test_there_and_back_are_one_card_when_one_followed_the_other(self):
    days = Days()
    for day in range(3):
      days.add(HOME, day, hour=6)   # recorded first, but it sets off later most days
      days.add(WORK, day + 7, hour=7)
      days.add(HOME, day + 7, hour=16)
      days.add(SHOP, day + 7, hour=18)
    cards = days.page()['cards']
    self.assertEqual([[route['miles'] for route in card] for card in cards], [[12.5, 12.5], [5.0]])
    self.assertEqual([route['toward'] for route in cards[0]], ['east', 'west'])
    apart_ = Days()  # the same ways, but the truck was never driven from one right into the other
    for day in range(3):
      apart_.add(WORK, day, hour=7)
      apart_.add(HOME, day, hour=16, gap=40)
      apart_.add(SHOP, day, hour=18, gap=40)
    self.assertEqual([len(card) for card in apart_.page()['cards']], [1, 1, 1])

  def test_a_short_stop_does_not_tear_a_usual_route(self):
    first, second = ((4, 90), (1.5, 0), (1, 90)), ((4, 90), (2, 180))
    for waits, counted in (((300,), 4), ((590,), 4), ((620,), 3)):
      days = Days()
      for day in range(3):
        days.add(WORK, day, minutes=17)
      days.add(first, 7, minutes=9, gallons=.4)
      days.add(second, 7, minutes=8, gallons=.5, wait=waits[0])
      page = days.page()
      [[route]] = page['cards']
      self.assertEqual((route['count'], page['once']), (counted, 0 if counted == 4 else 2), waits)
      if counted == 4:
        self.assertEqual((page['on'], page['drives']), (5, 5))
        self.assertEqual({key: route['trips'][0][key] for key in ('id', 'seconds', 'miles', 'mpg', 'stops')},
                         {'id': name(3), 'seconds': 1020, 'miles': 12.5, 'mpg': 13.9, 'stops': 1})
    short = Days()  # the second half is too short to be one of the page's drives
    for day in range(3):
      short.add(WORK, day)
    short.add(((4, 90), (1.5, 0), (5, 90), (1, 180)), 7)
    short.add(((1, 180),), 7, wait=300)
    self.assertEqual([short.page()[key] for key in ('on', 'drives')], [4, 4])
    gone = Days()  # the odometer says it was somewhere else in between
    for day in range(3):
      gone.add(WORK, day)
    gone.add(first, 7)
    gone.add(second, 7, wait=300, gap=10)
    self.assertEqual(gone.page()['cards'][0][0]['count'], 3)

  def test_a_stop_only_joins_what_is_a_route_already(self):
    first, second = ((4, 90), (1.5, 0), (1, 90)), ((4, 90), (2, 180))
    days = Days()
    days.add(WORK, 0)
    days.add(first, 1)
    days.add(second, 1, wait=200)
    self.assertEqual((days.page()['twice'], days.page()['once']), (0, 3))

  def test_a_drive_is_part_of_one_trip_only(self):
    first, second, third = ((4, 90), (1.5, 0), (1, 90)), ((4, 90), (2, 180)), ((3, 90),)
    days = Days()
    for day in range(3):
      days.add(WORK, day, hour=7)
      days.add((*second, *third), day, hour=12)
    for number, legs in enumerate((first, second, third)):  # the one in the middle would fit both ways
      days.add(legs, 7, minutes=5, wait=200 if number else None)
    page = days.page()
    self.assertEqual((sorted(route['count'] for card in page['cards'] for route in card), page['on'], page['once']), ([3, 4], 8, 1))  # one in two drives
    self.assertEqual(page['on'] + page['once'], page['drives'])

  def test_stops_alone_make_no_route_and_end_none(self):
    first, second = ((4, 90), (1.5, 0), (1, 90)), ((4, 90), (2, 180))
    days = Days()
    for day in range(3):  # always with a stop: these are two ways
      days.add(first, day)
      days.add(second, day, wait=200)
    self.assertEqual(sorted(route['miles'] for card in days.page()['cards'] for route in card), [6.0, 6.5])

  def test_two_stops_and_the_drive_after(self):
    thirds = ((4, 90),), ((1.5, 0), (2, 90)), ((3, 90), (2, 180))
    days = Days()
    for day in range(3):
      days.add(WORK, day)
    for number, legs in enumerate(thirds):
      days.add(legs, 7, minutes=5, wait=None if not number else 240)
    days.add(HOME, 7, hour=9, wait=300)
    page = days.page()
    self.assertEqual((page['cards'][0][0]['count'], page['cards'][0][0]['trips'][0]['stops'], page['once']), (4, 2, 1))

  def test_a_recording_without_its_first_minutes(self):
    """It counts when the odometer says that the truck only stood until then."""
    for gap, counted in ((0, 4), (1, 4), (2, 3), (40, 3)):
      days = Days()
      for day in range(3):
        days.add(WORK, day)
      days.add(WORK, 7, gap=gap, late=True)
      page = days.page()
      self.assertEqual((page['cards'][0][0]['count'], page['without']), (counted, 4 - counted), gap)
    first = Days()
    first.add(WORK, 0, late=True)  # nothing is known of before
    self.assertEqual(first.page()['without'], 1)

  def test_drives_without_a_form_and_short_ones(self):
    days = Days()
    for day in range(5):
      days.add(WORK, day, known=day > 1)
      days.add(((1.9, 0),), day, hour=12)
    page = days.page()
    self.assertEqual((page['drives'], page['without'], page['on'], page['once'], page['least']), (5, 2, 3, 0, LEAST_MILES))

  def test_years_of_drives(self):
    chance, days = random.Random(1), Days()
    ways = [form([(chance.uniform(.7, 5), chance.uniform(0, 360)) for _ in range(4)], step=1.0) for _ in range(120)]
    for number in range(1500):
      own = chance.choice(ways[:3]) if number % 2 else chance.choice(ways)
      days.add(((own['miles'], 0),), number // 2, hour=7 + number % 12, known=False)
      days.ways[name(number)] = own
    page = days.page()
    self.assertEqual(page['on'] + page['without'] + 2 * page['twice'] + page['once'], 1500)
    self.assertLess(len(json.dumps(page)), 1_500_000)
    self.assertTrue(all(len(route['trips']) <= usual_routes.LISTED for card in page['cards'] for route in card))


class NameTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder, self.days = Path(folder.name), Days()
    for day in range(3):
      self.days.add(WORK, day)
    self.log = TripLog(lambda: FINGERPRINT, lambda: True, store=self.folder / 'trip-log.jsonl',
                       history=types.SimpleNamespace(root=self.folder, snapshot=lambda: {'routes': []}))
    self.take()

  def take(self):
    for record in self.days.lines[len(self.log.store.records):]:
      self.log._take({'kind': 'done', 'route': record['routeId'], 'files': record['segments'], 'summary': record, 'way': self.days.ways.get(record['routeId'])})

  def pages(self):
    return TruckPages(self.log, self.folder / 'fuel-prices.jsonl')

  def name(self, pages):
    return pages.page('routes', 'America/Boise')['routes']['cards'][0][0]['name']

  def test_a_name_stays_with_its_way(self):
    pages, route = self.pages(), name(0)
    self.assertIsNone(self.name(pages))
    self.assertEqual(pages.route({'route': route, 'name': ' To  work ', 'before': None}), {'saved': True, 'onlyOnTheComma': True})
    self.assertEqual(self.name(pages), 'To work')
    kept = (self.folder / 'route-names.jsonl').read_bytes()
    pages.route({'route': route, 'name': 'To work', 'before': None})  # sent once more
    self.assertEqual((self.folder / 'route-names.jsonl').read_bytes(), kept)
    with self.assertRaisesRegex(ValueError, 'changed since'):
      pages.route({'route': route, 'name': 'Other', 'before': None})
    for day in range(5, 9):
      self.days.add(WORK, day)
      self.days.add(SHOP, day, hour=12)
    self.take()
    pages = self.pages()  # after a restart, and with more drives
    self.assertEqual(self.name(pages), 'To work')
    with mock.patch('openpilot.starpilot.galaxy.truck_pages.MAX_DRIVES', 6):  # the drive it was given to is too old for the page
      self.assertEqual(self.name(self.pages()), 'To work')
    pages.route({'route': name(3), 'name': 'Office', 'before': 'To work'})
    self.assertEqual(self.name(pages), 'Office')
    pages.route({'route': name(0), 'name': None, 'before': 'Office'})
    self.assertIsNone(self.name(self.pages()))

  def test_strange_changes(self):
    pages, good = self.pages(), {'route': name(0), 'name': 'Work', 'before': None}
    for wrong in (None, [], 'x', {}, good | {'more': 1}, {'route': name(0), 'name': 'Work'}, good | {'route': name(77)}, good | {'route': None},
                  good | {'route': []}, good | {'name': ''}, good | {'name': 'x' * 25}, good | {'name': 7}, good | {'name': '\u202e'}, good | {'before': 'x'}):
      with self.assertRaises(ValueError, msg=repr(wrong)):
        pages.route(wrong)
    self.assertFalse((self.folder / 'route-names.jsonl').exists())

  def test_damaged_names_are_none(self):
    good = {'drive': name(0), 'kind': 'name', 'number': 2, 'name': 'Work'}
    (self.folder / 'route-names.jsonl').write_text('\n'.join(json.dumps(good | change) for change in (
      {}, {'name': 7, 'number': 9}, {'number': True, 'name': 'No'}, {'number': 0, 'name': 'No'}, {'number': 2.5, 'name': 'No'},
      {'kind': 'x', 'number': 9, 'name': 'No'}, {'drive': 5, 'number': 9})) + '\n{"kind"')
    self.assertEqual(self.name(self.pages()), 'Work')

  def test_a_full_disk_costs_the_form_and_not_the_drive(self):
    self.days.add(WORK, 3)
    with mock.patch.object(WayStore, 'append', side_effect=OSError(28, 'No space left on device')):
      self.take()
    self.assertEqual((len(self.log.store.records), len(self.log.forms())), (4, 3))

  def test_a_shorter_look_never_replaces_a_longer_one(self):
    route, before = name(0), self.log.forms()[name(0)]
    self.assertFalse(self.log.ways.keep(route, form(SHOP)))
    self.assertFalse(self.log.ways.keep(route, None))
    self.assertFalse(self.log.ways.keep(route, {'miles': 'x'}))
    self.assertEqual(WayStore(self.log.ways.path).records[route], before)
    self.assertTrue(self.log.ways.keep(route, form((*WORK, (3, 0)))))
    self.assertEqual(WayStore(self.log.ways.path).records[route]['miles'], 15.5)


class MergeTest(unittest.TestCase):
  def test_forms_from_another_computer_go_into_their_own_file(self):
    days = Days()
    for day in range(4):
      days.add(WORK, day)
    lines = '\n'.join(json.dumps(record | ({'way': days.ways[record['routeId']]} if number else {})) for number, record in enumerate(days.lines)).encode()
    for there in (0, 4):  # the drives themselves are new, or there already
      with tempfile.TemporaryDirectory() as folder:
        store = TripStore(Path(folder) / 'trip-log.jsonl')
        for record in days.lines[:there]:
          store.append(record)
        look = trip_merge.merge(store, lines, write=False)
        self.assertFalse((store.path.parent / 'ways.jsonl').exists())
        counts = trip_merge.merge(store, lines)
        self.assertEqual((counts['added'], counts['completed'], look['added'] + look['completed']), (4, 0, 4) if not there else (0, 3, 3))
        self.assertEqual(WayStore(store.path.with_name('ways.jsonl')).records, {drive: days.ways[drive] | {'drive': drive} for drive in list(days.ways)[1:]})
        self.assertNotIn(b'"way"', store.path.read_bytes())
        self.assertEqual(trip_merge.merge(store, lines), {'added': 0, 'completed': 0, 'there': 4, 'damaged': 0})


def recorded(legs, latitude, longitude, yaw=1.0, mph=60):
  """A whole drive as the recorder writes it, along these legs from this place on."""
  sharp = [leg[1] for leg in legs for _ in range(round(leg[0] / mph * 36000))]
  north, east, turn = 0.0, 0.0, [mean(sharp[max(0, index - 15):index + 15]) for index in range(len(sharp))]  # a corner takes three seconds
  items, count = drive([(5, {'mph': 0, 'gear': 0, 'cruise': False}), (len(turn) / 10, {'mph': mph}), (5, {'mph': 0, 'gear': 0, 'cruise': False})]), 0
  for item in items:
    if item.which() == 'can':
      degrees = turn[min(max(count - 50, 0), len(turn) - 1)]
      moving, count = 50 <= count < 50 + len(turn), count + 1
      north += moving * mph / 36000 * math.cos(math.radians(degrees))
      east += moving * mph / 36000 * math.sin(math.radians(degrees))
      fix = event('gpsLocationExternal', item.logMonoTime / 1e9 + .003)
      gps = fix.gpsLocationExternal
      gps.latitude, gps.longitude = latitude + north / 69, longitude + east / 69 / math.cos(math.radians(latitude))
      gps.hasFix, gps.altitude, gps.verticalAccuracy, gps.horizontalAccuracy = True, 1300.0, 4.0, 3.0
      gps.bearingDeg, gps.bearingAccuracyDeg = degrees % 360, 1.0
      gps.speed = mph / 2.237 if moving else 0.0
      yield fix
    elif item.which() == 'carControl':
      item.carControl.orientationNED = [0.0, .0063, math.remainder(math.radians(degrees) + yaw, math.tau)]
    yield item


def write(root, route, items, minutes=1):
  items = sorted(items, key=lambda item: item.logMonoTime)
  for number in range(99):
    own = [item for item in items if number * 60 * minutes <= item.logMonoTime / 1e9 - 100 < (number + 1) * 60 * minutes]
    if not own:
      return
    folder = root / f'{route}--{number}'
    folder.mkdir(parents=True)
    head = [item for item in items if item.which() == 'carParams'] if number else []
    (folder / 'rlog.zst').write_bytes(zstandard.ZstdCompressor(level=1).compress(b''.join(item.to_bytes() for item in [*head, *own])))


class RecordedTest(unittest.TestCase):
  LEGS = ((1.5, 90), (1, 0), (.6, -90))

  def test_the_form_out_of_a_recorded_drive_also_when_the_power_went(self):
    with tempfile.TemporaryDirectory() as folder:
      root = Path(folder)
      write(root / 'logs', name(1), recorded(self.LEGS, 40.0, -100.0))
      whole = DriveReader(root / 'logs', name(1))
      while whole.step():
        pass
      found = parse_way(whole.trip.form())
      self.assertAlmostEqual(found['miles'], 3.1, delta=.02)
      self.assertEqual((found['seconds'], found['late'], found['start']), (186, False, [-9, -10]))
      self.assertIsNotNone(apart(found, form(self.LEGS)))
      (root / 'states').mkdir()
      for _ in range(400):  # a new process after every few steps goes on from what was saved
        part = DriveReader(root / 'logs', name(1), root / 'states')
        worked = [part.step() for _ in range(7)]
        if not any(worked):
          break
        part.save()
        part.close()
      self.assertEqual(part.trip.form(), whole.trip.form())
      gone = TripSummary()
      gone.segment = 3
      for item in recorded(((1, 0),), 40.0, -100.0):
        gone.take(item.which(), item.to_bytes())
      self.assertTrue(gone.form()['late'])

  def test_a_hole_in_the_middle_is_no_fast_trip(self):
    """A log that is gone or damaged takes its minute out of the time. By the odometer nothing is missing, so the page can't see it."""
    items = list(recorded(self.LEGS, 40.0, -100.0))
    first = items[0].logMonoTime
    for holes, known in (((), True), (((60, 69),), True), (((60, 75),), False), (((60, 120),), False), (((30, 36), (90, 96)), False)):
      trip = TripSummary()
      for item in items:
        if not any(low <= (item.logMonoTime - first) / 1e9 < high for low, high in holes):
          trip.take(item.which(), item.to_bytes())
      self.assertEqual((trip.form() is not None, trip.way is not None), (known, True), holes)
      self.assertGreater(trip.result()['miles'], 2)

  def test_only_a_good_direction_counts(self):
    good = {'hasFix': True, 'speed': 20.0, 'bearingAccuracyDeg': 2.0, 'bearingDeg': 90.0}
    for change, counted in (({}, 1), ({'hasFix': False}, 0), ({'speed': 4.9}, 0), ({'bearingAccuracyDeg': 21.0}, 0), ({'bearingAccuracyDeg': 0.0}, 0)):
      trip = TripSummary()
      trip._compass(types.SimpleNamespace(**good))  # nothing of the truck was seen yet
      self.assertEqual(trip.way.open[2], 0)
      for item in drive([(1, {})]):
        trip.take(item.which(), item.to_bytes())
      trip._compass(types.SimpleNamespace(**good | change))
      self.assertAlmostEqual(trip.way.open[2], counted, msg=str(change))

  def test_a_fault_in_it_costs_the_form_and_nothing_else(self):
    lines = []
    for broken in (False, True):
      trip = TripSummary()
      for number, item in enumerate(recorded(((1, 0),), 40.0, -100.0)):
        trip.take(item.which(), item.to_bytes())
        if broken and number == 200:
          trip.way.cells = None
      lines.append(trip.result())
      self.assertEqual(trip.form() is None, broken)
    self.assertEqual(*lines)
    self.assertFalse([key for key in ('way', 'form', 'heading') if key in json.dumps(lines)])


def answers(latitude, longitude):
  """Four drives of one way from this place on, read by the real reader into the real trip log, and then every answer and file there is about the truck."""
  source = (Path(usual_routes.__file__).parent / 'server.py').read_text()
  paths = sorted(set(re.findall(r"'(/api/truck/[a-z/]+)'", source)))
  said = {}
  with comma() as it:
    log, tell = it.pages.trips, []
    it.local.drive_stats_source.snapshot = lambda *_, **__: {'schemaVersion': 1, 'state': 'ready', 'recentDrives': []}
    log.clock = it.pages.clock = lambda: datetime(FIRST.year, FIRST.month, FIRST.day, tzinfo=ZONE).timestamp() + 90 * 86400
    for number in range(4):
      items = [*recorded(RecordedTest.LEGS, latitude, longitude, yaw=number)]
      for item in items:
        if item.which() == 'clocks' and item.valid:
          item.clocks.wallTimeNanos += number * 86400 * 10**9
      write(it.root / 'logs', name(number), items, 5)
    (it.root / 'states').mkdir()
    work = Work(it.root / 'logs', it.root / 'states', tell.append)
    work.order(None, [name(number) for number in range(4)], {})
    while work.step():
      pass
    said['the reader'] = tell
    for answer in json.loads(json.dumps(tell)):
      if answer['kind'] == 'done':
        log._take(answer)
    cookie = ask(it.local, '/api/auth/session')[2]
    drives = [f'/api/truck/trips/report?drive={name(number)}' for number in range(4)]
    for path in (*paths, *drives, '/api/truck/trips?timezone=UTC', '/api/truck/year?year=2026', f'/api/truck/longtrips?trip={name(0)}',
                 '/api/truck/dashboard?after=0&filter=1'):
      said[path] = ask(it.local, path, cookie=cookie)[:2]
    said['files'] = {file.name: file.read_text() for file in it.root.glob('*.jsonl')}
    said['states'] = {file.name: file.read_bytes().hex() for file in (it.root / 'states').glob('*.state')}
  return said


class PlaceTest(unittest.TestCase):
  """Nothing about where the truck was is in any file or answer: the same drives somewhere else give the same bytes everywhere."""

  def test_the_same_drives_in_another_place_say_the_same(self):
    here, there = answers(-77.123456, 166.654321), answers(12.345678, -3.210987)
    self.assertEqual(set(here), set(there))
    read = {path: said[1] for path, said in here.items() if path.startswith('/api') and said[0] == 200}
    for page in TruckPages.NAMES:
      self.assertIn(f'/api/truck/{page}', read)
    for path in ('/api/truck/trips', '/api/truck/live', '/api/truck/parked', '/api/truck/drives', '/api/truck/dashboard?after=0&filter=1'):
      self.assertIn(path, read)
    self.assertIsNotNone(read[f'/api/truck/trips/report?drive={name(1)}']['drive'])
    self.assertEqual(read['/api/truck/routes']['routes']['cards'][0][0]['count'], 4)
    self.assertLessEqual({'trip-log.jsonl', 'ways.jsonl'}, set(here['files']))
    self.assertEqual(len(here['files']['ways.jsonl'].splitlines()), 4)
    self.assertEqual(len(here['states']), 4)
    for part in here:
      self.assertEqual(here[part], there[part], part)
    # And by itself: no number is one of the place's, however it is written.
    told = json.dumps({part: value for part, value in here.items() if part != 'states'})
    numbers = [abs(float(number)) for number in re.findall(r'-?\d+\.\d{2,}', told)]
    self.assertFalse([number for number in numbers for place in (77.123456, 166.654321) if abs(number - place) < .06])
    for digits in ('77123', '166654', '77.12', '166.65'):
      self.assertNotIn(digits, told)

  def test_the_forms_are_in_no_other_answer(self):
    said = answers(40.0, -100.0)
    for part, value in said.items():
      if part not in ('the reader', 'files', 'states', '/api/truck/routes'):
        self.assertFalse([word for word in ('"way', '"points": [[-', '"toward"', 'onlyOnTheComma') if word in json.dumps(value)], part)
    self.assertNotIn('points": [[', json.dumps(said['/api/truck/routes']))  # not even its own page gets them
    self.assertNotIn('"way"', said['files']['trip-log.jsonl'])

  def test_it_answers_only_a_direct_connection(self):
    with comma() as it:
      cookie = ask(it.local, '/api/auth/session')[2]
      path, days = '/api/truck/routes', Days()
      for day in range(3):
        days.add(WORK, day)
        it.pages.trips._take({'kind': 'done', 'route': name(day), 'files': 1, 'summary': days.lines[-1], 'way': days.ways[name(day)]})
      status, body = ask(it.local, path, cookie=cookie)[:2]
      self.assertEqual((status, body['onlyOnTheComma'], body['routes']['on']), (200, True, 3))
      login, gateway = it.sign_in()
      refused = (403, {'error': 'Usual routes only open with a direct connection to the comma', 'code': 'local_only'})
      change = {'route': name(0), 'name': 'Work', 'before': None}
      for prefix in it.prefixes:
        self.assertEqual(ask(it.remote, prefix + '/api/truck/health', cookie=login, **gateway)[0], 200)  # the login is real
        for query in ('', '?timezone=UTC', '?other=1'):
          self.assertEqual(ask(it.remote, prefix + path + query, cookie=login, **gateway)[:2], refused)
        self.assertEqual(ask(it.remote, prefix + path, change, cookie=login, **gateway)[:2],
                         (403, {'error': 'The name of a route can only be changed with a direct connection to the comma', 'code': 'local_only'}))
        self.assertEqual(ask(it.remote, prefix + path, cookie='nobody', **gateway)[0], 403)
        for other in (path + '/', path.replace('routes', '%72outes'), path.upper()):
          self.assertNotEqual(ask(it.remote, prefix + other, cookie=login, **gateway)[0], 200, other)
      for header in ('Forwarded', 'X-Forwarded-For', 'Via'):  # somebody passed it on
        self.assertEqual(ask(it.local, path, cookie=cookie, **{header: 'for=10.0.0.9'})[:2], refused, header)
      self.assertFalse((it.root / 'route-names.jsonl').exists())
      self.assertEqual(ask(it.local, path, change, cookie=cookie)[:2], (200, {'saved': True, 'onlyOnTheComma': True}))
      self.assertEqual(ask(it.local, path, cookie=cookie)[1]['routes']['cards'][0][0]['name'], 'Work')
      self.assertEqual(ask(it.local, path, change | {'name': 'x' * 99}, cookie=cookie)[:2], (400, {'error': 'Use 1 to 24 characters'}))

  def test_a_name_only_in_park(self):
    values, off = {'gear': 'D', 'odometerMiles': 149338.4}, [False]
    with comma(values=values, off=lambda: off[0]) as it:
      cookie, change = ask(it.local, '/api/auth/session')[2], {'route': name(0), 'name': 'Work', 'before': None}
      days = Days()
      for day in range(3):
        days.add(WORK, day)
        it.pages.trips._take({'kind': 'done', 'route': name(day), 'files': 1, 'summary': days.lines[-1], 'way': days.ways[name(day)]})
      for gear, permitted, status in (('D', False, 409), ('R', True, 409), ('N', True, 409), (None, False, 409), ('P', False, 200), (None, True, 200)):
        values['gear'], off[0] = gear, permitted
        self.assertEqual(ask(it.local, '/api/truck/routes', change, cookie=cookie)[0], status, (gear, permitted))


if __name__ == '__main__':
  unittest.main()
