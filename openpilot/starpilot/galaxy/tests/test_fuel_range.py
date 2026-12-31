"""Miles left in the tank: made-up drives with known answers. How it did on the recorded drives is in fuel_range itself."""

import unittest

from openpilot.starpilot.galaxy.fuel_range import (COUNTED, COUNTED_LIMITS, FULL_GALLONS, GAUGE_S, MIN_MILES, MIN_TOWED_MILES, RECENT_MILES, Gauge, averages,
                                                   counted_per_gallon, left)


def drive(number, miles=20.0, mpg=15.0, tow=None, **facts):
  """tow: miles and mpg of the part with tow/haul on. The gauge says nothing unless told."""
  own = None if tow is None else {'miles': tow[0], 'gallons': tow[0] / tow[1]}
  return {'id': f'd{number}', 'miles': miles, 'gallons': None if mpg is None else miles / mpg, 'tow': own, 'towMiles': 0.0 if tow is None else tow[0],
          'facts': {'gaugeStart': None, 'gaugeEnd': None, 'fill': None} | facts}


def tank(first, start, falls, counted, drives=5):
  """Drives of one tank: the gauge falls by so much altogether, and the engine counts so many gallons."""
  return [drive(first + index, 15 * counted / drives, gaugeStart=start - falls * index / drives, gaugeEnd=start - falls * (index + 1) / drives)
          for index in range(drives)]


ALONE = [drive(number) for number in range(10)]
TOWED = [drive(100 + number, 15, 10, (15, 10)) for number in range(4)]


class GaugeTest(unittest.TestCase):
  def test_a_curve_changes_nothing_and_a_fill_up_shows_soon(self):
    gauge = Gauge()
    self.assertIsNone(gauge.level())
    gauge.add(None)
    self.assertIsNone(gauge.level())
    for _ in range(GAUGE_S):
      gauge.add(20.0)
    for swing in (21.8, 18.2, 21.5, None, 18.5) * 5:
      gauge.add(swing)
    self.assertEqual(gauge.level(), 20.0)
    for _ in range(GAUGE_S // 2 + 1):
      gauge.add(28.5)
    self.assertEqual(gauge.level(), 28.5)
    gauge.forget()
    self.assertIsNone(gauge.level())


class CountedTest(unittest.TestCase):
  def test_how_fast_the_gauge_falls(self):
    self.assertEqual(counted_per_gallon([]), COUNTED)
    self.assertEqual(counted_per_gallon(tank(0, 28, 15, 13.5)), COUNTED)  # not enough yet
    self.assertAlmostEqual(counted_per_gallon(tank(0, 28, 24, 21.6)), .9)
    two = tank(0, 28, 12, 10.8) + tank(5, 28, 12, 12.0)
    self.assertAlmostEqual(counted_per_gallon(two), 22.8 / 24)
    # The drive with the fill-up is left out, and so is one that doesn't know its fuel or its tank.
    filled = drive(50, gaugeStart=16.0, gaugeEnd=28.0, fill={'gallons': 12.0})
    self.assertAlmostEqual(counted_per_gallon([*two[:5], filled, *two[5:]]), 22.8 / 24)
    for broken in (drive(51, mpg=None, gaugeStart=16.0, gaugeEnd=15.0), drive(51)):
      self.assertAlmostEqual(counted_per_gallon([*two[:5], broken, *two[5:]]), 22.8 / 24)

  def test_nonsense_stays_within_limits(self):
    self.assertEqual(counted_per_gallon(tank(0, 28, 25, 5)), COUNTED_LIMITS[0])
    self.assertEqual(counted_per_gallon(tank(0, 28, 25, 50)), COUNTED_LIMITS[1])
    self.assertEqual(counted_per_gallon(tank(0, 20, -4, 3)), COUNTED)

  def test_only_the_last_tanks_count(self):
    old = [item for number in range(6) for item in tank(10 * number, 28, 20, 21)]
    new = [item for number in range(6, 11) for item in tank(10 * number, 28, 20, 18)]
    self.assertAlmostEqual(counted_per_gallon(old + new), .9)


class AveragesTest(unittest.TestCase):
  def test_each_kind_by_its_own_miles(self):
    found = averages(ALONE + TOWED, {}, {}, None)
    self.assertAlmostEqual(found['alone']['mpg'], 15)
    self.assertAlmostEqual(found['tow']['mpg'], 10)
    self.assertEqual((found['alone']['miles'], found['tow']['miles'], found['tow']['drives'], found['trailer']), (200, 60, 4, None))
    # Of a drive with both, each part counts where it belongs.
    mixed = averages(ALONE + [drive(9, 40, 12, (20, 10))] * 2, {}, {}, None)
    self.assertAlmostEqual(mixed['tow']['mpg'], 10)
    self.assertAlmostEqual(mixed['alone']['mpg'], 240 / (200 / 15 + 2 * (40 / 12 - 2)))

  def test_too_few_miles_are_no_average(self):
    self.assertEqual(averages([], {}, {}, None), {'counted': COUNTED, 'alone': None, 'tow': None, 'trailer': None})
    self.assertIsNone(averages([drive(0, MIN_MILES - 1)], {}, {}, None)['alone'])
    self.assertIsNotNone(averages([drive(0, MIN_MILES)], {}, {}, None)['alone'])
    self.assertIsNone(averages([drive(0, 30, 10, (MIN_TOWED_MILES + 5, 10))], {}, {}, None)['tow'])  # one drive can be all uphill
    self.assertIsNone(averages([drive(0, 5, 10, (5, 10))] * 3, {}, {}, None)['tow'])
    self.assertIsNone(averages([drive(number, mpg=None) for number in range(9)], {}, {}, None)['alone'])

  def test_the_newest_miles_count(self):
    old, new = [drive(number, 50, 10) for number in range(20)], [drive(number, 50, 16) for number in range(int(RECENT_MILES / 50))]
    self.assertAlmostEqual(averages(old + new, {}, {}, None)['alone']['mpg'], 16)

  def test_a_trailer_by_its_own_drives_or_else_by_all(self):
    heavy = [drive(200 + number, 15, 8, (15, 8)) for number in range(3)]
    trips, names = ALONE + TOWED + heavy, {1: 'Boat', 2: 'Dump trailer'}
    behind = {trip['id']: 2 for trip in heavy} | {trip['id']: None for trip in TOWED}
    own = averages(trips, behind, names, 2)['trailer']
    self.assertEqual((own['name'], own['own'], own['average']['drives']), ('Dump trailer', True, 3))
    self.assertAlmostEqual(own['average']['mpg'], 8)
    other = averages(trips, behind, names, 1)
    self.assertEqual((other['trailer']['own'], other['trailer']['average']), (False, other['tow']))


class LeftTest(unittest.TestCase):
  FOUND = {'counted': .9, 'alone': {'mpg': 15.0, 'miles': 200, 'drives': 10}, 'tow': {'mpg': 10.0, 'miles': 60, 'drives': 4}, 'trailer': None}
  TRAILER = {'name': 'Boat', 'own': True, 'average': {'mpg': 8.0, 'miles': 40, 'drives': 3}}

  def miles(self, result):
    return [(case['with'], case['miles']) if case else None for case in (result['now'], result['other'])]

  def test_as_the_truck_is_now_and_the_other_case(self):
    alone = left(20.0, self.FOUND, False)
    self.assertEqual(self.miles(alone), [('alone', 270), ('tow', 180)])
    self.assertEqual((alone['now']['low'], alone['now']['high'], alone['now']['quarter']), (220, 320, round((20 - FULL_GALLONS / 4) * 1.35) * 10))
    full = left(28.0, self.FOUND, True)['now']
    self.assertEqual((full['miles'], full['low'], full['high']), (250, 190, 320))  # with tow/haul it is wider: far fewer miles are known
    self.assertEqual(self.miles(left(20.0, self.FOUND, True)), [('tow', 180), ('alone', 270)])
    self.assertEqual(self.miles(left(20.0, self.FOUND)), [('alone', 270), ('tow', 180)])
    # The tap counts, whatever tow/haul says.
    for tow_haul in (None, False, True):
      trailer = left(20.0, self.FOUND | {'trailer': self.TRAILER}, tow_haul)
      self.assertEqual((self.miles(trailer), trailer['now']['name'], trailer['unknown']), ([('trailer', 140), ('alone', 270)], 'Boat', None))

  def test_a_trailer_nobody_drove_yet_never_gets_the_number_of_the_truck_alone(self):
    found = left(20.0, self.FOUND | {'tow': None, 'trailer': self.TRAILER | {'own': False, 'average': None}})
    self.assertEqual((found['now'], found['unknown'], found['other']['miles']), (None, {'with': 'trailer', 'name': 'Boat'}, 270))
    found = left(20.0, self.FOUND | {'tow': None}, True)
    self.assertEqual((found['now'], found['unknown'], found['other']['miles']), (None, {'with': 'tow', 'name': None}, 270))

  def test_nothing_known_is_nothing(self):
    self.assertIsNone(left(None, self.FOUND))
    self.assertIsNone(left(20.0, None))
    self.assertIsNone(left(20.0, self.FOUND | {'alone': None, 'tow': None}))

  def test_a_low_tank_is_only_a_number(self):
    low = left(3.0, self.FOUND)
    self.assertEqual((low['now']['miles'], low['now']['low'], low['now']['high'], low['now']['quarter']), (40, 20, 60, None))
    empty = left(0.0, self.FOUND)
    self.assertEqual((empty['now']['miles'], empty['now']['low'], set(empty)), (0, 0, {'gallons', 'now', 'other', 'unknown', 'lowest'}))


if __name__ == '__main__':
  unittest.main()
