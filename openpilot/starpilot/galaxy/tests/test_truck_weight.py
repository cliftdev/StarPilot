"""What the truck weighs: a made-up truck on a made-up road, moved by the laws of motion, so its pounds are known. And what the pages say of it."""

import json
import math
import pickle
import random
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import trip_reader, truck_weight
from openpilot.starpilot.galaxy.tests.test_trip_log import drive, event, name
from openpilot.starpilot.galaxy.tests.test_truck_facts import more
from openpilot.starpilot.galaxy.tests.test_truck_pages import line, part, ready
from openpilot.starpilot.galaxy.trip_log import LATER
from openpilot.starpilot.galaxy.trip_summary import TripSummary
from openpilot.starpilot.galaxy.truck_pages import parse_facts, towing, trailers
from openpilot.starpilot.galaxy.truck_weight import (GEAR, OPEN, PIECES, SPEED, STEERING, Weight, last_tow, parse_weight, pounds, weighed, with_last,
                                                     within)

KG = 1 / 2.20462
# The truck's own numbers, written out once more: one that is changed in the program would come out as other pounds.
TURNS, KEPT = {3: 12.05, 4: 8.542, 5: 6.973, 6: 5.338}, {3: .90, 4: .92, 5: .90, 6: .89}
ENGINE_KGM2, WHEELS_KG = 1.5, 137.0
LEAN = .9  # what the sensor shows standing still: it isn't level


class Road:
  """A truck on hills, with a driver whose foot moves. At any moment something else can be said than what is true: then that second must not count."""

  def __init__(self, lb, drag=.8, seed=1, gear=6, mph=65.0):
    self.kg, self.drag, self.gear, self.at, self.mps, self.aim = lb * KG, drag, gear, 0.0, mph * .44704, mph * .44704
    self.random, self.part = random.Random(seed), Weight()
    self.odd = 0.0  # newton meters the engine says too much

  def slope(self):
    return .018 * math.sin(self.at / 37) + .012 * math.sin(self.at / 11 + 1)

  def drive(self, seconds, *, tow=False, wind=0.0, part=None, **wrong):
    part = part or self.part
    turns = TURNS[self.gear]
    for _ in range(round(seconds * 10)):
      for _ in range(10):
        torque = 260 + 260 * math.sin(self.at / 7) + 120 * (self.aim - self.mps) + self.kg * 9.81 * self.slope() / turns * .7
        held = self.drag * (self.mps + wind) ** 2 + (.008 + self.slope()) * self.kg * 9.81
        faster = (torque * turns * KEPT[self.gear] - held) / (self.kg + ENGINE_KGM2 * turns ** 2 + WHEELS_KG)
        part.motion(self.at, 'accelerometer', 9.8, 0.0, -(LEAN + faster + 9.81 * self.slope() + self.random.gauss(0, .05)))
        part.motion(self.at, 'gyroscope', 5.0, 5.0, 5.0)
        self.mps += faster * .01
        self.at += .01
      self.say(part, torque + self.odd, tow, **wrong)
    return self

  def say(self, part, torque, tow, *, step=.1, gear=None, lever='D', rpm=1.0, steering=0.0, travel=0, pressure=0, exhaust=False, without=(), old=(),
          lengths=None):
    stamp = round((self.at + 100) * 1e9)
    wheel = round((steering - 3.2 + 2048) * 2)
    latest = {}
    for address, data in ((GEAR, [0, 0, (self.gear if gear is None else gear) << 4]), (STEERING, [wheel >> 8, wheel & 255]),
                          (SPEED, [pressure >> 8, pressure & 255, travel >> 8, travel & 255, 0, 0])):
      if address not in without:
        latest[0, address] = stamp - 600_000_000 * (address in old), bytes(data)[:(lengths or {}).get(address)]
    part.look(latest)
    values = {'gear': lever, 'engineRpm': round(self.mps * TURNS[self.gear] * 30 / math.pi * rpm), 'torqueLbFt': round(torque / 1.3558179), 'towHaul': tow,
              'exhaustBrake': exhaust}
    part.sample(stamp, step, self.mps / .44704, 0.0, values, None)

  def lb(self, side='alone', part=None):
    return pounds((part or self.part).result()[side][1:6])


class PartTest(unittest.TestCase):
  def test_it_knows_the_pounds(self):
    for lb, drag, gear, mph in ((8300, .8, 6, 65), (8300, 3.0, 6, 65), (14_300, 3.0, 5, 50), (20_000, 1.0, 4, 40), (8300, .8, 4, 35), (8300, .8, 3, 32)):
      road = Road(lb, drag, gear=gear, mph=mph).drive(600)
      self.assertAlmostEqual(road.lb(), lb, delta=.02 * lb, msg=(lb, drag, gear))
      self.assertGreater(road.part.result()['alone'][0], 560)

  def test_what_stays_the_same_for_a_minute_is_not_weight(self):
    steady, headwind = Road(8300).drive(600), Road(8300).drive(300).drive(300, wind=6.0)
    self.assertAlmostEqual(headwind.lb(), steady.lb(), delta=250)

  def test_tow_haul_has_its_own_side(self):
    alone = Road(8300).drive(400)
    trailer = Road(12_300, 2.0, seed=2)
    trailer.at = alone.at
    trailer.drive(400, tow=True, part=alone.part)
    self.assertAlmostEqual(alone.lb(), 8300, delta=170)
    self.assertAlmostEqual(alone.lb('tow'), 12_300, delta=250)
    self.assertEqual(sorted(alone.part.result()), ['alone', 'tow'])

  def test_seconds_that_are_not_clean_never_count(self):
    """In each of these the engine says something that isn't true, so one that counts can be seen in the pounds too."""
    clean = Road(8300).drive(300)
    for wrong in ({'gear': 5}, {'gear': 2}, {'gear': 0}, {'lever': 'N'}, {'lever': None}, {'rpm': 1.03}, {'rpm': 1.015}, {'steering': 41}, {'steering': -41},
                  {'travel': 6}, {'travel': 600}, {'pressure': 3},
                  {'pressure': 300}, {'step': 0.0}, {'step': .5}, {'without': (STEERING,)}, {'without': (SPEED,)}, {'without': (GEAR,)},
                  {'old': (STEERING,)}, {'old': (SPEED,)}, {'old': (GEAR,)}, {'lengths': {STEERING: 1}}, {'lengths': {SPEED: 3}}, {'lengths': {GEAR: 2}}):
      road = Road(8300).drive(300)
      road.odd = 400
      for _ in range(20):
        road.drive(3, **wrong)
      seconds, *_ = road.part.result()['alone']
      self.assertLessEqual(seconds, clean.part.result()['alone'][0] + 1, wrong)
      self.assertAlmostEqual(road.lb(), 8300, delta=250, msg=wrong)
    for right in ({'steering': 38}, {'steering': -38}, {'travel': 5}, {'pressure': 2}, {'rpm': 1.005}, {'lengths': {STEERING: 2, SPEED: 4, GEAR: 3}}):
      self.assertGreater(Road(8300).drive(300).drive(60, **right).part.result()['alone'][0], clean.part.result()['alone'][0] + 50, right)

  def test_one_look_with_a_slipping_converter_spoils_its_second(self):
    road = Road(8300).drive(300)
    before = road.part.result()['alone'][0]
    for _ in range(60):
      road.drive(.9).drive(.1, rpm=1.06)  # over the whole second that is .6%
    self.assertLessEqual(road.part.result()['alone'][0], before + 2)  # the last ones before it

  def test_the_exhaust_brake_only_counts_with_fuel(self):
    road = Road(8300).drive(300)
    before = road.part.result()['alone'][0]
    road.odd = -900  # it holds
    road.drive(60, exhaust=True)
    self.assertLess(road.part.result()['alone'][0], before + 3)
    road.odd = 0
    strong = Road(20_000, gear=4, mph=40)
    strong.aim += 8  # always pushing
    self.assertGreater(strong.drive(100, exhaust=True).part.result()['alone'][0], 60)

  def test_a_gear_change_costs_the_seconds_around_it(self):
    clean = Road(8300).drive(300)
    road = Road(8300).drive(150)
    road.drive(.3, gear=5)  # the engine's speed still fits the old gear, but nobody knows what the torque does
    road.drive(149.7)
    lost = clean.part.result()['alone'][0] - road.part.result()['alone'][0]
    self.assertTrue(3 <= lost <= 5, lost)

  def test_a_hole_in_the_log(self):
    whole, road = Road(8300).drive(400), Road(8300).drive(200)
    road.at += 500
    road.drive(.1, step=0.0)  # as trip_summary says it
    road.drive(200)
    self.assertAlmostEqual(road.lb(), whole.lb(), delta=200)
    lost = whole.part.result()['alone'][0] - road.part.result()['alone'][0]
    self.assertTrue(3 <= lost <= 6, lost)  # none of them reaches over the hole

  def test_slow_or_silent_is_nothing(self):
    self.assertEqual(Weight().result(), {})
    self.assertEqual(Road(8300).drive(18).part.result(), {})
    self.assertEqual(Road(8300, mph=10, gear=4).drive(200).part.result(), {})
    road = Road(8300)
    with mock.patch.object(Weight, 'motion'):
      self.assertEqual(road.drive(200).part.result(), {})
    part = Weight()
    for stamp in range(0, 10**11, 10**8):  # a truck that says nothing at all
      part.sample(stamp, .1, None, None, dict.fromkeys(('gear', 'engineRpm', 'torqueLbFt', 'towHaul', 'exhaustBrake')), None)
    self.assertEqual(part.result(), {})

  def test_single_odd_seconds_hardly_move_it(self):
    road = Road(8300)
    for number in range(600):
      road.odd = 1500 if number % 20 == 5 and road.slope() > 0 else 0  # uphill, so they don't cancel each other out
      road.drive(1)
    self.assertAlmostEqual(road.lb(), 8300, delta=150)

  def test_torque_is_the_one_between_two_samples(self):
    part = Weight()
    for at, torque in ((1.0, 100), (1.1, 300), (1.2, None), (1.3, 200)):
      part.sample(round(at * 1e9), .1, 65, 0.0, {'gear': 'D', 'engineRpm': 1480, 'torqueLbFt': torque, 'towHaul': False, 'exhaustBrake': False}, None)
    self.assertEqual([look[4] for look in part.line], [100, 200, None, 200])

  def test_speeding_up_is_that_of_the_same_second(self):
    """Speeding up more and more: half a meter a second squared more each second. In the middle of the second that counts it is 1.225."""
    part, latest = Weight(), {(0, GEAR): bytes((0, 0, 0x60)), (0, STEERING): bytes((0x10, 0)), (0, SPEED): bytes(6)}
    for number in range(1, 41):
      at = number / 10
      mps = 20 + .25 * at ** 2
      part.motion(at, 'accelerometer', 9.8, 0.0, -1.0)
      part.look({key: (round(at * 1e9), data) for key, data in latest.items()})
      values = {'gear': 'D', 'engineRpm': mps * TURNS[6] * 30 / math.pi, 'torqueLbFt': 300, 'towHaul': False, 'exhaustBrake': False}
      part.sample(round(at * 1e9), .1, mps / .44704, 0.0, values, None)
    (at, felt, _, push), = part.around[0]
    self.assertEqual((at, felt), (2.5, 1.0))
    self.assertAlmostEqual(push * 1000, 300 * 1.3558179 * TURNS[6] * KEPT[6] - (ENGINE_KGM2 * TURNS[6] ** 2 + WHEELS_KG) * 1.225, delta=2)

  def test_a_second_is_taken_against_the_minute_on_both_sides(self):
    part = Weight()
    part.around[0].extend([(0.0, 7.0, 0.0, 0.0), (100.0, 1.0, 0.0, 2.0), (159.0, 3.0, 0.0, 4.0), (161.0, 9.0, 0.0, 9.0)])
    self.assertEqual(part._against(0, 1), (100.0, -1.0, 0.0, -1.0))

  def test_a_long_drive_takes_no_more_memory_and_weighs_the_same(self):
    road = Road(8300).drive(1500)
    size, lb = len(pickle.dumps(road.part)), road.lb()
    road.drive(6000)
    self.assertLess(len(pickle.dumps(road.part)), 1.3 * size)
    self.assertLess(size, 60_000)
    self.assertLessEqual(len(road.part.pieces[0]), PIECES)
    self.assertLess(len(road.part.open[0]), OPEN)
    self.assertAlmostEqual(road.lb(), lb, delta=80)
    self.assertGreater(road.part.result()['alone'][0], 7300)
    self.assertEqual(road.part.piece_s, [240, 30])  # a new piece is as long as the ones that were put together
    with mock.patch.object(truck_weight, 'OPEN', 10**6):  # every second kept until the end: the same sums, so none is lost on the way
      kept = Road(8300).drive(7500).part.result()['alone']
    for own, other in zip(road.part.result()['alone'][1:6], kept[1:6], strict=True):
      self.assertAlmostEqual(own, other, delta=.01 * abs(other))

  def test_asking_changes_nothing_and_a_saved_one_goes_on(self):
    quiet, asked = Road(8300).drive(2000), Road(8300)
    for _ in range(10):
      asked.drive(200)
      asked.part.result()
      asked.part = pickle.loads(pickle.dumps(asked.part))
    self.assertEqual(asked.part.result(), quiet.part.result())

  def test_the_sums_of_drives_add_up(self):
    one, other = Road(12_300).drive(300), Road(12_300, seed=5).drive(300)
    sums = [sum(pair) for pair in zip(one.part.result()['alone'][1:6], other.part.result()['alone'][1:6], strict=True)]
    self.assertAlmostEqual(pounds(sums), (one.lb() + other.lb()) / 2, delta=60)
    self.assertLess(len(json.dumps(one.part.result())), 90)

  def test_how_far_chance_can_move_it(self):
    """The spread of many drives must be about what one of them says of itself."""
    roads = []
    for seed in range(16):
      road = Road(8300, seed=seed)
      road.at = seed * 1000
      for _ in range(50):
        road.odd = road.random.gauss(0, 60)
        road.drive(6)
      roads.append(road)
    pounds_, says = [road.lb() for road in roads], sorted(road.part.result()['alone'][6] for road in roads)
    spread = (sum((lb - sum(pounds_) / 16) ** 2 for lb in pounds_) / 15) ** .5
    self.assertTrue(.5 < says[8] / spread < 2, (says[8], spread))


class SummaryTest(unittest.TestCase):
  def messages(self, seconds=120):
    """Out of the log: the sensor's messages between the truck's, in every form the driver of the sensor has."""
    extra = (*more(), (STEERING, (16, 0, 0, 0)))
    for index, item in enumerate(drive([(seconds, {'mph': 65, 'rpm': 1481, 'extra': extra})])):
      yield item
      if item.which() == 'can':
        for late in range(5):
          motion = event('accelerometer', item.logMonoTime / 1e9 + .001 + late * .02)
          motion.accelerometer.timestamp = motion.logMonoTime
          motion.accelerometer.init('acceleration').v = [9.8, 0.0, -.9 - .1 * math.sin(index / 50)]
          yield motion

  def read(self):
    trip = TripSummary()
    for item in self.messages():
      trip.add(item.as_reader())
    return trip

  def test_out_of_a_log(self):
    found = self.read().result()['truck']['weight']
    self.assertEqual(list(found), ['alone'])
    self.assertGreater(found['alone'][0], 110)

  def test_a_fault_costs_only_this(self):
    good = self.read().result()
    for where in ('look', 'motion', 'sample', 'result'):
      with mock.patch.object(Weight, where, side_effect=ZeroDivisionError):
        self.assertEqual(self.read().result(), good | {'truck': good['truck'] | {'weight': None}}, where)

  def test_the_reader_saves_it_and_the_trip_log_keeps_it(self):
    trip = self.read()
    again = trip_reader._Unpickler(__import__('io').BytesIO(pickle.dumps(trip, protocol=5))).load()
    self.assertEqual(again.result(), trip.result())
    self.assertIn('weight', LATER)


def sums(lb, seconds=300, off=150, drag=.8):
  """What a drive leaves behind: five sums that give these pounds."""
  xx, xz, zz = seconds / 20, seconds / 50, seconds / 1.5
  tonnes, drag = lb * KG / 1000, drag / 10
  return [seconds, xx, xz, zz, tonnes * xx + drag * xz, tonnes * xz + drag * zz, off]


def alone(number, lb=8300, **own):
  return line(number, towMiles=0.0, changes={'weight': {'alone': sums(lb, **own)}})


def towed(number, lb=9700, **own):
  return line(number, towMiles=10.0, changes={'tow': part(), 'weight': {'tow': sums(lb, **own)}})


USUAL = [{'when': number, 'facts': {'weight': {'alone': sums(8300), 'tow': None}}} for number in range(9)]


class PageTest(unittest.TestCase):
  def weigh(self, *lines):
    trips = ready(*lines)
    return weighed([trip for trip in trips if trip['towMiles']], [trip for trip in trips if not trip['towMiles']])

  def test_a_trailer(self):
    self.assertEqual(self.weigh(*map(alone, range(9)), towed(9), towed(10)),
                     {'seconds': 600, 'needed': 240, 'miles': 6, 'together': 9700, 'alone': 8300, 'trailer': 1400, 'within': 800, 'light': None, 'low': None,
                      'high': None, 'drives': 2})

  def test_what_is_shown_adds_up(self):
    for lb, usual in ((9657, 8312), (10_177, 8312), (9_749, 8_251), (9_751, 8_249)):
      found = self.weigh(*(alone(number, usual) for number in range(9)), towed(9, lb))
      self.assertEqual(found['trailer'], found['together'] - found['alone'])
      self.assertEqual([found[key] % 100 for key in ('together', 'alone', 'trailer', 'within')], [0] * 4)
      self.assertTrue(all(type(value) in (int, type(None)) for value in found.values()))

  def test_heavier_is_less_certain(self):
    self.assertEqual([within(lb) for lb in (-500, 0, 3000, 4500, 6000, 8000, 10_000, 15_000)], [800, 800, 800, 1000, 1200, 1400, 1600, 2400])
    for lb, off in ((3000, 800), (6000, 1200), (10_000, 1600), (15_000, 2400)):
      self.assertEqual(self.weigh(*map(alone, range(9)), towed(9, 8300 + lb))['within'], off)

  def test_a_drive_that_scatters_says_so(self):
    self.assertEqual(self.weigh(*map(alone, range(9)), towed(9, off=700))['within'], 1400)
    self.assertEqual(self.weigh(*map(alone, range(9)), towed(9, off=None))['within'], 800)
    both = self.weigh(*map(alone, range(9)), towed(9, off=700), towed(10, off=700))
    self.assertEqual(both['within'], 1000)  # two of them, half as much by chance

  def test_no_drive_with_a_number_of_its_own_says_more_than_the_page(self):
    found = self.weigh(*map(alone, range(9)), towed(9, 11_200), *(towed(number, 12_500) for number in range(10, 13)), towed(13, 12_000, seconds=60))
    self.assertEqual((found['trailer'], found['within'], found['low']), (3900, 1000, None))
    self.assertEqual(self.weigh(*map(alone, range(9)), *(towed(number, 8300) for number in range(9, 18)), towed(18, 9700))['light'], 1400)
    self.assertEqual(self.weigh(*map(alone, range(9)), *(towed(number, 8300) for number in range(9, 18)), towed(18, 9700, seconds=239))['light'], 900)

  def test_too_little(self):
    few = self.weigh(*map(alone, range(9)), towed(9, seconds=120), towed(10, seconds=119))
    self.assertEqual((few['seconds'], few['trailer'], few['within'], few['together'], few['light']), (239, None, None, None, None))
    self.assertEqual(self.weigh(*map(alone, range(9)), towed(9, seconds=120), towed(10, seconds=120))['trailer'], 1400)
    self.assertEqual([self.weigh(*map(alone, range(count)), towed(9))['alone'] for count in (0, 4, 5)], [None, None, 8300])
    self.assertIsNone(self.weigh(*map(alone, range(4)), towed(9))['trailer'])
    self.assertIsNone(self.weigh(*(alone(number, seconds=239) for number in range(9)), towed(9))['alone'])
    self.assertIsNone(self.weigh(*map(alone, range(9))))  # nothing was ever towed
    self.assertIsNone(self.weigh(*map(alone, range(9)), line(9, towMiles=10.0, changes={'tow': part()})))  # read before there was this
    nothing = self.weigh(*map(alone, range(9)), line(9, towMiles=10.0, changes={'tow': part(), 'weight': {}}))
    self.assertEqual((nothing['seconds'], nothing['trailer']), (0, None))

  def test_too_light_to_tell(self):
    for lb, most in ((8300, 800), (8900, 1400), (9100, 1600), (7900, 800)):
      found = self.weigh(*map(alone, range(9)), towed(9, lb))
      self.assertEqual((found['trailer'], found['light'], found['within']), (None, most, 800), lb)
    self.assertEqual(self.weigh(*map(alone, range(9)), towed(9, 9200))['trailer'], 900)

  def test_loaded_and_empty_are_not_one_weight(self):
    def ends(*own):
      found = self.weigh(*map(alone, range(9)), *(towed(9 + index, 8300 + lb, seconds=seconds) for index, (lb, seconds) in enumerate(own)))
      if found['low'] is None:
        return found['trailer'], found['light']
      self.assertEqual([found[key] for key in ('trailer', 'light', 'together')], [None] * 3)  # no single number beside it
      return found['low'], found['high'], found['within']

    self.assertEqual(ends((2000, 300), (8000, 300)), (2000, 8000, 1400))
    self.assertEqual(ends(*[(200, 300)] * 9, (6000, 300)), (200, 6000, 1200))  # never "less than 1,600 lb"
    self.assertEqual(ends((6000, 200), (300, 2000)), (300, 6000, 1400))  # loaded there, empty back, and too short for a number of its own
    self.assertEqual(ends((8000, 230), (1500, 230)), (1500, 8000, 1500))
    self.assertEqual(ends((-900, 300), (2500, 300)), (0, 2500, 800))  # a trailer has no weight below nothing
    self.assertEqual(ends((-900, 300), (-4000, 300)), (None, 800))
    self.assertEqual(ends((-2000, 900), (500, 300)), (None, 800))
    self.assertEqual(ends((2000, 300), (3300, 300)), (2700, None))
    self.assertEqual(ends((0, 300), (1600, 300)), (0, 1600, 800))
    self.assertEqual(ends((6000, 2000), (300, 200)), (300, 6000, 1200))
    self.assertEqual(ends((3000, 200), (4000, 200), (200, 200)), (200, 4000, 1100))  # all of them too short by themselves: then all of them count
    for off, apart in ((150, True), (900, False)):  # drives that say themselves that they scatter
      self.assertIs(self.weigh(*map(alone, range(9)), towed(9, 9300, off=off), towed(10, 11_300, off=off))['low'] is not None, apart, off)
    # A short one that the others are within reach of doesn't move the ends, one that is out of it does.
    self.assertEqual(ends((1000, 300), (6000, 300), (7000, 40), (-500, 40)), (1000, 6000, 1200))
    self.assertEqual(ends((1000, 300), (5000, 300), (16_000, 60)), (1000, 16_000, 5200))

  def test_one_load_is_rarely_called_two(self):
    """Made-up trailers that never change, each drive as far off as the page itself says: at most about one in twenty, however many drives there are."""
    chance, tries = random.Random(5), 400
    for count in (2, 5, 20, 50):
      wrong = 0
      for _ in range(tries):
        own = []
        for number in range(count):
          seconds = round(math.exp(chance.uniform(math.log(20), math.log(700))))
          lb = 8300 + 4000 + chance.gauss(0, within(4000) / 1.645 * max(1, (240 / seconds) ** .5))
          own.append({'when': number, 'facts': {'weight': {'alone': None, 'tow': sums(lb, seconds=seconds, off=None)}}})
        wrong += weighed(own, USUAL)['low'] is not None
      self.assertLess(wrong, .09 * tries, count)
    for number in range(2, 12):  # and a load among empty ones is seen
      self.assertIsNotNone(self.weigh(*map(alone, range(9)), *(towed(9 + index, 8500) for index in range(number)), towed(40, 13_300))['low'], number)

  def test_the_last_tow_stands_below_a_range(self):
    def last(own, tow):
      trips = ready(*map(alone, range(9)), *(towed(9 + index, 8300 + lb, seconds=seconds) for index, (lb, seconds) in enumerate(own)))
      found = with_last(trips[9:], trips[:9], trips[-tow:])
      self.assertEqual({key: value for key, value in found.items() if key != 'last'}, weighed(trips[9:], trips[:9]))
      return found['last'] and [found['last'][key] for key in ('tow', 'trailer', 'within', 'light')] + [found['last']['day'] == trips[-1]['day'].isoformat()]

    self.assertIsNone(last([(2000, 300)] * 3, 2))
    self.assertEqual(last([(200, 300), (6000, 300), (6000, 300)], 2), [True, 6000, 1200, None, True])
    self.assertEqual(last([(6000, 300), (200, 300)], 1), [True, None, 800, 1000, True])
    self.assertEqual(last([(200, 300), (6000, 300)], 2), [False, 6000, 1200, None, True])  # loaded in the middle of the last tow
    self.assertEqual(last([(200, 300), (6000, 100)], 2), [False, None, None, None, True])  # and then too short to say
    self.assertEqual(last([(200, 300), (6000, 100), (6000, 150)], 2), [True, 6000, 1200, None, True])

  def test_the_truck_alone_is_that_of_the_same_time(self):
    trips = [alone(number, 7000) for number in range(70)] + [alone(number, 8300) for number in range(70, 135)] + [towed(135)]
    self.assertEqual(self.weigh(*trips)['alone'], 8300)
    self.assertEqual(self.weigh(*trips[:134], towed(0))['alone'], 7000)
    self.assertEqual(self.weigh(*[alone(number, lb) for number, lb in enumerate((8000, 8100, 8300, 8400, 15_000))], towed(9))['alone'], 8300)
    # Nearest to the middle of the tows, not to the first or the last one.
    trips = [alone(number, lb) for start, lb in ((0, 7000), (100, 8300), (200, 9000)) for number in range(start, start + 61)]
    self.assertEqual(self.weigh(*trips, towed(70), towed(130), towed(190))['alone'], 8300)

  def test_the_last_tow(self):
    at = lambda number, hour, **own: towed(number) | {'startTime': ready(alone(number))[0]['when'] - 8 * 3600 + hour * 3600, 'seconds': 1800.0} | own  # noqa: E731

    def both(lines, behind=lambda trip: None):
      trips = ready(*lines)
      return [trip['id'] for trip in last_tow(trips, [trip for trip in trips if trip['towMiles']], {trip['id']: behind(trip) for trip in trips})]

    self.assertEqual(both([]), [])
    self.assertEqual(both([alone(1)]), [])
    self.assertEqual(both([at(1, 8), at(2, 8)]), [name(2)])  # a day apart
    same = at(1, 8), at(2, 0, startTime=ready(alone(1))[0]['when'] + 3 * 3600), alone(3)
    self.assertEqual(both(same), [name(1), name(2)])
    self.assertEqual(both(same, lambda trip: trip['id'] == name(2)), [name(2)])  # another trailer
    between = line(5, startTime=ready(alone(1))[0]['when'] + 1.5 * 3600, seconds=600.0, towMiles=0.0)
    self.assertEqual(both([*same, between]), [name(2)])  # without it between them
    self.assertEqual(both([*same, between | {'miles': .5}]), [name(1), name(2)])  # only moved

  def test_on_both_pages(self):
    trips = ready(*map(alone, range(9)), towed(9), towed(10, 14_300))
    rows = trailers(trips, [], {1: 'A', 2: 'B', 3: 'C'}, {trip['id']: {name(9): 1, name(10): 2}.get(trip['id']) for trip in trips})['trailers']
    self.assertEqual([row['weight'] and row['weight']['trailer'] for row in rows], [1400, 6000, None])
    # A drive that was partly towed is no drive of the truck alone, also where its own side without tow/haul is known.
    partly = [line(number, towMiles=2.0, changes={'tow': part(), 'weight': {'alone': sums(20_000)}}) for number in range(20, 40)]
    trips = ready(*map(alone, range(9)), towed(9), *partly)
    rows = trailers(trips, [], {1: 'A'}, {trip['id']: {name(9): 1}.get(trip['id']) for trip in trips})['trailers']
    self.assertEqual(rows[0]['weight']['alone'], 8300)
    self.assertIn('drives', towing(trips, []))

  def test_damaged_lines(self):
    good = sums(8300)
    self.assertEqual(parse_weight({'tow': good, 'other': good}), {'alone': None, 'tow': good})
    for wrong in (None, [], 'x', good[:6], [*good, 1], [-1, *good[1:]], [300, 0, *good[2:]],
                  [300, -5, *good[2:]], [*good[:2], float('nan'), *good[3:]], [*good[:4], 1e99, 1, 1],
                  [True, *good[1:]], [*good[:6], -1], [*good[:6], 'x'], [*good[:6], 1.5]):
      self.assertEqual(parse_weight({'tow': wrong}), {'alone': None, 'tow': None}, wrong)
      json.dumps(self.weigh(*map(alone, range(9)), line(9, towMiles=10.0, changes={'tow': part(), 'weight': {'tow': wrong}})), allow_nan=False)
    for wrong in (None, [], 'x', 5):
      self.assertIsNone(parse_weight(wrong))
    self.assertIsNone(parse_facts(json.dumps({'oilLife': 5}))['weight'])


if __name__ == '__main__':
  unittest.main()
