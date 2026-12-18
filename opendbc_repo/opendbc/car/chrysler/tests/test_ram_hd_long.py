"""RamPilot gas/brake (ram_hd_long.py): params, the controller, and that every staged DAS_3 is one the panda accepts."""
import unittest

import numpy as np

from opendbc.can import CANPacker
from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.chrysler import ram_hd_long as rl
from opendbc.car.chrysler.interface import CarInterface
from opendbc.car.chrysler.aol_contract import qualified as aol_qualified
from opendbc.car.chrysler.values import CAR, ChryslerFlags, ChryslerSafetyFlags, ram_hd_long

LongCtrlState = structs.CarControl.Actuators.LongControlState

CAMERA = dict(ACC_AVAILABLE=1, ACC_ACTIVE=1, ENGINE_TORQUE_REQUEST_MAX=1, ENGINE_TORQUE_REQUEST=300.0, ACC_DECEL_REQ=0,
              ACC_DECEL=3.994, DISABLE_FUEL_SHUTOFF=1, GR_MAX_REQ=0, ACC_FAULTED=0, ACC_STANDSTILL=0, ACC_GO=0,
              COLLISION_BRK_PREP=0, ACC_BRK_PREP=0, COUNTER=0, CHECKSUM=0)
RPM_75MPH = 1710.0


def hd_params(alpha_long):
  return CarInterface.get_params(CAR.RAM_HD_5TH_GEN, gen_empty_fingerprint(), [], alpha_long, False, False)


def plant(v, torque, rpm, pitch=0.0, mass=1.0):
  return rl.kp_at(v) / mass * torque * rpm * 2 * np.pi / 60 / max(v, 1.0) - rl.resistance(v, pitch)


class TestRamHdLongParams(unittest.TestCase):
  def test_toggle(self):
    off = hd_params(False)
    self.assertFalse(ram_hd_long(off))
    self.assertEqual(off.safetyConfigs[0].safetyParam, ChryslerSafetyFlags.RAM_HD)
    on = hd_params(True)
    self.assertTrue(ram_hd_long(on))
    # the stock cruise keeps its state machine: still a stock-ACC car to openpilot and AOL
    self.assertTrue(on.pcmCruise)
    self.assertFalse(on.openpilotLongitudinalControl)
    self.assertFalse(on.alphaLongitudinalAvailable)
    self.assertEqual(on.safetyConfigs[0].safetyParam, ChryslerSafetyFlags.RAM_HD | ChryslerSafetyFlags.RAM_HD_LONG)
    self.assertEqual(list(on.longitudinalTuning.kiV), [0.])
    # other Chrysler cars ignore the request
    ram1500 = CarInterface.get_params(CAR.RAM_1500_5TH_GEN, gen_empty_fingerprint(), [], True, False, False)
    self.assertFalse(int(ram1500.flags) & ChryslerFlags.RAM_HD_LONG)

  def test_aol_still_qualifies(self):
    for alpha_long in (False, True):
      with self.subTest(alpha_long=alpha_long):
        cp = hd_params(alpha_long)
        cp.alternativeExperience = 32
        self.assertTrue(aol_qualified(cp, marked_only=True))
    # the flag and the panda bit must agree
    cp = hd_params(True)
    cp.alternativeExperience = 32
    cp.safetyConfigs[0].safetyParam = int(ChryslerSafetyFlags.RAM_HD)
    self.assertFalse(aol_qualified(cp, marked_only=True))
    cp = hd_params(False)
    cp.alternativeExperience = 32
    cp.safetyConfigs[0].safetyParam = int(ChryslerSafetyFlags.RAM_HD | ChryslerSafetyFlags.RAM_HD_LONG)
    self.assertFalse(aol_qualified(cp, marked_only=True))


class TestRamHdLongController(unittest.TestCase):
  def run_closed_loop(self, a_des_fn, v0=30.0, seconds=30.0, mass=1.0, pitch=0.0, das_3=CAMERA):
    ctl = rl.RamHdLongController()
    v, a, eng, a_brk = v0, 0.0, plant_torque(v0, 0.0), 0.0
    out = []
    for i in range(int(seconds / rl.DT)):
      rpm = RPM_75MPH * v / 33.5
      cmd = ctl.update(True, a_des_fn(i * rl.DT), v, a, rpm, pitch, das_3)
      eng += ((cmd.torque if cmd.mode == rl.MODE_TORQUE else ctl.t_req) - eng) * min(1, rl.DT / 0.04)
      a_brk += ((rl.BRAKE_GAIN * cmd.decel if cmd.mode == rl.MODE_BRAKE else 0.0) - a_brk) * min(1, rl.DT / 0.25)
      a_eng = plant(v, eng, rpm, pitch, mass)
      a = min(a_eng, a_brk) if cmd.mode == rl.MODE_BRAKE else a_eng
      v = max(v + a * rl.DT, 0.0)
      out.append((i * rl.DT, a, cmd.mode, cmd.torque, cmd.decel))
    return ctl, out

  def test_takeover_without_a_step(self):
    ctl = rl.RamHdLongController()
    v, rpm = 30.0, RPM_75MPH * 30 / 33.5
    torque_hold = plant_torque(v, 0.0)
    cmd = ctl.update(True, 0.0, v, 0.0, rpm, 0.0, CAMERA)
    self.assertEqual(cmd.mode, rl.MODE_TORQUE)
    self.assertAlmostEqual(cmd.torque, torque_hold, delta=10)
    # from a camera brake: start braking where the truck is
    ctl = rl.RamHdLongController()
    cmd = ctl.update(True, -0.8, v, -0.6, rpm, 0.0, dict(CAMERA, ENGINE_TORQUE_REQUEST_MAX=0, ACC_DECEL_REQ=1, ACC_DECEL=-0.7))
    self.assertEqual(cmd.mode, rl.MODE_BRAKE)
    self.assertAlmostEqual(cmd.decel * rl.BRAKE_GAIN, -0.6, delta=0.06)

  def test_tracks_acceleration(self):
    for mass in (1.0, 1.35):  # 1.35: towing
      with self.subTest(mass=mass):
        _, out = self.run_closed_loop(lambda t: 0.4 if 5 < t < 15 else 0.0, mass=mass)
        a = np.array([o[1] for o in out])
        self.assertAlmostEqual(np.mean(a[int(10 / rl.DT):int(15 / rl.DT)]), 0.4, delta=0.08)
        self.assertLess(np.abs(a[int(25 / rl.DT):]).max(), 0.1)
        self.assertNotIn(rl.MODE_BRAKE, [o[2] for o in out])

  def test_brakes_only_when_the_engine_cant(self):
    _, out = self.run_closed_loop(lambda t: -0.25 if t > 5 else 0.0, seconds=15)
    self.assertNotIn(rl.MODE_BRAKE, [o[2] for o in out])  # engine braking does -0.25 at 67 mph
    _, out = self.run_closed_loop(lambda t: -1.5 if 5 < t < 10 else 0.0, seconds=20)
    modes = [o[2] for o in out]
    self.assertIn(rl.MODE_BRAKE, modes)
    a = np.array([o[1] for o in out])
    self.assertLess(np.mean(a[int(7 / rl.DT):int(10 / rl.DT)]), -1.2)
    # brake -> exactly one coast frame -> torque, like the camera
    after = modes[modes.index(rl.MODE_BRAKE):]
    i = after.index(rl.MODE_COAST)
    self.assertEqual(after[i + 1], rl.MODE_TORQUE)
    self.assertTrue(all(m == rl.MODE_BRAKE for m in after[:i]))

  def test_requests_stay_in_panda_limits(self):
    _, out = self.run_closed_loop(lambda t: [2.0, -3.5, 1.0, -5.0, 0.0][int(t // 4) % 5], seconds=40)
    for _, _, mode, torque, decel in out:
      self.assertTrue(rl.TORQUE_MIN <= torque <= rl.TORQUE_MAX)
      if mode == rl.MODE_BRAKE:
        self.assertTrue(rl.DECEL_REQ_MIN <= decel <= 0.0)
      else:
        self.assertEqual(decel, rl.DECEL_NONE)

  def test_engage_hysteresis(self):
    ctl = rl.RamHdLongController()
    self.assertFalse(ctl.engaged(True, rl.ENGAGE_SPEED - 0.1))
    self.assertTrue(ctl.engaged(True, rl.ENGAGE_SPEED))
    ctl.active = True
    self.assertTrue(ctl.engaged(True, rl.RELEASE_SPEED))
    self.assertFalse(ctl.engaged(True, rl.RELEASE_SPEED - 0.1))
    self.assertFalse(ctl.engaged(False, 30.0))

  def test_stock_states_we_leave_alone(self):
    self.assertTrue(rl.stock_allows(CAMERA))
    for change in (dict(ACC_ACTIVE=0), dict(ACC_AVAILABLE=0), dict(ACC_FAULTED=1), dict(ACC_STANDSTILL=1), dict(ACC_GO=1),
                   dict(COLLISION_BRK_PREP=1), dict(ACC_DECEL_REQ=2), dict(ACC_DECEL_REQ=1, ACC_DECEL=-3.6)):
      with self.subTest(change=change):
        self.assertFalse(rl.stock_allows(dict(CAMERA, **change)))
    self.assertFalse(rl.stock_allows({}))


def cam(brake=None):
  """The camera's DAS_3: torque mode, or a brake request of `brake` (ACC_DECEL, m/s^2)."""
  d = dict(CAMERA)
  if brake is not None:
    d.update(ENGINE_TORQUE_REQUEST_MAX=0, ENGINE_TORQUE_REQUEST=-100.0, ACC_DECEL_REQ=1, ACC_DECEL=brake,
             DISABLE_FUEL_SHUTOFF=0)
  return d


class TestCameraBrakeGuard(unittest.TestCase):
  """Drive 1b0 (2026-12-17): overriding a camera brake request for 30 s made the camera shut ACC off ("ACC system
  needs service"). We may override one only briefly, then we follow it."""

  def run_guard(self, a_des_fn, cam_fn, seconds, v0=12.5):
    ctl = rl.RamHdLongController()
    v, a, eng, a_brk = v0, 0.0, plant_torque(v0, 0.0), 0.0
    out = []
    for i in range(int(seconds / rl.DT)):
      t = i * rl.DT
      das_3 = cam_fn(t)
      rpm = RPM_75MPH * v / 33.5
      cmd = ctl.update(True, a_des_fn(t), v, a, rpm, 0.0, das_3)
      eng += ((cmd.torque if cmd.mode == rl.MODE_TORQUE else ctl.t_req) - eng) * min(1, rl.DT / 0.04)
      a_brk += ((rl.BRAKE_GAIN * cmd.decel if cmd.mode == rl.MODE_BRAKE else 0.0) - a_brk) * min(1, rl.DT / 0.25)
      a_eng = plant(v, eng, rpm)
      a = min(a_eng, a_brk) if cmd.mode == rl.MODE_BRAKE else a_eng
      v = max(v + a * rl.DT, 1.0)
      ours = cmd.decel if cmd.mode == rl.MODE_BRAKE else 0.0
      cam_dec = das_3["ACC_DECEL"] if das_3["ACC_DECEL_REQ"] else None
      out.append((t, cmd.mode, cmd.decel, ctl.following, cam_dec is not None and ours > cam_dec + rl.GUARD_MARGIN))
    return out

  @staticmethod
  def longest_ignored(out):
    longest = cur = 0.0
    for _, _, _, _, ignored in out:
      cur = cur + rl.DT if ignored else 0.0
      longest = max(longest, cur)
    return longest

  def test_follows_a_long_camera_brake(self):
    # the 1b0 case: camera asks -1.2 for 30 s, openpilot wants gentle gas
    out = self.run_guard(lambda t: 0.3, lambda t: cam(-1.2 if 1.0 <= t < 31.0 else None), 34.0)
    self.assertFalse(any(m == rl.MODE_BRAKE for t, m, *_ in out if t < 2.95))  # 2 s of override allowed
    at = {round(t, 2): (m, d) for t, m, d, *_ in out}
    self.assertEqual(at[3.8][0], rl.MODE_BRAKE)
    self.assertAlmostEqual(at[3.8][1], -1.2, delta=0.1)
    self.assertTrue(all(m == rl.MODE_BRAKE and d <= -1.1 for t, m, d, *_ in out if 3.8 <= t < 31.0))
    self.assertLessEqual(self.longest_ignored(out), 2.0 + 0.7)  # grace, then the brake dwell and ramp-in
    # camera done: we drive again (release 0.5 s, brake dwell-out 0.8 s, one coast frame)
    self.assertEqual(at[33.0][0], rl.MODE_TORQUE)

  def test_short_phantom_is_still_skipped(self):
    out = self.run_guard(lambda t: 0.2, lambda t: cam(-1.5 if 1.0 <= t < 2.5 else None), 6.0)
    self.assertFalse(any(m == rl.MODE_BRAKE for _, m, *_ in out))
    self.assertFalse(any(f for *_, f, _ in out))

  def test_hard_request_followed_sooner(self):
    out = self.run_guard(lambda t: 0.2, lambda t: cam(-3.0 if t >= 1.0 else None), 4.0)
    at = {round(t, 2): (m, d) for t, m, d, *_ in out}
    self.assertFalse(any(m == rl.MODE_BRAKE for t, m, *_ in out if t < 1.7))
    self.assertEqual(at[2.0][0], rl.MODE_BRAKE)
    self.assertLessEqual(at[2.3][1], -2.8)

  def test_agreeing_never_trips_the_guard(self):
    # openpilot already wants about what the camera asks
    out = self.run_guard(lambda t: -1.05 if t >= 1.0 else 0.0, lambda t: cam(-1.2 if t >= 1.0 else None), 12.0)
    self.assertFalse(any(f for *_, f, _ in out))
    self.assertLessEqual(self.longest_ignored(out), 0.7)  # only our own brake ramp-in

  def test_never_ignored_longer_than_the_grace(self):
    rng = np.random.default_rng(17)
    for trial in range(20):
      spans, t = [], 0.5
      while t < 60:
        dur, gap = rng.uniform(0.3, 12.0), rng.uniform(0.1, 4.0)
        spans.append((t, t + dur, rng.uniform(-3.4, -0.4)))
        t += dur + gap
      def cam_fn(tt, spans=spans):
        for a, b, d in spans:
          if a <= tt < b:
            return cam(d)
        return cam()
      a_des = rng.uniform(-0.2, 0.6)
      out = self.run_guard(lambda tt: a_des, cam_fn, 60.0)
      with self.subTest(trial=trial):
        self.assertLessEqual(self.longest_ignored(out), 2.0 + 0.7)


def plant_torque(v, a, pitch=0.0):
  rpm = RPM_75MPH * v / 33.5
  return (a + rl.resistance(v, pitch)) / (rl.kp_at(v) * rpm * 2 * np.pi / 60 / v)


class TestRamHdLongCarController(unittest.TestCase):
  def setUp(self):
    self.ci = CarInterface(hd_params(True))
    self.ci.update([])
    self.packer = CANPacker("chrysler_ram_hd_generated")
    self.cc = structs.CarControl(enabled=True, orientationNED=[0.0, 0.0, 0.0])
    self.cc.actuators.accel = 0.3
    self.cc.actuators.longControlState = LongCtrlState.pid  # controlsd's accel loop runs for RamPilot
    self.frame = 0

  def step(self, counter, v=30.0, **cs):
    self.ci.CS.das_3 = dict(CAMERA, COUNTER=counter)
    self.ci.CS.engine_rpm = RPM_75MPH * v / 33.5
    out = self.ci.CS.out
    out.vEgo, out.aEgo, out.canValid, out.canTimeout = v, 0.0, True, False
    out.cruiseState.enabled, out.cruiseState.nonAdaptive = cs.get("cruise", True), cs.get("non_adaptive", False)
    out.gasPressed, out.brakePressed = cs.get("gas", False), cs.get("brake", False)
    self.ci.CC.frame = self.frame
    _, messages = self.ci.CC.update(self.cc.as_reader(), self.ci.CS, self.frame * 10_000_000)
    self.frame += 1
    return [m for m in messages if m[0] == 0x1F4]

  def test_one_staged_frame_per_camera_frame(self):
    self.assertEqual(len(self.step(1)), 1)
    self.assertEqual(len(self.step(1)), 0)  # same camera frame: nothing new
    staged = self.step(2)
    self.assertEqual(len(staged), 1)
    self.assertEqual(staged[0][2], 0)  # bus 0: to the panda, which writes it into the camera's frame

  def test_stock_cases(self):
    for name, kwargs in (("slow", dict(v=rl.ENGAGE_SPEED - 0.2)), ("gas", dict(gas=True)), ("brake", dict(brake=True)),
                         ("acc off", dict(cruise=False)), ("normal cruise", dict(non_adaptive=True))):
      with self.subTest(name):
        self.setUp()
        self.assertEqual(self.step(1, **kwargs), [])
    for name, change in (("disengaged", dict(enabled=False)), ("accel loop off", dict(state=LongCtrlState.off))):
      with self.subTest(name):
        self.setUp()
        self.cc.enabled = change.get("enabled", True)
        self.cc.actuators.longControlState = change.get("state", LongCtrlState.pid)
        self.assertEqual(self.step(1), [])

  def test_staged_frames_pass_the_panda(self):
    from opendbc.safety.tests.libsafety import libsafety_py
    safety = libsafety_py.libsafety
    if safety.set_safety_hooks(structs.CarParams.SafetyModel.allOutput, 0) != 0:
      self.skipTest("DEBUG safety library needed")
    safety.init_tests()
    self.assertEqual(safety.set_safety_hooks(structs.CarParams.SafetyModel.chrysler,
                                             int(self.ci.CP.safetyConfigs[0].safetyParam)), 0)
    safety.set_controls_allowed(True)
    safety.set_aol_test_heartbeat(True)
    counter, accepted, modes = 0, 0, set()
    for target in [0.5] * 100 + [-0.2] * 100 + [-2.5] * 100 + [0.3] * 200:
      self.cc.actuators.accel = target
      counter = (counter + 1) % 16
      for addr, dat, bus in self.step(counter):
        safety.set_timer(self.frame * 10_000)
        accepted += safety.safety_stage_tx_hook(libsafety_py.make_CANPacket(addr, bus, dat))
      modes.add(self.ci.CC.ram_hd_long_mode)
    self.assertEqual(accepted, 500)
    self.assertEqual(modes, {rl.MODE_TORQUE, rl.MODE_BRAKE, rl.MODE_COAST})


if __name__ == "__main__":
  unittest.main()
