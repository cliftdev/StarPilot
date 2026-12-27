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
