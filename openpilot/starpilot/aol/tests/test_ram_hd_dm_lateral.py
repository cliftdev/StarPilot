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

  dm = {'level': 'none', 'lockout': False, 'always': False, 'dead': None}
  original = sd.update_events

  def dm_events(state):
    message = sd.sm['driverMonitoringState'].as_builder()
    message.alertLevel = dm['level']
    message.activePolicy = 'vision'
    message.lockout = dm['lockout']
    message.alwaysOnLockout = dm['always']
    sd.sm.data['driverMonitoringState'] = message.as_reader()
    if dm['dead']:
      getattr(sd.sm, dm['dead'])['driverMonitoringState'] = False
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

  def step(self, panda_steers=True, cruise=False, lost=False, **driver):
    """-> (steering, latch) after one 10 ms pass. panda_steers: what the panda reports, 10 times a second in the truck.
    lost: selfdrived never gets the message with this button press"""
    self.tick += 1
    state = car_state()
    state.cruiseState.enabled = cruise
    latch = self.receive(self.tick, state=state, **driver)
    if lost:
      state.buttonEvents = []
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
  red = EVENTS[EventName.driverDistracted3][ET.PERMANENT](cp_for(CAR.RAM_HD_5TH_GEN), None, None, False, 0, None)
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


@pytest.mark.parametrize('level, dead', [('three', 'alive'), ('three', 'valid'), ('two', 'alive')])  # no new message, or its inputs are too old
@pytest.mark.parametrize('candidate', [CAR.RAM_HD_5TH_GEN, CAR.RAM_1500_5TH_GEN])
def test_red_alarm_of_dead_driver_monitoring_ends_with_the_cruise(candidate, level, dead):
  """Its last message says "red" until the next start. On the HD the driver can end the alarm, once and for all. On other cars, and for the
  earlier warnings, it stays as upstream."""
  with ExitStack() as cleanup:
    d = Drive(cleanup, candidate)
    alert = EventName.driverDistracted3 if level == 'three' else EventName.driverDistracted2

    def on(ticks, cruise):
      return {alert in d.sd.events.names for _ in range(ticks) if d.step(cruise=cruise)}

    d.press_lkas()  # only the cruise is on
    d.dm.update(level=level, dead=dead)
    assert on(200, cruise=True) == {True}, 'the truck drives and nobody has reacted'
    assert not d.sd.aol_axis_decision.lateral_active, 'nothing steers without driver monitoring'
    assert on(10, cruise=False) == on(100, cruise=True) == {True}, 'the cruise is only off for a moment'
    d.run(20, cruise=False, brakePressed=True)
    stays = candidate != CAR.RAM_HD_5TH_GEN or level != 'three'
    assert on(50, cruise=False) == on(200, cruise=True) == {stays}, 'the driver has ended it, and sets the cruise again'
    d.dm.update(dead=None)
    d.run(5)  # its next message
    assert on(50, cruise=False) == {True}, 'driver monitoring is back'


def alarm_on(d, ticks, **driver):
  """Was the red alarm on in these passes?"""
  return {EventName.driverDistracted3 in d.sd.events.names for _ in range(ticks) if d.step(**driver)}


Button = car.CarState.ButtonEvent.Type
BUTTONS = {'LKA switch': Button.lkas, 'Cancel': Button.cancel, 'ACC on/off': Button.mainCruise}


def react(d, reaction, **driver):
  if reaction == 'brake':
    d.run(3, brakePressed=True, **driver)
  elif reaction == 'none, the truck stands':
    d.run(15, standstill=True, **driver)
  else:
    d.step(buttonEvents=[car.CarState.ButtonEvent(type=BUTTONS[reaction], pressed=True)], **driver)


LOST = {
  'driver monitoring dies': (dict(dead='alive'), {}),
  # driver monitoring lives, and ends its alarm as soon as nothing has driven for three of its frames
  'the steering box refuses': (dict(level='none'), dict(steerFaultTemporary=True, panda_steers=False)),
  'a fault that switches the steering off in the card': (dict(level='none'), dict(steerFaultPermanent=True, panda_steers=False)),
  'neutral': (dict(level='none'), dict(gearShifter='neutral', panda_steers=False)),
}


@pytest.mark.parametrize('reaction', ['brake', *BUTTONS, 'none, the truck stands'])
@pytest.mark.parametrize('lost', LOST)
def test_hd_red_alarm_waits_for_the_driver_when_the_steering_alone_is_lost_by_itself(lost, reaction):
  """Nothing drives any more, but he may not know it."""
  after, fault = LOST[lost]
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(135, brakePressed=True)  # a foot that has rested on the brake for long is no reaction
    d.dm.update(level='three')
    assert set(d.run(100, brakePressed=True)) == {STEERS}
    assert alarm_on(d, 12, brakePressed=True, **fault) == {True}
    d.dm.update(**after)
    assert alarm_on(d, 150, brakePressed=True, **fault) == alarm_on(d, 150, **fault) == {True}
    assert alarm_on(d, 10, standstill=True, **fault) == {True}, "the card's first message after a start says 0 mph"
    assert not d.sd.aol_axis_decision.lateral_active
    react(d, reaction, **fault)
    d.run(15, **fault)
    assert alarm_on(d, 100, **fault) == alarm_on(d, 100, cruise=True, **fault) == {False}, 'he has reacted, and sets the cruise later'
    if reaction == 'brake':
      assert not d.card.aol_card_intent.allowed_latch, 'the steering does not come back by itself either'


@pytest.mark.parametrize('reaction', ['brake', *BUTTONS])
def test_hd_red_alarm_waits_for_the_driver_when_the_cruise_alone_drops_out_by_itself(reaction):
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.press_lkas(cruise=True)  # the steering is paused
    d.run(120, cruise=True)
    d.dm.update(level='three')
    assert alarm_on(d, 100, cruise=True) == alarm_on(d, 12) == {True}
    d.dm.update(level='none')
    assert alarm_on(d, 300) == {True}
    react(d, reaction)
    d.run(15)
    assert alarm_on(d, 100) == {False}


@pytest.mark.parametrize('lost', [dict(gearShifter='neutral'), dict(doorOpen=True)], ids=['neutral', 'door'])
def test_hd_lka_switch_that_answers_a_waiting_red_alarm_does_not_switch_the_steering_on(lost):
  """The steering was lost by itself, and the card's latch with it. The press answers the alarm; the next one switches the steering on."""
  off = {'panda_steers': False}
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.dm.update(level='three')
    assert set(d.run(100)) == {STEERS}
    d.run(100, **off, **lost)
    d.dm.update(level='none')
    assert alarm_on(d, 50, **off) == {True} and not d.card.aol_card_intent.allowed_latch
    assert not any(latch for _, latch in d.press_lkas(**off) + d.run(50, **off)), 'it only answers the alarm'
    assert alarm_on(d, 50, **off) == {False}
    assert d.steers_after_lkas(), 'the next press'


def test_the_red_alarm_says_what_ends_it():
  from openpilot.selfdrive.selfdrived.events import ET, EVENTS
  for name, reason in ((EventName.driverDistracted3, 'Driver Distracted'), (EventName.driverUnresponsive3, 'Driver Unresponsive')):
    for candidate, text in ((CAR.RAM_HD_5TH_GEN, 'Press Brake or Cancel'), (CAR.RAM_1500_5TH_GEN, reason)):
      alert = EVENTS[name][ET.PERMANENT](cp_for(candidate), car_state(), None, False, 0, None)
      assert (alert.alert_text_1, alert.alert_text_2) == ('DISENGAGE IMMEDIATELY', text)


NO_ANSWER = {
  'SET': dict(button='setCruise'), 'SET-': dict(button='decelCruise'), 'SET+': dict(button='accelCruise'), 'RES': dict(button='resumeCruise'),
  'distance': dict(button='gapAdjustCruise'), 'gas': dict(gasPressed=True), 'hands': dict(steeringPressed=True),
}


@pytest.mark.parametrize('does', NO_ANSWER)
def test_hd_red_alarm_goes_on_when_he_does_something_that_is_no_reaction(does):
  driver = dict(NO_ANSWER[does])
  button = driver.pop('button', None)
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    fault = dict(steerFaultTemporary=True, panda_steers=False)
    d.dm.update(level='three')
    d.run(20)
    d.run(12, **fault)
    d.dm.update(level='none')
    for pressed in (True, False):
      events = [car.CarState.ButtonEvent(type=button, pressed=pressed)] if button else []
      d.step(buttonEvents=events, **driver, **fault)
      d.run(15, **driver, **fault)
    assert alarm_on(d, 100, **fault) == {True}


@pytest.mark.parametrize('reaction', BUTTONS)
@pytest.mark.parametrize('cruise', [False, True])
def test_hd_reaction_counts_when_the_message_with_the_press_is_lost(cruise, reaction):
  """selfdrived never gets it, the card has seen it. The message when he lets go of the button is enough."""
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5, cruise=cruise)
    d.dm.update(level='three')
    assert alarm_on(d, 100, cruise=cruise) == {True}
    react(d, reaction, cruise=cruise, lost=True)
    assert alarm_on(d, 12) == {True}
    d.dm.update(level='none')
    assert alarm_on(d, 50) == {True}
    d.step(buttonEvents=[car.CarState.ButtonEvent(type=BUTTONS[reaction], pressed=False)])
    d.run(15)
    assert alarm_on(d, 100) == {False}


@pytest.mark.parametrize('button', BUTTONS)
@pytest.mark.parametrize('together', [False, True])
def test_hd_reaction_counts_in_the_last_message_and_in_one_that_came_together_with_it(together, button):
  from types import SimpleNamespace
  from openpilot.starpilot.aol.dm import RedAlarm
  sd = SimpleNamespace(sm=mock.Mock(), aol_last_intent=SimpleNamespace(allowedLatch=True, pauseLateral=False), car_state_samples=())
  alarm, press, CS = RedAlarm(), car_state(), car_state()
  assert all(alarm.update(sd, CS, True) for _ in range(50))
  assert all(alarm.update(sd, CS, False) for _ in range(50))
  press.buttonEvents = [car.CarState.ButtonEvent(type=BUTTONS[button], pressed=True)]
  if together:
    sd.car_state_samples = ((press, True), (CS, True))
  assert alarm.update(sd, CS if together else press, False)
  sd.car_state_samples = ()
  assert [alarm.update(sd, CS, False) for _ in range(15)] == [True] * 12 + [False] * 3


def test_hd_red_alarm_goes_on_while_the_cruise_drives_whatever_he_does():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5, cruise=True)
    d.dm.update(level='three')
    assert alarm_on(d, 100, cruise=True) == {True}
    d.dm.update(dead='alive')
    react(d, 'LKA switch', cruise=True)
    assert alarm_on(d, 100, cruise=True) == alarm_on(d, 50, cruise=True, standstill=True) == alarm_on(d, 50, cruise=True) == {True}
    d.run(15)
    assert alarm_on(d, 100) == {False}


def test_hd_the_brake_ends_the_red_alarm_also_when_the_last_word_about_the_cruise_was_on():
  """The camera is gone, or only its message about the cruise, and driver monitoring can't use the car state any more."""
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5, cruise=True)
    d.dm.update(level='three')
    assert alarm_on(d, 100, cruise=True) == {True}
    d.dm.update(dead='valid')
    assert alarm_on(d, 200, cruise=True) == {True}, 'nobody has reacted'
    d.run(18, cruise=True, brakePressed=True)
    assert alarm_on(d, 100, cruise=True) == {False}


def test_hd_steering_does_not_come_back_by_itself_when_he_brakes_just_as_driver_monitoring_stops():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.dm.update(level='three')
    assert set(d.run(100)) == {STEERS}
    d.dm.update(dead='alive')
    d.run(20, brakePressed=True)
    d.dm.update(level='none', dead=None)  # its next message
    assert not any(steers or latch for steers, latch in d.run(100))


def test_hd_red_alarm_goes_on_when_the_cruise_and_the_steering_are_lost_together():
  """That can be his Cancel, but also a fault. The card has seen no press."""
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5, cruise=True)
    d.dm.update(level='three')
    assert alarm_on(d, 50, cruise=True) == {True}
    d.card.aol_card_intent.allowed_latch = False
    assert alarm_on(d, 12) == {True}
    d.dm.update(level='none')
    assert alarm_on(d, 200) == {True}
    react(d, 'brake')
    d.run(15)
    assert alarm_on(d, 100) == {False}


@pytest.mark.parametrize('passes', [0, 1, 2, 5, 12])
def test_hd_red_alarm_does_not_wait_when_the_driver_switched_the_steering_off_just_before(passes):
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.run(5)
    d.step(lkas=True)
    d.run(passes)
    d.dm.update(level='three')
    assert alarm_on(d, 12 - passes // 2) == {True}
    d.dm.update(level='none')
    d.step()
    assert alarm_on(d, 100) == {False}


def test_hd_red_alarm_of_the_always_on_monitor_ends_with_it_when_nothing_was_switched_on():
  with ExitStack() as cleanup:
    d = Drive(cleanup)
    d.dm.update(level='three')
    assert alarm_on(d, 50) == {True}
    d.run(3, brakePressed=True)  # his reaction to an alarm with the steering on switches it off
    d.dm.update(level='none')
    d.run(120)
    d.dm.update(level='three')
    assert alarm_on(d, 200) == {True}
    d.dm.update(level='none')
    d.step()
    assert alarm_on(d, 100) == {False}
    # and if driver monitoring dies then, he can end it
    d.dm.update(level='three')
    d.run(100)
    d.dm.update(dead='alive')
    assert alarm_on(d, 200) == {True}
    d.run(18, brakePressed=True)
    assert alarm_on(d, 100) == {False}


def test_hd_refused_engagement_does_not_cover_a_red_alarm_that_waits_for_the_driver():
  with ExitStack() as cleanup:
    from openpilot.selfdrive.selfdrived.events import Priority
    d = Drive(cleanup)
    fault = dict(steerFaultTemporary=True, panda_steers=False)
    d.dm.update(level='three', lockout=True)
    d.run(50)
    d.run(12, **fault)
    d.dm.update(level='none')
    d.run(450, **fault)  # "TAKE CONTROL IMMEDIATELY" is over
    shown = {str(d.sd.pm.messages['selfdriveState'].selfdriveState.alertType) for _ in range(100) if d.step(cruise=True, **fault)}
    assert EventName.tooDistracted in d.sd.events.names
    assert shown == {'driverDistracted3/permanent'}
    # once he has ended the alarm, it's as loud as ever
    d.run(18, brakePressed=True, **fault)
    d.run(300)
    d.step(cruise=True)
    assert d.sd.AM.alerts['tooDistracted/noEntry'].alert.priority == Priority.HIGH


@pytest.mark.parametrize('gone', ['the card', 'the CAN bus', "the panda's process"])
def test_hd_red_alarm_ends_by_itself_only_without_news_from_the_truck(gone):
  """Then nobody sees the driver react, and the card isn't started again before the next drive: the alarm went on until the truck was off."""
  from types import SimpleNamespace
  from openpilot.starpilot.aol.dm import RedAlarm
  alarm, CS = RedAlarm(), car_state()
  CS.cruiseState.available = CS.cruiseState.enabled = True
  news = ((CS, True),)
  sd = SimpleNamespace(sm=mock.Mock(), aol_last_intent=SimpleNamespace(allowedLatch=True, pauseLateral=False), car_state_samples=news)

  def on(frames, news_comes=True):
    sd.car_state_samples = () if gone == 'the card' and not news_comes else news
    CS.canTimeout = gone == 'the CAN bus' and not news_comes
    out = []
    for _ in range(frames):
      CS.canErrorCounter += gone == "the panda's process" and not news_comes
      out.append(alarm.update(sd, CS, True))
    return out
  assert all(on(6000)), 'the truck drives and nobody reacts'
  sd.sm.all_valid.return_value = False  # driver monitoring needs the car state too
  assert all(on(1400, False) + on(1) + on(1500, False)), 'back in time'
  assert not any(on(3000, False))
  sd.sm.all_valid.return_value = True
  assert all(on(500)), 'everything is back, and driver monitoring still says red'


def test_hd_red_alarm_without_always_on_lateral():
  from types import SimpleNamespace
  from openpilot.starpilot.aol.dm import RedAlarm
  sd = SimpleNamespace(sm=mock.Mock(), aol_last_intent=None)
  driving, off, brake = car_state(), car_state(), car_state(brake=True)
  driving.cruiseState.enabled = driving.cruiseState.available = off.cruiseState.available = brake.cruiseState.available = True
  alarm = RedAlarm()
  assert all(alarm.update(sd, driving, True) for _ in range(50))
  sd.sm.all_alive.return_value = False
  assert all(alarm.update(sd, state, True) for state in [driving] * 50 + [off] * 50)
  assert [alarm.update(sd, brake, True) for _ in range(16)] == [True] * 13 + [False] * 3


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
