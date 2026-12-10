"""Ram HD: a DM escalation withdraws AOL steering; it returns only through a driver re-arm.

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

  def receive(tick, *, lkas=None):
    now = BASE + tick * 10_000_000
    frames = []
    for name in ('pandaStates', 'aolSafetyWire', 'deviceState', 'carControl'):
      message = messaging.new_message(name, len(sd.sm[name]) if name in ('pandaStates', 'aolSafetyWire') else None,
                                      valid=sd.sm.valid[name], logMonoTime=int(sd.sm.logMonoTime[name]))
      setattr(message, name, sd.sm[name])
      frames.append(messaging.log_from_bytes(message.to_bytes()))
    frames.extend(sd.pm.messages[name] for name in ('aolAxisState', 'onroadEvents'))
    card.sm.update_msgs(now / 1e9, frames)
    physical = car_state()
    physical.cruiseState.available = True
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
    axis, _, command = raw_drive(tick, native_request_long=False, **kwargs)
    return axis.lateralActive and command.latActive

  for tick in (0, 1):
    assert drive(tick)
    assert receive(tick)
  return sd, card, dm, drive, receive


@pytest.mark.parametrize('escalation', ['level_three', 'lockout', 'always_on_lockout'])
def test_hd_dm_escalation_withdraws_steering_until_a_fresh_lkas_press(escalation):
  with ExitStack() as cleanup:
    sd, card, dm, drive, receive = chrysler_callers(cleanup, CAR.RAM_HD_5TH_GEN)
    assert dm_withdraws_lateral(sd.CP)
    dm.update(level='three' if escalation == 'level_three' else 'none',
              lockout=escalation == 'lockout', always=escalation == 'always_on_lockout')
    assert not drive(2), 'HD steering must drop on the first escalated frame'
    expected = EventName.driverDistracted3 if escalation == 'level_three' else EventName.tooDistracted
    assert expected in sd.events.names
    assert not receive(2), 'Card must disarm the AOL latch on the DM event'
    # A press during the escalation does nothing.
    assert not receive(3, lkas=False)
    assert not receive(4, lkas=True)
    assert not receive(5, lkas=False)
    assert not drive(5)
    # DM clears: steering stays off and the latch stays down until the driver re-arms.
    dm.update(level='none', lockout=False, always=False)
    for tick in range(6, 12):
      assert not drive(tick), tick
      assert not receive(tick), tick
    assert not sd.aol_dm_lateral_inhibit
    assert receive(12, lkas=True), 'a fresh LKA-switch press re-arms'
    assert receive(13, lkas=False)
    assert drive(14)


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
