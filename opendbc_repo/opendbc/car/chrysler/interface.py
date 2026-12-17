#!/usr/bin/env python3
from opendbc.car import get_safety_config, structs
from opendbc.car.chrysler.carcontroller import CarController
from opendbc.car.chrysler.carstate import CarState
from opendbc.car.chrysler.radar_interface import RadarInterface
from opendbc.car.chrysler.values import CAR, CUSW_CARS, RAM_HD, RAM_DT, RAM_CARS, RAM_HD_LOW_SPEED_FLOOR, ChryslerFlags, \
                                        ChryslerSafetyFlags
from opendbc.car.chrysler import ram_hd_torque
from opendbc.car.interfaces import CarInterfaceBase, LateralAccelFromTorqueCallbackType, TorqueFromLateralAccelCallbackType


class CarInterface(CarInterfaceBase):
  CarState = CarState
  CarController = CarController
  RadarInterface = RadarInterface

  DRIVABLE_GEARS = (structs.CarState.GearShifter.low,)

  @classmethod
  def get_params(cls, candidate, fingerprint, car_fw, alpha_long, is_release, docs) -> structs.CarParams:
    ret = super().get_params(candidate, fingerprint, car_fw, alpha_long, is_release, docs)
    if candidate == CAR.RAM_HD_5TH_GEN:
      # measured RAM HD tire stiffness (sunnypilot, commaai/openpilot#25389); set after the base class scales it from mass
      ret.tireStiffnessFront = 65155.
      ret.tireStiffnessRear = 80926.
    return ret

  # Ram 2500 HD: soft around centre, firmer in big turns (see ram_hd_torque.py)
  def torque_from_lateral_accel(self) -> TorqueFromLateralAccelCallbackType:
    if self.CP.carFingerprint == CAR.RAM_HD_5TH_GEN:
      return ram_hd_torque.torque_from_lateral_accel
    return super().torque_from_lateral_accel()

  def lateral_accel_from_torque(self) -> LateralAccelFromTorqueCallbackType:
    if self.CP.carFingerprint == CAR.RAM_HD_5TH_GEN:
      return ram_hd_torque.lateral_accel_from_torque
    return super().lateral_accel_from_torque()

  @staticmethod
  def _get_params(ret: structs.CarParams, candidate, fingerprint, car_fw, alpha_long, is_release, docs) -> structs.CarParams:
    ret.brand = "chrysler"

    # TODO: Chrysler CUSW in dashcam pending comma safety validation and a fix for LKAS fault on disengage
    # cliftdev/ram-hd: RAM HD enabled the way sunnypilot does it (Ram 2500 HD Mega Cab daily driver)
    ret.dashcamOnly = candidate in CUSW_CARS

    # radar parsing needs some work, see https://github.com/commaai/openpilot/issues/26842
    ret.radarUnavailable = True # Bus.radar not in DBC[candidate][Bus.radar]
    ret.steerActuatorDelay = 0.1
    ret.steerLimitTimer = 0.4

    # safety config
    ret.safetyConfigs = [get_safety_config(structs.CarParams.SafetyModel.chrysler)]
    if candidate in RAM_HD:
      ret.safetyConfigs[0].safetyParam |= ChryslerSafetyFlags.RAM_HD.value
      # RamPilot gas/brake (ram_hd_long.py): the stock cruise keeps its on/off, set speed and dash; openpilot replaces
      # the camera's engine-torque and brake request above about 20 mph. Developer toggle, DEBUG panda firmware only.
      ret.alphaLongitudinalAvailable = True
      if alpha_long:
        ret.openpilotLongitudinalControl = True
        ret.safetyConfigs[0].safetyParam |= ChryslerSafetyFlags.RAM_HD_LONG.value
        ret.longitudinalTuning.kiBP, ret.longitudinalTuning.kiV = [0.], [0.]  # ram_hd_long closes the loop on accel
        ret.longitudinalActuatorDelay = 0.25  # engine ~0.04 s, brakes ~0.25 s
    elif candidate in RAM_DT:
      ret.safetyConfigs[0].safetyParam |= ChryslerSafetyFlags.RAM_DT.value
    elif candidate in CUSW_CARS:
      ret.safetyConfigs = [get_safety_config(structs.CarParams.SafetyModel.chryslerCusw)]

    CarInterfaceBase.configure_torque_tune(candidate, ret.lateralTuning)
    if candidate not in RAM_CARS:
      # Newer FW versions standard on the following platforms, or flashed by a dealer onto older platforms have a higher minimum steering speed.
      new_eps_platform = candidate in (CAR.CHRYSLER_PACIFICA_2019_HYBRID, CAR.CHRYSLER_PACIFICA_2020, CAR.JEEP_GRAND_CHEROKEE_2019, CAR.DODGE_DURANGO)
      new_eps_firmware = any(fw.ecu == 'eps' and fw.fwVersion[:4] >= b"6841" for fw in car_fw)
      if new_eps_platform or new_eps_firmware:
        ret.flags |= ChryslerFlags.HIGHER_MIN_STEERING_SPEED.value

    # Chrysler
    if candidate in (CAR.CHRYSLER_PACIFICA_2018, CAR.CHRYSLER_PACIFICA_2018_HYBRID, CAR.CHRYSLER_PACIFICA_2019_HYBRID,
                     CAR.CHRYSLER_PACIFICA_2020, CAR.DODGE_DURANGO):
      ret.lateralTuning.init('pid')
      ret.lateralTuning.pid.kpBP, ret.lateralTuning.pid.kiBP = [[9., 20.], [9., 20.]]
      ret.lateralTuning.pid.kpV, ret.lateralTuning.pid.kiV = [[0.15, 0.30], [0.03, 0.05]]
      ret.lateralTuning.pid.kf = 0.00006

    # Jeep
    elif candidate == CAR.JEEP_CHEROKEE_5TH_GEN:
      ret.steerActuatorDelay = 0.15

    elif candidate in (CAR.JEEP_GRAND_CHEROKEE, CAR.JEEP_GRAND_CHEROKEE_2019):
      ret.steerActuatorDelay = 0.2
      ret.flags |= ChryslerFlags.JEEP_BRAKE_HOLD_AVAILABLE.value

      ret.lateralTuning.init('pid')
      ret.lateralTuning.pid.kpBP, ret.lateralTuning.pid.kiBP = [[9., 20.], [9., 20.]]
      ret.lateralTuning.pid.kpV, ret.lateralTuning.pid.kiV = [[0.15, 0.30], [0.03, 0.05]]
      ret.lateralTuning.pid.kf = 0.00006

    # Ram
    elif candidate == CAR.RAM_1500_5TH_GEN:
      ret.steerActuatorDelay = 0.2
      ret.minEnableSpeed = 14.5
      ret.minSteerSpeed = 0.5

    elif candidate == CAR.RAM_HD_5TH_GEN:
      # lagd starts from steerActuatorDelay + 0.2 and never converges on this truck, so this sets the delay the model,
      # the torque controller and Lane Centering use: 0.40 s (RamPilot, 2026-12-16). The truck's desired-to-actual lag
      # is about 0.85 s, but in closed-loop replays of 21 highway stretches (calibrated truck response, Lane Centering
      # and the heading damper on) Off Policy v9 told 0.40 s held the lane better than at 0.62 s (lane score -7%,
      # same-hold drives -10%) with 19% less curve jerk and a third less 1-2.5 s wiggle; WMI v11 gained too.
      # Telling only the model (controller kept at 0.62) was worse, so the delay changes for all three together.
      ret.steerActuatorDelay = 0.20
      # RAM HD tire stiffness from sunnypilot, see https://github.com/commaai/openpilot/issues/25389 (fit confirms factor 1.0)
      ret.tireStiffnessFactor = 1.0
      # fitted 17.8 from 400k steady samples on the Mega Cab (both engaged and manual; sunnypilot used 19)
      ret.steerRatio = 17.8
      # low-speed steering test: arm above RAM_HD_LKAS_ARM_SPEED (carcontroller), then steer down to this floor
      ret.minSteerSpeed = RAM_HD_LOW_SPEED_FLOOR
      # Mega Cab only: 11.1in longer than the crew-cab short-bed wheelbase this platform otherwise assumes,
      # see https://en.wikipedia.org/wiki/Ram_Heavy_Duty_(fifth_generation)#Cab_configurations. Use 3.79 for other cab/bed configs.
      ret.wheelbase = 4.08

    else:
      raise ValueError(f"Unsupported car: {candidate}")

    if ret.flags & ChryslerFlags.HIGHER_MIN_STEERING_SPEED:
      # TODO: allow these cars to steer down to 13 m/s if already engaged.
      # TODO: Durango 2020 may be able to steer to zero once above 38 kph
      ret.minSteerSpeed = 17.5  # m/s 17 on the way up, 13 on the way down once engaged.

    if candidate not in CUSW_CARS and 0x4FF in fingerprint[0]:
      ret.flags |= ChryslerFlags.STEERING_SPEED_BYPASS.value
      ret.minSteerSpeed = 0.

    ret.centerToFront = ret.wheelbase * 0.44
    if (0x62cc033 if candidate in CUSW_CARS else 0x2d0) in fingerprint[0]:
      ret.flags |= ChryslerFlags.HAS_BSM.value

    return ret
