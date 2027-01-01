"""The engine with tow/haul on and off for the Towing log: what a drive keeps of it, and what the page makes of many."""

import json
import unittest

from openpilot.starpilot.galaxy.tests.test_truck_engine import CRUISE, message
from openpilot.starpilot.galaxy.tests.test_truck_pages import line, part, ready
from openpilot.starpilot.galaxy.tow_engine import LIMITS, parse_at_speed, side_by_side
from openpilot.starpilot.galaxy.truck_engine import AT_SPEED, CLASSES, Engine
from openpilot.starpilot.galaxy.truck_facts import SPEEDS
from openpilot.starpilot.galaxy.truck_pages import towing

LEVEL = .0063
NAMES = list(AT_SPEED)


def drive(*moments, engine=None):
  """(seconds, mph, tow/haul, changes): a steady cruise, ten times a second. gallons an hour: 4."""
  engine, at = engine or Engine(), 100.0
  for seconds, mph, tow, *changes in moments:
    says = {'pitch': LEVEL, 'coolant': 190, 'cleaning': 0, 'gallons': 4 / 36000, 'without': ()} | (changes[0] if changes else {})
    for _ in range(round(seconds * 10)):
      stamp = round(at * 1e9)
      for name, number in (CRUISE | {'mph': round(mph * 1.609344 * 128)}).items():
        if name not in says['without']:
          engine.answer(stamp, message(name, number))
      values = {'torqueLbFt': 300, 'coolantF': says['coolant'], 'towHaul': tow}
      engine.truck(stamp + 1, .1, says['gallons'], values, [90, 300], bytes([says['cleaning']]), says['pitch'])
      at += .1
  return engine


def rows(*moments, **more):
  return [dict(zip(('speed', 'tow', 'looks', *NAMES), item, strict=True)) for item in drive(*moments, **more).at_speed()]


class DriveTest(unittest.TestCase):
  def test_by_hand(self):
    own, = rows((60, 70, True))
    self.assertEqual((own['speed'], own['tow']), (4, 1))
    self.assertAlmostEqual(own['looks'], 115, delta=8)
    # 2624/64 kPa of boost; 7040/128 thousand rpm; 3260/20 kPa before the turbo over 84 kPa of air; 138000/128 bar
    self.assertEqual({name: own[name] for name in NAMES}, {'boost': 5.9, 'turbo': 55.0, 'exhaust': 11.5, 'exhaustF': 360, 'rail': 15637, 'vanes': 77,
                                                          'line': 90, 'rpm': 1600, 'horsepower': 90, 'gallonsPerHour': 4.0})

  def test_each_speed_and_tow_haul_by_itself(self):
    found = rows((30, 70, False), (30, 70, True), (30, 50, True), (30, 30, False))
    self.assertEqual([(own['speed'], own['tow']) for own in found], [(0, 0), (2, 1), (4, 0), (4, 1)])

  def test_only_what_is_alike_counts(self):
    for changes in ({'pitch': LEVEL + .012}, {'pitch': LEVEL - .012}, {'pitch': None}, {'pitch': 0.0}, {'coolant': 150}, {'coolant': None}, {'cleaning': 0x50},
                    {'without': ('mph',)}):
      self.assertEqual(rows((60, 70, True, changes)), [], changes)
    self.assertEqual(rows((60, 70, None)), [])  # the truck doesn't say whether it is on
    self.assertEqual(rows((60, 20, True)) + rows((60, 90, True)), [])
    self.assertEqual(rows(*[(2, 60 + 4 * (number % 2), True) for number in range(30)]), [])  # never steady for three seconds
    self.assertEqual(rows((4, 70, True)), [])  # too short

  def test_a_value_that_is_missing_costs_only_itself(self):
    own, = rows((60, 70, True, {'without': ('boost',), 'gallons': None}))
    self.assertEqual({name for name in NAMES if own[name] is None}, {'boost', 'gallonsPerHour'})

  def test_without_the_gauge(self):
    self.assertEqual(Engine().at_speed(), [])
    self.assertEqual(rows((60, 70, True, {'without': tuple(CRUISE)})), [])

  def test_the_speeds_are_those_of_the_other_pages(self):
    self.assertEqual(CLASSES, SPEEDS)
    self.assertEqual(set(LIMITS), set(AT_SPEED))


def kept(speed, tow, looks, **values):
  return [speed, tow, looks, *(values.get(name, 10) for name in NAMES)]


class PageTest(unittest.TestCase):
  def page(self, *lines):
    return {item['from']: item for item in side_by_side(ready(*lines))['speeds']}

  def test_over_all_the_time_there_is(self):
    on = lambda number, *own: line(number, towMiles=10.0, changes={'tow': part(), 'atSpeed': list(own)})  # noqa: E731
    off = lambda number, *own: line(number, towMiles=0.0, changes={'atSpeed': list(own)})  # noqa: E731
    found = self.page(on(1, kept(4, 1, 100, boost=8.0)), on(2, kept(4, 1, 300, boost=9.0), kept(4, 0, 500, boost=1.0)), off(3, kept(4, 0, 200, boost=4.0)),
                      off(4, kept(4, 0, 200, boost=5.0)), off(5, kept(2, 0, 60, boost=2.0)))
    at = found[65]
    # Drive 2 had tow/haul on for a while: what it did with it off says nothing about a truck without a trailer.
    self.assertEqual((at['on']['boost'], at['on']['seconds'], at['on']['drives']), (8.8, 200, 2))
    self.assertEqual((at['off']['boost'], at['off']['seconds'], at['off']['drives']), (4.5, 200, 2))
    self.assertEqual((found[45]['on']['seconds'], found[45]['on']['boost'], found[45]['off']['boost']), (0, None, 2.0))

  def test_nothing_of_a_damaged_line_becomes_a_number(self):
    good = kept(4, 1, 100)
    self.assertEqual(len(parse_at_speed([good])), 1)
    for wrong in (None, {}, 'x', 7):
      self.assertIsNone(parse_at_speed(wrong))
    for wrong in ([], good[:-1], [*good, 1], [6, *good[1:]], [-1, *good[1:]], [4, 2, *good[2:]], [4, True, *good[2:]], [4, 1, 3, *good[3:]], 'x', None):
      self.assertEqual(parse_at_speed([wrong]), [], wrong)
    for wrong in ('1', True, None, 1e9, float('nan'), [1]):
      self.assertIsNone(parse_at_speed([[*good[:3], wrong, *good[4:]]])[0]['boost'])

  def test_old_drives_have_nothing(self):
    body = towing(ready(line(1), line(2, towMiles=10.0, changes={'tow': part()})), [])
    self.assertEqual(body['count'], 1)
    found = side_by_side(ready(line(1)))
    self.assertEqual({item['on']['seconds'] + item['off']['seconds'] for item in found['speeds']}, {0})
    json.dumps(found, allow_nan=False)


if __name__ == '__main__':
  unittest.main()
