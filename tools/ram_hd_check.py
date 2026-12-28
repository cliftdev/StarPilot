"""Offline smoke test for the Ram 2500 HD Mega Cab patches.

Run from the repo root:
  python tools/ram_hd_check.py
Checks: StarPilot fingerprints the truck's real FW to RAM_HD_5TH_GEN, the
resulting CarParams can steer, and the Mega Cab/HD values are applied.
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "opendbc_repo"), ROOT]

from opendbc.car import structs  # noqa: E402
from opendbc.car.fw_versions import match_fw_to_car  # noqa: E402
from opendbc.car.chrysler.interface import CarInterface  # noqa: E402
from opendbc.car.chrysler.values import CAR  # noqa: E402

ECU = structs.CarParams.Ecu
# Read from the truck's own CarParams (qlog, route 00000186, 2026-11)
TRUCK_FW = [
  (ECU.abs, 0x747, b'68504022AC'),
  (ECU.fwdRadar, 0x753, b'68462657AF'),
  (ECU.eps, 0x761, b'68421036AC'),
  (ECU.combinationMeter, 0x742, b'68437746AD'),
  (ECU.srs, 0x744, b'68428503AA'),
  (ECU.engine, 0x7e0, b'P6370031PC'),
]


def car_fw():
  out = []
  for ecu, addr, ver in TRUCK_FW:
    fw = structs.CarParams.CarFw(ecu=ecu, address=addr, subAddress=0, fwVersion=ver, brand="chrysler")
    out.append(fw)
  return out


def main():
  fws = car_fw()
  exact, matches = match_fw_to_car(fws, "", log=False)
  print("fingerprint matches:", matches, "| exact:", exact)
  assert matches == {CAR.RAM_HD_5TH_GEN}, matches

  fingerprint = {i: {} for i in range(8)}
  cp = CarInterface.get_params(CAR.RAM_HD_5TH_GEN, fingerprint, fws, alpha_long=False, is_release=False, docs=False)
  print(f"dashcamOnly={cp.dashcamOnly} wheelbase={cp.wheelbase} centerToFront={cp.centerToFront:.3f} steerRatio={cp.steerRatio} "
        f"tireStiffness F/R={cp.tireStiffnessFront:.0f}/{cp.tireStiffnessRear:.0f} rotInertia={cp.rotationalInertia:.0f} "
        f"deadzone={cp.lateralTuning.torque.steeringAngleDeadzoneDeg} minSteerSpeed={cp.minSteerSpeed} mass={cp.mass:.0f} "
        f"torque={cp.lateralTuning.torque.latAccelFactor}/{cp.lateralTuning.torque.friction}")
  assert cp.dashcamOnly is False
  assert abs(cp.wheelbase - 4.08) < 1e-6 and abs(cp.steerRatio - 17.8) < 1e-6
  assert abs(cp.centerToFront - 4.08 * 0.44) < 1e-6
  assert (round(cp.tireStiffnessFront), round(cp.tireStiffnessRear)) == (65155, 80926)
  # sunnypilot's EnforceTorqueControl reset the 0.25 deg deadzone to 0.0 on the truck, so match what actually drove
  assert cp.lateralTuning.torque.steeringAngleDeadzoneDeg == 0.0
  # torque model fitted from the truck's logs (tools in ~/comma-logs/tools/torque_fit.py)
  t = cp.lateralTuning.torque
  assert abs(t.latAccelFactor - 1.58) < 1e-6 and abs(t.friction - 0.265) < 1e-6, (t.latAccelFactor, t.friction)
  # values read from the truck's own CarParams on sunnypilot
  assert abs(cp.mass - 3541.0) < 0.5 and abs(cp.rotationalInertia - 13826.5) < 1.0 and cp.minSteerSpeed == 16.0
  # 0.40 s total delay (lagd starts at steerActuatorDelay + 0.2 and never converges here): RamPilot 2026-12-16 sims
  assert abs(cp.steerActuatorDelay - 0.20) < 1e-6, cp.steerActuatorDelay

  # RamPilot gas/brake (2026-12-17): off unless AlphaLongitudinalEnabled; when on, a car flag + panda bit 32, and the
  # truck stays a stock-ACC car (pcmCruise, no openpilotLongitudinalControl) so AOL still qualifies
  from opendbc.car.chrysler.aol_contract import qualified as aol_qualified
  from opendbc.car.chrysler.values import ram_hd_long
  assert not ram_hd_long(cp) and int(cp.safetyConfigs[0].safetyParam) == 2
  cpl = CarInterface.get_params(CAR.RAM_HD_5TH_GEN, fingerprint, fws, alpha_long=True, is_release=False, docs=False)
  assert ram_hd_long(cpl) and int(cpl.safetyConfigs[0].safetyParam) == 34
  assert cpl.pcmCruise and not cpl.openpilotLongitudinalControl and not cpl.alphaLongitudinalAvailable
  # the panda's AOL report for this car's own safety param must be accepted at runtime (missed 12-17: drive 1af
  # raised controlsMismatch because native_profile_supported listed 2 but not 34)
  from openpilot.starpilot.aol.vehicle import native_matches_cp
  for c in (cp, cpl):
    c.alternativeExperience = 32
    assert aol_qualified(c, marked_only=True)
    assert native_matches_cp(c, int(c.safetyConfigs[0].safetyModel.raw), int(c.safetyConfigs[0].safetyParam)), \
      f"panda AOL report for param {c.safetyConfigs[0].safetyParam} would be rejected"
    c.alternativeExperience = 0
  try:
    from openpilot.common.params import Params
    print(f"gas/brake: {'ON' if Params().get_bool('AlphaLongitudinalEnabled') else 'off'} (AlphaLongitudinalEnabled)")
  except Exception as e:  # noqa: BLE001 (off-device)
    print(f"gas/brake: param not readable here ({type(e).__name__})")

  # A Ram 1500 must be unaffected by the HD-only changes
  cp15 = CarInterface.get_params(CAR.RAM_1500_5TH_GEN, fingerprint, [], alpha_long=False, is_release=False, docs=False)
  assert cp15.lateralTuning.torque.steeringAngleDeadzoneDeg == 0.0 and abs(cp15.wheelbase - 3.88) < 1e-6
  assert abs(cp15.steerActuatorDelay - 0.2) < 1e-6
  print("Ram 1500 unchanged: OK")

  try:
    from openpilot.starpilot.feature_capabilities import lateral_supported
    print("StarPilot lateral_supported (lane centering admission):", lateral_supported(cp))
    assert lateral_supported(cp)
  except ImportError as e:
    print("feature_capabilities import skipped:", e)
  # learned torque must be usable for Chrysler, as sunnypilot's Live Torque Params toggle allowed
  import ast
  src = open(os.path.join(ROOT, "openpilot/selfdrive/locationd/torqued.py")).read()
  allowed = next(ast.literal_eval(n.value) for n in ast.parse(src).body
                 if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "ALLOWED_CARS")
  print("torqued ALLOWED_CARS:", allowed)
  assert cp.brand in allowed

  # The truck's panda latches interruptRateCan2 ~3 s into every drive. StarPilot raises "Controls Mismatch"
  # for any panda fault not on its per-car allowlist, so the HD must allow that one bit and nothing else.
  from openpilot.cereal import log
  from opendbc.car.structs import car
  from openpilot.starpilot.aol.panda_faults import blocking_fault_list, blocking_fault_mask
  F = log.PandaState.FaultType
  sc = cp.safetyConfigs[0]
  print(f"safety: {sc.safetyModel} param {int(sc.safetyParam)}")
  live = car.CarParams.new_message(brand=cp.brand, carFingerprint=cp.carFingerprint,
                                   safetyConfigs=[{"safetyModel": str(sc.safetyModel), "safetyParam": int(sc.safetyParam)}])
  for p in (cp, live):
    assert not blocking_fault_list([F.interruptRateCan2], p)
    assert not blocking_fault_mask(1 << 3, p)
    assert blocking_fault_list([F.interruptRateCan1], p) and blocking_fault_list([F.relayMalfunction], p)
    assert blocking_fault_list([F.interruptRateCan2, F.relayMalfunction], p)
    assert blocking_fault_mask((1 << 3) | (1 << 2), p)
  assert blocking_fault_list([F.interruptRateCan2], cp15), "Ram 1500 must keep StarPilot's default"
  print("panda fault policy: interruptRateCan2 allowed on the HD only: OK")

  # The comma sits ~1.88 m up; Cheddar thinks 1.33 m and reads lanes too narrow for Lane Centering. The model is shown the
  # road as from a camera that much lower; other cars, other models and the identity case are unchanged.
  import numpy as np
  from openpilot.common.transformations.model import get_warp_matrix
  from openpilot.common.transformations.camera import DEVICE_CAMERAS
  from openpilot.starpilot.car.chrysler.camera_height import road_camera_height_scale
  k = road_camera_height_scale(cp, "cheddar")
  assert abs(k - 1.88 / 1.33) < 1e-6, k
  assert road_camera_height_scale(cp, "some_other_model") == 1.0 and road_camera_height_scale(cp15, "cheddar") == 1.0
  # WMI is shown the camera as it is, exactly as sunnypilot showed it on this truck
  assert road_camera_height_scale(cp, "wmi1123") == 1.0
  intr = DEVICE_CAMERAS[("mici", "os04c10")].narrow_road.intrinsics
  rpy = np.array([0.0, 0.03, -0.01])
  assert np.allclose(get_warp_matrix(rpy, intr, False, 1.0), get_warp_matrix(rpy, intr, False))
  # a road point the real camera sees along (X, Y, h) must be drawn where a camera at h/k sees it: (X, Y, h/k)
  from openpilot.common.transformations.model import calib_from_medmodel
  from openpilot.common.transformations.orientation import rot_from_euler
  from openpilot.common.transformations.camera import view_frame_from_device_frame
  W = get_warp_matrix(rpy, intr, False, k)
  X, Y, h = 30.0, 1.8, 1.88
  model_px = np.linalg.inv(calib_from_medmodel) @ np.array([X, Y, h / k])
  cam_px = W @ (model_px / model_px[2])
  real_px = intr @ view_frame_from_device_frame @ rot_from_euler(rpy) @ np.array([X, Y, h])
  assert np.allclose(cam_px[:2] / cam_px[2], real_px[:2] / real_px[2], atol=1e-6)
  print(f"road camera height correction: x{k:.3f} for Cheddar on the HD only: OK")
  # gyro heading damper after Lane Centering (controlsd), HD only
  from openpilot.starpilot.car.chrysler.heading_damper import HeadingDamper, supported as heading_damper_supported
  assert heading_damper_supported(cp) and not heading_damper_supported(cp15)
  damper = HeadingDamper()
  assert damper.update(0.01, 30.0, 0.01, 0.0, 0.0, 1e-3, True) == 1e-3   # no lanes yet: unchanged
  from openpilot.starpilot.car.chrysler import heading_damper as hd
  assert damper.zeta == hd.ZETA and damper.set_model("opv93") and (damper.zeta, damper.h_wash, damper.h_wash_amax, damper.ki, damper.ki_target) == hd.PER_MODEL_TUNING["opv93"]
  assert damper.set_model("cheddar") and damper.zeta == hd.ZETA
  assert damper.set_model("wmi1123") and (damper.zeta, damper.h_wash, damper.h_wash_amax, damper.ki, damper.ki_target) == hd.PER_MODEL_TUNING["opv93"]
  print(f"gyro heading damper on the HD only: OK (zeta {hd.ZETA}; opv93 and wmi1123 zeta, washout, washout amax, centre trim, trim target {hd.PER_MODEL_TUNING['opv93']})")
  # models other than v9 / WMI get +0.38 s on top of lagd's delay (model only); the torque controller keeps lagd's
  from openpilot.starpilot.car.chrysler.model_delay import seconds as ram_hd_model_delay
  assert abs(ram_hd_model_delay(cp) - 0.38) < 1e-9 and ram_hd_model_delay(cp15) == 0., (ram_hd_model_delay(cp), ram_hd_model_delay(cp15))
  assert ram_hd_model_delay(cp, "opv93") == 0. and ram_hd_model_delay(cp, "wmi1123") == 0. and abs(ram_hd_model_delay(cp, "op523") - 0.38) < 1e-9
  print("model-only extra steering delay +0.38 s on the HD only (none for Off Policy v9 or WMI v11): OK")
  # steering-pressed filter: a 40 ms road-kick spike is not an override, a held press is (after 60 ms)
  from opendbc.car.chrysler.carstate import CarState
  cs = CarState(cp)
  spike = [cs.update_steering_pressed(i < 4, 5) for i in range(20)]
  held = [cs.update_steering_pressed(True, 5) for _ in range(10)]
  assert not any(spike) and held.index(True) == 5, (spike, held)
  src = open(os.path.join(ROOT, "opendbc_repo/opendbc/car/chrysler/carstate.py")).read()
  assert "self.update_steering_pressed(abs(ret.steeringTorque) > STEER_THRESHOLD, 5)" in src
  print("steering-pressed debounce (60 ms) on the HD: OK")
  # torque map: linear at the configured factor around centre, never softer than 1/2.24 in big turns, HD only
  # (linear at the truck's pinned 2.24 since 2026-12-16; the firmer 1/1.8 turns made curves jerky)
  from types import SimpleNamespace
  from opendbc.car.chrysler import ram_hd_torque
  ci = CarInterface(cp)
  fwd, inv = ci.torque_from_lateral_accel(), ci.lateral_accel_from_torque()
  tp = SimpleNamespace(latAccelFactor=2.24)
  assert fwd is ram_hd_torque.torque_from_lateral_accel and inv is ram_hd_torque.lateral_accel_from_torque
  assert ram_hd_torque.TURN_FACTOR == 2.24 and abs(fwd(0.5, tp) - 0.5 / 2.24) < 1e-12 and abs(fwd(1.5, tp) - 1.5 / 2.24) < 1e-12
  assert 1.5 / 2.6 < fwd(1.5, SimpleNamespace(latAccelFactor=2.6)) < 1.5 / 2.24
  assert abs(inv(fwd(1.5, tp), tp) - 1.5) < 1e-9
  assert abs(fwd(1.5, SimpleNamespace(latAccelFactor=1.58)) - 1.5 / 1.58) < 1e-12
  cp15 = CarInterface.get_non_essential_params(CAR.RAM_1500_5TH_GEN)
  assert abs(CarInterface(cp15).torque_from_lateral_accel()(1.5, tp) - 1.5 / 2.24) < 1e-12
  print("torque map (linear at 2.24; turns never softer than 1/2.24) on the HD only: OK")
  # stock ACC: openpilot never cancels the truck's ACC just because openpilot is disengaged (HD only)
  from openpilot.starpilot.car.chrysler.stock_acc import RedAlarmHold, cancel_stock_acc, keeps_stock_acc
  assert keeps_stock_acc(cp) and not cancel_stock_acc(cp, True, False)
  assert not keeps_stock_acc(cp15) and cancel_stock_acc(cp15, True, False)
  print("stock ACC kept while openpilot is disengaged, HD only: OK")
  # RES: openpilot never presses it by itself (HD only), also when the truck reports a stop and the plan wants to drive on
  def presses_res(params):
    from opendbc.car.structs import CarControl
    ci, control = CarInterface(params), CarControl(enabled=True, orientationNED=[0.0, 0.0, 0.0])
    ci.update([])
    control.cruiseControl.resume = True
    ci.CS.out.cruiseState.enabled = ci.CS.out.cruiseState.standstill = ci.CS.out.canValid = True
    pressed = 0
    for frame in range(30):
      ci.CC.frame = frame
      pressed += sum(message[0] in (0x23A, 0xB1) for message in ci.CC.update(control.as_reader(), ci.CS, frame * 10_000_000)[1])
    return pressed > 0
  assert not presses_res(cp) and presses_res(cp15)
  print("openpilot never presses RES by itself, HD only: OK")
  # always-on lateral (AOL): panda param 2, the dash LKA switch, and a DM lockout withdrawing steering (HD only)
  from opendbc.car import Bus
  from opendbc.can.dbc import DBC as DBCFile
  from opendbc.car.chrysler.values import DBC
  from opendbc.car.chrysler.aol_contract import lkas_button_supported, qualified
  from openpilot.starpilot.aol.vehicle import dm_withdraws_lateral, policy_for
  from openpilot.starpilot.car.chrysler.aol import DmTakeover, native_profile_supported
  from openpilot.starpilot.car.chrysler.button_defaults import RAM_HD_LKAS_DEFAULT

  def aol_marked(p):
    p = p.as_reader().as_builder()
    p.safetyConfigs[0].safetyParam |= policy_for(p).safety_param_addition
    p.alternativeExperience |= policy_for(p).alternative_experience_addition
    return p
  aol, aol15 = aol_marked(cp), aol_marked(cp15)
  assert qualified(aol, marked_only=True), "HD must qualify for AOL"
  assert (aol.safetyConfigs[0].safetyParam, aol.alternativeExperience) == (2, 32)
  assert native_profile_supported(9, 2) and policy_for(aol).lkas_button_supported and lkas_button_supported(aol)
  assert not lkas_button_supported(aol15) and RAM_HD_LKAS_DEFAULT == 3
  assert dm_withdraws_lateral(aol) and not dm_withdraws_lateral(aol15)
  switch = DBCFile(DBC[CAR.RAM_HD_5TH_GEN][Bus.pt]).addr_to_msg[650]
  assert switch.name == "Center_Stack_2" and switch.sigs["LKAS_Button"].start_bit == 57
  for path, text in (("opendbc_repo/opendbc/safety/modes/chrysler_aol.h", "CHRYSLER_RAM_HD_CENTER_STACK_2"),
                     ("openpilot/starpilot/car/chrysler/aol_policy.h", "(param == 2U)")):
    assert text in open(os.path.join(ROOT, path)).read(), path
  # the red driver alarm: hands on the wheel don't end it, a new brake press or the LKA switch does, and it lasts while ACC drives
  red = [log.OnroadEvent.new_message(name="driverDistracted3")]
  pedals = lambda brake: SimpleNamespace(brakePressed=brake, standstill=False, steeringPressed=True, gasPressed=True)  # noqa: E731
  for brake, paused in ((True, False), (False, True)):
    takeover = DmTakeover()
    takeover.observe(pedals(False), False)
    assert not takeover.update(red), "the alarm starts with the steering on"
    for _ in range(300):
      takeover.observe(pedals(False), False)
    assert not takeover.update(red), "nobody reacted: the steering stays on"
    takeover.observe(pedals(brake), paused)
    assert takeover.update(red) and DmTakeover().update([]), "taken over, or a lockout without an alarm"
  hold = RedAlarmHold()
  assert keeps_stock_acc(cp) and hold.update(True, True) and not any([hold.update(True, False) for _ in range(3)][2:])
  print("AOL on the HD (param 2), dash LKA switch (Pause steering), DM: alarm and steering last until the driver takes over, alarm while ACC drives: OK")
  # on the comma: the processes carrying the HD patches must import cleanly before the update is kept
  if os.path.isfile("/AGNOS"):
    import importlib
    for module in ("openpilot.selfdrive.controls.controlsd", "openpilot.selfdrive.selfdrived.selfdrived",
                   "openpilot.starpilot.speed_limits.runtime", "openpilot.selfdrive.car.card",
                   "openpilot.starpilot.aol.dm"):
      importlib.import_module(module)
    print("controlsd, selfdrived, card, the speed-limit runtime and AOL DM import on the device: OK")
  print("ALL OK")


if __name__ == "__main__":
  main()
