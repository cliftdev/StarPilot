"""Truck health, Towing log and Fuel: made-up drives with known answers. What a drive itself says: test_truck_facts."""

from datetime import date, datetime, timedelta
import http.client
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from urllib.parse import quote
from zoneinfo import ZoneInfo

from openpilot.starpilot.galaxy import trip_merge, truck_pages
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.tests.test_trip_log import name, report, trip
from openpilot.starpilot.galaxy.tests.test_truck_facts import STANDING, facts, moment
from openpilot.starpilot.galaxy.trip_log import TRIP_VERSION, TripLog, TripStore, parse_record
from openpilot.starpilot.galaxy.trends import overview as trends_overview, slim
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages, drives, fuel, health, parse_facts, price_on, towing

ZONE = ZoneInfo('America/Boise')
FIRST = date(2026, 10, 5)  # a Monday
PRICE = [(FIRST, 4.0)]


def part(miles=10.0, gallons=.7, seconds=1200, **changes):
  return {'seconds': seconds, 'miles': miles, 'gallons': gallons, 'idleSeconds': 60, 'brakingSeconds': 0, 'hardSeconds': 0, 'gears': [10, 20, 30, 40, 50, 60],
          'coolantF': 190.0,
          'outsideF': 50.0, 'coolantMaxF': 200, 'oilMaxF': 205, 'transmissionMaxF': 170, 'boostMaxPsi': 20, 'torqueMaxLbFt': 500, 'horsepowerMax': 200,
          'rpmMax': 2000,
          'speedMaxMph': 70} | changes


def truck(whole=None, **changes):
  """What truck_facts says about ten uneventful miles after a night."""
  return {'whole': part(**(whole or {})), 'tow': None, 'coolantF': 191.0, 'warmSeconds': 900, 'oilF': 192.0, 'transmissionF': 165.0, 'batteryV': 14.1,
          'batteryStartV': 11.8,
          'oilIdle': 54.0, 'oilCruise': 87.0, 'tiresStart': [60, 60, 60, 60], 'tiresFilled': [False] * 4, 'outsideStartF': 60, 'parkedMinutes': 700,
          'defStart': 60, 'defEnd': 60,
          'filterStart': 1, 'filterEnd': 1, 'cleaningSeconds': 0, 'cleaningMiles': 0.0, 'oilLife': 80, 'oilHours': 90, 'oilMiles': 3000,
          'steady': [[0, 0], [0, 0], [0, 0], [4.0, .2], [2.0, .1], [0, 0]], 'steadyTow': None, 'cold': [300, 2.0, .3], 'hot': [900, 8.0, .4],
          'gaugeStart': 20.0, 'gaugeEnd': 19.0, 'fill': None} | changes


def day(number, hour=8):
  return datetime(FIRST.year, FIRST.month, FIRST.day, hour, tzinfo=ZONE).timestamp() + number * 86400


def line(number, on=None, changes=None, **own):
  """A drive as the trip log writes it: one a day, ten miles, no gaps between them. changes: what the truck says differently."""
  return trip(name(number), startTime=day(number if on is None else on), gallons=.7, truck=truck(**(changes or {})), coolantStartF=50) | own


def parsed(*lines):
  return [parse_record(json.dumps(item).encode()) for item in lines]


def ready(*lines):
  return drives(parsed(*lines), ZONE)


def today(trips):
  return trips[-1]['day']


def lines(count, change=lambda number: {}, **own):
  return [line(number, changes=change(number), **own) for number in range(count)]


class ParseTest(unittest.TestCase):
  def test_damaged_or_impossible_is_unknown(self):
    good = parse_facts(json.dumps(truck()))
    self.assertEqual((good['coolantF'], good['whole']['miles'], good['tow'], good['steady'][3]), (191.0, 10.0, None, [4.0, .2]))
    for text in (None, '', '{', '[]', '7', 'null'):
      self.assertIsNone(parse_facts(text), text)
    for key in good:
      for wrong in ('x', [], {}, True, -999, 1e99, None, [None], [[1]], {'miles': 'x'}):
        value = parse_facts(json.dumps(truck() | {key: wrong}))
        self.assertEqual({other for other in good if value[other] != good[other]} - {key}, set())
        self.assertIn(value[key], (None, [], [None] * 4, [False] * 4, {'oil': None, 'transmission': None}, {'alone': None, 'tow': None},
                                   *([parse_facts('{"tow":{}}')['tow'] | {'miles': None}] if key in ('whole', 'tow') else [])),
                      (key, wrong))
    self.assertIsNone(parse_facts('{"coolantF":NaN}')['coolantF'])

  def test_every_page_survives_every_damage(self):
    for key in truck():
      for wrong in (None, 'x', [], {}, -1, 1e300, [[]] * 6, [1, 2, 3, 4]):
        trips = ready(*lines(12), *[line(number, truck=truck() | {key: wrong}) for number in range(12, 25)])
        for body in (health(trips, today(trips)), towing(trips, PRICE), fuel(trips, PRICE, today(trips))):
          json.dumps(body, allow_nan=False)

  def test_a_drive_that_does_not_know_its_distance_counter_is_still_in_its_place(self):
    trips = ready(line(1), line(2), line(9, counterStart=None, counterEnd=None), line(5), line(3, startTime=None, counterStart=None, counterEnd=None))
    self.assertEqual([item['id'] for item in trips], [name(number) for number in (1, 2, 5, 9)])

  def test_drives_of_an_older_version_and_ones_without_a_clock(self):
    old = trip(name(1), startTime=None, truck=None, gallons=None, miles=5.0, towMiles=3.0)
    trips = ready(old, line(2))
    self.assertEqual([(item['id'], item['time'], item['day'], item['tow'], item['towMiles']) for item in trips],
                     [(name(1), None, FIRST + timedelta(days=2), None, 3.0), (name(2), '08:00', FIRST + timedelta(days=2), None, 0.0)])
    self.assertEqual(ready(old), [])  # nobody knows which day it was
    row = towing(trips, PRICE)['drives'][0]
    self.assertEqual((row['miles'], row['time'], {row[key] for key in ('mpg', 'cost', 'gallons', 'coolantMaxF', 'seconds', 'gears')}), (3.0, None, {None}))


class TireTest(unittest.TestCase):
  def page(self, *lines_, after=0):
    trips = ready(*lines_)
    return health(trips, today(trips) + timedelta(days=after))['tires']

  def states(self, *lines_, **options):
    return [row['state'] for row in self.page(*lines_, **options)['rows']]

  def test_too_few_cold_starts_say_nothing(self):
    leak = lambda number: {'tiresStart': [60, 60, 60, 60 - number // 2]}  # noqa: E731
    self.assertEqual(self.states(*lines(7, leak)), ['early'] * 4)
    self.assertEqual([row['starts'] for row in self.page(*lines(30, lambda number: leak(number % 9) | {'parkedMinutes': 60}))['rows']], [0] * 4)
    warm = self.page(*lines(30, coolantStartF=150))  # the truck repeats the minutes parked when a new recording starts without a stop
    self.assertEqual([(row['starts'], row['state'], row['psi']) for row in warm['rows']], [(0, 'unknown', None)] * 4)

  def test_without_new_values_the_pressure_is_unknown(self):
    gone = lambda number: {'tiresStart': [60, 60, 60, 60 if number < 20 else None]}  # noqa: E731
    self.assertEqual(self.states(*lines(24, gone)), ['steady'] * 4)
    page = self.page(*lines(25, gone))
    self.assertEqual([row['state'] for row in page['rows']], ['steady'] * 3 + ['unknown'])
    self.assertEqual(page['rows'][3]['last'], (FIRST + timedelta(days=19)).isoformat())
    self.assertEqual(self.states(*lines(25, lambda number: {'tiresStart': [60 if number < 20 else None] * 4})), ['unknown'] * 4)
    self.assertEqual(self.states(*lines(25, lambda number: {'outsideStartF': 60 if number < 20 else None})), ['unknown'] * 4)
    self.assertEqual([self.states(*lines(20), after=days)[0] for days in (21, 22)], ['steady', 'unknown'])  # the truck stood there
    self.assertEqual(self.states(*lines(20), *[line(number, changes={'parkedMinutes': 30}) for number in range(20, 45)]), ['unknown'] * 4)

  def test_much_less_than_before_is_said_at_once(self):
    for count in (1, 2, 3, 4):  # however many of them
      nail = lambda number, count=count: {'tiresStart': [45 if tire < count and number == 39 else 60 for tire in range(4)]}  # noqa: E731
      page = self.page(*lines(40, nail))
      self.assertEqual([(row['state'], row['psi'], row['before']) for row in page['rows']], [('low', 45, 60)] * count + [('steady', 60, None)] * (4 - count))
    for psi, state in ((56, 'low'), (57, 'steady')):
      self.assertEqual(self.states(*lines(20, lambda number, psi=psi: {'tiresStart': [psi if number == 19 else 60, 60, 60, 60]}))[0], state)
    self.assertEqual(self.states(*lines(2, lambda number: {'tiresStart': [60 - 6 * number, 60, 60, 60]})), ['low'] + ['early'] * 3)
    once = lambda number: {'tiresStart': [45 if number == 15 else 60, 60, 60, 60]}  # noqa: E731
    self.assertEqual([self.states(*lines(count, once))[0] for count in range(15, 26)], ['steady', 'low'] + ['steady'] * 9)  # pumped up or a wrong value
    weeks_later = [*lines(30), line(45, changes={'tiresStart': [60, 60, 60, 52]})]
    self.assertEqual(self.states(*weeks_later)[3], 'low')
    pumped = lambda number: {'tiresStart': [60 if number < 10 else 80 if number < 13 else 70, 60, 60, 60]}  # noqa: E731
    self.assertEqual(self.states(*lines(14, pumped))[0], 'low')  # against the pressure since the air was added

  def test_air_let_out_is_no_leak(self):
    for psi in (56, 45):
      for count in (1, 2, 4):
        change = lambda number, psi=psi, count=count: {'tiresStart': [psi if tire < count and number >= 20 else 60 for tire in range(4)]}  # noqa: E731
        since = (FIRST + timedelta(days=20)).isoformat()
        found = [(self.page(*lines(number, change))['rows'][0]) for number in range(21, 60)]
        self.assertEqual([row['state'] for row in found], ['low'] * 2 + ['lowered'] * 37, (psi, count))  # it stays lower until somebody adds air
        self.assertEqual({(row['drop'], row['since']) for row in found[2:]}, {(psi - 60, since)})
        # The mark in the curve only comes once nothing can change it any more.
        self.assertEqual([(row['changed'], row['added']) for row in found], [(None, None)] * 7 + [(since, False)] * 32)
        self.assertEqual({row['before'] for row in found[:2]}, {60})
    little = lambda number: {'tiresStart': [60 if number < 20 else 57, 60, 60, 60]}  # noqa: E731
    found = [self.page(*lines(number, little))['rows'][0] for number in range(21, 60)]
    self.assertEqual([row['state'] for row in found], ['steady', 'low'] + ['lowered'] * 37)
    self.assertEqual({row['since'] for row in found[2:]}, {(FIRST + timedelta(days=20)).isoformat()})  # the day it happened, not the one it was certain
    # Let out in two halves it looks like a leak, but it doesn't stay one for good.
    halves = lambda number: {'tiresStart': [60 if number < 20 else 58 if number < 24 else 56, 60, 60, 60]}  # noqa: E731
    states = [self.states(*lines(number, halves))[0] for number in range(21, 70)]
    self.assertEqual((set(states[5:]) <= {'leak', 'lowered'}, set(states[26:])), (True, {'lowered'}))
    everywhere = lambda number: {'tiresStart': [60 if number < 20 else 58 if number < 24 else 56] * 4}  # noqa: E731
    self.assertEqual(self.states(*lines(60, everywhere)), ['lowered'] * 4)
    # A nail: much lower at once, and it is called that for as long as nobody knows whether it goes on.
    for first in (12, 30):
      def nail(number, first=first):
        return {'tiresStart': [60, 60, 45 if number >= first else 60, 60]}
      self.assertEqual([self.states(*lines(first + count, nail))[2] for count in range(6)], ['steady', 'low', 'low', 'lowered', 'lowered', 'lowered'])
    # Air was added on the way, and the next morning there is less than ever: nothing to compare with yet.
    filled = lambda number: {'tiresStart': [60 if number < 20 else 50, 60, 60, 60], 'tiresFilled': [number == 19, False, False, False]}  # noqa: E731
    self.assertEqual([self.states(*lines(number, filled))[0] for number in (19, 21, 27, 28, 40)], ['steady', 'early', 'early', 'steady', 'steady'])
    # And once more after air was let out.
    again = lambda number: {'tiresStart': [60 if number < 20 else 50 if number < 26 else 40, 60, 60, 60]}  # noqa: E731
    self.assertEqual([self.page(*lines(number, again))['rows'][0]['state'] for number in range(24, 32)], ['lowered'] * 3 + ['low'] * 2 + ['lowered'] * 3)
    row = self.page(*lines(60, again))['rows'][0]  # how much is missing counts from the full tire, since the day the first part was gone
    self.assertEqual((row['state'], row['drop'], row['since'], row['changed']),
                     ('lowered', -20.0, *((FIRST + timedelta(days=day)).isoformat() for day in (20, 26))))
    sooner = lambda number: {'tiresStart': [60 if number < 20 else 45 if number < 25 else 40, 60, 60, 60]}  # noqa: E731
    self.assertEqual([self.states(*lines(number, sooner))[0] for number in (25, 26)], ['lowered', 'low'])  # a nail soon after it
    sinking = lambda number: {'tiresStart': [max(58, 60 - number // 8) if number < 30 else 50, 60, 60, 60]}  # noqa: E731
    for number in (35, 60):
      row = self.page(*lines(number, sinking))['rows'][0]
      self.assertEqual((row['state'], row['drop'], row['since']), ('lowered', -10.0, (FIRST + timedelta(days=30)).isoformat()))
    # A leak that begins later is found, and so is one that goes on after a sudden loss.
    later = lambda number: {'tiresStart': [60 if number < 20 else 50 - max(0, number - 30) // 3, 60, 60, 60]}  # noqa: E731
    row = self.page(*lines(45, later))['rows'][0]  # it lost four psi since then, not fourteen
    self.assertEqual((row['state'], row['drop'], row['since']), ('leak', -4.0, (FIRST + timedelta(days=20)).isoformat()))
    both = lambda number: {'tiresStart': [60 - number // 6 if number < 30 else 45 - max(0, number - 40) // 3, 60, 60, 60]}  # noqa: E731
    row = self.page(*lines(55, both))['rows'][0]  # it leaked, was let out, and goes on leaking
    self.assertEqual((row['state'], row['drop'], row['since']), ('leak', -4.0, (FIRST + timedelta(days=30)).isoformat()))
    stopped = lambda number: {'tiresStart': [60 if number < 20 else 50 - min(5, max(0, number - 30) // 3), 60, 60, 60]}  # noqa: E731
    row = self.page(*lines(75, stopped))['rows'][0]
    self.assertEqual((row['state'], row['drop'], row['since']), ('lowered', -15.0, (FIRST + timedelta(days=20)).isoformat()))
    on = lambda number: {'tiresStart': [60 if number < 20 else 52 - (number - 20), 60, 60, 60]}  # noqa: E731
    states = [self.states(*lines(number, on))[0] for number in range(21, 32)]
    self.assertNotIn('lowered', states[3:])
    self.assertNotIn('steady', states)
    self.assertEqual(states[-1], 'leak')

  def test_a_fall_in_the_first_week(self):
    day = lambda number: (FIRST + timedelta(days=number)).isoformat()  # noqa: E731
    for psi, count, expected in (((60, 60, 60, 60, 57, 57, 57), 7, ('lowered', -3.0, day(4))),  # in one step
                                 ((60, 60, 60, 60, 60, 57, 55), 12, ('lowered', -5.0, day(6))),  # over two mornings
                                 ((60, 60, 60, 57, 57, 57, 59), 10, ('steady', -1.0, day(0))),  # and nearly back
                                 ((60, 60, 60, 57, 57, 57, 59), 9, ('lowered', -1.2, day(3))),  # one more morning has to show it
                                 (tuple(range(60, 40, -2)), 7, ('leak', -10.0, day(0)))):  # every morning a little
      row = self.page(*lines(count, lambda number, psi=psi: {'tiresStart': [psi[min(number, len(psi) - 1)], 60, 60, 60]}))['rows'][0]
      self.assertEqual((row['state'], row['drop'], row['since']), expected, psi)

  def test_a_tire_that_fell_is_never_steady_again_before_the_air_is_back(self):
    # A psi in five to thirty cold starts: with only the last weeks in view the slow ones were called steady again and again.
    for starts in (5, 14, 30):
      for leaking in ((0,), (0, 1, 2, 3)):
        def leak(number, starts=starts, leaking=leaking):
          return {'tiresStart': [60 - (number // starts if index in leaking else 0) for index in range(4)]}
        rows = [self.page(*lines(number, leak))['rows'][0] for number in range(starts * 5, starts * 12, starts)]
        self.assertLessEqual({row['state'] for row in rows}, {'leak', 'lowered'}, (starts, leaking))
        self.assertLessEqual(max(abs(row['drop'] - (row['psi'] - 60)) for row in rows), 1)
    # It holds still at 56: lower, by how much and since when. Two psi up isn't enough, three psi or a filled tire is.
    for psi, expected in ((58, 'lowered'), (59, 'steady'), (60, 'steady')):
      still = lambda number, psi=psi: {'tiresStart': [max(56, 60 - number // 8) if number < 80 else psi, 60, 60, 60]}  # noqa: E731
      rows = [self.page(*lines(count, still))['rows'][0] for count in (80, 95)]
      self.assertEqual([row['state'] for row in rows], ['lowered', expected], psi)
      self.assertEqual((rows[0]['drop'], rows[0]['since']), (-4.0, (FIRST + timedelta(days=25)).isoformat()))
    # Three odd mornings are not enough, five are.
    for odd in (3, 5):
      lucky = lambda number, odd=odd: {'tiresStart': [60 if number < 20 else 58.9 if 40 <= number < 40 + odd else 57, 60, 60, 60]}  # noqa: E731
      self.assertEqual(self.states(*lines(60, lucky))[0], 'lowered' if odd == 3 else 'steady')
    # A step of three psi, scattered as the real mornings are: the first one after it is still halfway.
    halfway = (59.6,) * 15 + (60.2, 60.2, 59.4, 60.6, 59.5, 58.4, 56.7, 56.6, 57.4, 57.6, 57.7, 56.5, 57.1)
    self.assertEqual([self.states(*lines(count, lambda number: {'tiresStart': [halfway[number] if number < len(halfway) else 57, 60, 60, 60]}))[0]
                      for count in (28, 60)], ['lowered'] * 2)
    chance = lambda number: {'tiresStart': [60 if number < 20 else 59 if number == 21 else 57, 60, 60, 60]}  # noqa: E731
    row = self.page(*lines(60, chance))['rows'][0]  # one odd morning right after the step
    self.assertEqual((row['state'], row['since']), ('lowered', (FIRST + timedelta(days=20)).isoformat()))
    # In small steps, too: within a psi of where it was is back.
    slowly = lambda number: {'tiresStart': [max(56, 60 - number // 8) if number < 80 else min(59, 56 + (number - 80) // 4), 60, 60, 60]}  # noqa: E731
    self.assertEqual([self.states(*lines(count, slowly))[0] for count in (85, 90, 96)], ['lowered', 'lowered', 'steady'])
    twice = lambda number: slowly(number) if number < 110 else {'tiresStart': [max(56, 59 - (number - 110) // 4), 60, 60, 60]}  # noqa: E731
    self.assertIn(self.states(*lines(135, twice))[0], ('leak', 'lowered'))  # and the next fall is found as well

  def test_whatever_the_tires_do_a_row_is_whole(self):
    seen = set()
    for seed in range(250):
      chance, psi, trips = random.Random(seed), [60.0] * 4, []
      for number in range(chance.randrange(5, 60)):
        moves = [chance.choice((0, 0, 0, chance.gauss(0, .5), chance.choice((-15, -4, -2.6, 3, 20)) * (chance.random() < .2))) for _ in psi]
        psi = [max(5, min(120, one + move)) for one, move in zip(psi, moves, strict=True)]
        trips.append(line(number, changes={'tiresStart': [None if chance.random() < .05 else round(one) for one in psi],
                                          'tiresFilled': [chance.random() < .03 for _ in psi]}))
      for row in self.page(*trips)['rows']:
        seen.add(row['state'])
        if row['state'] in ('leak', 'lowered'):
          self.assertTrue(row['since'] is not None and row['drop'] is not None and row['drop'] <= -1.2, (seed, row))
        if row['state'] == 'low':
          self.assertGreater(row['before'], row['psi'], (seed, row))
    self.assertEqual(seen, {'low', 'leak', 'lowered', 'early', 'steady'})

  def test_tires_falling_away_from_the_others_are_named(self):
    for leaking in ((0,), (3,), (1, 2), (0, 1, 3)):
      def leak(number, leaking=leaking):
        return {'tiresStart': [60 - (number // 4 if index in leaking else 0) for index in range(4)]}
      page = self.page(*lines(16, leak))
      self.assertEqual([row['state'] for row in page['rows']], ['leak' if index in leaking else 'steady' for index in range(4)])
      row = page['rows'][leaking[0]]
      self.assertEqual((row['psi'], row['drop'], row['since']), (57, -3.0, FIRST.isoformat()))
      self.assertEqual(self.states(*lines(12, leak)), ['steady'] * 4)  # two psi can be the sensor's own steps

  def test_cold_weather_is_no_leak(self):
    def winter(number):
      outside = 90 - 5 * number
      return {'outsideStartF': outside, 'tiresStart': [round((60 + 12.2) * (460 + outside) / 520 - 12.2)] * 4}
    page = self.page(*lines(18, winter))
    self.assertEqual([row['state'] for row in page['rows']], ['steady'] * 4)
    self.assertLessEqual(max(max(abs(row['drop']), abs(row['psi'] - 60)) for row in page['rows']), 1)  # the sensor shows whole psi

  def test_real_mornings_of_a_tire_that_held_its_air(self):
    # Three starts at each end and 1.5 psi called the fourth tire leaking here.
    outside = (66, 66, 65, 66, 66, 66, 64, 64, 66, 63, 63, 61, 63, 63, 63, 64, 64, 59, 61, 61, 57, 59, 57)
    psi = ((62, 62, 58, 58), (61, 62, 57, 57), (62, 62, 57, 58), (62, 62, 57, 57), (61, 61, 57, 58), (62, 62, 57, 57), (61, 61, 57, 57), (62, 61, 58, 57),
           (62, 61, 57, 57),
           (62, 61, 57, 56), (61, 61, 57, 56), (61, 61, 57, 57), (61, 61, 57, 57), (61, 61, 56, 57), (62, 61, 57, 57), (61, 61, 57, 56), (61, 61, 57, 57),
           (60, 62, 57, 56),
           (61, 61, 57, 56), (61, 61, 56, 56), (60, 61, 55, 56), (60, 60, 56, 56), (60, 60, 56, 56))
    for count in range(1, len(psi) + 1):
      page = self.page(*lines(count, lambda number: {'outsideStartF': outside[number], 'tiresStart': list(psi[number])}))
      self.assertEqual([(row['state'], row['changed']) for row in page['rows']], [('early' if count < 8 else 'steady', None)] * 4, count)

  def test_an_odd_morning_long_after_air_was_let_out_is_nothing_new(self):
    odd = lambda number: {'tiresStart': [60 if number < 20 else 43 if number == 50 else 45] * 4}  # noqa: E731
    self.assertEqual([self.states(*lines(count, odd)) for count in (50, 51, 52)], [['lowered'] * 4] * 3)

  def test_a_tire_that_got_air_says_nothing_about_the_others(self):
    # Three go down with the weather and one was filled: they are only compared with those that weren't.
    fall = lambda number: 60 - min(3, number // 5)  # noqa: E731
    for filled in ((3,), (1, 2, 3)):
      def cold(number, filled=filled):
        return {'tiresStart': [70 if tire in filled and number >= 10 else fall(number) for tire in range(4)]}
      page = self.page(*lines(24, cold))
      self.assertEqual([(row['state'], row['drop']) for row in page['rows'][:4 - len(filled)]], [('steady', -3.0)] * (4 - len(filled)), filled)
    much = lambda number: {'tiresStart': [60 - min(4, number // 5), *[70 if number >= 10 else 60] * 3]}  # noqa: E731
    self.assertEqual(self.states(*lines(26, much))[0], 'leak')  # so much is no weather
    alone = lambda number: {'tiresStart': [fall(number), 60, 60, 70 if number >= 10 else 60]}  # noqa: E731
    self.assertEqual(self.states(*lines(24, alone)), ['leak'] + ['steady'] * 3)

  def test_all_four_together_also_when_one_of_them_fell_in_steps(self):
    def leak(number):
      return {'tiresStart': [60 - number // 5, 60 - number // 5, 60 - number // 5, 60 - 3 * (number // 15)]}
    for count in range(24, 60):
      self.assertNotIn('steady', self.states(*lines(count, leak)), count)
    at_once = lambda number: {'tiresStart': [*[60 - number // 8] * 3, 60 if number < 20 else 56]}  # noqa: E731
    self.assertEqual(self.states(*lines(31, at_once)), ['leak'] * 3 + ['lowered'])

  def test_all_four_together(self):
    self.assertEqual(self.states(*lines(16, lambda number: {'tiresStart': [60 - number // 4] * 4})), ['leak'] * 4)
    self.assertEqual(self.states(*lines(12, lambda number: {'tiresStart': [60 - number // 4] * 4})), ['steady'] * 4)  # that much can be the weather

  def test_air_starts_a_new_count(self):
    def pumped(number, seen=True):
      return {'tiresStart': [60, 60, 60, 56 if number < 10 else 60], 'tiresFilled': [False, False, False, seen and number == 9]}
    for seen in (True, False):  # with the comma off nobody sees the pump, but the step stays
      rows = self.page(*lines(14, lambda number, seen=seen: pumped(number, seen)))['rows']
      self.assertEqual((rows[3]['state'], rows[3]['starts'], rows[3]['drop'], rows[0]['starts']), ('early', 4, None, 14))
      self.assertEqual((rows[3]['changed'], rows[3]['added']), ((FIRST + timedelta(days=9 if seen else 10)).isoformat(), True))
      self.assertIsNone(rows[0]['changed'])
    row = self.page(*lines(28, lambda number: {'tiresStart': [60, 60, 60, 56 if number < 10 else 60 - (number - 10) // 5]}))['rows'][3]
    self.assertEqual((row['state'], row['drop']), ('leak', -3.0))  # and a leak after the air is found again
    twice = self.page(*lines(40, lambda number: {'tiresStart': [60, 60, 60, 52 if number < 8 else 56 if number < 24 else 60],
                                                 'tiresFilled': [False, False, False, number == 23]}))['rows'][3]
    self.assertEqual((twice['changed'], twice['starts']), ((FIRST + timedelta(days=23)).isoformat(), 16))  # the last air counts
    one = self.page(*lines(20, lambda number: {'tiresStart': [60, 60, 60, 64 if number == 10 else 60]}))['rows'][3]  # one start in the sun
    self.assertEqual((one['changed'], one['state']), (None, 'steady'))


class HealthTest(unittest.TestCase):
  def page(self, *lines_):
    trips = ready(*lines_)
    return health(trips, today(trips))

  def test_temperatures_against_before(self):
    for degrees, change in ((0, 0), (4, 4), (-4, -4)):
      page = self.page(*lines(30, lambda number, degrees=degrees: {'coolantF': 191.0 + number % 3 + (degrees if number >= 20 else 0)}))['coolant']
      self.assertAlmostEqual(page['change'], change, delta=1)
    self.assertIsNone(self.page(*lines(19))['coolant']['change'])
    # Only against drives when it was as warm outside: a summer is no fault, and one is still seen in it.
    def seasons(number, fault=0):
      outside = 40 if number < 30 or number >= 70 else 85
      return {'coolantF': 190.0 + (outside - 40) / 5 + (fault if number >= 65 else 0), 'whole': {'outsideF': outside}}
    for count, change in ((30, 0), (35, None), (40, None), (50, 0), (65, 0), (75, None), (80, 0)):
      self.assertEqual(self.page(*lines(count, seasons))['coolant']['change'], change, count)
    self.assertEqual(self.page(*lines(70, lambda number: seasons(number, 6)))['coolant']['change'], 3)  # five of the last ten
    self.assertEqual(self.page(*lines(80, lambda number: seasons(number, 6)))['coolant']['change'], 6)
    self.assertIsNone(self.page(*lines(40, lambda number: {'whole': {'outsideF': None}}))['coolant']['change'])
    none = self.page(*lines(3, lambda number: {'coolantF': None, 'whole': {'coolantMaxF': None}}))['coolant']
    self.assertEqual((none['usual'], none['highest'], none['highestDay'], none['weeks']), (None, None, None, [{'usual': None, 'highest': None}]))

  def test_the_highest_and_when(self):
    page = self.page(*lines(9, lambda number: {'whole': {'coolantMaxF': 215 if number == 4 else 200}, 'tow': part(coolantMaxF=215) if number == 4 else None}))
    self.assertEqual([page['coolant'][key] for key in ('highest', 'highestDay', 'highestTow')], [215, (FIRST + timedelta(days=4)).isoformat(), True])
    self.assertEqual([week['highest'] for week in page['coolant']['weeks']], [215, 200])
    self.assertFalse(page['oilTemperature']['highestTow'])
    # It wasn't the trailer when it was hotter before or after it on the same drive.
    page = self.page(*lines(9, lambda number: {'whole': {'coolantMaxF': 215 if number == 4 else 200}, 'tow': part(coolantMaxF=199) if number == 4 else None}))
    self.assertEqual([page['coolant'][key] for key in ('highest', 'highestTow')], [215, False])

  def test_oil(self):
    page = self.page(*lines(30, lambda number: {'oilMiles': 14000 + 40 * number if number < 20 else 40 * (number - 20),
                                                'oilLife': 6 if number < 20 else 98}))['oil']
    self.assertEqual((page['life'], page['miles'], page['changed'], page['left'], page['pressure']),
                     (98, 360, (FIRST + timedelta(days=20)).isoformat(), 14600, 'same'))
    # 15,000 miles in all. If the truck ever counts faster than that, its percentage decides.
    for miles, life, left in ((3000, 80, 12000), (3847, 75, 11200), (3920, 75, 11100), (0, 100, 15000), (15400, 0, 0), (3000, 60, 4400), (300, 60, None),
                              (3000, 97, None)):
      self.assertEqual(self.page(line(0, changes={'oilMiles': miles, 'oilLife': life}))['oil']['left'], left, (miles, life))
    for factor, word in ((.9, 'lower'), (1.1, 'higher'), (.97, 'same')):
      page = self.page(*lines(30, lambda number, factor=factor: {'oilCruise': 87.0 * (factor if number >= 20 else 1)}))['oil']
      self.assertEqual((page['pressure'], round(page['pressureChange'], 2)), (word, round(abs(1 - factor), 2)))
    self.assertEqual((self.page(line(0))['oil']['pressure'], self.page(line(0, changes={'oilLife': None}))['oil']), (None, None))

  def test_battery(self):
    page = lambda change, count=30: self.page(*lines(count, change))['battery']  # noqa: E731
    self.assertEqual([page(lambda number: {})[key] for key in ('verdict', 'charging', 'start', 'lowest')], ['same', 14.1, 11.8, 11.8])
    self.assertEqual([page(lambda number, volts=volts: {'batteryV': volts if number >= 20 else 14.1})['verdict'] for volts in (13.5, 13.7)],
                     ['lower', 'same'])
    # The lowest at a start goes with the cold and the time it stood, and the engine runs already. It is shown and never judged.
    low = page(lambda number: {'batteryStartV': 10.0 if number >= 25 else 11.8})
    self.assertEqual((low['verdict'], low['start'], low['lowest'], low['lowestDay']), ('same', 10.0, 10.0, (FIRST + timedelta(days=25)).isoformat()))
    never = page(lambda number: {'parkedMinutes': 30})
    self.assertEqual((never['start'], never['lowest'], never['lowestDay']), (None, None, None))
    self.assertEqual((page(lambda number: {}, 5)['verdict'], page(lambda number: {'batteryV': None})['verdict']), (None, None))

  def test_fluid_for_the_exhaust(self):
    level = lambda number: 60 - 2 * number if number < 10 else 90 - 2 * (number - 10)  # noqa: E731
    page = self.page(*lines(16, lambda number: {'defStart': level(number), 'defEnd': level(number)}))['fluid']
    self.assertEqual([page[key] for key in ('percent', 'filled', 'used', 'usedMiles')], [80, (FIRST + timedelta(days=10)).isoformat(), 10, 50])
    for used, shown in ((4, None), (5, 5)):
      page = self.page(line(0, changes={'defEnd': 60}), line(1, changes={'defEnd': 60 - used}))['fluid']
      self.assertEqual((page['used'], page['usedMiles']), (shown, shown and 10))
    slow = self.page(*lines(4, lambda number: {'defStart': 40, 'defEnd': 40 if number < 2 else 88}))['fluid']
    self.assertEqual((slow['filled'], slow['used'], slow['usedMiles']), ((FIRST + timedelta(days=2)).isoformat(), None, None))
    moving = self.page(*lines(9, lambda number: {'defStart': 60 + 3 * (number % 2), 'defEnd': 60 + 3 * (number % 2)}))['fluid']  # it moves in its tank
    self.assertEqual((moving['percent'], moving['filled']), (60, None))
    self.assertIsNone(self.page(line(0, changes={'defEnd': None}))['fluid'])

  def test_cleanings_of_the_exhaust_filter(self):
    busy = {5: 300, 6: 200, 8: 400, 38: 900}
    def change(number):  # from three miles into the drive to its sixth, the last time from five
      seconds = busy.get(number, 0)
      return {'filterEnd': number % 5, 'cleaningSeconds': seconds, 'cleaningMiles': seconds / 100,
              'cleaningFrom': (5.0 if number == 72 else 3.0) if seconds else None, 'cleaningUntil': 6.0 if seconds else None}
    page = self.page(*lines(42, change))['filter']
    self.assertEqual(page['cleanings'], [{'first': '2026-11-12', 'last': '2026-11-12', 'seconds': 900, 'miles': 9, 'drives': 1, 'open': False},
                                         {'first': '2026-10-10', 'last': '2026-10-13', 'seconds': 900, 'miles': 9, 'drives': 3, 'open': False}])
    self.assertEqual((page['step'], page['every'], page['ago']), (1, None, 34))  # one stretch between two of them says nothing yet
    busy[72] = 900
    page = self.page(*lines(74, change))['filter']
    self.assertEqual((page['every'], page['ago'], len(page['cleanings'])), (336, 14, 3))
    self.assertEqual({key: self.page(line(0))['filter'][key] for key in ('every', 'ago', 'cleanings')}, {'every': None, 'ago': None, 'cleanings': []})

  def test_a_cleaning_that_is_not_finished(self):
    def cleaned(number, until, **own):
      return line(number, changes={'filterEnd': 3, 'cleaningSeconds': 300, 'cleaningMiles': 4.0, 'cleaningFrom': 6.0, 'cleaningUntil': until}, **own)
    page = lambda *more: self.page(*lines(3), cleaned(3, 10.0), *more)['filter']  # noqa: E731
    self.assertEqual((page()['cleanings'][0]['open'], page()['ago']), (True, None))  # the drive ended with it on
    stood = line(4, miles=0.0, counterEnd=line(4)['counterStart'])
    self.assertTrue(page(stood)['cleanings'][0]['open'])
    self.assertEqual([page(line(4))[key] for key in ('ago',)] + [page(line(4))['cleanings'][0]['open']], [10, False])
    self.assertEqual([page(cleaned(4, 7.0))['cleanings'][0][key] for key in ('drives', 'open', 'seconds')], [2, False, 600])
    two = page(cleaned(4, 7.0), line(5), line(6), line(7), cleaned(8, 10.0))
    self.assertEqual([item['open'] for item in two['cleanings']], [True, False])

  def test_the_pages_after_the_old_counter_started_over(self):
    """Forty drives past 150,000 miles. Written by a version before 5, the counter starts over in the middle, and nothing on the pages changes."""
    def page(version):
      def change(number):
        return {'defStart': 80 - number, 'defEnd': 79 - number, 'filterEnd': number % 5, 'cleaningSeconds': 300 if number in (5, 15, 35) else 0,
                'cleaningMiles': 3.0, 'cleaningFrom': 7.0, 'cleaningUntil': 10.0, 'gaugeStart': 25.0 - number % 20, 'gaugeEnd': 24.0 - number % 20}
      own = [line(number, changes=change(number), version=version, counterStart=97950 + 100 * number, counterEnd=98050 + 100 * number) for number in range(40)]
      if version < 5:
        own = [item | {key: item[key] % 100_000 for key in ('counterStart', 'counterEnd')} for item in own]
      trips = ready(*own)
      return health(trips, today(trips)), fuel(trips, PRICE, today(trips))
    (body, tanks), old = page(5), page(4)
    self.assertEqual((body, tanks), old)
    self.assertEqual((body['all']['odometer'], body['fluid']['usedMiles'], body['filter']['every'], body['filter']['ago'], tanks['tanks'][0]['miles']),
                     (150_195, 390, 150, 40, 200))

  def test_the_pages_after_the_instrument_cluster_was_replaced(self):
    for zero in (-1_400_000, 500_000):
      trips = ready(*[line(number, changes={'defStart': 80 - number, 'defEnd': 79 - number}, counterStart=(90000 if number < 20 else zero) + 100 * number,
                           counterEnd=(90000 if number < 20 else zero) + 100 * number + 100) for number in range(40)])
      body = health(trips, today(trips))
      self.assertEqual((body['all']['odometer'], body['fluid']['usedMiles']), ((zero + 4000 + 1_400_004) // 10, 390))

  def test_all_drives_together(self):
    page = self.page(line(1, horsepowerMax=350), line(2, horsepowerMax=360, seconds=600.0, cruiseSeconds=None),
                     line(3, truck=None, idleSeconds=None, horsepowerMax=None))
    self.assertEqual(page['peaks']['horsepowerMax'], {'value': 360, 'day': '2026-10-07'})
    self.assertEqual((page['all']['drives'], page['all']['miles'], page['all']['odometer'], page['all']['gears']), (3, 30, 140_040, [20, 40, 60, 80, 100, 120]))
    unknown = self.page(trip(name(1), startTime=day(1), truck=None, **dict.fromkeys(('horsepowerMax', 'idleSeconds', 'cruiseSeconds', 'counterEnd'))))
    self.assertEqual((unknown['peaks']['horsepowerMax'], unknown['peaks']['rpmMax'], unknown['all']['idlePercent'], unknown['all']['cruisePercent'],
                      unknown['all']['odometer'],
                      unknown['all']['gears'], unknown['oil'], unknown['fluid'], unknown['filter']), (None,) * 9)

  def test_weeks_go_on_until_today(self):
    trips = ready(*lines(3))
    page = health(trips, FIRST + timedelta(days=15))
    self.assertEqual((page['weeks'], [week['usual'] for week in page['coolant']['weeks']]), (['2026-10-05', '2026-10-12', '2026-10-19'], [191.0, None, None]))
    self.assertEqual((len(health(trips, FIRST + timedelta(days=900))['weeks']), len(health(trips, FIRST + timedelta(days=900))['tireWeeks'])), (10, 26))


class TowingTest(unittest.TestCase):
  def test_the_button_touched_for_a_moment_is_no_towing(self):
    trips = ready(line(1, changes={'tow': part(miles=.6, gallons=.1)}, towMiles=.6), line(2, changes={'tow': part(miles=4.0, gallons=.4)}, towMiles=4.0))
    page = towing(trips, PRICE)
    self.assertEqual((page['count'], page['miles'], page['mpg'], page['gallons'], page['cost']), (1, 4.0, 10.0, .4, 1.6))
    self.assertEqual(page['without'], round(16 / 1.0, 1))
    split = fuel(trips, PRICE, today(trips))
    self.assertEqual((split['off'], split['on']), ({'miles': 16.0, 'mpg': 16.0}, {'miles': 4.0, 'mpg': 10.0}))
    self.assertEqual(split['miles'], split['off']['miles'] + split['on']['miles'])

  def test_a_drive_opened(self):
    trips = ready(line(1), line(2, changes={'tow': part(miles=6.0, gallons=.5, seconds=720, coolantMaxF=207, hardSeconds=42)}, towMiles=6.0))
    row = towing(trips, PRICE)['drives'][0]
    self.assertEqual({key: row[key] for key in ('id', 'day', 'time', 'miles', 'driveMiles', 'mpg', 'cost', 'averageMph', 'coolantMaxF', 'hardSeconds',
                                                'gears')},
                     {'id': name(2), 'day': '2026-10-07', 'time': '08:00', 'miles': 6.0, 'driveMiles': 10.0, 'mpg': 12.0, 'cost': 2.0, 'averageMph': 30,
                      'coolantMaxF': 207,
                      'hardSeconds': 42, 'gears': [10, 20, 30, 40, 50, 60]})

  def test_the_sums_and_the_highest_are_each_their_own(self):
    own = lambda number: part(miles=6.0, gallons=.5, seconds=700 + number, brakingSeconds=10 + number, hardSeconds=40, coolantMaxF=201 + number,  # noqa: E731
                              oilMaxF=211, transmissionMaxF=171, boostMaxPsi=31, horsepowerMax=361, torqueMaxLbFt=801)
    trips = ready(*[line(number, changes={'tow': own(number)}, towMiles=6.0) for number in (1, 2)])
    page = towing(trips, PRICE)
    self.assertEqual({key: page[key] for key in ('count', 'miles', 'mpg', 'seconds', 'gallons', 'cost', 'brakingSeconds', 'coolantMaxF', 'oilMaxF',
                                                 'transmissionMaxF', 'boostMaxPsi', 'horsepowerMax', 'torqueMaxLbFt')},
                     {'count': 2, 'miles': 12.0, 'mpg': 12.0, 'seconds': 1403, 'gallons': 1.0, 'cost': 4.0, 'brakingSeconds': 23, 'coolantMaxF': 203,
                      'oilMaxF': 211, 'transmissionMaxF': 171, 'boostMaxPsi': 31, 'horsepowerMax': 361, 'torqueMaxLbFt': 801})

  def test_nothing_towed_and_very_much(self):
    self.assertEqual({key: towing(ready(line(1)), [])[key] for key in ('count', 'drives', 'miles', 'mpg', 'cost', 'coolantMaxF', 'brakingSeconds')},
                     {'count': 0, 'drives': [], 'miles': 0, 'mpg': None, 'cost': None, 'coolantMaxF': None, 'brakingSeconds': None})
    page = towing(ready(*lines(130, lambda number: {'tow': part()}, towMiles=10.0)), [])
    self.assertEqual((page['count'], len(page['drives']), page['drives'][0]['id'], page['miles'], page['cost']), (130, 100, name(129), 1300.0, None))


class FuelTest(unittest.TestCase):
  def page(self, *lines_, prices=PRICE):
    trips = ready(*lines_)
    return fuel(trips, prices, today(trips))

  def test_a_new_price_counts_from_its_day_on(self):
    prices = [(FIRST + timedelta(days=5), 3.0), (FIRST + timedelta(days=10), 5.0)]
    self.assertEqual([price_on(prices, FIRST + timedelta(days=number)) for number in (0, 5, 9, 10, 99)], [3.0, 3.0, 3.0, 5.0, 5.0])
    self.assertIsNone(price_on([], FIRST))
    page = self.page(*lines(15), prices=prices)
    self.assertAlmostEqual(page['cost'], 10 * .7 * 3 + 5 * .7 * 5, places=2)
    self.assertEqual((page['drives'][0]['cost'], page['drives'][-1]['cost']), (3.5, 2.1))
    self.assertEqual(page['price'], {'now': 5.0, 'since': '2026-10-15', 'first': '2026-10-10'})
    without = self.page(*lines(3), prices=[])
    self.assertEqual((without['price'], without['cost'], without['weeks'][0]['cost'], without['idle']['cost'], without['drives'][0]['cost']), (None,) * 5)

  def test_weeks_and_months_add_up(self):
    page = self.page(*lines(60))
    for key in ('weeks', 'months'):
      self.assertAlmostEqual(sum(item['miles'] for item in page[key]), 600, places=3)
      self.assertAlmostEqual(sum(item['cost'] for item in page[key]), page['cost'], delta=.05)
      for before, after in zip(page[key], page[key][1:], strict=False):
        self.assertEqual(date.fromisoformat(before['end']) + timedelta(days=1), date.fromisoformat(after['start']))
    self.assertEqual(([month['start'] for month in page['months']], page['weeks'][0]['start']), (['2026-10-01', '2026-11-01', '2026-12-01'], '2026-10-05'))
    gap = self.page(line(0), line(20))['weeks'][1]
    self.assertEqual((gap['miles'], gap['gallons'], gap['mpg'], gap['cost']), (0, None, None, None))

  def test_a_drive_that_does_not_know_its_fuel_spoils_no_average(self):
    page = self.page(line(1), line(2, gallons=None, miles=500.0, changes={'whole': {'gallons': None}, 'steady': None, 'cold': None, 'hot': None}))
    self.assertEqual((page['mpg'], page['miles'], page['drives'][0]['cost'], page['drives'][0]['mpg'], page['weeks'][0]['mpg']), (14.3, 10.0, None, None, 14.3))

  def test_from_fill_up_to_fill_up(self):
    def tank(number):
      if number == 10:  # seen during the drive, after four of its ten miles
        return {'fill': {'gallons': 15.0, 'miles': 4.0, 'used': .3}, 'gaugeStart': 8.0, 'gaugeEnd': 22.0}
      return {'gaugeStart': 26.0, 'gaugeEnd': 25.0} if number >= 20 else {}  # or while the comma was off
    page = self.page(*lines(25, tank))['tanks']
    self.assertEqual([(item['day'], item['added'], item['miles'], item['current']) for item in page],
                     [('2026-10-25', 7.0, 50, True), ('2026-10-15', 15.0, 96, False)])
    self.assertAlmostEqual(page[1]['gallons'], 10 * .7 - .3, delta=.051)
    self.assertAlmostEqual(page[1]['cost'], (10 * .7 - .3) * 4, delta=.02)
    self.assertEqual(self.page(*lines(9))['tanks'], [])
    self.assertEqual(self.page(*lines(9, lambda number: {'gaugeStart': 20 + 3 * (number % 2)}))['tanks'], [])  # it moves with the fuel

  def test_a_tank_with_missing_drives_is_unknown(self):
    some = [line(number, changes={'gaugeStart': 26.0, 'gaugeEnd': 25.0} if number >= 2 else {}) for number in (0, 1, 2, 3, 9)]
    tank = self.page(*some)['tanks'][0]
    self.assertEqual((tank['miles'], tank['gallons'], tank['mpg'], tank['cost']), (80, None, None, None))

  def test_speed_classes_need_some_miles(self):
    page = self.page(line(1))['speeds']
    self.assertEqual([item['off']['mpg'] for item in page], [None, None, None, 20.0, None, None])
    towed = self.page(line(1, changes={'tow': part(), 'steadyTow': [[0, 0]] * 3 + [[5.0, .5], [0, 0], [0, 0]]}, towMiles=10.0))['speeds'][3]
    self.assertEqual((towed['on'], towed['off']), ({'miles': 5.0, 'mpg': 10.0}, {'miles': 4.0, 'mpg': 20.0}))
    touched = self.page(line(1, changes={'tow': part(miles=.5), 'steadyTow': [[0, 0]] * 3 + [[.5, .025], [0, 0], [0, 0]]}, towMiles=.5))['speeds'][3]
    self.assertEqual((touched['on'], touched['off']), ({'miles': 0, 'mpg': None}, {'miles': 4.5, 'mpg': 20.0}))

  def test_outside_temperature_waits_for_enough_miles(self):
    def weather(number):
      cold = number % 2
      return {'whole': {'outsideF': 30.0 if cold else 50.0}, 'steady': [[0, 0]] * 3 + [[6.0, .3 if cold else .25], [0, 0], [0, 0]]}
    self.assertEqual(self.page(*lines(30, weather))['outside'], [])
    page = self.page(*lines(36, weather))['outside']
    self.assertEqual([(item['from'], item['to'], item['miles'], item['mpg']) for item in page], [(None, 32, 108, 20.0), (45, 60, 108, 24.0)])
    self.assertEqual(self.page(*lines(36, lambda number: weather(number) | {'cleaningSeconds': 300}))['outside'], [])

  def test_short_drives_and_warming_up(self):
    page = self.page(*lines(6, miles=3.0, gallons=.3), *[line(number) for number in range(6, 12)])
    self.assertEqual([(item['drives'], item['mpg']) for item in page['lengths']], [(6, 10.0), (0, None), (6, 14.3), (0, None)])
    # 2 miles in .3 gallons, a warm engine takes .1 for them
    self.assertEqual({key: page['warmUp'][key] for key in ('starts', 'each', 'gallons', 'cost', 'seconds', 'warmMpg', 'mpg')},
                     {'starts': 12, 'each': .2, 'gallons': 2.4, 'cost': 9.6, 'seconds': 300, 'warmMpg': 20.0, 'mpg': 6.7})
    self.assertEqual([(item['drives'], item['mpg']) for item in self.page(*lines(4))['lengths']][2], (4, None))
    self.assertIsNone(self.page(line(1), line(2))['warmUp'])
    self.assertIsNone(self.page(*lines(6, coolantStartF=150))['warmUp'])
    # Downhill a cold engine can burn less than a warm one. That saves nothing for the others.
    downhill = self.page(*[line(number, changes={'cold': [300, 2.0, 0.0 if number < 3 else .3]}) for number in range(6)])['warmUp']
    self.assertEqual((downhill['gallons'], downhill['each']), (.6, .1))

  def test_best_worst_and_idling(self):
    page = self.page(line(1, gallons=.5), line(2, gallons=1.0), line(3, miles=2.0, gallons=1.0), line(4))
    self.assertEqual((page['best']['id'], page['best']['mpg'], page['worst']['id'], page['worst']['mpg']), (name(1), 20.0, name(2), 10.0))
    self.assertEqual((page['idle']['seconds'], page['idle']['gallons'], page['idle']['cost']), (240, .04, .16))
    unknown = self.page(*lines(3, idleGallons=None))['idle']
    self.assertEqual((unknown['seconds'], unknown['gallons'], unknown['percent'], unknown['cost']), (180, None, None, None))
    alone = self.page(line(1, idleSeconds=None, idleGallons=None))
    self.assertEqual((alone['best'], alone['worst'], alone['idle']), (None, None, None))


class PagesTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder, self.now = Path(folder.name), day(20, 12)
    history = types.SimpleNamespace(root=self.folder, snapshot=lambda: {'routes': []})
    self.log = TripLog(lambda: FINGERPRINT, lambda: True, store=self.folder / 'trip-log.jsonl', history=history, clock=lambda: self.now)

  def pages(self):
    return TruckPages(self.log, self.folder / 'fuel-prices.jsonl', clock=lambda: self.now)

  def add(self, *items):
    for item in items:
      self.log._keep(item['routeId'], 1, {key: value for key, value in item.items() if key not in ('routeId', 'version', 'segments')})

  def test_no_drive_yet_and_a_single_one(self):
    pages = self.pages()
    for page in set(TruckPages.NAMES) - {'service', 'checklist'}:  # these two are there before the first drive: test_service_log, test_checklist
      self.assertEqual(pages.page(page, 'America/Boise'), {'schemaVersion': 1, 'state': 'ready', 'pending': 0, 'since': None, 'until': None, page: None} |
                       ({'onlyOnTheComma': True} if page == 'routes' else {}))
    self.add(line(1))
    for page in TruckPages.NAMES:
      answer = pages.page(page, 'America/Boise')
      self.assertEqual((answer['since'], answer['until'], answer[page] is None), ('2026-10-06', '2026-10-06', False))
    for wrong in ('Nowhere', '', '../etc/passwd'):
      with self.assertRaises(ValueError):
        pages.page('fuel', wrong)
    with self.assertRaises(KeyError):
      pages.page('trips')

  def test_an_entry_in_the_service_log_shows_on_the_page_engine_at_once(self):
    self.add(line(1, changes={'engine': {'seconds': 60, 'systems': {'cooler': [89.0, 50]}}}))
    pages = self.pages()
    anew = lambda: {item['id']: item['anew'] for item in pages.page('engine', 'America/Boise')['engine']['systems'] if item['anew']}  # noqa: E731
    self.assertEqual(anew(), {})
    own = {'job': None, 'name': 'Charge cooler', 'day': '2026-10-20', 'odometer': None, 'note': '', 'cost': None, 'today': '2026-10-25'}
    entry = pages.service({'action': 'add'} | own)['entry']
    self.assertEqual(anew(), {'cooler': '2026-10-20'})
    pages.service({'action': 'remove', 'entry': entry})
    self.assertEqual(anew(), {})

  def test_the_numbers_are_worked_out_once_per_new_drive(self):
    self.add(*lines(5))
    pages = self.pages()
    with mock.patch.object(truck_pages, 'fuel', wraps=fuel) as work, mock.patch.object(truck_pages, 'health', wraps=health) as other, \
         mock.patch.object(truck_pages, 'parse_facts', wraps=parse_facts) as parse:
      for _ in range(50):
        first = pages.page('fuel', 'America/Boise')
        pages.page('health', 'America/Boise')
      self.assertEqual((work.call_count, other.call_count, parse.call_count), (1, 1, 5))
      self.add(line(5))
      self.assertNotEqual(pages.page('fuel', 'America/Boise'), first)
      self.assertEqual((work.call_count, parse.call_count), (2, 11))
      pages.page('health', 'America/Boise')
      pages.price({'price': 4.0, 'timezone': 'America/Boise'})  # changes what drives cost, not how the truck is
      self.assertAlmostEqual(pages.page('fuel', 'America/Boise')['fuel']['cost'], 6 * .7 * 4, places=2)
      pages.page('health', 'America/Boise')
      self.assertEqual((work.call_count, other.call_count, parse.call_count), (3, 2, 11))
      self.now += 86400  # the next day begins a new week sometime
      pages.page('fuel', 'America/Boise')
      self.assertEqual(work.call_count, 4)
      for number in range(-14, 13):
        pages.page('fuel', f'Etc/GMT{number:+d}')
      self.assertLessEqual(max(len(pages.made), len(pages.by_zone)), 12)

  def test_miles_left_on_the_fuel_page_and_the_dashboard(self):
    pages = self.pages()
    self.assertIsNone(pages.miles_left(20.0, False))  # no drive yet
    self.add(*lines(9, lambda number: {'gaugeEnd': 20.0 if number < 8 else None}))
    self.assertIsNone(pages.miles_left(20.0, False))  # the look before this one was a moment ago
    pages.looked -= truck_pages.LOOK_S
    live, shown = pages.miles_left(20.0, False), pages.page('fuel', 'America/Boise')['fuel']['range']
    self.assertEqual(shown, live | {'day': '2026-10-12'})  # the newest drive that knows its tank
    self.assertEqual((live['now']['with'], live['now']['miles'], live['other']), ('alone', round(20 * .94 * 10 / .7 / 10) * 10, None))
    towed = {'towMiles': 15.0, 'miles': 15.0, 'gallons': 1.5}
    self.add(*[line(number, changes={'whole': part(15.0, 1.5), 'tow': part(15.0, 1.5), 'gaugeEnd': 20.0}, **towed) for number in range(9, 12)])
    pages.looked -= truck_pages.LOOK_S
    self.assertEqual([pages.miles_left(20.0, on)['now']['with'] for on in (False, True, None)], ['alone', 'tow', 'alone'])
    # A tap counts at once, in both places.
    self.assertEqual(pages.page('fuel', 'America/Boise')['fuel']['range']['now']['with'], 'alone')
    trailer = pages.trailer({'action': 'add', 'name': 'Boat'})['trailer']
    pages.trailer({'action': 'now', 'trailer': trailer}, None)
    for found in (pages.miles_left(20.0, False), pages.page('fuel', 'America/Boise')['fuel']['range']):
      self.assertEqual([found['now'][key] for key in ('with', 'name', 'own', 'miles')], ['trailer', 'Boat', False, 190])
      self.assertEqual(found['other']['with'], 'alone')
    pages.trailer({'action': 'now', 'trailer': None}, None)
    self.assertEqual(pages.miles_left(20.0, False)['now']['with'], 'alone')

  def test_the_dashboard_asks_twice_a_second_and_that_costs_nothing(self):
    self.add(*lines(9))
    pages = self.pages()
    with mock.patch.object(self.log, 'drives', wraps=self.log.drives) as look, mock.patch.object(truck_pages, 'parse_facts', wraps=parse_facts) as parse:
      for _ in range(1000):
        pages.miles_left(20.0, False)
      self.assertEqual((look.call_count, parse.call_count), (1, 9))
      pages.looked -= truck_pages.LOOK_S
      pages.miles_left(20.0, False)
      self.assertEqual((look.call_count, parse.call_count), (2, 9))

  def test_the_exhaust_filter_on_the_dashboard(self):
    pages = self.pages()
    self.assertEqual(pages.filter_now(2, 'none', None, 5000.0), {'load': 2, 'state': 'none', 'minutes': None, 'least': False, 'usual': [], 'since': None})
    cleaned = {'filterEnd': 0, 'cleaningSeconds': 1500, 'cleaningMiles': 5.0, 'cleaningFrom': 1.0, 'cleaningUntil': 6.0}
    self.add(*lines(3), line(3, changes=cleaned), line(4, changes={'filterEnd': 0}))
    with mock.patch.object(self.log, 'drives', wraps=self.log.drives) as look, mock.patch.object(truck_pages, 'parse_facts', wraps=parse_facts) as parse:
      pages.looked -= truck_pages.LOOK_S
      odometer = drives(self.log.store.records.values(), ZONE)[-1]['odometer']
      parse.reset_mock()
      for _ in range(1000):
        found = pages.filter_now(0, 'none', None, odometer + 20.2)
      self.assertEqual((look.call_count, parse.call_count), (1, 5))
    self.assertEqual((found['since'], found['usual']), (34, [25]))

  def test_every_phone_gets_its_own_calendar(self):
    self.add(line(1, startTime=day(1, 21)))
    pages = self.pages()
    self.assertEqual([pages.page('fuel', zone)['since'] for zone in ('America/Boise', 'UTC', 'America/Boise')], ['2026-10-06', '2026-10-07', '2026-10-06'])

  def test_years_of_drives(self):
    self.log.store.records = {record['routeId']: record
                              for record in parsed(*lines(3000, lambda number: {'tow': part()} if number % 5 == 0 else {}, towMiles=0.0))}
    self.now = day(2999, 12)
    pages, start = self.pages(), time.process_time()
    sizes = {page: len(json.dumps(pages.page(page, 'America/Boise'))) for page in TruckPages.NAMES}
    self.assertLess(time.process_time() - start, 5)
    self.assertLess(max(sizes.values()), 100_000, sizes)
    self.assertEqual(pages.page('fuel', 'America/Boise')['fuel']['miles'], 10 * truck_pages.MAX_DRIVES)
    self.assertEqual(pages.page('trends', 'America/Boise')['trends']['drives'], 3000)  # this one goes back to the first

  def test_no_other_page_waits_for_trends(self):
    """With years of drives it takes seconds. Meanwhile the Dashboard asks twice a second, and a drive ends or somebody writes some work down.
    The first phone gets what was there when it asked, the second one what came meanwhile."""
    work = {'action': 'add', 'job': None, 'name': 'Battery', 'day': '2026-10-20', 'odometer': None, 'note': '', 'cost': None, 'today': '2026-10-25'}
    self.add(*lines(60))
    for change, before, after in ((lambda pages: self.add(line(60)), (60, []), (61, [])), (lambda pages: pages.service(work), (61, []), (61, ['Battery']))):
      pages, going, go_on, done, answers, locked = self.pages(), threading.Event(), threading.Event(), threading.Event(), [], []

      def slow(*given, going=going, go_on=go_on):
        going.set()
        go_on.wait(20)
        return trends_overview(*given)

      def reading(trip_, pages=pages, locked=locked):
        if not locked:  # nobody else is there yet
          locked.append(pages.lock.locked())
        return slim(trip_)

      def others(pages=pages, change=change, done=done):
        for name_ in ('health', 'towing', 'engine'):
          pages.page(name_, 'America/Boise')
        pages.miles_left(10.0, False)
        pages.price({'price': 3.459, 'timezone': 'America/Boise'})
        change(pages)
        pages.page('health', 'America/Boise')  # finds the new drive before Trends is done
        done.set()

      ask = lambda pages=pages, answers=answers: answers.append(pages.page('trends', 'America/Boise'))  # noqa: E731
      with mock.patch.object(truck_pages, 'trends_overview', slow), mock.patch.object(truck_pages, 'slim', reading):
        threads = [threading.Thread(target=target) for target in (ask, ask, others)]
        for thread in threads[:2]:
          thread.start()
        self.assertTrue(going.wait(20))
        threads[2].start()
        self.assertTrue(done.wait(10))
        self.assertEqual((answers, locked), ([], [False]))
        go_on.set()
        for thread in threads:
          thread.join(20)
      self.assertEqual([(answer['trends']['drives'], [item['name'] for item in answer['trends']['work']]) for answer in answers], [before, after])
      self.assertEqual(pages.page('trends', 'America/Boise'), answers[1])

  def test_trends_with_a_newest_drive_that_is_years_ahead(self):
    self.add(*lines(60), line(60, startTime=day(2000)))
    self.now = day(61)
    found = self.pages().page('trends', 'America/Boise')['trends']
    self.assertEqual((found['drives'], found['until']), (60, (FIRST + timedelta(days=59)).isoformat()))

  def test_trends_reads_a_drive_only_once(self):
    self.add(*lines(50))
    pages = self.pages()
    with mock.patch.object(truck_pages, 'parse_facts', wraps=parse_facts) as parse:
      pages.page('trends', 'America/Boise')
      self.assertEqual(parse.call_count, 50)
      self.add(line(50))
      pages.page('trends', 'America/Boise')
      self.assertEqual(parse.call_count, 51)
      self.add(line(20, miles=12.0))  # written once more
      found = pages.page('trends', 'America/Boise')
      self.assertEqual(parse.call_count, 52)
      moved = pages.page('trends', 'Pacific/Auckland')['trends']  # another calendar, the same drives
      self.assertEqual(parse.call_count, 52)
    self.assertEqual(found, self.pages().page('trends', 'America/Boise'))
    self.assertEqual(moved, self.pages().page('trends', 'Pacific/Auckland')['trends'])
    self.assertNotEqual(moved['from'], moved['until'])

  def test_trends_gives_a_kept_drive_its_new_place(self):
    """A drive without a time has that of the drive after it. Another one in between, and it stands at another day and other miles, though nobody wrote it again."""
    after = line(31)['counterStart']
    self.add(*lines(30), line(30, startTime=None), *[line(number, on=number + 9) for number in range(31, 50)])
    pages, given = self.pages(), []
    with mock.patch.object(truck_pages, 'trends_overview', lambda trips, *rest: given.append(trips) or trends_overview(trips, *rest)):
      pages.page('trends', 'America/Boise')
      self.add(line(100, startTime=line(30)['startTime'] + 7200, counterStart=after, counterEnd=after, miles=0.0))
      pages.page('trends', 'America/Boise')
      self.pages().page('trends', 'America/Boise')
    place = [next(trip for trip in trips if trip['id'] == name(30)) for trips in given]
    self.assertNotEqual((place[0]['day'], place[0]['when']), (place[1]['day'], place[1]['when']))
    self.assertEqual(given[1], given[2])

  def test_work_in_the_service_log_is_in_trends_at_once(self):
    reset = lambda number: {'oilMiles': number * 10 + 3000 if number < 30 else (number - 30) * 10, 'oilLife': 60 if number < 30 else 100,  # noqa: E731
                            'oilHours': 90 + number if number < 30 else number - 30}
    self.add(*lines(60, reset))
    pages = self.pages()
    names = lambda: [work['name'] for work in pages.page('trends', 'America/Boise')['trends']['work']]  # noqa: E731
    self.assertEqual(names(), ['Oil life reset'])  # the one before the first drive can have been on any day
    work = {'action': 'add', 'job': None, 'name': 'Battery', 'day': '2026-10-20', 'odometer': None, 'note': '', 'cost': None, 'today': '2026-10-25'}
    entry = pages.service(work)['entry']
    self.assertEqual(names(), ['Battery', 'Oil life reset'])
    battery = lambda: next(line_ for line_ in pages.page('trends', 'America/Boise')['trends']['lines'] if line_['id'] == 'battery')['anew']  # noqa: E731
    self.assertEqual(battery()['day'], '2026-10-20')
    pages.service({'action': 'remove', 'entry': entry})
    self.assertEqual((names(), battery()), (['Oil life reset'], None))

  def test_another_truck_and_drives_still_being_read(self):
    self.log.vehicle = lambda: 'RAM_1500_5TH_GEN'
    pages = self.pages()
    self.assertEqual(pages.page('fuel')['state'], 'other-vehicle')
    self.add(line(1))
    self.log.vehicle, self.log.reading, self.log.old = lambda: FINGERPRINT, True, ['a', 'b']
    self.assertEqual({key: pages.page('fuel')[key] for key in ('state', 'pending')}, {'state': 'reading', 'pending': 2})
    self.log.reading, self.log.old = False, []  # no new drive, but the page says at once that it is up to date
    self.assertEqual({key: pages.page('fuel')[key] for key in ('state', 'pending')}, {'state': 'ready', 'pending': 0})

  def test_prices(self):
    pages, price = self.pages(), lambda value, zone='America/Boise': {'price': value, 'timezone': zone}
    for wrong in (None, [], {}, {'price': 3.0}, price(0), price(.49), price(20.01), price('3.50'), price(True), price(float('nan')), price(None),
                  price(3.0, 'Nowhere'), price(3.0, 7),
                  price(3.0) | {'day': '2020-01-01'}):
      with self.assertRaises(ValueError, msg=wrong):
        pages.price(wrong)
    self.assertFalse((self.folder / 'fuel-prices.jsonl').exists())
    self.add(line(1), line(2))
    self.assertEqual(pages.price(price(3.459)), {'saved': True, 'since': '2026-10-25'})
    pages.price(price(3.5))  # typed wrong the first time: the newest of a day counts
    self.now = day(30, 12)
    pages.price(price(4.0))
    self.assertEqual(pages._prices(), [(date(2026, 10, 25), 3.5), (date(2026, 11, 4), 4.0)])
    with (self.folder / 'fuel-prices.jsonl').open('ab') as target:
      target.write(b'{"day":"2026-13-45","price":3}\n{"day":7,"price":3}\n[]\n{"day":"2026-12-01","price":-1}\n\xff\n{"day":"2026-12-02","pri')
    again = self.pages()
    self.assertEqual(again._prices(), pages._prices())
    again.price(price(5.0))  # a line cut off by a power cut spoils nothing that is written after it
    self.assertEqual(self.pages()._prices()[-1], (date(2026, 11, 4), 5.0))

  def test_a_price_typed_in_while_the_clock_was_ahead(self):
    self.add(line(1), line(2))
    self.now = day(60)
    pages, price = self.pages(), lambda value, zone='America/Boise': {'price': value, 'timezone': zone}
    pages.price(price(9.0))
    self.now = day(20)
    shown = lambda: pages.page('fuel', 'America/Boise')['fuel']['price']  # noqa: E731
    pages.made.clear()
    self.assertEqual(shown(), {'now': 9.0, 'since': '2026-12-04', 'first': '2026-12-04'})  # nothing better is known
    pages.price(price(3.5))
    self.assertEqual(shown(), {'now': 3.5, 'since': '2026-10-25', 'first': '2026-10-25'})
    self.assertEqual({value for _, value in pages._prices()}, {3.5})  # and it doesn't come back in December
    self.now = day(20, 23)
    pages.price(price(3.6, 'Asia/Tokyo'))  # there it is tomorrow
    self.assertEqual(shown()['now'], 3.5)
    pages.price(price(3.7))
    self.assertEqual((shown()['now'], pages._prices()[1]), (3.7, (date(2026, 10, 26), 3.7)))

  def test_a_clock_that_is_behind_never_dates_a_price_before_the_drives(self):
    self.add(line(1), line(15))
    self.now = day(-300)
    pages = self.pages()
    self.assertEqual(pages.price({'price': 3.5, 'timezone': 'America/Boise'})['since'], '2026-10-20')
    self.assertEqual(pages.page('fuel', 'America/Boise')['fuel']['weeks'][-1]['start'], '2026-10-19')

  def test_the_page_script_takes_what_this_sends(self):
    node = shutil.which(os.environ.get('STARPILOT_NODE') or 'node')
    self.assertIsNotNone(node, 'Node.js is required')
    pages, answers = self.pages(), []
    ask = lambda: answers.extend([page, pages.page(page, 'America/Boise')] for page in TruckPages.NAMES)  # noqa: E731
    ask()
    self.add(trip(name(0), startTime=day(0), truck=None,
                  **dict.fromkeys(('gallons', 'idleSeconds', 'idleGallons', 'towMiles', 'cruiseSeconds', 'counterStart', 'counterEnd', 'horsepowerMax'))))
    ask()
    self.add(line(1, startTime=None, truck={}), *[line(number,
                                                       changes={'tow': part(), 'tiresFilled': [number == 9, False, False, False],
                                                                'fill': {'gallons': 9.0, 'miles': 1.0, 'used': .1},
                                                                        'cleaningSeconds': 90 * (number % 9 == 0)}, towMiles=10.0) for number in range(2, 40)])
    ask()
    pages.price({'price': 3.459, 'timezone': 'America/Boise'})
    ask()
    real = facts(moment(400, tow=True), moment(60, **STANDING))  # and what the recorder itself makes
    self.add(line(41, truck=real), *[line(number) for number in range(42, 80)], line(80, miles=150.0, counterEnd=9500, truck=real))
    ask()
    script = """
import { readFileSync } from 'node:fs'
import { validHealth, validTowing, validFuel } from './web/js/truck-pages.js'
import { validTrailers } from './web/js/trailers.js'
import { validService } from './web/js/service-log.js'
import { validLongTrips } from './web/js/long-trip.js'
import { validColdStarts } from './web/js/cold-starts.js'
import { validYear } from './web/js/truck-year.js'
import { validHills } from './web/js/hills.js'
import { validEngine } from './web/js/engine.js'
import { validTrends } from './web/js/trends.js'
import { validChecklist } from './web/js/checklist.js'
import { validRoutes } from './web/js/usual-routes.js'
const check = { longtrips: validLongTrips, health: validHealth, towing: validTowing, fuel: validFuel, trailers: validTrailers, service: validService }
check.checklist = validChecklist
check.year = validYear
check.coldstarts = validColdStarts
check.hills = validHills
check.routes = validRoutes
check.engine = validEngine
check.trends = validTrends
for (const [name, answer] of JSON.parse(readFileSync(0, 'utf8'))) if (!check[name](answer)) { console.log(name, JSON.stringify(answer)); process.exit(1) }"""
    result = subprocess.run([node, '--input-type=module', '-e', script], cwd=Path(truck_pages.__file__).parent, input=json.dumps(answers, allow_nan=False),
                            capture_output=True,
                            text=True, timeout=30, check=False)
    self.assertEqual(result.returncode, 0, result.stdout[:1500] + result.stderr[:1500])
    self.assertEqual(len(answers), 5 * len(TruckPages.NAMES))
    self.assertEqual(dict(answers)['longtrips']['longtrips']['shown']['id'], name(80))
    self.assertEqual([own['numbers'] is None for page, answer in answers if page == 'year' and (own := answer['year'])], [True, False, False, False])
    self.assertGreater(dict(answers)['coldstarts']['coldstarts']['count'], 40)


class MergeTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / 'trip-log.jsonl'
    self.mark = {'monoNs': 7, 'source': 'phone', 'atSeconds': 3.0, 'speedMph': 50.0, 'driving': [False, 'you'], 'before': None, 'beforeSeconds': None,
                 'word': ''}

  def text(self, *items):
    return b''.join(json.dumps(item).encode() + b'\n' for item in items)

  def test_nothing_is_lost_or_doubled_and_a_second_run_does_nothing(self):
    store = TripStore(self.path)
    old = line(1) | {'version': TRIP_VERSION - 1, 'truck': None, 'report': report()}  # read by the version before
    whole, unread = line(2) | {'version': TRIP_VERSION}, line(3)
    for item in (old, whole):
      store.append(item)
    file = self.text(line(1) | {'version': TRIP_VERSION, 'miles': 9.9}, line(2) | {'version': TRIP_VERSION, 'miles': 9.9}, unread) + b'{"routeId":"x"\n\n[]\n'
    self.assertEqual(trip_merge.merge(store, file, write=False), {'added': 1, 'completed': 1, 'there': 1, 'damaged': 2})
    self.assertEqual(len(TripStore(self.path).records), 2)
    before = self.path.read_bytes()
    self.assertEqual(trip_merge.merge(store, file), {'added': 1, 'completed': 1, 'there': 1, 'damaged': 2})
    self.assertTrue(self.path.read_bytes().startswith(before))
    after = TripStore(self.path).records
    self.assertEqual((set(after), after), ({name(1), name(2), name(3)}, store.records))
    self.assertEqual((after[name(1)]['miles'], json.loads(after[name(1)]['truck']), after[name(1)]['version'], json.loads(after[name(1)]['report'])),
                     (10.0, truck(), TRIP_VERSION, report()))
    self.assertEqual(after[name(2)], parsed(whole)[0])
    size = self.path.stat().st_size
    self.assertEqual(trip_merge.merge(TripStore(self.path), file), {'added': 0, 'completed': 0, 'there': 3, 'damaged': 2})
    self.assertEqual(self.path.stat().st_size, size)

  def test_the_longer_look_counts_and_marks_stay(self):
    for mine, theirs, miles, facts_ in ((600.0, 1200.0, 7.0, True), (1200.0, 600.0, 10.0, False), (1200.0, 1199.5, 10.0, True)):
      with self.subTest(theirs):
        self.path.unlink(missing_ok=True)
        store = TripStore(self.path)
        store.append(line(1, truck=None, seconds=mine, marks=[self.mark], cruiseSeconds=None))
        trip_merge.merge(store, self.text(line(1, miles=7.0, seconds=theirs)))
        record = TripStore(self.path).records[name(1)]
        self.assertEqual((record['miles'], record['truck'] is not None, len(record['marks']), record['seconds'], record['cruiseSeconds'] is not None),
                         (miles, facts_, 1, max(mine, theirs), facts_))

  def test_a_drive_that_still_lacks_its_report_is_read_once_more(self):
    store = TripStore(self.path)
    store.append(line(1, truck=None) | {'version': TRIP_VERSION - 1})
    trip_merge.merge(store, self.text(line(1) | {'version': TRIP_VERSION}))
    self.assertEqual(TripStore(self.path).records[name(1)]['version'], TRIP_VERSION - 1)

  def test_a_line_of_a_newer_program_adds_what_the_truck_says(self):
    old = line(1, marks=[self.mark], miles=10.1) | {'version': TRIP_VERSION - 1, 'report': report()}
    theirs = line(1, truck=truck(course={'step': .3}), miles=9.9, report=None) | {'version': TRIP_VERSION}
    for changes, taken, version in (({}, True, TRIP_VERSION), ({'seconds': 1100.0}, False, TRIP_VERSION - 1),
                                    ({'version': TRIP_VERSION - 1}, False, TRIP_VERSION - 1)):
      with self.subTest(changes):
        self.path.unlink(missing_ok=True)
        store = TripStore(self.path)
        store.append(old)
        trip_merge.merge(store, self.text(theirs | changes))
        record = TripStore(self.path).records[name(1)]
        self.assertEqual(('course' in json.loads(record['truck']), record['version'], record['miles'], len(record['marks']), json.loads(record['report'])),
                         (taken, version, 10.1, 1, report()))
        self.assertEqual(trip_merge.merge(TripStore(self.path), self.text(theirs | changes))['there'], 1)
    # The driver's steering isn't in every line that is brought along. Then the comma reads the drive once more, if it still can.
    self.path.unlink()
    store = TripStore(self.path)
    store.append(old | {'report': None})
    trip_merge.merge(store, self.text(theirs))
    record = TripStore(self.path).records[name(1)]
    self.assertEqual(('course' in json.loads(record['truck']), record['version']), (True, TRIP_VERSION - 1))

  def test_a_value_that_came_later_without_another_version_is_added_and_nothing_else(self):
    warming, later = {'oil': [59, 640, 1], 'transmission': [61, 700, 1]}, {
      'hills': {'miles': 9.0, 'towMiles': 0.0, 'hills': []}, 'engine': {'seconds': 60.0}, 'atSpeed': [[4, 1, 30, *[1.0] * 10]],
      'weight': {'alone': [300, 30.0, 0.0, 200.0, 113.0, 130.0, 150]}, 'slowed': [[1900, 1000, 200, 0], [0, 0, 0, 0]]}
    mine = line(1, marks=[self.mark], miles=10.1, truck=truck(course={'step': .3}, oilLife=None)) | {'version': TRIP_VERSION, 'report': report()}
    theirs = line(1, miles=9.9, truck=truck(course={'step': .5}, oilLife=3, warming=warming, **later), cruiseSeconds=1.0) | {'version': TRIP_VERSION}
    for version in (TRIP_VERSION - 1, TRIP_VERSION):  # a file without the driver's steering has the version before
      self.path.unlink(missing_ok=True)
      TripStore(self.path).append(mine)
      before = TripStore(self.path).records[name(1)]
      self.assertEqual(trip_merge.merge(TripStore(self.path), self.text(theirs | {'version': version}))['completed'], 1)
      after = TripStore(self.path).records[name(1)]
      self.assertEqual(json.loads(after['truck']), json.loads(before['truck']) | {'warming': warming} | later)
      self.assertEqual(after | {'truck': None}, before | {'truck': None})
      size = self.path.stat().st_size
      self.assertEqual(trip_merge.merge(TripStore(self.path), self.text(theirs | {'version': version}))['there'], 1)
      # One that the comma read itself stays.
      again = self.text(theirs | {'truck': truck(warming={'oil': [1, 2, 1], 'transmission': None}, hills={'miles': 1.0, 'towMiles': 0.0, 'hills': []})})
      self.assertEqual(trip_merge.merge(TripStore(self.path), again)['there'], 1)
      self.assertEqual(self.path.stat().st_size, size)
    # Not out of a look at half the drive, not without anything in it, and not where the comma knows nothing of the truck but the version.
    for changes in ({'seconds': 1100.0}, {'truck': truck()}, {'truck': None}, {'truck': truck(warming=None)}):
      self.path.unlink()
      TripStore(self.path).append(mine)
      self.assertEqual(trip_merge.merge(TripStore(self.path), self.text(theirs | changes))['there'], 1, changes)
    # And it survives a newer line without it.
    self.path.unlink()
    TripStore(self.path).append(mine | {'truck': truck(warming=warming)})
    trip_merge.merge(TripStore(self.path), self.text(theirs | {'version': TRIP_VERSION + 1, 'truck': truck(oilLife=5)}))
    found = json.loads(TripStore(self.path).records[name(1)]['truck'])
    self.assertEqual((found['oilLife'], found['warming']), (5, warming))

  def test_the_power_can_go_at_any_byte(self):
    TripStore(self.path).append(line(1))
    start = self.path.read_bytes()
    file = self.text(*[line(number, truck={'oilLife': number}) for number in range(1, 4)])
    trip_merge.merge(TripStore(self.path), file)
    whole, records = self.path.read_bytes(), TripStore(self.path).records
    self.assertEqual(len(records), 3)
    for cut in range(len(start), len(whole), 7):
      for rest in (b'', b'\0' * 5):
        self.path.write_bytes(whole[:cut] + rest)
        store = TripStore(self.path)
        self.assertEqual(store.records[name(1)], records[name(1)])
        trip_merge.merge(store, file)
        self.assertEqual(TripStore(self.path).records, records, cut)

  def test_a_full_log_is_refused_before_old_drives_are_lost(self):
    store = TripStore(self.path)
    store.append(line(1))
    with mock.patch.object(trip_merge, 'MAX_STORE_BYTES', self.path.stat().st_size + 100), self.assertRaises(OSError):
      trip_merge.merge(store, self.text(line(2)))
    self.assertEqual(set(TripStore(self.path).records), {name(1)})

  def test_by_hand(self):
    file = self.path.parent / 'drives.jsonl'
    file.write_bytes(self.text(line(1), line(2)))
    with mock.patch('openpilot.starpilot.storage.galaxy_storage_root', return_value=self.path.parent), mock.patch('builtins.print') as said:
      self.assertEqual([trip_merge.main(arguments) for arguments in ([], ['a', 'b'], [str(file), '--look'])], [2, 2, 0])
      self.assertFalse(self.path.exists())
      self.assertEqual([trip_merge.main([str(file)]) for _ in range(2)], [0, 0])
    self.assertEqual([call.args[0].split('. Galaxy reads the trip log when it starts')[0] for call in said.call_args_list[-2:]],
                     ['0 drives before, 2 now. 2 added, 0 completed, 0 there, 0 damaged', '2 drives before, 2 now. 0 added, 0 completed, 2 there, 0 damaged'])


class HTTPTest(unittest.TestCase):
  def test_the_pages_and_the_price(self):
    with tempfile.TemporaryDirectory() as folder:
      parked, gear = [False], ['D']
      history = types.SimpleNamespace(root=Path(folder), snapshot=lambda: {'routes': []})
      log = TripLog(lambda: FINGERPRINT, lambda: parked[0], store=Path(folder) / 'trip-log.jsonl', history=history, clock=lambda: day(3))
      log.store.append(line(1))
      live = types.SimpleNamespace(snapshot=lambda: {'schemaVersion': 1, 'state': 'current', 'values': {'gear': gear[0]}}, close=lambda: None)
      statistics = types.SimpleNamespace(snapshot=lambda: {'recentDrives': []})
      pages = TruckPages(log, Path(folder) / 'fuel-prices.jsonl', clock=lambda: day(3))
      server = make_server(port=0, owner=GalaxyAccessOwner(Path(folder)), trips=log, truck=live, drive_stats=statistics, truck_pages=pages)
      threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
      state = {'cookie': None}

      def request(path, method='GET', body=None, **headers):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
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
      try:
        for page in TruckPages.NAMES:
          self.assertEqual(request(f'/api/truck/{page}', Forwarded='for=203.0.113.8')[0], 403 if page == 'routes' else 503)
        self.assertEqual(pages.made, {})  # a stranger doesn't even make it work
        price = {'price': 3.5, 'timezone': 'America/Boise'}
        self.assertIn(request('/api/truck/fuel/price', 'POST', price, Forwarded='for=203.0.113.8')[0], (401, 403, 503))
        self.assertEqual(request('/api/auth/session')[0], 200)
        for page in TruckPages.NAMES:
          status, body = request(f'/api/truck/{page}?timezone=' + quote('America/Boise'))
          self.assertEqual((status, body['schemaVersion'], body['since'], page in body), (200, 1, '2026-10-06', True))
          for query in ('timezone=Nowhere', 'other=1', 'timezone=UTC&timezone=UTC'):
            self.assertEqual(request(f'/api/truck/{page}?' + query)[0], 400, query)
          self.assertNotEqual(request(f'/api/truck/{page}', 'POST', {})[0], 200)
        for query, status in (('year=2026', 200), ('year=2026&timezone=UTC', 200), ('year=2019', 404), ('year=x', 400), ('trip=1', 400),
                              ('year=2026&year=2026', 400)):
          self.assertEqual(request('/api/truck/year?' + query)[0], status, query)
        self.assertEqual(request('/api/truck/fuel?year=2026')[0], 400)
        self.assertEqual(request('/api/truck/fuel/price')[0], 404)
        for off, lever, expected in ((False, 'D', 409), (False, 'R', 409), (False, None, 409), (False, 'P', 200), (True, None, 200)):
          parked[0], gear[0] = off, lever
          self.assertEqual(request('/api/truck/fuel/price', 'POST', price)[0], expected, (off, lever))
        self.assertEqual(request('/api/truck/fuel/price', 'POST', price | {'price': 99})[0], 400)
        self.assertEqual(request('/api/truck/fuel')[1]['fuel']['cost'], 2.45)
      finally:
        server.shutdown()
        server.server_close()


if __name__ == '__main__':
  unittest.main()
