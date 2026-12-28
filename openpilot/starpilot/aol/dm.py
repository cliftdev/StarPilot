def armed_lateral_current(cp, cs, intent, native, *, source_ns, now_ns, axis_session_id, returning=False) -> bool:
  """Retain only a current deliberately armed native-permitted lateral owner. returning: the panda need not permit
  steering at this instant, so steering that dropped out for a moment can come back."""
  from opendbc.car.structs import car
  from openpilot.starpilot.aol.vehicle import policy_for
  from openpilot.starpilot.aol.runtime import AXIS_MAX_AGE_NS, SAFETY_MAX_AGE_NS, native_inventory_matches_cp
  try:
    return bool(policy_for(cp).intent_supported and
      cs.canValid and not cs.canTimeout and not cs.accFaulted and not cs.doorOpen and
      not cs.steerFaultTemporary and not cs.steerFaultPermanent and cs.cruiseState.available and
      (cs.gearShifter in (car.CarState.GearShifter.drive, car.CarState.GearShifter.low,
                         car.CarState.GearShifter.sport, car.CarState.GearShifter.brake) or
       cp.carFingerprint == 'SUBARU_LEGACY_2025' and cs.gearShifter == car.CarState.GearShifter.manumatic) and
      intent is not None and intent.settingsQualified and intent.allowedLatch and intent.lateralArmed and
      intent.producerSessionId and intent.carStateLogMonoTime == source_ns and
      0 < source_ns <= intent.observedMonoTime <= now_ns <= intent.validUntilMonoTime and
      now_ns - source_ns <= AXIS_MAX_AGE_NS and
      intent.validUntilMonoTime - intent.observedMonoTime <= SAFETY_MAX_AGE_NS and
      native is not None and native.compatible and int(native.protocolVersion) == 1 and
      axis_session_id and native.axisSessionId == axis_session_id and
      (returning or native.requestedLateral and native.lateralAllowed) and native.pandaInventory and
      native_inventory_matches_cp(native, cp) and
      0 < native.observedMonoTime <= now_ns <= native.validUntilMonoTime and
      native.validUntilMonoTime - native.observedMonoTime <= SAFETY_MAX_AGE_NS)
  except (AttributeError, KeyError, IndexError, TypeError, ValueError):
    return False


def always_on_lockout(self) -> bool:
  """alwaysOnLockout, which the optional always-on driver monitor sets at the orange alert to refuse a new engagement.

  The Ram HD's rule reads a lockout as "switch the steering off", so there it counts only while nothing steers.
  Otherwise the orange alert ended the steering and the red alarm never came."""
  from openpilot.starpilot.aol.vehicle import dm_withdraws_lateral
  if not self.sm['driverMonitoringState'].alwaysOnLockout:
    return False
  steers = self.enabled or getattr(getattr(self, 'aol_axis_decision', None), 'lateral_active', False)
  return not (steers and dm_withdraws_lateral(self.CP))


class RedAlarm:
  """Ram HD, in selfdrived: once the red alarm is on, only the driver ends it, or the truck when it stands. While the cruise drives, it goes on.

  Driver monitoring itself ends it as soon as nothing drives any more, also when the steering was lost by itself. And if driver monitoring,
  its camera or a model it needs dies, its last message says "red" until the next start, and upstream sounds the alarm until then.

  Only when there is no news from the truck any more does it end by itself: nobody could see the driver react, and a dead card or a
  panda process that hangs isn't started again before the next drive."""
  OFF = 15  # frames at 100 Hz: the cruise off or the truck standing for a moment is no reason to end it (the card's first message says 0 mph)
  BLIND = 1500  # frames: 15 s when the CAN bus is silent, 30 s without the card or the panda's process (every frame then waits 20 ms)

  def __init__(self):
    from openpilot.starpilot.car.chrysler.aol import DmTakeover
    self.brake = DmTakeover()  # which press on the brake counts: the same as in the card, which switches the steering off with it
    self.frames = self.OFF  # since there was a reason for the alarm
    self.red = False  # driver monitoring's last word
    self.reacted = self.switched_on = False  # during this alarm: the driver; the cruise or the always-on steering
    self.blind = self.can_errors = 0  # frames since the last news from the truck; the card's count of passes without a CAN message

  def update(self, sd, CS, red: bool) -> bool:
    from opendbc.car.structs import car
    from openpilot.starpilot.car.chrysler.stock_acc import acc_drives
    Button = car.CarState.ButtonEvent.Type
    dm, intent = ['driverMonitoringState'], sd.aol_last_intent
    lives = sd.sm.all_alive(dm) and sd.sm.all_valid(dm)
    says_red = red and (lives or not self.red)  # its first red word counts even if it comes late
    self.red = red

    self.brake.alarm = self.frames < self.OFF
    if not self.brake.alarm:
      self.reacted = self.switched_on = False
    self.switched_on |= CS.cruiseState.enabled or intent is not None and intent.allowedLatch and not intent.pauseLateral
    # Letting go of the button counts too, in case the message with the press was lost. That the steering or the cruise is off says nothing
    # about him: the card switches the steering off by itself, too, e.g. after a fault or in neutral.
    self.brake.observe(CS, False)
    states = (CS, *(state for state, _ in getattr(sd, 'car_state_samples', ())))
    self.reacted |= self.brake.brakes() or any(be.type in (Button.cancel, Button.mainCruise, Button.lkas) for state in states for be in state.buttonEvents)

    # (when the panda's process hangs, the card goes on publishing its last values as if they were new; only this count goes up)
    news = getattr(sd, 'car_state_samples', True) and not CS.canTimeout and CS.canErrorCounter == self.can_errors
    self.blind, self.can_errors = 0 if news else self.blind + 1, CS.canErrorCounter
    over = self.reacted or CS.standstill or lives and not self.switched_on
    if self.blind > self.BLIND:
      self.frames = self.OFF
    elif says_red:
      self.frames = 0
    elif self.frames < self.OFF:
      if acc_drives(CS) or not over:
        self.frames = 1
      else:  # (if driver monitoring has ended the alarm itself, it's over at once)
        self.frames = self.OFF if lives and self.frames == 0 else self.frames + 1
    return self.frames < self.OFF


def plain_openpilot(self) -> bool:
  """Ram HD with Always On Lateral switched off: like plain openpilot, it stays engaged and steering with the red alarm
  on until the driver disengages. (The LKA switch's pause keeps this runtime going with the setting off.)"""
  from openpilot.starpilot.aol.vehicle import dm_withdraws_lateral
  settings = getattr(self, 'aol_settings', None)
  return bool(self.enabled and settings is not None and not settings.enabled and dm_withdraws_lateral(self.CP))


def lateral_event_context(self, CS, intent, native, now_ns, ordinary_lag):
  from openpilot.selfdrive.selfdrived.events import EventName
  from openpilot.cereal import log
  from openpilot.starpilot.aol.vehicle import dm_withdraws_lateral
  dm = self.sm['driverMonitoringState']
  needs_exception = bool(dm.alertLevel == log.DriverMonitoringState.AlertLevel.three or
    dm.lockout or always_on_lockout(self) or EventName.tooDistracted in self.events.names)
  # The stricter vehicles keep steering only while the level-three alarm sounds, never through a lockout alone.
  strict = needs_exception and dm_withdraws_lateral(self.CP)
  may_retain = dm.alertLevel == log.DriverMonitoringState.AlertLevel.three or not strict
  retained_dm_lateral = bool(needs_exception and self.sm.all_checks(['driverMonitoringState']) and
    (plain_openpilot(self) or may_retain and intent is not None and
     getattr(self, 'aol_dm_retained_owner', None) == (intent.producerSessionId, self.aol_session_id) and
     armed_lateral_current(self.CP, CS, intent, native, source_ns=self.aol_car_state_log_ns,
                           now_ns=now_ns, axis_session_id=self.aol_session_id, returning=strict)))
  lateral_events = [name for name in self.events.names if not (
    name == EventName.selfdrivedLagging and ordinary_lag or
    name == EventName.tooDistracted and retained_dm_lateral)]
  return retained_dm_lateral, lateral_events


def observe_owner(self, intent, previous_intent):
  from openpilot.cereal import log
  from openpilot.starpilot.aol.vehicle import dm_withdraws_lateral
  AlertLevel = log.DriverMonitoringState.AlertLevel
  strict = dm_withdraws_lateral(self.CP)
  if (intent is None or not intent.allowedLatch or previous_intent is None or
      intent.producerSessionId != previous_intent.producerSessionId or strict and intent.pauseLateral):
    self.aol_dm_retained_owner = None
  elif self.aol_axis_decision.lateral_active and previous_intent.allowedLatch:
    self.aol_dm_retained_owner = (intent.producerSessionId, self.aol_session_id)
  if (self.sm['driverMonitoringState'].alertLevel == AlertLevel.three or
      self.sm['driverMonitoringState'].lockout or always_on_lockout(self)):
    if plain_openpilot(self):
      self.aol_dm_lateral_inhibit = False
      return
    self.aol_availability_long_inhibit = True
    # Vehicles with the stricter rule keep the steering that was on (and with it the alarm) only until the driver takes
    # over: the card then drops the latch, the retained owner goes with it, and steering stays off after DM clears until
    # the driver re-arms it. Steering that was not on at the escalation cannot start.
    alarm_keeps_steering = (self.sm['driverMonitoringState'].alertLevel == AlertLevel.three and
                            self.aol_dm_retained_owner is not None)
    self.aol_dm_lateral_inhibit = strict and not alarm_keeps_steering
  elif intent is not None and (not intent.allowedLatch or intent.pauseLateral):
    # (paused: DM can clear before the card sees the alarm again, and the card then keeps its latch. Only the driver's next press
    # ends the pause, so that press must be able to bring the steering back.)
    self.aol_dm_lateral_inhibit = False


def dm_clear(self):
  from openpilot.cereal import log
  return (self.sm['driverMonitoringState'].alertLevel != log.DriverMonitoringState.AlertLevel.three and
          not self.sm['driverMonitoringState'].lockout and not always_on_lockout(self))
