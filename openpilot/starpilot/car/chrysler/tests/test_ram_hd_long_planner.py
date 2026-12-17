"""RamPilot gas/brake: the HD's cruise acceleration toward the set speed is capped like the truck's stock cruise."""
from types import SimpleNamespace

from openpilot.selfdrive.controls.lib.longitudinal_planner import (RAM_HD_A_CRUISE_MAX_BP, RAM_HD_A_CRUISE_MAX_VALS,
                                                                  get_cruise_accel)


def cp(fingerprint="RAM_HD_5TH_GEN", long=True):
  from opendbc.car.chrysler.values import ChryslerFlags
  return SimpleNamespace(carFingerprint=fingerprint, openpilotLongitudinalControl=False, steerRatio=17.8, wheelbase=3.9,
                         flags=int(ChryslerFlags.RAM_HD_LONG) if long else 0)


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


def test_hd_never_slows_for_curves_or_navigation_turns():
  # Dalton 2026-12-12: curve slowing is a firm no; with RamPilot gas/brake the planner must not apply either ceiling
  from pathlib import Path
  src = Path(__file__).parents[4].joinpath("selfdrive/controls/lib/longitudinal_planner.py").read_text()
  assert "if curve.effective_mps is not None and not ram_hd_no_curve_slowing:" in src
  assert "if profile_eligible and not ram_hd_no_curve_slowing else None" in src
