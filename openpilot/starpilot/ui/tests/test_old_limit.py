"""Ram HD: from the map's silence to the small screen. An old limit is dimmed, then gone; nothing else changes, and only this truck."""
from types import SimpleNamespace as NS

import pytest

from opendbc.car.car_helpers import interfaces
from opendbc.car.chrysler.values import CAR
from openpilot.cereal import messaging
from openpilot.common.constants import CV
from openpilot.starpilot.feature_runtime import slc_runtime_settings
from openpilot.starpilot.longitudinal.tests.test_cruise_ceiling import messages
from openpilot.starpilot.speed_limits import acceptance as acc, old_limit as ol
from openpilot.starpilot.speed_limits.runtime import Runtime
from openpilot.starpilot.speed_limits.tests.test_maps_runtime import packet
from openpilot.starpilot.ui import speed_limit_widget as sw
from openpilot.starpilot.ui.runtime_snapshot import RuntimeSnapshotAdapter
from openpilot.starpilot.ui.shell import ShellMode
from openpilot.starpilot.ui.tests.test_runtime_snapshot import BOOT_OFFSET_NS, vehicle_ui
from openpilot.starpilot.ui.unified_speed_presentation import displayed_limit_mps

S = 1_000_000_000
MPH = CV.MPH_TO_MS
# What is saved on the truck.
HIS = {'SpeedLimitController': False, 'ShowSpeedLimits': True, 'SLCPriority1': 'Map Data', 'SLCPriority2': 'Off', 'SLCPriority3': 'Off'}
UNKNOWN = acc.Observation(acc.ObservationKind.UNKNOWN)


def answer(mph):
  return acc.Observation(acc.ObservationKind.VALID,
                         acc.Candidate('map', acc.ObservationIdentity(acc.IdentityKind.GEOGRAPHIC, value='a' * 64), mph * MPH))


class Gap:
  """The map answered at t = 1 s and says nothing since."""
  def __init__(self, limit, mph):
    self.rule, self.t, self.mph = ol.OldLimit(), S, mph
    self.rule.step(answer(limit), no_limit=False, now_ns=S, speed_mps=mph * MPH, curvature=0.)

  def drive(self, seconds, *, mph=None, curvature=0., says=UNKNOWN, no_limit=False):
    self.mph = self.mph if mph is None else mph
    for _ in range(round(seconds * 20)):
      self.t += S // 20
      self.rule.step(says, no_limit=no_limit, now_ns=self.t, speed_mps=self.mph * MPH, curvature=curvature)
    return not self.rule.gone


def test_a_quarter_mile_in_town_a_mile_and_a_half_on_the_interstate():
  town = Gap(40, 40)
  assert town.drive(.24 * 90) and not town.drive(.02 * 90)
  interstate = Gap(70, 75)
  assert interstate.drive(1.45 * 48) and not interstate.drive(.1 * 48)


def test_a_turn_ends_it_and_a_bend_does_not():
  gap = Gap(35, 25)
  assert gap.drive(3, curvature=.02) and not gap.drive(2, curvature=.03)
  assert not gap.drive(2, curvature=-.05), 'turning back does not bring it back'
  assert Gap(70, 70).drive(20, curvature=.0008), '29 degrees of interstate'


def test_a_road_without_a_limit_an_exit_and_standing_still_end_it():
  assert not Gap(50, 40).drive(.05, no_limit=True)
  leaving = Gap(70, 72)
  assert leaving.drive(3, mph=55) and not leaving.drive(.1, mph=50)
  assert Gap(40, 40).drive(5, mph=0), 'braking in town is a traffic light'
  assert Gap(40, 0).drive(74) and not Gap(40, 0).drive(76)


def test_the_next_answer_brings_a_number_back():
  gap = Gap(40, 30)
  gap.drive(80)
  assert gap.rule.gone and gap.drive(.05, says=answer(35)) and gap.drive(10)


def test_lost_time_ends_it_and_a_short_hiccup_does_not():
  gap = Gap(40, 30)
  gap.rule.step(UNKNOWN, no_limit=False, now_ns=gap.t + S // 2, speed_mps=float('nan'), curvature=float('nan'))
  gap.t += S // 2
  assert gap.drive(1)
  gap.t += 2 * S
  assert not gap.drive(.05)
  quiet = ol.OldLimit()
  quiet.step(UNKNOWN, no_limit=False, now_ns=S, speed_mps=20., curvature=0.)
  assert not quiet.gone, 'nothing was ever answered, so there is nothing to take away'


class Messages(dict):
  """The part of a SubMaster that the speed limit code reads."""


class Truck:
  def __init__(self, folder, car=CAR.RAM_HD_5TH_GEN, saved=HIS):
    self.cp = interfaces[car].get_params(car, {bus: {} for bus in range(8)}, [], alpha_long=True, is_release=False, docs=False)
    self.ui = vehicle_ui(folder)
    self.ui.CP = self.cp
    for key, value in saved.items():
      self.ui.params.put(key, value, block=True)
    self.runtime = Runtime(slc_runtime_settings(self.ui.params, self.cp, {}), session_id='drive')
    self.data, _ = messages()
    self.data['carState'].cruiseState.enabled = self.data['carState'].canValid = True
    self.data['slcDashboardObservation'] = messaging.new_message('slcDashboardObservation').slcDashboardObservation
    self.t, self.outputs = 10 * S, []
    self.adapter = RuntimeSnapshotAdapter(self.ui, mono_clock=lambda: self.t, boot_clock=lambda: self.t + BOOT_OFFSET_NS)

  def drive(self, seconds, limit=None, *, mph=30, curvature=0., **road):
    """Returns what the screen shows: number, dimmed."""
    if limit is None and not road:
      road = {'roadStatus': 'unknown', 'speedLimit': 0., 'wayId': 0, 'waySelectionType': 'fail'}  # two roads fit the position
    elif limit is not None:
      road = {'speedLimit': limit * MPH} | road
    for _ in range(max(1, round(seconds * 20))):
      self.t += S // 20
      boot = self.t + BOOT_OFFSET_NS
      self.data['carState'].vEgo = self.data['carState'].vEgoCluster = mph * MPH
      self.data['controlsState'].curvature = curvature
      sm = Messages(self.data, mapdOut=packet(gpsMonoTime=boot - S // 10, computedMonoTime=boot, **road).mapdOut)
      sm.logMonoTime = {service: boot if service == 'mapdOut' else self.t for service in sm}
      sm.valid = sm.alive = sm.updated = sm.seen = dict.fromkeys(sm, True)
      self.outputs.append(self.runtime.step(sm, self.cp, now_ns=self.t, now_boot_ns=boot))
    self.ui.sm.put('slcState', self.outputs[-1].message.slcState)
    for service in self.ui.sm.logMonoTime:
      self.ui.sm.logMonoTime[service] = self.t + (BOOT_OFFSET_NS if service == 'pandaStates' else 0)
      self.ui.sm.recv_time[service] = self.t / 1e9
    shown = self.adapter.build(ShellMode.ONROAD, now_ns=self.t).onroad.speed_limit
    limit = displayed_limit_mps(shown)
    return None if limit is None else round(limit / MPH), shown.old


def test_current_dimmed_gone_and_back(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(1) == (None, False)
  assert truck.drive(1, 40) == (40, False)
  assert truck.drive(9.5) == (40, False), 'the hold for short gaps is as before'
  assert truck.drive(1) == (40, True)
  assert truck.drive(3, 40) == (40, False)
  assert truck.drive(25) == (40, True)
  assert truck.drive(10) == (None, False), 'a quarter mile'
  assert truck.drive(1, 35) == (35, False)
  assert truck.drive(3.9, curvature=.03) == (35, False) and truck.drive(.2) == (None, False), 'turned: gone after four seconds, never dimmed'
  assert truck.drive(1, 50) == (50, False)
  assert truck.drive(9, roadStatus='matchedNoLimit', speedLimit=0.) == (50, False), 'the hold'
  assert truck.drive(2, roadStatus='matchedNoLimit', speedLimit=0.) == (None, False)


@pytest.mark.parametrize('control', [False, True])
def test_the_speed_never_depends_on_it(tmp_path, control):
  truck = Truck(tmp_path, saved=HIS | {'SpeedLimitController': control})
  assert truck.drive(2, 40) == (40, False) and truck.drive(15) == (40, True) and truck.drive(30) == (None, False)
  for output in truck.outputs:
    wire = output.message.slcState
    assert output.result.ceiling is None and output.command is None and not (wire.hasCeiling or wire.hasPending or wire.hasAccepted)


def test_other_cars_keep_the_number_as_it_was(tmp_path):
  truck = Truck(tmp_path, CAR.RAM_1500_5TH_GEN)
  truck.drive(2, 40)
  assert truck.drive(60) == (40, False)
  assert not ol.applies(NS(carFingerprint=CAR.RAM_HD_5TH_GEN), False) and not ol.applies(None, True), 'control mode keeps its accepted limit'


class Widget(sw.SpeedLimitWidget):
  def __init__(self):
    self.old, self._old_at, self._old_failed = 0., float('-inf'), False


def look(old, *, widget=None, start=0., seconds=0.):
  widget = widget or Widget()
  for i in range(round(seconds * 60) + 1):
    widget._dim(old, start + i / 60)
  return widget


def test_dims_slowly_comes_back_quickly_and_never_blinks():
  widget = look(False, seconds=1)
  assert widget._aged(sw.INK) is sw.INK
  assert look(True, widget=widget, start=1.02, seconds=1).old == pytest.approx(1 / 3, abs=.02), 'a gap of a second is hardly seen'
  assert look(True, widget=widget, start=2.04, seconds=2.1).old == 1.
  grey = widget._aged(sw.INK)
  assert (grey.r, grey.g, grey.b) == (sw.OLD_INK.r, sw.OLD_INK.g, sw.OLD_INK.b) and widget._aged(sw.INK, sw.OLD_BORDER_ALPHA).a == sw.OLD_BORDER_ALPHA
  assert look(False, widget=widget, start=4.2, seconds=.5).old == 0.


@pytest.mark.parametrize('broken', ['_dim', '_aged'])
def test_an_error_in_the_dimming_leaves_the_sign_as_it_was(broken):
  widget, small = Widget(), sw.rl.Color(223, 232, 227, 255)
  assert widget._look(False, 1., sw.INK, small) == (sw.INK, sw.INK, small)
  assert widget._look(True, 9., sw.INK, small)[1].a == sw.OLD_BORDER_ALPHA
  setattr(widget, broken, lambda *_: 1 / 0)
  for now in (9.1, 9.2):
    assert widget._look(True, now, sw.INK, small) == (sw.INK, sw.INK, small) and widget._old_failed


def test_an_alert_over_the_sign_does_not_make_an_old_number_bright():
  widget = look(False, seconds=1)
  assert look(True, widget=widget, start=8.).old == 1.
  assert look(False, widget=widget, start=20.).old == 0.


@pytest.mark.parametrize('old', [False, True])
def test_a_clock_that_jumps_back_keeps_the_look(old):
  widget = look(old, start=100., seconds=4)
  assert look(old, widget=widget, start=50.).old == float(old)
  assert look(old, widget=widget, start=50.1, seconds=4).old == float(old)
