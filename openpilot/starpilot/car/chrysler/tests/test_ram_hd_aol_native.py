"""Ram HD AOL: openpilot must accept the panda's AOL report for every safety param the HD panda can run.

Regression (2026-12-17, drive 1af): the panda ran param 34 (RAM_HD | RAM_HD_LONG) and reported it on aolSafetyWire,
but native_profile_supported only listed 2, so selfdrived dropped the report and raised controlsMismatch at startup.
"""
import re
from pathlib import Path

import pytest

from opendbc.car import gen_empty_fingerprint, structs
from opendbc.car.chrysler.interface import CarInterface
from opendbc.car.chrysler.values import CAR, ChryslerSafetyFlags, ram_hd_long
from openpilot.starpilot.aol.vehicle import native_matches_cp, native_profile_supported

CHRYSLER = int(structs.CarParams.SafetyModel.chrysler)
HD = int(ChryslerSafetyFlags.RAM_HD)
HD_LONG = int(ChryslerSafetyFlags.RAM_HD | ChryslerSafetyFlags.RAM_HD_LONG)


def hd(gas_brake):
  cp = CarInterface.get_params(CAR.RAM_HD_5TH_GEN, gen_empty_fingerprint(), [], gas_brake, False, False)
  cp.alternativeExperience = 32
  return cp


@pytest.mark.parametrize("gas_brake,param", [(False, HD), (True, HD_LONG)])
def test_panda_report_accepted(gas_brake, param):
  cp = hd(gas_brake)
  assert ram_hd_long(cp) == gas_brake
  assert int(cp.safetyConfigs[0].safetyParam) == param
  assert native_profile_supported(CHRYSLER, param)
  assert native_matches_cp(cp, CHRYSLER, param)


def test_panda_report_must_match_this_drive():
  # a panda still on the other param is a mismatch, not a match
  assert not native_matches_cp(hd(True), CHRYSLER, HD)
  assert not native_matches_cp(hd(False), CHRYSLER, HD_LONG)


def test_python_and_pandad_param_lists_agree():
  policy = Path(__file__).resolve().parents[1] / "aol_policy.h"
  native = {int(x) for x in re.findall(r"param == (\d+)U", policy.read_text())}
  python = {p for p in range(256) if native_profile_supported(CHRYSLER, p)}
  assert native == python, (native, python)
