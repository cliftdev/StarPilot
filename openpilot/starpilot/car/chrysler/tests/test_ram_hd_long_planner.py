"""RamPilot gas/brake: the HD's cruise acceleration toward the set speed is capped like the truck's stock cruise."""
from types import SimpleNamespace

from openpilot.selfdrive.controls.lib.longitudinal_planner import (RAM_HD_A_CRUISE_MAX_BP, RAM_HD_A_CRUISE_MAX_VALS,
                                                                  get_cruise_accel)


def cp(fingerprint="RAM_HD_5TH_GEN", long=True):
  return SimpleNamespace(carFingerprint=fingerprint, openpilotLongitudinalControl=long, steerRatio=17.8, wheelbase=3.9)


def settle(CP, v_ego, v_cruise=40.0):
  a = 0.0
  for _ in range(200):  # 10 s at 20 Hz: past the jerk limit
    a = get_cruise_accel(False, v_cruise, v_ego, a, 0.0, CP, 0.05, 2.0, True)
  return a


def test_hd_cap():
  for v, cap in zip(RAM_HD_A_CRUISE_MAX_BP, RAM_HD_A_CRUISE_MAX_VALS, strict=True):
    assert settle(cp(), v) <= cap + 1e-6
  assert settle(cp(), 30.0) < settle(cp("TOYOTA_RAV4"), 30.0)


def test_cap_only_with_rampilot_gas_brake():
  assert settle(cp(long=False), 30.0) == settle(cp("TOYOTA_RAV4"), 30.0)
