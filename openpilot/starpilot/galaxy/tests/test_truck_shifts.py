"""How long an upshift takes: made-up messages of the transmission whose times are known. Nothing here is a real drive."""

import io
import json
import math
import pickle
import unittest

from openpilot.starpilot.galaxy.trends import USUAL_SHIFT_S, parse_shifts
from openpilot.starpilot.galaxy.trip_reader import _Unpickler
from openpilot.starpilot.galaxy.truck_shifts import MODEL, RATIOS, Shifts

CODES = {1: 1, 2: 2, 3: 9, 4: 3, 5: 4, 6: 5}  # as the truck names them
MS = 1_000_000


def message(wants, gear, turbine, output) -> bytes:
  return bytes((0, CODES.get(wants, 15) << 4 | CODES.get(gear, 15), 0, output >> 8, output & 255, turbine >> 8, turbine & 255))


class Truck:
  """Drives the part: fifty messages and ten samples a second. The output always turns as fast, so the ratio is the turbine's."""

  def __init__(self, torque=300, fluid=160.0, lever='D', output=1000, mph=40.0):
    self.part, self.now, self.ratio = Shifts(), 5_000_000_000, 0.0
    self.torque, self.lever, self.output, self.mph, self.change = torque, lever, output, mph, lambda part: part
    self.fluid = round((fluid - 32) / 1.8) + 50
    self.before = lambda data: data

  def go(self, wants, gear, ratio, output=None):
    self.now += 20 * MS
    output = output or self.output
    if self.now // (20 * MS) % 5 == 0:
      self.part.frame(self.now, 0x178, bytes((0, self.fluid)))
      self.part.sample(self.now, .1, self.mph, 0, {'gear': self.lever and f'{self.lever}{gear or ""}', 'torqueLbFt': self.torque}, None)
    self.part.frame(self.now, 0x144, self.before(message(wants, gear, round(ratio * output), output)))
    self.part = self.change(self.part)

  def up(self, gear, moved=.5, named=.9, racing=0.0, over=.2, raced_at=(.1, .3)):
    """From this gear into the next. moved: seconds until a tenth of the way is done, which takes over seconds in all. named: until it is in it."""
    old, new = RATIOS[gear - 1], RATIOS[gear]
    for _ in range(50):
      self.go(gear, gear, old)
    for tick in range(round((named + 1.2) / .02)):
      at = tick * .02
      way = min(1.0, max(0.0, .1 + (at - moved) / over))
      extra = racing / self.output if raced_at[0] <= at < raced_at[1] else 0
      self.go(gear + 1, gear + 1 if at >= named - 1e-9 else gear, old + (new - old) * way + extra)
    return self

  def result(self):
    return self.part.result()


class ShiftsTest(unittest.TestCase):
  def test_the_time_until_the_next_gear_takes_over(self):
    """At 300 lb-ft, 1,000 rpm and 160 F the first number of each line of the model is the usual time."""
    for gear in range(1, 6):
      usual = MODEL[gear - 1][0]
      for part in (.8, 1.0, 1.37):
        found = Truck().up(gear, moved=usual * part).result()
        self.assertEqual((found['shifts'], found['ups'], found['raced']), (1, 1, 0))
        self.assertAlmostEqual(found['wait'], 100 * part, delta=.7, msg=(gear, part))  # of the turbine's whole rpm
        self.assertEqual([count for count, _ in found['pairs']], [int(index == gear - 1) for index in range(5)])

  def test_what_is_usual_follows_pull_speed_and_oil(self):
    found = Truck(torque=390, output=800, fluid=185).up(2, moved=.4779 - .0596 * .3 - .2238 * .09 - .0979 * .2 + .0078 * 1.25).result()
    self.assertAlmostEqual(found['wait'], 100, delta=.7)

  def test_what_is_usual_for_each_pair_of_gears(self):
    """Written out from the study: at 300 lb-ft, 1,000 rpm and 160 F, and at 180 lb-ft, 1,500 rpm and 180 F."""
    for gear, usual, other in ((1, .8984, 1.1949), (2, .4779, .5227), (3, .5031, .4833), (4, .3453, .3989), (5, .563, .5819)):
      self.assertAlmostEqual(Truck().up(gear, moved=usual).result()['wait'], 100, delta=.8, msg=gear)
      self.assertAlmostEqual(Truck(torque=180, output=1500, fluid=180).up(gear, moved=other, named=1.4).result()['wait'], 100, delta=.8, msg=gear)

  def test_the_pull_is_that_of_the_moments_before_it(self):
    """Three samples. In the shift itself the engine computer takes the torque away."""
    truck, seen = Truck(), []

    def lifts(data):
      seen.append(1)
      truck.torque = 130 if len(seen) < 46 else 440 if len(seen) < 51 else 20
      return data
    truck.before = lifts
    usual = .8984 + .1344 * .2222 - .1029 * .2222 ** 2  # with 233 lb-ft
    self.assertAlmostEqual(truck.up(1, moved=usual).result()['wait'], 100, delta=.7)

  def test_the_middle_of_a_drive(self):
    truck = Truck()
    for late in (.9, 1.0, 1.1, 1.2, 3.0):
      truck.up(2, moved=MODEL[1][0] * late, named=1.8).up(3, moved=MODEL[2][0] * (late + .02), named=1.8)
    found = truck.result()
    self.assertAlmostEqual(found['wait'], 111, delta=1)
    self.assertEqual([count for count, _ in found['pairs']], [0, 5, 5, 0, 0])
    self.assertAlmostEqual(found['pairs'][1][1], 110, delta=.8)
    self.assertAlmostEqual(found['pairs'][2][1], 112, delta=.8)
    self.assertEqual(json.loads(json.dumps(found)), found)
    self.assertLess(len(json.dumps(found, separators=(',', ':'))), 130)

  def test_only_shifts_that_are_alike_are_timed(self):
    """All of them count as shifts."""
    for truck in (Truck(torque=100), Truck(torque=470), Truck(torque=None), Truck(fluid=120), Truck(mph=2.0), Truck(mph=None)):
      found = truck.up(2).result()
      self.assertEqual((found['shifts'], found['wait'], found['ups']), (0, None, 1))
    for truck in (Truck(fluid=134), Truck(torque=130), Truck(torque=440), Truck(mph=4.0)):  # just inside
      self.assertEqual(truck.up(2).result()['shifts'], 1)
    for truck in (Truck(lever='P'), Truck(lever=None), Truck(lever='R')):
      self.assertIsNone(truck.up(2).result())

  def test_shifting_down_is_not_counted(self):
    """Out of the highest gear, and two at once."""
    truck = Truck()
    for old, new in ((6, 5), (5, 4), (4, 2)):
      for tick in range(150):
        truck.go(old if tick < 50 else new, old if tick < 80 else new, RATIOS[old - 1 if tick < 70 else new - 1])
    self.assertIsNone(truck.result())
    self.assertEqual(truck.up(2).result()['ups'], 1)

  def test_one_that_is_taken_back_is_none(self):
    truck = Truck()
    for _ in range(60):
      truck.go(2, 2, RATIOS[1])
    for _ in range(20):
      truck.go(3, 2, RATIOS[1])
    for _ in range(80):
      truck.go(2, 2, RATIOS[1])
    self.assertIsNone(truck.result())
    for _ in range(400):  # eight seconds and it never comes
      truck.go(3, 2, RATIOS[1])
    for _ in range(80):
      truck.go(3, 3, RATIOS[2])
    self.assertIsNone(truck.result())
    for _ in range(80):  # down again, and two at once
      truck.go(2, 3, RATIOS[2])
    for _ in range(80):
      truck.go(2, 2, RATIOS[1])
    for _ in range(80):
      truck.go(4, 2, RATIOS[1])
    for _ in range(80):
      truck.go(4, 4, RATIOS[3])
    self.assertIsNone(truck.result())

  def test_a_hole_costs_the_shift(self):
    """Also shortly before it, because then nobody knows when it began."""
    for number, count in ((65, None), (40, None), (20, 1)):  # it begins with the 51st message
      truck, seen = Truck(), []

      def late(data, truck=truck, seen=seen, number=number):
        seen.append(1)
        truck.now += 200 * MS * (len(seen) == number)
        return data
      truck.before = late
      found = truck.up(2).result()
      self.assertEqual(found and found['ups'], count, number)

  def test_racing(self):
    """Above the gear it was leaving, by 200 rpm and for more than a single message."""
    for racing, count in ((190, 0), (215, 1), (900, 1)):
      self.assertEqual(Truck().up(2, racing=racing).result()['raced'], count, racing)
    self.assertEqual(Truck().up(2, racing=900, raced_at=(.1, .115)).result()['raced'], 0)
    self.assertEqual(Truck(fluid=60).up(4, racing=400).result()['raced'], 1)  # cold ones count here, too
    # A clutch that slips: the next gear is named, and only then the engine races.
    self.assertEqual(Truck().up(2, moved=1.1, named=.4, racing=400, raced_at=(.6, .9)).result()['raced'], 1)
    # In the next gear with the foot down it turns faster, too. That is none.
    self.assertEqual(Truck().up(2, moved=.3, named=.5, racing=900, raced_at=(.8, 1.2)).result()['raced'], 0)

  def test_a_single_wrong_message_moves_nothing(self):
    plain = Truck().up(2).result()
    for wrong in (b'\x00' * 7, b'\xff' * 7):
      for index in (60, 66, 72, 80):
        truck, seen = Truck(), []
        truck.before = lambda data, seen=seen, index=index, wrong=wrong: (seen.append(1), data[:3] + wrong[3:] if len(seen) == index else data)[1]
        found = truck.up(2).result()
        self.assertTrue(found is None or abs(found['wait'] - plain['wait']) < 1 and found['raced'] == 0, (wrong, index))
    truck, seen = Truck(), []
    truck.before = lambda data, seen=seen: (seen.append(1), message(3, 2, round(1.5 * 1000), 1000) if len(seen) == 60 else data)[1]
    self.assertAlmostEqual(truck.up(2).result()['wait'], plain['wait'], delta=.2)

  def test_shifts_that_follow_each_other_closely(self):
    """The next one begins before the last one has been looked at to its end."""
    truck = Truck()
    for _ in range(50):
      truck.go(2, 2, RATIOS[1])
    for tick in range(40):
      truck.go(3, 3 if tick >= 30 else 2, RATIOS[1] + (RATIOS[2] - RATIOS[1]) * min(1, max(0, (tick - 20) / 5)))
    for tick in range(120):
      truck.go(4, 4 if tick >= 40 else 3, RATIOS[2] + (RATIOS[3] - RATIOS[2]) * min(1, max(0, (tick - 25) / 5)))
    found = truck.result()
    self.assertEqual((found['ups'], [count for count, _ in found['pairs']]), (2, [0, 1, 1, 0, 0]))
    self.assertAlmostEqual(found['pairs'][1][1], 41 / .4779, delta=1)
    self.assertAlmostEqual(found['pairs'][2][1], 51 / .5031, delta=1)

  def test_saved_and_loaded_at_every_message_it_goes_on_the_same(self):
    plain, other = Truck(), Truck()
    other.change = lambda part: _Unpickler(io.BytesIO(pickle.dumps(part, protocol=5))).load()
    for truck in (plain, other):
      truck.up(2, racing=250).up(3)
    self.assertEqual(plain.result(), other.result())
    self.assertEqual(plain.result()['ups'], 2)

  def test_damaged_values(self):
    part = Shifts()
    self.assertIsNone(part.result())
    for data in (b'\x00' * 7, b'\xff' * 7, bytes(range(7)), b'\x21' * 7):
      for stamp in (5, 5, 4, 10**9, 10**9 + 20 * MS, 0):
        part.frame(stamp, 0x144, data)
        part.frame(stamp, 0x178, b'\xff\xff')
        part.sample(stamp, 0.0, None, None, {'gear': None, 'torqueLbFt': None}, None)
    self.assertIsNone(part.result())

  def test_what_the_page_takes(self):
    good = {'shifts': 8, 'wait': 104.0, 'pairs': [], 'ups': 9, 'raced': 0}
    self.assertEqual(parse_shifts(good), {'shifting': 1.04 * USUAL_SHIFT_S, 'raced': [0, 9]})
    for bad in (None, [], {}, 'x'):
      self.assertEqual(parse_shifts(bad), {'shifting': None, 'raced': None}, bad)
    for bad in ({'shifts': 7}, {'shifts': True}, {'wait': None}, {'wait': '104'}, {'wait': math.nan}, {'wait': 0}):
      self.assertEqual(parse_shifts(good | bad), {'shifting': None, 'raced': [0, 9]}, bad)


if __name__ == '__main__':
  unittest.main()
