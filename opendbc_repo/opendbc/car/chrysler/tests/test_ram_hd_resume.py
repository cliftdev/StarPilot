"""Ram HD: openpilot never presses RES by itself, whatever the truck reports. Only the driver gets a standing truck going again."""
import itertools
import unittest

from opendbc.can import CANPacker, CANParser
from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.chrysler.interface import CarInterface
from opendbc.car.chrysler.values import CAR

BUTTONS = {CAR.RAM_HD_5TH_GEN: ("chrysler_ram_hd_generated", 0x23A), CAR.RAM_1500_5TH_GEN: ("chrysler_ram_dt_generated", 0xB1)}
CAMERA = dict(ACC_AVAILABLE=1, ACC_ACTIVE=1, ENGINE_TORQUE_REQUEST_MAX=0, ENGINE_TORQUE_REQUEST=0.0, ACC_DECEL_REQ=1, ACC_DECEL=-1.0,
              DISABLE_FUEL_SHUTOFF=0, GR_MAX_REQ=0, ACC_FAULTED=0, ACC_STANDSTILL=1, ACC_GO=0, COLLISION_BRK_PREP=0, ACC_BRK_PREP=0, COUNTER=0, CHECKSUM=0)


def buttons(car, gas_brake=False, always_on_steering=False, frames=60, cancel=False, accel=1.0, **state):
  """The cruise buttons that the car controller presses, controlsd asking for RES (and for Cancel) all the time."""
  cp = CarInterface.get_params(car, gen_empty_fingerprint(), [], gas_brake, False, False)
  if always_on_steering:
    cp.safetyConfigs[0].safetyParam |= 2
    cp.alternativeExperience |= 32
  ci = CarInterface(cp)
  ci.update([])
  control = structs.CarControl(enabled=True, latActive=True, longActive=True, orientationNED=[0.0, 0.0, 0.0])
  control.cruiseControl.resume, control.cruiseControl.cancel = True, cancel
  control.actuators.accel, control.actuators.longControlState = accel, structs.CarControl.Actuators.LongControlState.pid
  dbc, address = BUTTONS[car]
  parser, pressed = CANParser(dbc, [("CRUISE_BUTTONS", 0)], 2), []
  for frame in range(frames):
    ci.CS.das_3 = dict(CAMERA, COUNTER=frame // 2 % 16, ACC_STANDSTILL=int(state.get("standstill", True)), ACC_ACTIVE=int(state.get("cruise", True)))
    ci.CS.engine_rpm = 700.0
    out = ci.CS.out
    out.vEgo = out.vEgoRaw = state.get("v", 0.0)
    out.standstill, out.canValid, out.canTimeout = out.vEgo < 0.01, state.get("valid", True), False
    out.cruiseState.enabled, out.cruiseState.available, out.cruiseState.standstill = state.get("cruise", True), True, state.get("standstill", True)
    ci.CC.frame = frame
    for message in ci.CC.update(control.as_reader(), ci.CS, frame * 10_000_000)[1]:
      if message[0] == address and message[2] == 2:
        parser.update([(frame * 10_000_000 + 1, [message])])
        pressed.append([name for name in ("ACC_Cancel", "ACC_Resume") if parser.vl["CRUISE_BUTTONS"][name]])
  return pressed


class TestRamHdResume(unittest.TestCase):
  def test_never_whatever_the_truck_reports(self):
    for standstill, cruise, v, valid, gas_brake, always_on, accel in itertools.product(
        (True, False), (True, False), (0.0, 0.4, 5.0, 30.0), (True, False), (False, True), (False, True), (1.0, -1.0)):
      with self.subTest(standstill=standstill, cruise=cruise, v=v, valid=valid, gas_brake=gas_brake, always_on=always_on, accel=accel):
        self.assertEqual(buttons(CAR.RAM_HD_5TH_GEN, gas_brake, always_on, standstill=standstill, cruise=cruise, v=v, valid=valid, accel=accel), [])

  def test_cancel_still_works(self):
    pressed = buttons(CAR.RAM_HD_5TH_GEN, cancel=True)
    self.assertGreater(len(pressed), 5)
    self.assertEqual({tuple(p) for p in pressed}, {("ACC_Cancel",)})

  def test_the_ram_1500_is_as_before(self):
    pressed = buttons(CAR.RAM_1500_5TH_GEN)
    self.assertGreater(len(pressed), 5)
    self.assertEqual({tuple(p) for p in pressed}, {("ACC_Resume",)})


if __name__ == "__main__":
  unittest.main()
