from opendbc.can import CANDefine, CANParser
from opendbc.car import Bus, create_button_events, structs
from opendbc.car.chrysler.aol_contract import qualified as aol_qualified
from opendbc.car.chrysler.values import CUSW_CARS, DBC, STEER_THRESHOLD, RAM_CARS, RAM_HD, RAM_HD_EPS_ACTIVE, \
                                        RAM_HD_LKAS_ARM_SPEED, ChryslerFlags

# cliftdev/ram-hd: Dalton's lifted Ram 2500 HD Mega Cab only; set to 0.0 for a stock-height HD
RAM_HD_LIFT_ANGLE_OFFSET_DEG = 3.2
from opendbc.car.common.conversions import Conversions as CV
from opendbc.car.interfaces import CarStateBase

ButtonType = structs.CarState.ButtonEvent.Type


def ram_hd_low_speed_alert(v_ego: float, armed: bool, min_steer_speed: float) -> bool:
  """Between the HD's steering floor and its arming speed, steering only works if the box was armed above the arming
  speed and is still held. Otherwise the driver must see that it isn't steering (below the floor, minSteerSpeed already
  stops lateral)."""
  return bool(min_steer_speed <= v_ego <= RAM_HD_LKAS_ARM_SPEED and not armed)


class CarState(CarStateBase):
  def __init__(self, CP):
    super().__init__(CP)
    self.CP = CP
    can_define = CANDefine(DBC[CP.carFingerprint][Bus.pt])

    self.auto_high_beam = 0
    self.button_counter = 0
    self.lkas_car_model = -1

    if CP.carFingerprint in RAM_CARS:
      self.shifter_values = can_define.dv["Transmission_Status"]["Gear_State"]
    else:
      self.shifter_values = can_define.dv["GEAR"]["PRNDL"]

    self.distance_button = 0
    self.aol_pause_longitudinal = False
    self.aol_pause_longitudinal_stamp_ns = 0
    self.aol_buttons = {ButtonType.mainCruise: 0, ButtonType.cancel: 0, ButtonType.lkas: 0}
    self.brake_hold = False
    self.das_3 = {}
    self.das_3_timestamp = 0
    self.engine_rpm = 0.0
    self.jeep_driver_cancel = False
    # Ram HD low-speed steering: the steering box's own confirmation, and whether the carcontroller's LKAS request is
    # on (written by the carcontroller after each command frame; the Jeep brake hold shares state the same way)
    self.eps_lkas_active = False
    self.ram_hd_lkas_armed = False

  def update(self, can_parsers) -> structs.CarState:
    cp = can_parsers[Bus.pt]
    cp_cam = can_parsers[Bus.cam]

    if self.CP.carFingerprint in CUSW_CARS:
      return self.update_cusw(cp, cp_cam)

    ret = structs.CarState()

    prev_distance_button = self.distance_button
    self.distance_button = cp.vl["CRUISE_BUTTONS"]["ACC_Distance_Dec"]

    # lock info
    ret.doorOpen = any([cp.vl["BCM_1"]["DOOR_OPEN_FL"],
                        cp.vl["BCM_1"]["DOOR_OPEN_FR"],
                        cp.vl["BCM_1"]["DOOR_OPEN_RL"],
                        cp.vl["BCM_1"]["DOOR_OPEN_RR"]])
    ret.seatbeltUnlatched = cp.vl["ORC_1"]["SEATBELT_DRIVER_UNLATCHED"] == 1

    # brake pedal
    ret.brakePressed = cp.vl["ESP_1"]['Brake_Pedal_State'] == 1  # Physical brake pedal switch

    # gas pedal
    ret.gasPressed = cp.vl["ECM_5"]["Accelerator_Position"] > 1e-5

    # car speed
    if self.CP.carFingerprint in RAM_CARS:
      ret.vEgoRaw = cp.vl["ESP_8"]["Vehicle_Speed"] * CV.KPH_TO_MS
      ret.gearShifter = self.parse_gear_shifter(self.shifter_values.get(cp.vl["Transmission_Status"]["Gear_State"], None))
    else:
      ret.vEgoRaw = (cp.vl["SPEED_1"]["SPEED_LEFT"] + cp.vl["SPEED_1"]["SPEED_RIGHT"]) / 2.
      ret.gearShifter = self.parse_gear_shifter(self.shifter_values.get(cp.vl["GEAR"]["PRNDL"], None))
    ret.vEgo, ret.aEgo = self.update_speed_kf(ret.vEgoRaw)
    ret.standstill = not ret.vEgoRaw > 0.001

    # button presses
    ret.leftBlinker, ret.rightBlinker = self.update_blinker_from_stalk(200, cp.vl["STEERING_LEVERS"]["TURN_SIGNALS"] == 1,
                                                                       cp.vl["STEERING_LEVERS"]["TURN_SIGNALS"] == 2)
    ret.genericToggle = cp.vl["STEERING_LEVERS"]["HIGH_BEAM_PRESSED"] == 1

    # steering wheel
    ret.steeringAngleDeg = cp.vl["STEERING"]["STEERING_ANGLE"] + cp.vl["STEERING"]["STEERING_ANGLE_HP"]
    if self.CP.carFingerprint in RAM_HD:
      # cliftdev/ram-hd: the HD never fills STEERING_ANGLE_HP (nibble always 0 in 72k frames, which reads as a -0.4 deg
      # bias), so use the 0.5 deg main signal, as sunnypilot does. The lifted truck's clock spring reads 3.2 deg right of
      # centre when driving straight (vehicle-model fit over 858 segments, every drive -1.2..-5.9, median -3.1); it is
      # permanent, so correct it here and let paramsd learn only the small residual.
      ret.steeringAngleDeg = cp.vl["STEERING"]["STEERING_ANGLE"] + RAM_HD_LIFT_ANGLE_OFFSET_DEG
    ret.steeringRateDeg = cp.vl["STEERING"]["STEERING_RATE"]
    ret.steeringTorque = cp.vl["EPS_2"]["COLUMN_TORQUE"]
    ret.steeringTorqueEps = cp.vl["EPS_2"]["EPS_TORQUE_MOTOR"]
    if self.CP.carFingerprint in RAM_HD:
      # cliftdev/ram-hd: road kicks through the solid front axle put 10-50 ms spikes over the threshold. Unfiltered, each
      # one is a driver override (Lane Centering resets, torqued/Auto Learn drop data, a kick with the blinker on can start
      # a lane change). 46-84% of the truck's override onsets lasted < 60 ms. Same 60 ms filter Hyundai/Tesla/Ford use;
      # replayed on the truck's 100 Hz torque it removes 55-80% of onsets and sees real presses 50 ms later.
      ret.steeringPressed = self.update_steering_pressed(abs(ret.steeringTorque) > STEER_THRESHOLD, 5)
    else:
      ret.steeringPressed = abs(ret.steeringTorque) > STEER_THRESHOLD

    # cruise state
    cp_cruise = cp_cam if self.CP.carFingerprint in RAM_CARS else cp

    ret.cruiseState.available = cp_cruise.vl["DAS_3"]["ACC_AVAILABLE"] == 1
    ret.cruiseState.enabled = cp_cruise.vl["DAS_3"]["ACC_ACTIVE"] == 1
    ret.cruiseState.speed = cp_cruise.vl["DAS_4"]["ACC_SET_SPEED_KPH"] * CV.KPH_TO_MS
    ret.cruiseState.nonAdaptive = cp_cruise.vl["DAS_4"]["ACC_STATE"] in (1, 2)  # 1 NormalCCOn and 2 NormalCCSet
    ret.cruiseState.standstill = cp_cruise.vl["DAS_3"]["ACC_STANDSTILL"] == 1
    ret.accFaulted = cp_cruise.vl["DAS_3"]["ACC_FAULTED"] != 0
    if self.CP.flags & ChryslerFlags.JEEP_BRAKE_HOLD_AVAILABLE:
      self.das_3 = dict(cp_cruise.vl["DAS_3"])
      self.jeep_driver_cancel = bool(cp.vl["CRUISE_BUTTONS"]["ACC_Cancel"])
      self.das_3_timestamp = cp_cruise.ts_nanos["DAS_3"]["COUNTER"]
      ret.brakeHoldActive = self.brake_hold
    elif self.CP.carFingerprint in RAM_HD and self.CP.openpilotLongitudinalControl:
      # RamPilot gas/brake (ram_hd_long.py): the camera's latest frame, and the engine speed for the truck model
      self.das_3 = dict(cp_cruise.vl["DAS_3"])
      self.das_3_timestamp = cp_cruise.ts_nanos["DAS_3"]["COUNTER"]
      self.engine_rpm = cp.vl["ECM_1"]["ENGINE_RPM"]

    if self.CP.carFingerprint in RAM_CARS:
      # Auto High Beam isn't Located in this message on chrysler or jeep currently located in 729 message
      self.auto_high_beam = cp_cam.vl["DAS_6"]['AUTO_HIGH_BEAM_ON']
      ret.steerFaultTemporary = cp.vl["EPS_3"]["DASM_FAULT"] == 1
      if self.CP.carFingerprint in RAM_HD:
        self.eps_lkas_active = cp.vl["EPS_3"]["Activation_Status"] == RAM_HD_EPS_ACTIVE
        ret.lowSpeedAlert = ram_hd_low_speed_alert(ret.vEgo, self.ram_hd_lkas_armed, self.CP.minSteerSpeed)
    else:
      ret.steerFaultTemporary = cp.vl["EPS_2"]["LKAS_TEMPORARY_FAULT"] == 1
      ret.steerFaultPermanent = cp.vl["EPS_2"]["LKAS_STATE"] == 4

    # blindspot sensors
    if self.CP.flags & ChryslerFlags.HAS_BSM:
      ret.leftBlindspot = cp.vl["BSM_1"]["LEFT_STATUS"] == 1
      ret.rightBlindspot = cp.vl["BSM_1"]["RIGHT_STATUS"] == 1

    self.lkas_car_model = cp_cam.vl["DAS_6"]["CAR_MODEL"]
    self.button_counter = cp.vl["CRUISE_BUTTONS"]["COUNTER"]

    button_events = create_button_events(self.distance_button, prev_distance_button, {1: ButtonType.gapAdjustCruise})
    if aol_qualified(self.CP, marked_only=True):
      buttons = cp.vl["CRUISE_BUTTONS"]
      values = {ButtonType.mainCruise: bool(buttons["Cruise_OnOff"] or buttons["ACC_OnOff"]),
                ButtonType.cancel: bool(buttons["ACC_Cancel"])}
      if self.CP.carFingerprint in RAM_HD:
        # cliftdev/ram-hd: the dash LKA switch drives AOL (see aol_contract.lkas_button_supported)
        values[ButtonType.lkas] = bool(cp.vl["Center_Stack_2"]["LKAS_Button"])
      for button, value in values.items():
        button_events += create_button_events(value, self.aol_buttons[button], {1: button})
        self.aol_buttons[button] = value
    ret.buttonEvents = button_events

    return ret

  def update_cusw(self, cp, cp_cam):
    ret = structs.CarState()

    ret.doorOpen = any([cp.vl["DOORS"]["DOOR_OPEN_FL"],
                        cp.vl["DOORS"]["DOOR_OPEN_FR"],
                        cp.vl["DOORS"]["DOOR_OPEN_RL"],
                        cp.vl["DOORS"]["DOOR_OPEN_RR"]])
    ret.seatbeltUnlatched = bool(cp.vl["SEATBELT_STATUS"]["SEATBELT_DRIVER_UNLATCHED"])

    ret.brakePressed = bool(cp.vl["BRAKE_3"]["DRIVER_BRAKE_SWITCH"])
    ret.gasPressed = cp.vl["ACCEL_GAS"]["GAS_HUMAN"] > 0

    ret.espDisabled = bool(cp.vl["TRACTION_BUTTON"]["TRACTION_OFF"])

    ret.vEgoRaw = cp.vl["BRAKE_1"]["VEHICLE_SPEED"]
    ret.vEgo, ret.aEgo = self.update_speed_kf(ret.vEgoRaw)
    ret.standstill = not ret.vEgoRaw > 0.001
    self.parse_wheel_speeds(ret,
      cp.vl["WHEEL_SPEEDS_FRONT"]["WHEEL_SPEED_FL"],
      cp.vl["WHEEL_SPEEDS_REAR"]["WHEEL_SPEED_RR"],
      cp.vl["WHEEL_SPEEDS_REAR"]["WHEEL_SPEED_RL"],
      cp.vl["WHEEL_SPEEDS_FRONT"]["WHEEL_SPEED_FR"],
      unit=1,
    )

    ret.leftBlinker = cp.vl["STEERING_LEVERS"]["TURN_SIGNALS"] == 1
    ret.rightBlinker = cp.vl["STEERING_LEVERS"]["TURN_SIGNALS"] == 2
    ret.steeringAngleDeg = cp.vl["STEERING"]["STEER_ANGLE"]
    ret.gearShifter = self.parse_gear_shifter(self.shifter_values.get(cp.vl["GEAR"]["PRNDL"], None))

    ret.cruiseState.speed = cp.vl["ACC_HUD"]["ACC_SET_SPEED_KMH"] * CV.KPH_TO_MS
    ret.cruiseState.available = bool(cp.vl["ACC_CONTROL"]["ACC_MAIN_ON"])
    ret.cruiseState.enabled = bool(cp.vl["ACC_CONTROL"]["ACC_ACTIVE"])

    ret.steeringTorque = cp.vl["EPS_STATUS"]["TORQUE_DRIVER"]
    ret.steeringTorqueEps = cp.vl["EPS_STATUS"]["TORQUE_MOTOR"]
    ret.steeringPressed = abs(ret.steeringTorque) > STEER_THRESHOLD
    ret.steerFaultPermanent = bool(cp.vl["EPS_STATUS"]["LKAS_FAULT"])

    if self.CP.flags & ChryslerFlags.HAS_BSM:
      ret.leftBlindspot = bool(cp.vl["BSM_LEFT"]["LEFT_DETECTED"])
      ret.rightBlindspot = bool(cp.vl["BSM_RIGHT"]["RIGHT_DETECTED"])

    self.lkas_car_model = cp_cam.vl["DAS_6"]["CAR_MODEL"]

    return ret

  @staticmethod
  def get_can_parsers(CP):
    # cliftdev/ram-hd: the HD's Center_Stack_2 (dash LKA switch) comes at 1 Hz plus on every change. A learned rate
    # from an early burst of presses would time out at the idle rate, so it never counts toward canValid (NaN).
    pt_messages = [("Center_Stack_2", float('nan'))] if CP.carFingerprint in RAM_HD else []
    return {
      Bus.pt: CANParser(DBC[CP.carFingerprint][Bus.pt], pt_messages, 0),
      Bus.cam: CANParser(DBC[CP.carFingerprint][Bus.pt], [], 2),
    }
