"""What slowed the truck: moments with known shares, and what the drive report makes of them."""

import json
import pickle
import unittest
from unittest import mock

from openpilot.starpilot.galaxy.tests.test_trip_log import drive, name, summarize
from openpilot.starpilot.galaxy.tests.test_truck_facts import more
from openpilot.starpilot.galaxy.tests.test_truck_pages import ZONE, line, parsed
from openpilot.starpilot.galaxy.trip_log import LATER, report_view
from openpilot.starpilot.galaxy.truck_live import LITERS_PER_GALLON
from openpilot.starpilot.galaxy.truck_slowed import GEAR, SPEED, Slowed, parse_slowed, percents, slowed


class PartTest(unittest.TestCase):
  def setUp(self):
    self.part, self.at = Slowed(), 100.0

  def go(self, seconds, *, mps=20.0, pressure=0, nm=0.0, liters_per_hour=0.0, gear=6, lever='D', exhaust=False, tow=False, step=.1, without=()):
    for _ in range(round(seconds * 10)):
      self.at += .1
      stamp = round(self.at * 1e9)
      self.part.look({(0, address): (stamp, bytes(data)) for address, data in ((SPEED, (pressure >> 8, pressure & 255)), (GEAR, (0, 0, gear << 4)))
                      if address not in without})
      self.part.sample(stamp, step, mps / .44704, liters_per_hour / 3600 * step / LITERS_PER_GALLON,
                       {'gear': lever, 'torqueLbFt': nm / 1.3558179, 'towHaul': tow, 'exhaustBrake': exhaust}, None)
    return self.part.result()

  def test_air_and_rolling(self):
    """A hundred seconds at 20 m/s without gas: 2000 m with .1679 m/s2 for the tires and .0582 for the air."""
    self.assertEqual(self.go(100), [[0, round(2000 * (.1679 + .1455 * .4)), 0, 0], [0, 0, 0, 0]])

  def test_the_pads(self):
    pads, air, engine, exhaust = self.go(10, pressure=1000)[0]
    self.assertAlmostEqual(pads, 200 * (1.3388 - .0799 - .1385 * .8), delta=1)
    self.assertEqual((air, engine, exhaust), (45, 0, 0))
    self.setUp()
    self.assertEqual(self.go(10, pressure=40)[0][0], 0)  # the sensor's own zero moves
    self.setUp()
    self.assertGreater(self.go(10, pressure=300, liters_per_hour=20, nm=500)[0][0], 0)  # also with a foot on the gas

  def test_the_engine_and_the_exhaust_brake(self):
    held = 200 * .5568 * 100 * .625 * 3.73 / .4235 / 3700
    self.assertEqual(self.go(10, nm=-100)[0][2:], [round(held), 0])
    for changes, place in (({'exhaust': True}, 1), ({}, 0), ({'exhaust': True, 'liters_per_hour': 5}, 0)):
      self.setUp()
      own = self.go(10, nm=-400, **changes)[0][2:]
      self.assertEqual((own[place], own[1 - place]), (round(held * 4), 0), changes)
    self.setUp()
    self.assertEqual(self.go(10, nm=-130, exhaust=True)[0][3], 0)  # switched on, but it doesn't hold
    self.setUp()
    self.assertAlmostEqual(self.go(10, nm=-100, gear=3)[0][2], held * 1.41 / .625, delta=1)

  def test_what_is_not_slowing_does_not_count(self):
    for changes in ({'liters_per_hour': 10, 'nm': 200}, {'mps': .5}, {'lever': 'R'}, {'lever': None}, {'gear': 0}, {'gear': 7}, {'step': 0.0}, {'step': 1.5},
                    {'without': (SPEED,)}, {'without': (GEAR,)}):
      self.setUp()
      self.assertIsNone(self.go(10, **{'pressure': 0} | changes), changes)
    part = Slowed()
    for stamp in range(0, 10**10, 10**8):
      part.sample(stamp, .1, None, None, dict.fromkeys(('gear', 'torqueLbFt', 'towHaul', 'exhaustBrake')), None)
    self.assertIsNone(part.result())

  def test_a_message_that_is_too_short_is_none(self):
    values = {'gear': 'D', 'torqueLbFt': 0, 'towHaul': False, 'exhaustBrake': False}
    for speed, gear, read in ((2, 3, True), (1, 3, False), (2, 2, False)):
      part = Slowed()
      part.look({(0, SPEED): (10**9, bytes((4, 0))[:speed]), (0, GEAR): (10**9, bytes((0, 0, 0x60))[:gear])})
      part.sample(10**9, .1, 45, 0.0, values, None)
      self.assertIs(part.result() is not None, read, (speed, gear))

  def test_an_old_message_is_none(self):
    latest = {(0, SPEED): (10**9, bytes((4, 0))), (0, GEAR): (10**9, bytes((0, 0, 0x60)))}
    values = {'gear': 'D', 'torqueLbFt': 0, 'towHaul': False, 'exhaustBrake': False}
    self.part.look(latest)
    self.part.sample(3 * 10**9, .1, 45, 0.0, values, None)
    self.assertIsNone(self.part.result())
    self.part.sample(15 * 10**8, .1, 45, 0.0, values, None)
    self.assertIsNotNone(self.part.result())

  def test_tow_haul_is_kept_apart_and_a_saved_one_goes_on(self):
    alone = self.go(10)[0]
    self.part = pickle.loads(pickle.dumps(self.part))
    self.assertEqual(self.go(10, tow=True, pressure=500)[0], alone)
    self.assertGreater(self.part.result()[1][0], 0)

  def test_out_of_a_log(self):
    braking = *more(liters_per_hour=0), (SPEED, (1, 0, 0, 0, 22, 80, 0, 0))
    moments = [(60, {'mph': 60, 'extra': more()}), (20, {'mph': 45, 'liters_per_hour': 0, 'torque_nm': -100, 'extra': braking})]
    good = summarize(moments)
    pads, air, engine, exhaust = good['truck']['slowed'][0]
    self.assertTrue(pads > 50 and air > 40 and engine > 10 and exhaust == 0, good['truck']['slowed'])
    self.assertIn('slowed', LATER)
    self.assertEqual(len(list(drive(moments))), 1602 + 1)
    for where in ('look', 'sample', 'result'):
      with mock.patch.object(Slowed, where, side_effect=ZeroDivisionError):
        self.assertEqual(summarize(moments), good | {'truck': good['truck'] | {'slowed': None}}, where)


def made(number, *sums, miles=10.0, tow=(0, 0, 0, 0), **own):
  return line(number, changes={'slowed': [list(sums), list(tow)]}, miles=miles, **own)


class ReportTest(unittest.TestCase):
  def show(self, *lines, place=-1):
    trips = parsed(*lines)
    return slowed(trips[place], trips)

  def test_whole_percents_make_a_hundred(self):
    self.assertEqual(percents(((1, 1, 1, 0), (0, 0, 0, 0))), {'pads': 34, 'air': 33, 'engine': 33, 'exhaust': 0})
    self.assertEqual(percents(((560, 350, 83, 7), (0, 0, 0, 0))), {'pads': 56, 'air': 35, 'engine': 8, 'exhaust': 1})
    self.assertEqual(percents(((10, 10, 0, 0), (30, 10, 20, 20))), {'pads': 40, 'air': 20, 'engine': 20, 'exhaust': 20})
    for first in range(1, 300, 7):
      self.assertEqual(sum(percents(((first, 101, 57, 3), (0, 0, 0, 0))).values()), 100)

  def test_a_drive_among_others(self):
    others = [made(number, 50 + number, 50 - number, 0, 0) for number in range(11)]
    self.assertEqual(self.show(*others, made(20, 700, 200, 100, 0)),
                     {'needed': 2.0, 'percent': {'pads': 70, 'air': 20, 'engine': 10, 'exhaust': 0}, 'tow': False, 'usual': [51, 59]})
    self.assertIsNone(self.show(*others[:9], made(20, 700, 200, 100, 0))['usual'])  # too few others
    short = [made(number, 99, 1, 0, 0, miles=1.9) for number in range(11, 15)]
    behind = [made(number, 99, 1, 0, 0, tow=(9, 0, 0, 0)) for number in range(15, 20)]
    self.assertEqual(self.show(*others, *short, *behind, made(20, 700, 200, 100, 0))['usual'], [51, 59])
    partly = self.show(*others, made(20, 10, 10, 0, 0, tow=(30, 10, 20, 20)))  # both sides of it, with and without tow/haul
    self.assertEqual((partly['tow'], partly['percent']), (True, {'pads': 40, 'air': 20, 'engine': 20, 'exhaust': 20}))

  def test_the_others_are_those_closest_in_time(self):
    old, newer = [made(number, 10, 90, 0, 0) for number in range(100)], [made(number, 60, 40, 0, 0) for number in range(100, 200)]
    self.assertEqual(self.show(*old, *newer, made(200, 1, 1, 0, 0))['usual'], [60, 60])
    self.assertEqual(self.show(*old, *newer, made(200, 1, 1, 0, 0), place=0)['usual'], [10, 10])

  def test_too_short_and_unknown(self):
    self.assertEqual(self.show(made(1, 5, 5, 0, 0, miles=1.99)), {'needed': 2.0, 'percent': None, 'tow': False, 'usual': None})
    self.assertIsNotNone(self.show(made(1, 5, 5, 0, 0, miles=2.0))['percent'])
    self.assertIsNone(self.show(line(1)))  # read before there was this
    for wrong in (None, [], 'x', [[1, 2, 3], [0, 0, 0, 0]], [[1, 2, 3, 4]], [[0] * 4] * 2, [[-1, 2, 3, 4], [0] * 4], [[1, 2, 3, None], [0] * 4],
                  [[1, 2, 3, 1e300], [0] * 4], [[True, 2, 3, 4], [0] * 4], [5, 6], {'a': 1}):
      self.assertIsNone(self.show(line(1, changes={'slowed': wrong})), wrong)
    for text in (None, '', '{', '[]', '{}', '{"slowed":[[1,2,3,NaN],[0,0,0,0]]}'):
      self.assertIsNone(parse_slowed(text), text)

  def test_in_the_answer(self):
    answer = report_view(parsed(*(made(number, 50, 50, 0, 0) for number in range(12))), ZONE, name(3))
    self.assertEqual((answer['slowed']['percent']['pads'], answer['slowed']['usual']), (50, [50, 50]))
    self.assertIsNone(report_view([], ZONE)['slowed'])
    json.dumps(answer, allow_nan=False)
    with mock.patch('openpilot.starpilot.galaxy.truck_slowed.percents', side_effect=ZeroDivisionError):
      broken = report_view(parsed(*(made(number, 50, 50, 0, 0) for number in range(12))), ZONE, name(3))
    self.assertEqual(broken, answer | {'slowed': None})


if __name__ == '__main__':
  unittest.main()
