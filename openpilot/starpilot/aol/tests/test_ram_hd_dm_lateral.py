"""Ram HD: a DM lockout withdraws AOL steering, and so does the driver taking over at level three; until then the
level-three alarm and the steering stay on (test_ram_hd_level_three_loop.py). It returns only through a driver re-arm.

Actual SelfdriveD, Controls and Card owners; synthetic transport and explicit clocks.
The Ram 1500 runs through the same callers to show other Chryslers keep upstream AOL behaviour.
"""

from contextlib import ExitStack
import os
from unittest import mock

import pytest

from opendbc.car.car_helpers import interfaces
from opendbc.car.chrysler.values import CAR
from opendbc.car.structs import car
from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.car import card as card_module
from openpilot.selfdrive.selfdrived.events import EventName
from openpilot.starpilot.aol.tests.stock_lateral_test_helpers import authority_case
from openpilot.starpilot.aol.tests.test_chrysler import cp_for
from openpilot.starpilot.aol.tests.test_ioniq_availability import car_state
from openpilot.starpilot.aol.vehicle import dm_withdraws_lateral, intent_disarming_fault

BASE = 10_000_000_000


def chrysler_callers(cleanup, candidate):
  cleanup.enter_context(OpenpilotPrefix())
  cleanup.enter_context(mock.patch.dict(os.environ, {'SIMULATION': '0', 'AOL_REPLAY_RUNTIME': '1'}))
  Params().put_bool('AlwaysOnLateral', True, block=True)
  cp = cp_for(candidate)
  case = authority_case()
  cleanup.callback(case.doCleanups)
  sd, _, raw_drive = case._authority_callers(False, cp=cp, genuine_events=True)
  interface = interfaces[str(cp.carFingerprint)]
  parsed_cp = cp.as_reader().as_builder()
  card = card_module.Car(CI=interface(parsed_cp), RI=interface.RadarInterface(parsed_cp))
  assert card.CP.to_dict() == sd.CP.to_dict()
  card.slc_producer_session = 'authority-card'
  physical = car_state()
  physical.cruiseState.available = True
  card.aol_card_intent.update(physical, now_ns=BASE - 10_000_000)
  assert card.aol_card_intent.allowed_latch, 'MAIN-following AOL did not arm'

  dm = {'level': 'none', 'lockout': False, 'always': False}
  original = sd.update_events

  def dm_events(state):
    message = sd.sm['driverMonitoringState'].as_builder()
    message.alertLevel = dm['level']
    message.activePolicy = 'vision'
    message.lockout = dm['lockout']
    message.alwaysOnLockout = dm['always']
    sd.sm.data['driverMonitoringState'] = message.as_reader()
    return original(state)

  cleanup.enter_context(mock.patch.object(sd, 'update_events', side_effect=dm_events))

  # As on the comma: a message reaches the card once. selfdrived sends onroadEvents once a second, or when they change.
  outbox, send = {}, sd.pm.send

  def tracked_send(service, message):
    send(service, message)
    outbox[service] = sd.pm.messages[service]

  sd.pm.send = tracked_send

  def receive(tick, *, lkas=None, state=None, **driver):
    now = BASE + tick * 10_000_000
    frames = []
    for name in ('pandaStates', 'aolSafetyWire', 'deviceState', 'carControl'):
      message = messaging.new_message(name, len(sd.sm[name]) if name in ('pandaStates', 'aolSafetyWire') else None,
                                      valid=sd.sm.valid[name], logMonoTime=int(sd.sm.logMonoTime[name]))
      setattr(message, name, sd.sm[name])
      frames.append(messaging.log_from_bytes(message.to_bytes()))
    frames.extend(outbox.pop(name) for name in ('aolAxisState', 'onroadEvents') if name in outbox)
    card.sm.update_msgs(now / 1e9, frames)
    physical = car_state() if state is None else state
    physical.cruiseState.available = True
    for name, value in driver.items():
      setattr(physical, name, value)
    if lkas is not None:
      physical.buttonEvents = [car.CarState.ButtonEvent(type=car.CarState.ButtonEvent.Type.lkas, pressed=lkas)]
    with (
      mock.patch.object(card_module.messaging, 'drain_sock_raw', return_value=[b'fixture']),
      mock.patch.object(card_module, 'can_capnp_to_list', return_value=[]),
      mock.patch.object(card_module.time, 'monotonic_ns', return_value=now),
      mock.patch.object(card_module, 'REPLAY', False),
      mock.patch.object(card.sm, 'update'),
      mock.patch.object(card.CI, 'update', return_value=physical),
    ):
      actual, _ = card.state_update()
    assert actual is physical
    return card.aol_card_intent.allowed_latch

  def drive(tick, **kwargs):
    kwargs.setdefault('latched', card.aol_card_intent.allowed_latch)
    kwargs.setdefault('pause', card.aol_card_intent.pause_lateral)
    axis, _, command = raw_drive(tick, native_request_long=False, **kwargs)
    return axis.lateralActive and command.latActive

  for tick in (0, 1):
    assert drive(tick)
    assert receive(tick)
  return sd, card, dm, drive, receive


class Drive:
  """The card and selfdrived see the same truck, 100 times a second."""
  def __init__(self, cleanup, candidate=CAR.RAM_HD_5TH_GEN):
    self.sd, self.card, self.dm, self.drive, self.receive = chrysler_callers(cleanup, candidate)
    self.tick = 1

  def step(self, panda_steers=True, **driver):
    """-> (steering, latch) after one 10 ms pass. panda_steers: what the panda reports, 10 times a second in the truck"""
    self.tick += 1
    state = car_state()
    latch = self.receive(self.tick, state=state, **driver)
    return bool(self.drive(self.tick, observed_state=state, steering=state.steeringPressed, gas=state.gasPressed,
                           native_request_lat=panda_steers, allowed=panda_steers)), latch

  def run(self, ticks, **driver):
    return [self.step(**driver) for _ in range(ticks)]

  def press_lkas(self, **driver):
    return [self.step(lkas=True, **driver), *self.run(19, **driver), self.step(lkas=False, **driver)]

  def steers_after_lkas(self):
    """The driver switches the steering on again; the panda reports it 30 ms later."""
    self.step(lkas=True, panda_steers=False)
    self.run(3, panda_steers=False)
    self.run(16)
    self.step(lkas=False)
    return self.run(5)[-1] == STEERS


STEERS, OFF = (True, True), (False, False)


@pytest.mark.parametrize('takeover', ['brake', 'lkas'])
def test_hd_level_three_steers_until_the_driver_takes_over(takeover):
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.dm.update(level='three')
    # Nobody reacts: a foot that was already on the gas and hands on the wheel (3 s of real steering) change nothing.
    for driver in ({}, {'gasPressed': True}, {'gasPressed': True, 'steeringPressed': True}):
      assert set(d.run(300, **driver)) == {STEERS}, driver
      assert EventName.driverDistracted3 in d.sd.events.names
    assert not d.sd.aol_dm_lateral_inhibit and not d.sd.enabled
    if takeover == 'brake':
      d.run(3, brakePressed=True)
      assert d.run(3)[-1] == OFF, 'a 30 ms press on the brake ends the steering within 60 ms'
    else:
      assert not any(steers for steers, _ in d.press_lkas(panda_steers=False)[1:]), 'the LKA switch ends the steering'
      assert set(d.run(150, panda_steers=False)[100:]) == {OFF}, 'and drops the latch with the next onroadEvents'
    # Nobody steers now. Until driver monitoring clears, the switch does nothing.
    off = {'panda_steers': False}
    assert not any(steers for steers, _ in d.press_lkas(**off) + d.run(150, **off))
    d.dm.update(level='none')
    assert not any(steers for steers, _ in d.run(150, **off))
    assert not d.sd.aol_dm_lateral_inhibit
    assert d.steers_after_lkas(), 'a fresh LKA-switch press re-arms'


@pytest.mark.parametrize('then', ['pressed again', 'the truck stands'])
def test_hd_brake_held_since_long_before_the_alarm_is_not_a_response_while_it_rolls(then):
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(130, brakePressed=True)
    d.dm.update(level='three')
    assert set(d.run(150, brakePressed=True)) == {STEERS}
    if then == 'pressed again':
      d.run(2)
      d.run(3, brakePressed=True)
      assert d.run(3)[-1] == OFF
    else:
      assert d.run(6, brakePressed=True, standstill=True)[-1] == OFF


def test_hd_brake_pressed_in_the_second_before_the_alarm_answers_it():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    assert set(d.run(60, brakePressed=True)) == {STEERS}, 'the brake alone never ends always-on steering'
    d.dm.update(level='three')
    assert d.run(6, brakePressed=True)[-1] == OFF


@pytest.mark.parametrize('panda_first', [False, True])
def test_hd_steering_comes_back_after_the_lka_switch_answered_the_alarm(panda_first):
  """If the panda stops steering in the very tick of the press, the card keeps its latch and is only paused, and with ACC off driver
  monitoring clears at once. The next press must bring the steering back. (It stayed off, whatever the driver pressed.)"""
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.dm.update(level='three')
    d.run(100)
    d.step(lkas=True, panda_steers=not panda_first)
    d.dm.update(level='none')
    off = [*d.run(20, panda_steers=False), d.step(lkas=False, panda_steers=False), *d.run(120, panda_steers=False)]
    assert set(off) == {(False, panda_first)}, 'steering is off, and the latch only stays if the panda was first'
    assert d.steers_after_lkas()


def test_hd_a_refused_engagement_never_covers_the_red_alarm():
  """ACC SET during a lockout shows how long it lasts, for 3 s and with its own sound."""
  from types import SimpleNamespace
  from openpilot.selfdrive.selfdrived.events import ET, EVENTS
  red = EVENTS[EventName.driverDistracted3][ET.PERMANENT]
  for level, covers in (('three', False), ('none', True)):
    dm = log.DriverMonitoringState.new_message(alertLevel=level, lockout=True, lockoutMinutesRemaining=1)
    refused = EVENTS[EventName.tooDistracted][ET.NO_ENTRY](None, None, {'driverMonitoringState': dm}, False, 0, SimpleNamespace())
    assert (refused.priority >= red.priority) == covers, level


def test_hd_steering_paused_before_the_alarm_cannot_start_during_it():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.press_lkas()
    assert set(d.run(5)) == {(False, True)}, 'paused, still armed'
    d.dm.update(level='three')
    d.step()
    assert not any(steers for steers, _ in d.press_lkas() + d.run(120) + d.press_lkas() + d.run(120))
    assert not d.card.aol_card_intent.allowed_latch


def test_hd_steering_returns_after_a_short_steering_box_fault_during_the_alarm():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.dm.update(level='three')
    d.run(100)
    assert not any(steers for steers, _ in d.run(30, steerFaultTemporary=True, panda_steers=False)[2:])
    for _ in range(30):  # the panda steers again only when openpilot asks for it
      result = d.step(panda_steers=bool(d.sd.pm.messages['aolAxisState'].aolAxisState.desiredLateral))
    assert result == STEERS


def test_hd_always_on_monitor_keeps_steering_through_the_orange_alert():
  # alwaysOnLockout is set from the orange alert on, with the optional always-on driver monitor.
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.dm.update(level='two', always=True)
    assert set(d.run(150)) == {STEERS}
    assert EventName.tooDistracted not in d.sd.events.names
    d.dm.update(level='three', always=True)
    assert set(d.run(150)) == {STEERS}, 'the red alarm comes, with the steering still on'
    # Nothing steers: it refuses a new engagement, as upstream.
    d.dm.update(level='none', always=False)
    d.press_lkas()
    d.run(150)
    d.dm.update(level='two', always=True)
    d.run(5)
    assert EventName.tooDistracted in d.sd.events.names
    assert not any(steers for steers, _ in d.press_lkas() + d.run(120))


def test_hd_dm_lockout_withdraws_steering_until_a_fresh_lkas_press():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    assert dm_withdraws_lateral(d.sd.CP)
    d.dm.update(lockout=True)
    assert not d.step()[0], 'HD steering must drop on the first escalated frame'
    assert EventName.tooDistracted in d.sd.events.names
    assert d.run(2)[-1] == OFF, 'Card must disarm the AOL latch on the DM event'
    # A press during the lockout does nothing.
    assert not any(steers for steers, _ in d.press_lkas() + d.run(150))
    # DM clears: steering stays off and the latch stays down until the driver re-arms.
    d.dm.update(lockout=False)
    assert set(d.run(150)) == {OFF}
    assert not d.sd.aol_dm_lateral_inhibit
    d.press_lkas()
    assert d.run(5)[-1] == STEERS, 'a fresh LKA-switch press re-arms'


def test_hd_stale_armed_intent_cannot_steer_after_dm_clears():
  # Even if an armed intent outlived the escalation, SelfdriveD holds HD steering off until it sees the latch drop.
  with ExitStack() as cleanup:
    sd, _, dm, drive, _ = chrysler_callers(cleanup, CAR.RAM_HD_5TH_GEN)
    dm.update(level='none', lockout=True)
    assert not drive(2, latched=True)
    assert sd.aol_dm_lateral_inhibit
    dm.update(level='none', lockout=False)
    for tick in range(3, 8):
      assert not drive(tick, latched=True), tick
    assert not drive(8, latched=False)
    assert not sd.aol_dm_lateral_inhibit
    assert drive(9, latched=True)


@pytest.mark.parametrize('escalation', ['level_three', 'lockout'])
def test_ram_1500_keeps_upstream_aol_retention(escalation):
  with ExitStack() as cleanup:
    sd, card, dm, drive, receive = chrysler_callers(cleanup, CAR.RAM_1500_5TH_GEN)
    assert not dm_withdraws_lateral(sd.CP)
    dm.update(level='three' if escalation == 'level_three' else 'none', lockout=escalation == 'lockout')
    for tick in (2, 3):
      assert drive(tick), tick
      assert receive(tick), tick
    assert not sd.aol_dm_lateral_inhibit and not sd.enabled


def test_only_marked_hd_disarms_on_dm_events():
  events = log.OnroadEvent.new_message
  for name in ('tooDistracted', 'driverDistracted3', 'driverUnresponsive3'):
    for candidate, enabled, expected in ((CAR.RAM_HD_5TH_GEN, True, True), (CAR.RAM_HD_5TH_GEN, False, False),
                                         (CAR.RAM_1500_5TH_GEN, True, False), (CAR.CHRYSLER_PACIFICA_2018, True, False)):
      cp = cp_for(candidate, enabled=enabled)
      assert dm_withdraws_lateral(cp) == expected, (candidate, enabled)
      faulted = intent_disarming_fault(cp, [events(name=name, noEntry=True)], car_state())
      assert faulted == expected, (name, candidate, enabled)
  # Lower DM levels never disarm.
  for name in ('driverDistracted1', 'driverDistracted2', 'driverUnresponsive1', 'driverUnresponsive2'):
    assert not intent_disarming_fault(cp_for(CAR.RAM_HD_5TH_GEN), [events(name=name)], car_state())
