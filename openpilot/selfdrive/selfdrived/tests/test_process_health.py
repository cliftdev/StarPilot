"""Optional projection cannot acquire driving health authority."""
import os
import signal
from contextlib import ExitStack
from unittest import mock

import pytest

from opendbc.car.car_helpers import interfaces
from opendbc.car.chrysler.values import CAR as CHRYSLER
from opendbc.car.hyundai.values import CAR as HYUNDAI

from openpilot.cereal import log, messaging
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.selfdrived import selfdrived as owner
from openpilot.selfdrive.selfdrived.events import ET, EventName, Events
from openpilot.selfdrive.selfdrived.selfdrived import SelfdriveD
from openpilot.selfdrive.selfdrived.state import StateMachine
from openpilot.starpilot.aol.tests import test_ioniq_availability as fixture
from openpilot.starpilot.aol.tests.test_long_only_input_wait import BASE, intent
from openpilot.starpilot.feature_runtime import limit_can_control_speed, slc_runtime_settings
from openpilot.starpilot.maps import shadow_lifecycle
from openpilot.system.manager.process import ensure_running
from openpilot.system.manager.process_config import managed_processes
from openpilot.system.manager.process_health import ANCILLARY_PROCESSES, driving_process_failures


def process_health(processes):
  message = messaging.new_message('managerState')
  message.managerState.processes = [{'name': name, 'running': running, 'shouldBeRunning': requested}
                                    for name, running, requested in processes]
  drive = SelfdriveD.__new__(SelfdriveD)
  class Sources:
    recv_frame = {'managerState': 1}

    def __getitem__(self, key):
      assert key == 'managerState'
      return message.managerState.as_reader()

  vars(drive)['sm'] = Sources()
  drive.not_running_prev = None
  drive.events = Events()
  return drive


SIDE_PROCESSES = {'galaxy', 'galaxy_phone', 'companion_uplink', 'navtilesd', 'usage_stats'}
OPTIONAL = {'starportd', 'galaxy_hotspot', 'jetlinkd', 'netwatchd', 'ui'} | SIDE_PROCESSES


@pytest.mark.parametrize('name', sorted(OPTIONAL))
@pytest.mark.parametrize('running,requested', [(False, False), (False, True), (True, True)])
def test_optional_lifecycle_does_not_block_engagement(name, running, requested):
  drive = process_health([(name, running, requested)])
  assert not drive.update_process_health()
  assert not drive.events.contains(ET.NO_ENTRY)
  drive.events.add(EventName.buttonEnable)
  state = StateMachine()
  state.update(drive.events)
  assert state.state == log.SelfdriveState.OpenpilotState.enabled
  # Manager still reports the real failed/requested service rather than hiding it.
  assert drive.sm['managerState'].processes[0].running == running
  assert drive.sm['managerState'].processes[0].shouldBeRunning == requested


@pytest.mark.parametrize('critical', ['controlsd', 'pandad', 'modeld', 'card', 'unknown_service'])
def test_projection_failure_does_not_hide_critical_process_failure(critical):
  drive = process_health([('starportd', False, True), (critical, False, True)])
  assert drive.update_process_health()
  assert drive.not_running_prev == {critical}
  assert drive.events.contains(ET.NO_ENTRY)
  assert drive.events.contains(ET.SOFT_DISABLE)
  drive.events.add(EventName.buttonEnable)
  state = StateMachine()
  state.update(drive.events)
  assert state.state == log.SelfdriveState.OpenpilotState.disabled


def test_optional_failure_does_not_soft_disable_existing_drive():
  drive = process_health([('starportd', False, True)])
  assert not drive.update_process_health()
  state = StateMachine()
  state.state = log.SelfdriveState.OpenpilotState.enabled
  state.update(drive.events)
  assert state.state == log.SelfdriveState.OpenpilotState.enabled


def test_every_other_process_still_switches_openpilot_off():
  # Taking a process off the driving check needs a reason: this list only changes together with process_health.py.
  assert ANCILLARY_PROCESSES == OPTIONAL - {'ui'}
  assert OPTIONAL <= set(managed_processes)
  for name in set(managed_processes) - OPTIONAL:
    drive = process_health([(name, False, True)])
    assert drive.update_process_health(), name
    assert drive.events.contains(ET.SOFT_DISABLE) and drive.events.contains(ET.NO_ENTRY), name


def test_all_side_processes_dead_at_once_keep_openpilot_on():
  drive = process_health([(name, False, True) for name in sorted(SIDE_PROCESSES)] + [('controlsd', True, True)])
  assert not drive.update_process_health()
  assert not len(drive.events)
  state = StateMachine()
  state.state = log.SelfdriveState.OpenpilotState.enabled
  state.update(drive.events)
  assert state.state == log.SelfdriveState.OpenpilotState.enabled


@pytest.mark.parametrize('critical', ['dmonitoringd', 'dmonitoringmodeld', 'soundd', 'camerad', 'controlsd', 'pandad'])
def test_dead_galaxy_does_not_hide_a_needed_process(critical):
  drive = process_health([('galaxy', False, True), (critical, False, True)])
  assert drive.update_process_health()
  assert drive.not_running_prev == {critical}
  assert drive.events.contains(ET.SOFT_DISABLE)


def test_missing_starport_service_does_not_block_engagement():
  drive = process_health([])
  assert not drive.update_process_health()
  drive.events.add(EventName.buttonEnable)
  state = StateMachine()
  state.update(drive.events)
  assert state.state == log.SelfdriveState.OpenpilotState.enabled


@pytest.mark.parametrize('critical', ['controlsd', 'selfdrived', 'pandad', 'modeld', 'card', 'camerad', 'soundd', 'unknown_service'])
def test_ui_restart_does_not_hide_driving_failure(critical):
  drive = process_health([('ui', False, True), (critical, False, True)])
  assert drive.update_process_health()
  assert drive.not_running_prev == {critical}
  assert drive.events.contains(ET.SOFT_DISABLE)


def test_ui_restart_preserves_enabled_state_without_warning():
  drive = process_health([('ui', False, True), ('controlsd', True, True), ('selfdrived', True, True)])
  assert not drive.update_process_health()
  state = StateMachine()
  state.state = log.SelfdriveState.OpenpilotState.enabled
  state.update(drive.events)
  assert state.state == log.SelfdriveState.OpenpilotState.enabled
  assert not drive.events.contains(ET.SOFT_DISABLE)
  assert not drive.events.contains(ET.IMMEDIATE_DISABLE)


def params_of(car, alpha_long):
  return interfaces[car].get_params(car, {bus: {} for bus in range(8)}, [], alpha_long=alpha_long, is_release=False, docs=False)


@pytest.fixture
def dead_in_the_gap(monkeypatch):
  """The manager's own class and loop step with a real child process, killed after the look at it and before the report."""
  monkeypatch.setattr(shadow_lifecycle, 'preflight', lambda: True)
  monkeypatch.setattr(shadow_lifecycle, 'enabled', lambda *_: True)
  process = shadow_lifecycle.MapdShadowProcess()
  monkeypatch.setattr(process, '_wanted', lambda *_: True)
  process.should_run, process.cmdline = process._wanted, ['/bin/sleep', '60']
  look = lambda: ensure_running([process], True, params=None, CP=None)
  look()
  pid = process.proc.pid
  look()
  assert process.proc.pid == pid and process.get_process_state_msg().running
  os.kill(pid, signal.SIGKILL)
  process.proc.join(5)
  yield process, look
  process.stop()


@pytest.mark.parametrize(('car', 'alpha_long', 'follows'), [
  (CHRYSLER.RAM_HD_5TH_GEN, False, False), (CHRYSLER.RAM_HD_5TH_GEN, True, False),  # RamPilot's gas and brake never follow a limit
  (CHRYSLER.RAM_1500_5TH_GEN, False, False), (HYUNDAI.HYUNDAI_IONIQ_5, False, False), (HYUNDAI.HYUNDAI_IONIQ_5, True, True)])
def test_a_map_program_dying_before_the_report_matters_only_where_the_speed_can_follow_it(dead_in_the_gap, car, alpha_long, follows):
  process, look = dead_in_the_gap
  CP = params_of(car, alpha_long)
  report = process.get_process_state_msg()
  assert (report.name, report.running, report.shouldBeRunning) == ('mapd_shadow', False, True)
  drive = process_health([(report.name, report.running, report.shouldBeRunning), ('controlsd', True, True)])
  drive.CP, drive.map_only_shows = CP, not limit_can_control_speed(CP, {})
  assert limit_can_control_speed(CP, {}) == follows
  assert drive.update_process_health() == follows
  assert drive.events.contains(ET.SOFT_DISABLE) == drive.events.contains(ET.NO_ENTRY) == follows
  # At the next look the manager has cleared it away: reported as not needed, as before.
  look()
  assert not driving_process_failures([process.get_process_state_msg()])


def test_only_the_map_program_is_let_off_and_only_when_asked():
  for name in set(managed_processes) - OPTIONAL - {'mapd_shadow'}:
    drive = process_health([(name, False, True), ('mapd_shadow', False, True)])
    drive.map_only_shows = True
    assert drive.update_process_health() and drive.not_running_prev == {name}, name


def test_a_saved_speed_control_never_reaches_a_car_that_is_let_off(tmp_path):
  params = Params(str(tmp_path))
  params.put_bool('SpeedLimitController', True, block=True)
  for car, alpha_long in ((CHRYSLER.RAM_HD_5TH_GEN, False), (CHRYSLER.RAM_HD_5TH_GEN, True), (HYUNDAI.HYUNDAI_IONIQ_5, False), (HYUNDAI.HYUNDAI_IONIQ_5, True)):
    CP = params_of(car, alpha_long)
    assert slc_runtime_settings(params, CP, {}).enabled == limit_can_control_speed(CP, {})


def test_a_replay_that_forces_speed_control_keeps_the_check():
  assert limit_can_control_speed(params_of(CHRYSLER.RAM_HD_5TH_GEN, False), {'SLC_REPLAY_RUNTIME': '1'})


@pytest.mark.parametrize(('car', 'alpha_long', 'shows'), [
  (CHRYSLER.RAM_HD_5TH_GEN, False, True), (CHRYSLER.RAM_HD_5TH_GEN, True, True), (HYUNDAI.HYUNDAI_IONIQ_5, True, False)])
def test_the_question_is_asked_once_at_the_real_start(car, alpha_long, shows):
  with OpenpilotPrefix():
    assert SelfdriveD(CP=params_of(car, alpha_long).as_reader()).map_only_shows is shows
  assert SelfdriveD.map_only_shows is False, 'nobody asked: reported as in every car'


def test_the_steering_proof_looks_at_the_same_list():
  case = fixture.IoniqAvailabilityTests(methodName='runTest')
  with ExitStack() as cleanup:
    cleanup.callback(case.doCleanups)
    with OpenpilotPrefix():
      sd, _, step, _, _ = case._ioniq_availability_callers(full_op=True)
      axis, _, _ = step(2, offset_ns=5_323_004, state_stamp=BASE, intent_message=intent(BASE, 3),
                        latched=False, pause=True, native_request_lat=False, allowed=False)
      origin = BASE + 5_323_005
      def wait(dead, only_shows):
        sd.map_only_shows = only_shows
        sd.sm.data['managerState'] = process_health([(name, False, True) for name in dead]).sm['managerState']
        with mock.patch.object(owner.time, 'monotonic_ns', return_value=origin + 1), mock.patch.object(owner.messaging, 'recv_one_or_none', return_value=None):
          return sd.event_input_wait_ns(sd.CS_prev, origin)
      allowed = wait([], False)
      assert allowed == min(axis.validUntilMonoTime, origin + 10_000_000) - origin
      assert wait(['mapd_shadow'], True) == allowed and wait(['mapd_shadow'], False) == 0
      assert wait(['mapd_shadow', 'modeld'], True) == 0
