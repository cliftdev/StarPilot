import unittest

from opendbc.can import CANParser
from opendbc.car import Bus, gen_empty_fingerprint, structs
from opendbc.car.chrysler.carstate import ram_hd_low_speed_alert
from opendbc.car.chrysler.interface import CarInterface
from opendbc.car.chrysler.values import CAR, DBC, RAM_HD_LKAS_ARM_SPEED, RAM_HD_LOW_SPEED_FLOOR, RAM_HD_UNCONFIRMED_FRAMES


def hd_params(fingerprint=None):
  return CarInterface.get_params(CAR.RAM_HD_5TH_GEN, fingerprint or gen_empty_fingerprint(), [], False, False, False)


class TestRamHdLowSpeed(unittest.TestCase):
  def setUp(self):
    self.ci = CarInterface(hd_params())
    self.ci.update([])
    self.command = structs.CarControl(latActive=True)
    self.command.actuators.torque = 0.1
    self.parser = CANParser(DBC[CAR.RAM_HD_5TH_GEN][Bus.pt], [("LKAS_COMMAND", 0)], 0)

  def step(self, frame, speed, eps_active=True):
    self.ci.CC.frame = frame
    self.ci.CS.out.vEgo = speed
    self.ci.CS.eps_lkas_active = eps_active
    _, messages = self.ci.CC.update(self.command.as_reader(), self.ci.CS, frame * 10_000_000)
    self.parser.update((frame * 10_000_000, messages))
    bit = self.ci.CC.lkas_control_bit_prev
    self.assertEqual(self.ci.CS.ram_hd_lkas_armed, bit)
    if not bit:
      self.assertEqual(self.parser.vl["LKAS_COMMAND"]["STEERING_TORQUE"], 0)
    return bit

  def test_params(self):
    cp = hd_params()
    self.assertAlmostEqual(cp.minSteerSpeed, RAM_HD_LOW_SPEED_FLOOR, places=5)  # CarParams holds float32
    self.assertAlmostEqual(RAM_HD_LOW_SPEED_FLOOR, 25 * 0.44704)
    self.assertLess(cp.minSteerSpeed, RAM_HD_LKAS_ARM_SPEED)
    fingerprint = gen_empty_fingerprint()
    fingerprint[0][0x4FF] = 8
    self.assertEqual(hd_params(fingerprint).minSteerSpeed, 0.)  # the bypass device still wins

  def test_arms_above_36_holds_to_the_floor_and_needs_rearming(self):
    floor = RAM_HD_LOW_SPEED_FLOOR
    self.assertFalse(self.step(200, RAM_HD_LKAS_ARM_SPEED - 0.5))  # never armed: nothing below 36 mph
    self.assertTrue(self.step(202, RAM_HD_LKAS_ARM_SPEED + 0.5))
    self.assertTrue(self.step(204, 14.0))
    self.assertTrue(self.step(206, floor - 0.4))
    self.assertFalse(self.step(208, floor - 0.6))
    self.assertFalse(self.step(210, 14.0))  # back above the floor, but the box must be re-armed above 36 mph
    self.assertFalse(self.step(300, RAM_HD_LKAS_ARM_SPEED + 0.5))  # 2 s re-arm cooldown
    self.assertTrue(self.step(410, RAM_HD_LKAS_ARM_SPEED + 0.5))

  def test_lets_go_when_the_box_stops_confirming(self):
    self.assertTrue(self.step(202, RAM_HD_LKAS_ARM_SPEED + 0.5, eps_active=False))  # above 36 mph: unchanged behaviour
    self.assertTrue(self.step(204, RAM_HD_LKAS_ARM_SPEED + 0.5, eps_active=False))
    frame = 206
    for _ in range(RAM_HD_UNCONFIRMED_FRAMES - 1):
      self.assertTrue(self.step(frame, 14.0, eps_active=False))
      frame += 2
    self.assertTrue(self.step(frame, 14.0, eps_active=True))  # a confirmation resets the count
    frame += 2
    for _ in range(RAM_HD_UNCONFIRMED_FRAMES - 1):
      self.assertTrue(self.step(frame, 14.0, eps_active=False))
      frame += 2
    self.assertEqual(self.ci.CC.ram_hd_released, 0)
    self.assertFalse(self.step(frame, 14.0, eps_active=False))
    self.assertEqual(self.ci.CC.ram_hd_released, 1)
    self.assertFalse(self.step(frame + 2, 14.0, eps_active=True))  # stays released until re-armed above 36 mph

  def test_low_speed_alert(self):
    floor = RAM_HD_LOW_SPEED_FLOOR
    for v, armed, expected in ((floor - 0.1, False, False), (floor, False, True), (14.0, False, True), (14.0, True, False),
                               (RAM_HD_LKAS_ARM_SPEED, False, True), (RAM_HD_LKAS_ARM_SPEED + 0.1, False, False)):
      with self.subTest(v=v, armed=armed):
        self.assertEqual(ram_hd_low_speed_alert(v, armed, floor), expected)


if __name__ == "__main__":
  unittest.main()
