"""The parts of the trip reader next to each other: what one of them answers never costs the others or the drive."""

from fractions import Fraction
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

from openpilot.starpilot.galaxy.tests.test_trip_log import name, summarize
from openpilot.starpilot.galaxy.trip_log import TripStore
from openpilot.starpilot.galaxy.trip_summary import TRIP_VERSION
from openpilot.starpilot.galaxy.truck_extras import PARTS, Extras


class ResultTest(unittest.TestCase):
  def answer(self, value):
    part = next(iter(PARTS.values()))
    with mock.patch.object(part, 'result', return_value=value):
      return summarize([(60, {})])

  def test_what_the_trip_log_cannot_write_costs_only_itself(self):
    first, good = next(iter(PARTS)), summarize([(60, {})])
    itself = []
    itself.append(itself)
    for wrong in (math.nan, [1, math.inf], {'a': [-math.inf]}, {1, 2}, Fraction(1, 3), np.int64(3), np.zeros(3), b'x', {(1, 2): 3}, itself):
      drive = self.answer(wrong)
      self.assertEqual(drive, good | {'truck': good['truck'] | {first: None}}, type(wrong))
      with tempfile.TemporaryDirectory() as folder:
        store = TripStore(Path(folder) / 'trip-log.jsonl')
        store.append(drive | {'routeId': name(1), 'version': TRIP_VERSION, 'segments': 1})
        self.assertIn(name(1), TripStore(store.path).records)

  def test_what_it_can_write_stays(self):
    for right in (None, [], {}, 0, [1.5, None, True], {'a': {'b': [1]}}):
      self.assertEqual(self.answer(right)['truck'][next(iter(PARTS))], right)
    json.dumps(Extras().result(), allow_nan=False)


if __name__ == '__main__':
  unittest.main()
