"""Ram HD: a driver who never looks back must keep hearing the level-three alarm.

The real dmonitoringd loop, selfdrived and controlsd together at 100 Hz (gas/brake build, 70 mph, driver always distracted)."""
import os
import queue
import threading
from collections import defaultdict
from contextlib import ExitStack, suppress
from types import SimpleNamespace
from unittest import mock

import pytest

from opendbc.car.chrysler.values import CAR
from openpilot.common.params import Params
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.selfdrive.monitoring import dmonitoringd
from openpilot.selfdrive.monitoring.dmonitoringd import _read_car
from openpilot.selfdrive.monitoring.test_monitoring import msg_DISTRACTED
from openpilot.starpilot.aol.intent import read_settings
from openpilot.starpilot.aol.tests.stock_lateral_test_helpers import authority_case
from openpilot.starpilot.aol.tests.test_chrysler import cp_for
from openpilot.starpilot.aol.tests.test_ioniq_availability import car_state
from openpilot.starpilot.car.chrysler.stock_acc import RedAlarmHold, keeps_stock_acc


CASES = {
  'ACC on': dict(steers=True),
  'always-on steering only': dict(acc=False, steers=True),
  'always-on steering only, two late messages': dict(acc=False, steers=True, late=True),
  'ACC on, Always On Lateral switched off': dict(aol=False, steers=True),
  'ACC on, steering paused with the LKA switch': dict(pause=True, steers=False),
  'ACC on, steering box refuses (drive 1b1)': dict(fault=True, steers=False),
}


class MonitoringLoop:
  """dmonitoringd_thread itself, one camera frame per call. Only its sockets are replaced."""
  class Stop(Exception):
    pass

  def __init__(self, cleanup):
    self.frames, self.packets = queue.Queue(), queue.Queue()
    loop = self

    class Sub:
      updated, valid = {'driverStateV2': True}, defaultdict(lambda: True)

      def __init__(self, services, poll=None):
        self.data = {}

      def update(self):
        self.data = loop.frames.get()
        if self.data is None:
          raise loop.Stop

      def __getitem__(self, service):
        return self.data[service]

      def all_checks(self, services=None):
        return True

    class Pub:
      def __init__(self, services):
        pass

      def send(self, service, message):
        loop.packets.put(message.as_reader().driverMonitoringState)

    cleanup.enter_context(mock.patch.object(dmonitoringd, 'config_realtime_process'))
    cleanup.enter_context(mock.patch.object(dmonitoringd, 'monitoring_lateral_engaged', side_effect=lambda sm, now_ns: sm['steering']))
    cleanup.enter_context(mock.patch.object(dmonitoringd.messaging, 'SubMaster', Sub))
    cleanup.enter_context(mock.patch.object(dmonitoringd.messaging, 'PubMaster', Pub))
    self.thread = threading.Thread(target=self.run, daemon=True)
    cleanup.callback(self.stop)
    self.thread.start()
    self.count = 0

  def run(self):
    with suppress(self.Stop):
      dmonitoringd.dmonitoringd_thread()

  def stop(self):
    self.frames.put(None)
    self.thread.join(10)

  def frame(self, CS, enabled, steering):
    camera = msg_DISTRACTED.as_reader().as_builder()
    camera.frameId = self.count
    self.count += 1
    self.frames.put({'carState': CS, 'selfdriveState': SimpleNamespace(enabled=enabled), 'driverStateV2': camera, 'steering': steering,
                     'modelV2': SimpleNamespace(meta=SimpleNamespace(disengagePredictions=SimpleNamespace(brakeDisengageProbs=[0.0]))),
                     'extrinsicsCalibration': SimpleNamespace(rpyCalib=[0.0, 0.0, 0.0])})
    return self.packets.get(timeout=10)


@pytest.mark.parametrize('case', CASES, ids=str)
def test_alarm_lasts_until_the_driver_responds(case):
  c = {'acc': True, 'aol': True, 'pause': False, 'fault': False, 'late': False, **CASES[case]}
  acc = c['acc']
  with ExitStack() as cleanup:
    cleanup.enter_context(OpenpilotPrefix())
    cleanup.enter_context(mock.patch.dict(os.environ, {'SIMULATION': '0', 'AOL_REPLAY_RUNTIME': '1'}))
    Params().put_bool('AlwaysOnLateral', True, block=True)
    Params().put('LKASButtonControl', 3, block=True)
    owner = authority_case()
    cleanup.callback(owner.doCleanups)
    sd, controls, step = owner._authority_callers(acc, cp=cp_for(CAR.RAM_HD_5TH_GEN, alpha=True), genuine_events=True)
    Params().put_bool('AlwaysOnLateral', c['aol'], block=True)
    sd.aol_settings = read_settings(Params())
    assert sd.aol_settings.enabled == c['aol']
    Params().remove('CarParams')
    monitor = MonitoringLoop(cleanup)
    packet = [monitor.frame(car_state(), False, False)]  # it starts before the car is known
    Params().put('CarParams', sd.CP.as_builder().to_bytes(), block=True)
    real = type(sd).update_events

    def update_events(state):
      sd.sm.data['driverMonitoringState'] = controls.sm.data['driverMonitoringState'] = packet[0]
      return real(sd, state)
    cleanup.enter_context(mock.patch.object(sd, 'update_events', side_effect=update_events))

    red_at, silent, end = None, 0, 1950  # red after 13 s, 5 s later it counts as "no response"
    for tick in range(end + 60):
      driving = acc and tick < end  # then the driver brakes: ACC goes off
      cs = car_state()
      cs.cruiseState.available, cs.cruiseState.enabled, cs.vEgo = True, driving, 31.0
      cs.steerFaultTemporary, cs.brakePressed = c['fault'], tick >= end
      axis, ss, cc = step(tick, observed_state=cs, native_request_long=False, panda_controls_allowed=driving,
                          latched=c['aol'] and tick < end, pause=c['pause'])
      steering = bool(axis.lateralActive and cc.latActive)
      if red_at is None and str(packet[0].alertLevel) == 'three':
        red_at = tick
      if red_at is not None and red_at + 1 < tick < end:
        silent += str(ss.alertSound) != 'warningImmediate'
        assert steering == c['steers'], tick
        # below 36 mph this truck can't be steered: openpilot must not slow it down there with nobody reacting
        assert not controls.pm.messages['controlsState'].controlsState.forceDecel, tick
      if tick % 5 == 0:  # dmonitoringd runs at 20 Hz
        late = c['late'] and red_at is not None and red_at + 100 <= tick < red_at + 110
        packet[0] = monitor.frame(cs, bool(ss.enabled), steering and not late)
    assert red_at is not None and packet[0].alert3Count == packet[0].noResponseCount == 1
    assert silent == 0, f"alarm silent for {silent * 10} ms after level three"
    assert not steering and str(packet[0].alertLevel) == 'none' and str(ss.alertSound) == 'none', "the brake ends both"


def test_red_alarm_hold():
  hold = RedAlarmHold()
  assert not hold.update(True, False), "nothing drives"
  assert not hold.update(False, True), "no red alarm: ACC alone never starts one"
  assert hold.update(True, True)
  assert hold.update(True, False) and hold.update(True, False), "a restart of the card reads ACC off for a moment"
  assert not hold.update(True, False)
  assert hold.update(True, True)


def test_dmonitoringd_reads_the_rule_from_car_params(tmp_path):
  params = Params(str(tmp_path))
  assert _read_car(params, keeps_stock_acc) is None
  for candidate, expected in ((CAR.RAM_HD_5TH_GEN, True), (CAR.RAM_1500_5TH_GEN, False)):
    params.put('CarParams', cp_for(candidate).to_bytes(), block=True)
    assert _read_car(params, keeps_stock_acc) is expected
