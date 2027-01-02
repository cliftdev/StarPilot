"""What turns with the wheels and the driveshaft: made-up drives whose shake is known. Nothing here is a real drive."""

import io
import json
import math
from pathlib import Path
import pickle
import random
import unittest
from unittest import mock

import numpy as np

from openpilot.starpilot.galaxy import truck_shakes
from openpilot.starpilot.galaxy.trends import parse_shakes
from openpilot.starpilot.galaxy.trip_reader import _Unpickler
from openpilot.starpilot.galaxy.truck_extras import PARTS, Extras
from openpilot.starpilot.galaxy.truck_shakes import ON, Shakes, power_around

WHEELS, SHAFT = .0035, .14  # rad/s and m/s2
TURNS_A_MILE = 586.3  # counted in the messages of the wheels themselves, on recorded drives


def made(seconds=150, mph=lambda at: 76.0, wheels=WHEELS, shaft=SHAFT, tires=1.0, noise=1.0, change=lambda part, at: part,
         hear=lambda at: True, seed=1, bend=0.0):
  """Feeds a part with a drive: samples ten times a second, both sensors a hundred times. tires: how much farther a wheel rolls than the truck thinks."""
  chance, part, turns = random.Random(seed), Shakes(), 0.0
  for tick in range(int(seconds * 100)):
    at = 1000 + tick / 100
    speed = mph(tick / 100)
    turns += (speed or 0.0) / 3600 / 100 * TURNS_A_MILE / tires
    if tick % 10 == 0:
      part.sample(int(at * 1e9), .1 if tick else 0.0, speed, None, {}, None)
    if hear(tick / 100):
      # The sensors run a little slower than the clock here, and each at its own moment.
      part.motion(at + .0031, 'gyroscope', wheels * math.sin(2 * math.pi * (turns + .0031 * (speed or 0) / 3600 * TURNS_A_MILE)) +
                  chance.gauss(0, .002) * noise + .025 + bend * tick, 7.0, 7.0)
      part.motion(at + .0057, 'accelerometer', shaft * math.sin(2 * math.pi * 3.732 * (turns + .0057 * (speed or 0) / 3600 * TURNS_A_MILE)) +
                  chance.gauss(0, .3) * noise + 9.8, 7.0, 7.0)
    part = change(part, tick)
  return part


class ShakesTest(unittest.TestCase):
  def test_the_size_of_what_turns_with_them(self):
    for wheels, shaft in ((WHEELS, SHAFT), (2 * WHEELS, SHAFT), (WHEELS, 2 * SHAFT)):
      found = made(wheels=wheels, shaft=shaft).result()
      self.assertEqual((found['stretches'], found['mph']), (14, 76.0))
      self.assertAlmostEqual(found['wheels'][0], wheels * 1e3, delta=wheels * 1e3 * .04)
      self.assertAlmostEqual(found['shaft'][0], shaft * 1e3, delta=shaft * 1e3 * .06)
      self.assertGreater(min(found['wheels'][1], found['shaft'][1]), 20)
      self.assertEqual(json.loads(json.dumps(found)), found)
      self.assertLess(len(json.dumps(found, separators=(',', ':'))), 90)

  def test_as_if_the_truck_always_drove_as_fast(self):
    """The same wheel shakes the truck more or less at another speed. That is taken out, in power, as it was found on one half of the recorded drives."""
    for speed, *expected in ((65, .559, .430), (66, .7935, .463), (69, 1.268, .654), (71, 1.213, .629), (73, 1.234, .840), (75, 1.158, 1.061),
                             (79, .989, .639)):
      found = made(mph=lambda _, speed=speed: float(speed), noise=.3).result()
      self.assertAlmostEqual(found['wheels'][0], WHEELS * 1e3 / expected[0] ** .5, delta=.1)
      self.assertAlmostEqual(found['shaft'][0], SHAFT * 1e3 / expected[1] ** .5, delta=6)

  def test_what_is_beside_it_is_taken_off(self):
    """A rough road alone is nothing that turns. And it doesn't make the wheels' shake larger."""
    rough = made(wheels=0, shaft=0, noise=4, seconds=300).result()
    self.assertLess(max(rough['wheels'][1], rough['shaft'][1]), 2)
    self.assertEqual(parse_shakes(rough), {'wheels': None, 'shaft': None})
    self.assertAlmostEqual(made(noise=3, seconds=600).result()['wheels'][0], WHEELS * 1e3, delta=.25)

  def test_another_tire_size_or_axle_gives_no_value_and_not_a_small_one(self):
    for tires in (.97, 1.03, 1.1):
      self.assertEqual(parse_shakes(made(tires=tires).result()), {'wheels': None, 'shaft': None}, tires)
    found = made().result()
    self.assertEqual(parse_shakes(found), {'wheels': found['wheels'][0], 'shaft': found['shaft'][0]})
    self.assertEqual(parse_shakes(made(shaft=0).result()), {'wheels': made(shaft=0).result()['wheels'][0], 'shaft': None})

  def test_it_listens_in_the_middle_of_the_line(self):
    """Both sides of it lose the same when a wheel rolls a little farther or less than usual."""
    usual, *others = (made(tires=tires, noise=.2).result()['wheels'][0] for tires in (1.0, .9955, 1.0045))
    for other in others:
      self.assertAlmostEqual(other / usual, 1, delta=.02)

  def test_only_where_it_is_steady_and_fast_enough(self):
    for mph in (lambda at: 60.0, lambda at: 82.0, lambda at: 70 + 8 * math.sin(at / 3), lambda at: 64 + at % 16, lambda at: None, lambda at: 0.0):
      self.assertIsNone(made(mph=mph, seconds=80).result())
    # It slows down for a town in the middle and for a stop.
    town = made(mph=lambda at: 76.0 if at < 60 or at > 100 else 30.0 if at < 80 else 0.0, seconds=160).result()
    self.assertIn(town['stretches'], (9, 10, 11))
    self.assertAlmostEqual(town['wheels'][0], WHEELS * 1e3, delta=.2)

  def test_how_steady_it_has_to_be(self):
    waves = lambda by, each: lambda at: 72 * (1 + by * math.sin(2 * math.pi * at / each))  # noqa: E731
    dips = lambda by: lambda at: 72 * (1 - by) if at % 10 < .25 else 72.0  # noqa: E731
    # Scatter of 1.8 and 2.5%, then for a moment 6 and 10% slower
    for mph, some in ((waves(.025, 3), True), (waves(.035, 3), False), (dips(.06), True), (dips(.10), False)):
      self.assertEqual(made(mph=mph, seconds=60).result() is not None, some)
    # Around 65 mph it is slower than 64 for more than a moment, and that counts.
    self.assertGreaterEqual(made(mph=lambda at: 65 + 1.6 * math.sin(2 * math.pi * at / 4), seconds=60).result()['stretches'], 4)

  def test_a_value_that_is_no_number_costs_its_stretch(self):
    """Also when what was read so far was saved and loaded in between. The trip log couldn't be written with such a number."""
    whole = made().result()
    for kind in ('gyroscope', 'accelerometer'):
      for wrong in (math.nan, math.inf, -math.inf):
        def spoil(part, tick, kind=kind, wrong=wrong):
          if tick == 5000:
            part.sensors[kind][1][-1] = wrong
          return _Unpickler(io.BytesIO(pickle.dumps(part))).load() if tick % 700 == 0 else part
        found = made(change=spoil).result()
        json.dumps(found, allow_nan=False)
        self.assertEqual(found['stretches'], whole['stretches'] - 1, (kind, wrong))
        self.assertAlmostEqual(found['wheels'][0], whole['wheels'][0], delta=.1)

  def test_without_the_trucks_messages_the_lists_end(self):
    """The sensors go on, and nobody says any more that it stands."""
    part = made(seconds=20)
    for tick in range(60_000):
      part.motion(1020 + tick / 100, 'gyroscope', 0.0, 0.0, 0.0)
    self.assertLessEqual(len(part.sensors['gyroscope'][0]), 5000)
    self.assertEqual(len(part.sensors['gyroscope'][0]), len(part.sensors['gyroscope'][1]))

  def test_after_an_unsteady_stretch_it_tries_again_a_quarter_later(self):
    found = made(mph=lambda at: min(76.0, 60 + 2 * at), seconds=40).result()
    self.assertEqual(found['stretches'], 3)  # it is steady for 32 of these seconds, and a stretch takes 10.3

  def test_a_hole_costs_its_stretch(self):
    whole = made(seconds=100).result()['stretches']
    self.assertEqual(made(seconds=100, hear=lambda at: not 30 < at < 30.5).result()['stretches'], whole - 1)
    self.assertIsNone(made(seconds=60, hear=lambda at: False).result())
    self.assertIsNone(made(seconds=60, hear=lambda at: at % .03 < .012).result())  # a third of the messages
    self.assertIsNone(Shakes().result())

  def test_a_message_that_comes_twice_or_late_changes_nothing(self):

    def twice(part, tick):
      if tick % 50 == 0 and part.listening:
        for kind in ('gyroscope', 'accelerometer'):
          when, what = part.sensors[kind]
          if len(when) > 3:
            part.motion(when[-1] + 5e-5, kind, what[-1], 0, 0)
            when[-3], when[-2], what[-3], what[-2] = when[-2], when[-3], what[-2], what[-3]
      return part
    plain, other = made().result(), made(change=twice).result()
    self.assertEqual(plain['stretches'], other['stretches'])
    self.assertAlmostEqual(plain['wheels'][0], other['wheels'][0], delta=.02)

  def test_lost_messages_make_no_shake_out_of_gravity(self):
    whole, lossy = (made(seconds=60, noise=.2, hear=hear).result() for hear in (lambda at: True, lambda at: round(at * 100) % 9))
    self.assertEqual(whole['stretches'], lossy['stretches'])
    self.assertAlmostEqual(lossy['wheels'][0] / whole['wheels'][0], 1, delta=.03)
    self.assertAlmostEqual(lossy['shaft'][0] / whole['shaft'][0], 1, delta=.05)

  def test_a_message_counts_for_the_time_around_it(self):
    """Each ninth is read twice. Counted twice, a strong hum 11 times a second slower would be heard at the driveshaft's place."""
    once = np.arange(1040) / 100
    twice = np.sort(np.append(once, once[::9] + 1e-5))
    lines = []
    for at in (once, twice):
      turns = at * 12.377
      hum = .14 * np.sin(2 * np.pi * 3.732 * turns) + 2 * np.sin(2 * np.pi * (3.732 * turns - 100 / 9 * at))
      lines.append(math.sqrt(power_around(at, hum, turns, 3.732)[ON].sum()))
    self.assertAlmostEqual(lines[1] / lines[0], 1, delta=.02)

  def test_a_slow_bend_of_the_road_is_no_shake(self):
    self.assertAlmostEqual(made(bend=2e-6).result()['wheels'][0], made().result()['wheels'][0], delta=.03)

  def test_saved_and_loaded_anywhere_it_goes_on_the_same(self):
    again = lambda part, tick: _Unpickler(io.BytesIO(pickle.dumps(part, protocol=5))).load() if tick % 997 == 500 else part  # noqa: E731
    self.assertEqual(made(change=again).result(), made().result())

  def test_it_does_not_grow(self):
    sizes = []
    def look(part, tick):
      sizes.append(sum(len(own) for pair in (*part.sensors.values(), part.samples) for own in pair if not isinstance(own, float)))
      return part
    made(seconds=300, mph=lambda at: 76.0 if at < 100 else 62.0 if at < 150 else 35.0 if at < 200 else 61 + 6 * math.sin(at / 5), change=look)
    self.assertLess(max(sizes), 6500)
    self.assertLess(sizes[19_500], 800)  # slower there is nothing to listen to

  def test_a_fault_costs_only_this_part(self):
    extras = Extras()
    with mock.patch.object(Shakes, 'motion', side_effect=ValueError):
      extras.give('motion', 1.0, 'gyroscope', 0.0, 0.0, 0.0)
    self.assertEqual(set(extras.parts), set(PARTS) - {'shakes'})
    self.assertEqual(set(extras.result()), set(PARTS))

  def test_no_matrices(self):
    """numpy gives those to threads on every core, and they take a hundred times the processor time while they wait."""
    code = Path(truck_shakes.__file__).read_text().split('"""', 2)[2]
    for word in (' @ ', 'linalg', '.dot(', 'matmul', 'einsum', 'inner('):
      self.assertNotIn(word, code)

  def test_what_cannot_be_is_unknown(self):
    good = {'stretches': 20, 'mph': 75.1, 'wheels': [3.5, 40.0], 'shaft': [142.0, 12.1]}
    self.assertEqual(parse_shakes(good), {'wheels': 3.5, 'shaft': 142.0})
    nothing = {'wheels': None, 'shaft': None}
    for bad in (None, [], 'x', {}, *(good | wrong for wrong in (
      {'stretches': 7}, {'stretches': True}, {'stretches': '20'}, {'wheels': None}, {'wheels': [3.5]}, {'wheels': [3.5, 2.9]}, {'wheels': [-1, 40]},
      {'wheels': ['3', 40]}, {'wheels': [math.nan, 40]}, {'wheels': [1e99, 40]}))):
      self.assertEqual(parse_shakes(bad), nothing, bad)
    self.assertEqual(parse_shakes(good | {'shaft': [142.0, 1.9]}), {'wheels': 3.5, 'shaft': None})


if __name__ == '__main__':
  unittest.main()
