"""Gyro vs camera-odometry yaw-rate cross-check: skipped at walking pace, still enforced above it.

In sharp turns below ~4 m/s, Off Policy v9's camera odometry reads a fraction of the real yaw rate, so locationd threw
the gyro out as insane, and each rejection held inputsOK false for minutes (drives 1a5, 1a6 on 2026-12-14).
"""
import numpy as np

import openpilot.cereal.messaging as messaging
from openpilot.cereal import log
from openpilot.selfdrive.locationd.locationd import GYRO_CAMODO_CHECK_MIN_SPEED, HandleLogResult, LocationEstimator


def gyro_result(speed: float, gyro_yaw_rate: float) -> HandleLogResult:
  est = LocationEstimator(False)
  t = 1.0
  cs = messaging.new_message('carState')
  cs.carState.vEgo = speed
  est.handle_log(t, 'carState', cs.carState)
  # the camera sees no turn and is confident about it: threshold = 30 * 0.001 rad/s
  est.camodo_yawrate_distribution = np.array([0.0, 0.001])
  msg = messaging.new_message('gyroscope')
  msg.gyroscope.source = log.SensorEventData.SensorSource.lsm6ds3
  msg.gyroscope.timestamp = int(t * 1e9)
  msg.gyroscope.init('gyroUncalibrated')
  msg.gyroscope.gyroUncalibrated.v = [-gyro_yaw_rate, 0.0, 0.0]  # device z = -v[0]
  return est.handle_log(t, 'gyroscope', msg.gyroscope)


def test_gyro_kept_in_slow_sharp_turns():
  assert gyro_result(GYRO_CAMODO_CHECK_MIN_SPEED - 1.0, 0.4) == HandleLogResult.SUCCESS
  assert gyro_result(0.0, 0.4) == HandleLogResult.SUCCESS


def test_gyro_still_cross_checked_at_speed():
  assert gyro_result(GYRO_CAMODO_CHECK_MIN_SPEED + 1.0, 0.4) == HandleLogResult.INPUT_INVALID
  assert gyro_result(GYRO_CAMODO_CHECK_MIN_SPEED + 1.0, 0.0) == HandleLogResult.SUCCESS


def test_insane_gyro_rejected_at_any_speed():
  assert gyro_result(0.0, 20.0) == HandleLogResult.INPUT_INVALID
