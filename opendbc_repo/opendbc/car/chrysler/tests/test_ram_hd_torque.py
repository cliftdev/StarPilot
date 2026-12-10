from types import SimpleNamespace

import numpy as np
import pytest

from opendbc.car.chrysler import ram_hd_torque as rt


def params(laf):
  return SimpleNamespace(latAccelFactor=laf)


A = np.linspace(-4.0, 4.0, 8001)


@pytest.mark.parametrize("laf", [2.24, 2.0, 2.37, 1.9])
def test_shape(laf):
  p = params(laf)
  tq = np.array([rt.torque_from_lateral_accel(a, p) for a in A])
  # odd, continuous, strictly increasing
  assert np.allclose(tq, -tq[::-1], atol=1e-12)
  assert np.all(np.diff(tq) > 0)
  assert np.max(np.abs(np.diff(tq))) < 1e-3 * 1.01 / rt.TURN_FACTOR * 1.01 + 1e-9
  # identical to the linear map at laf around centre
  centre = np.abs(A) <= rt.CENTRE_END
  assert np.allclose(tq[centre], A[centre] / laf, atol=1e-12)
  # slope in big turns is 1/TURN_FACTOR, never above it
  slope = np.diff(tq) / np.diff(A)
  assert np.max(slope) <= 1 / rt.TURN_FACTOR + 1e-9
  big = (np.abs(A[1:]) > rt.TURN_START + 1e-3)
  assert np.allclose(slope[big], 1 / rt.TURN_FACTOR, atol=1e-9)
  # more torque than linear-at-laf in turns, less than linear-at-TURN_FACTOR
  x = 1.6
  assert x / laf < rt.torque_from_lateral_accel(x, p) < x / rt.TURN_FACTOR


@pytest.mark.parametrize("laf", [2.24, 2.0, 1.8, 1.58, 1.3, 1.106])
def test_inverse(laf):
  p = params(laf)
  for a in A:
    t = rt.torque_from_lateral_accel(a, p)
    assert rt.lateral_accel_from_torque(t, p) == pytest.approx(a, abs=1e-9)
  for t in np.linspace(-1.5, 1.5, 3001):
    assert rt.torque_from_lateral_accel(rt.lateral_accel_from_torque(t, p), p) == pytest.approx(t, abs=1e-9)


@pytest.mark.parametrize("laf", [1.8, 1.58, 1.3, 1.106])
def test_linear_when_factor_not_above_turn_factor(laf):
  p = params(laf)
  for a in A:
    assert rt.torque_from_lateral_accel(a, p) == pytest.approx(a / laf, abs=1e-12)
    assert rt.lateral_accel_from_torque(a, p) == pytest.approx(a * laf, abs=1e-12)


def test_known_values():
  p = params(2.24)
  # max torque (1.0) is reached at about 1.98 m/s^2 instead of 2.24 for the linear map
  assert rt.lateral_accel_from_torque(1.0, p) == pytest.approx(1.9768, abs=1e-3)
  assert rt.torque_from_lateral_accel(1.5, p) == pytest.approx(0.7350, abs=1e-3)


def test_interface_uses_map_only_for_ram_hd():
  from opendbc.car.chrysler.interface import CarInterface
  from opendbc.car.chrysler.values import CAR
  for car, expect in ((CAR.RAM_HD_5TH_GEN, True), (CAR.RAM_1500_5TH_GEN, False), (CAR.JEEP_GRAND_CHEROKEE, False)):
    CP = CarInterface.get_non_essential_params(car)
    CI = CarInterface(CP)
    tp = params(2.24)
    got = CI.torque_from_lateral_accel()(1.5, tp)
    assert (abs(got - 1.5 / 2.24) > 1e-3) == expect
    assert CI.lateral_accel_from_torque()(got, tp) == pytest.approx(1.5, abs=1e-9)
