"""Ram HD low-speed steering test: an unarmed steering box keeps lateral off and says why."""
from types import SimpleNamespace
import unittest

from opendbc.car.structs import car
from opendbc.car.chrysler.values import RAM_HD_LKAS_ARM_SPEED, RAM_HD_LOW_SPEED_FLOOR
from openpilot.selfdrive.selfdrived.events import below_steer_speed_alert
from openpilot.starpilot.aol.runtime import ordinary_lateral_requested


class TestRamHdLowSpeedGate(unittest.TestCase):
  def cs(self, low_speed_alert):
    return SimpleNamespace(vEgo=14., standstill=False, steerFaultTemporary=False, steerFaultPermanent=False,
                           lowSpeedAlert=low_speed_alert)

  def test_unarmed_chrysler_keeps_lateral_off(self):
    cp = SimpleNamespace(brand='chrysler', minSteerSpeed=RAM_HD_LOW_SPEED_FLOOR, steerAtStandstill=False)
    self.assertTrue(ordinary_lateral_requested(True, self.cs(False), cp))
    self.assertFalse(ordinary_lateral_requested(True, self.cs(True), cp))
    self.assertFalse(ordinary_lateral_requested(False, self.cs(False), cp))

  def test_other_brands_keep_upstream_semantics(self):
    for brand in ('volkswagen', 'honda', 'mazda', 'gm'):
      with self.subTest(brand=brand):
        cp = SimpleNamespace(brand=brand, minSteerSpeed=0., steerAtStandstill=False)
        self.assertTrue(ordinary_lateral_requested(True, self.cs(True), cp))

  def test_alert_text(self):
    CP = car.CarParams.new_message(brand='chrysler', minSteerSpeed=RAM_HD_LOW_SPEED_FLOOR)
    unarmed = below_steer_speed_alert(CP, car.CarState.new_message(lowSpeedAlert=True), None, False, 0, None)
    self.assertEqual(unarmed.alert_text_1, "Steer Assist Starts Above 36 mph")
    self.assertAlmostEqual(RAM_HD_LKAS_ARM_SPEED / 0.44704, 35.8, places=1)
    below = below_steer_speed_alert(CP, car.CarState.new_message(lowSpeedAlert=False), None, False, 0, None)
    self.assertEqual(below.alert_text_1, "Steer Assist Unavailable Below 25 mph")


if __name__ == "__main__":
  unittest.main()
