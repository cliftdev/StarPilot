import pytest

from opendbc.car.chrysler.interface import CarInterface as ChryslerInterface
from opendbc.car.chrysler.values import CAR as CHRYSLER
from opendbc.car.toyota.interface import CarInterface as ToyotaInterface
from opendbc.car.toyota.values import CAR as TOYOTA
from openpilot.starpilot.car.chrysler.stock_acc import cancel_stock_acc, keeps_stock_acc


def hd():
  return ChryslerInterface.get_non_essential_params(CHRYSLER.RAM_HD_5TH_GEN)


def test_hd_keeps_stock_acc():
  cp = hd()
  assert cp.pcmCruise and not cp.openpilotLongitudinalControl
  assert keeps_stock_acc(cp)
  # ACC on, openpilot disengaged (lockout, noEntry, fault, never engaged): no cancel
  assert not cancel_stock_acc(cp, cruise_enabled=True, openpilot_enabled=False)
  assert not cancel_stock_acc(cp, cruise_enabled=True, openpilot_enabled=True)
  assert not cancel_stock_acc(cp, cruise_enabled=False, openpilot_enabled=False)


@pytest.mark.parametrize("cp", [
  ChryslerInterface.get_non_essential_params(CHRYSLER.RAM_1500_5TH_GEN),
  ChryslerInterface.get_non_essential_params(CHRYSLER.JEEP_GRAND_CHEROKEE),
  ToyotaInterface.get_non_essential_params(TOYOTA.TOYOTA_RAV4_TSS2),
])
def test_other_cars_unchanged(cp):
  assert not keeps_stock_acc(cp)
  for cruise in (False, True):
    for enabled in (False, True):
      upstream = cruise and (not enabled or not cp.pcmCruise)
      assert cancel_stock_acc(cp, cruise, enabled) == upstream


def test_hd_with_openpilot_longitudinal_is_unchanged():
  cp = hd()
  cp.openpilotLongitudinalControl = True
  cp.pcmCruise = False
  assert not keeps_stock_acc(cp)
  assert cancel_stock_acc(cp, cruise_enabled=True, openpilot_enabled=True)


def test_hd_rampilot_gas_brake_keeps_stock_acc():
  # RamPilot gas/brake is a car flag; the stock cruise keeps its state machine and openpilot never cancels it
  from opendbc.car.chrysler.values import ChryslerFlags
  cp = hd()
  cp.flags = int(cp.flags) | int(ChryslerFlags.RAM_HD_LONG)
  assert cp.pcmCruise and not cp.openpilotLongitudinalControl
  assert keeps_stock_acc(cp)
  assert not cancel_stock_acc(cp, cruise_enabled=True, openpilot_enabled=False)


def test_controlsd_and_selfdrived_use_it():
  import os
  root = os.path.dirname(os.path.abspath(__file__)) + "/../../../../"
  controlsd = open(root + "selfdrive/controls/controlsd.py").read()
  selfdrived = open(root + "selfdrive/selfdrived/selfdrived.py").read()
  assert "CC.cruiseControl.cancel = cancel_stock_acc(self.CP, CS.cruiseState.enabled, CC.enabled)" in controlsd
  assert "and not keeps_stock_acc(self.CP)" in selfdrived
