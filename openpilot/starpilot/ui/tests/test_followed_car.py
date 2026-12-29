"""Ram HD: the line under the car being followed is calm when the camera isn't, and only there while openpilot drives the pedals."""
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
import pytest

from opendbc.car.chrysler.interface import CarInterface
from opendbc.car.chrysler.values import CAR
from openpilot.selfdrive.ui.mici.onroad import model_renderer as native
from openpilot.starpilot.ui import followed_car as fc
from openpilot.starpilot.ui.raylib import rl

DT = 1 / 60
Source = fc.Source
# a camera 1.4 m above a flat road, 1100 px focal length, horizon at 90 px, as on the small screen
TRANSFORM = np.array([[238., 1100., 0.], [90., 0., 1100.], [1., 0., 0.]])
FLAT = np.array([[0., 0., 0.], [200., 0., 0.]])


def drive(marker, seconds, car, *, follows=True, accel=0., active=True):
  """car(t) or a fixed reading. Returns what was drawn in every picture."""
  drawn = []
  for i in range(round(seconds / DT)):
    reading = car(i * DT) if callable(car) else car
    marker.update(reading, plan_follows=follows(i * DT) if callable(follows) else follows, accel=accel, active=active, dt=DT)
    drawn.append((marker.alpha, marker.distance, marker.side))
  return np.array(drawn)


def blinks(drawn):
  return int((np.diff((drawn[:, 0] > .2).astype(int)) != 0).sum())


def test_appears_after_the_plan_has_followed_for_a_moment():
  marker = fc.FollowedCar()
  assert not drive(marker, .4, (40., 0., 0.))[:, 0].any()
  assert drive(marker, 1., (40., 0., 0.))[-1, 0] == 1.
  assert drive(fc.FollowedCar(), 5., (40., 0., 0.), follows=False)[:, 0].max() == 0., 'a car the plan ignores gets no line'


def test_braking_for_a_car_shows_it_at_once():
  assert drive(fc.FollowedCar(), .3, (40., 0., -8.), accel=-1.)[-1, 0] == 1.


def test_a_flickering_plan_and_a_flickering_camera_do_not_blink():
  marker = fc.FollowedCar()
  drive(marker, 2., (90., 0., 0.))
  drawn = drive(marker, 10., lambda t: (90., 0., 0.) if t % .3 < .15 else None, follows=lambda t: t % .5 < .25)
  assert blinks(drawn) == 0 and drawn[:, 0].min() > .8
  never = drive(fc.FollowedCar(), 10., lambda t: (95., 0., 0.) if t % .4 < .1 else None)
  assert blinks(never) == 0, 'seen a quarter of the time: not followed, no line'


def test_a_lost_car_moves_on_and_fades_within_a_second():
  marker = fc.FollowedCar()
  drive(marker, 2., (50., 0., -5.))
  marker.distance, marker._last = 50., (50., 0.)
  drawn = drive(marker, .9, None)
  assert .3 < drawn[-1, 0] < .7 and drawn[-1, 1] == pytest.approx(45.5, abs=.5)
  assert drive(marker, .4, None)[-1, 0] == 0.


def test_another_car():
  marker = fc.FollowedCar()
  drive(marker, 2., (60., 0., 0.))
  closer = drive(marker, 1., (30., .5, 0.))
  assert closer[20, 1] < 45. and closer[-1, 1] == pytest.approx(30., abs=1.), 'the closer one at once'
  assert abs(np.diff(closer[:, 1])).max() < 3., 'and it glides'
  marker = fc.FollowedCar()
  drive(marker, 2., (30., 0., 0.))
  assert drive(marker, .6, (80., 0., 0.))[:, 1].max() < 31., 'a farther reading can be a mistake'
  assert drive(marker, 1.5, (80., 0., 0.))[-1, 1] == pytest.approx(80., abs=1.)


def test_ends_when_the_driver_drives():
  marker = fc.FollowedCar()
  drive(marker, 2., (40., 0., 0.))
  off = drive(marker, .3, (40., 0., 0.), active=False)
  assert off[-1, 0] == 0. and marker._last is None


@pytest.mark.parametrize('long, enabled, cruise, drives', [(True, True, True, True), (False, True, True, False),
                                                           (True, False, True, False), (True, True, False, False)])
def test_only_while_openpilot_drives_the_pedals(long, enabled, cruise, drives):
  cp = CarInterface.get_params(CAR.RAM_HD_5TH_GEN, {bus: {} for bus in range(8)}, [], alpha_long=long, is_release=False, docs=False)
  assert not cp.openpilotLongitudinalControl
  assert fc.applies(cp) and fc.drives_pedals(cp, enabled, cruise) is drives


def test_line_lies_under_the_car_and_stays_readable():
  marker = fc.FollowedCar()
  marker.alpha, marker.distance, marker.side = 1., 40., 1.
  x, y, width, thickness = marker.line(TRANSFORM, FLAT, 1.4)
  assert x + width / 2 == pytest.approx(238 + 1100 / 40, abs=.1) and y == pytest.approx(90 + 1.4 * 1100 / 40, abs=.1)
  assert width == pytest.approx(2 * fc.HALF_WIDTH_M * 1100 / 40, abs=.1) and fc.THICKNESS[0] <= thickness <= fc.THICKNESS[1]
  marker.distance = 110.
  assert marker.line(TRANSFORM, FLAT, 1.4)[2] == fc.MIN_WIDTH
  marker.distance = 3.
  assert marker.line(TRANSFORM, FLAT, 1.4)[2] == fc.MAX_WIDTH
  marker.alpha = 0.
  assert marker.line(TRANSFORM, FLAT, 1.4) is None


def messages(*, source=Source.lead0, present=True, distance=40., valid=True):
  lead = NS(present=present, dRel=distance, yRel=-1., vRel=-1., vLead=20.)
  data = {'radarState': NS(leadOne=lead, leadTwo=NS(present=True, dRel=80., yRel=0., vRel=0., vLead=20.)),
          'longitudinalPlan': NS(longitudinalPlanSource=source, aTarget=0.), 'selfdriveState': NS(enabled=True),
          'carState': NS(cruiseState=NS(enabled=True), vEgo=21.)}
  sm = type('SM', (dict,), {})(data)
  sm.valid = dict.fromkeys(data, valid)
  return sm


CP = NS(carFingerprint=fc.CAR, openpilotLongitudinalControl=True)


@pytest.mark.parametrize('changed, shown', [({}, True), ({'source': Source.lead1}, True), ({'source': Source.cruise}, False),
                                            ({'source': Source.e2e}, False), ({'present': False}, False), ({'valid': False}, False),
                                            ({'distance': float('nan')}, False), ({'distance': -5.}, False)])
def test_messages(changed, shown):
  marker = fc.FollowedCar()
  for _ in range(120):
    fc.update(marker, messages(**changed), CP, DT)
  assert (marker.alpha == 1.) is shown
  if shown:
    assert marker.distance == pytest.approx(40. + fc.RADAR_TO_CAMERA, abs=.5) and marker.side == pytest.approx(1., abs=.05)


@pytest.mark.parametrize('car, setting, lines, bars', [(fc.CAR, True, 1, 0), (fc.CAR, False, 0, 0), ('RAM_1500_5TH_GEN', True, 0, 1)])
def test_the_ram_gets_the_line_and_other_cars_keep_the_bars(car, setting, lines, bars):
  renderer, drawn = render(car, setting)
  assert (drawn, renderer._draw_lead_indicator.call_count, renderer._followed_failed) == (3 * lines, 3 * bars, False)


@pytest.mark.parametrize('broken, tried', [('update', 0), ('draw', 1)])
def test_an_error_in_the_line_leaves_the_road_and_the_screen(broken, tried):
  with patch.object(native.followed_car, broken, side_effect=ZeroDivisionError) as failed:
    renderer, drawn = render(fc.CAR, True, draw=failed if broken == 'draw' else None)
  assert failed.call_count == 1 and drawn == tried, 'tried once, then left out'
  assert renderer._followed_failed and renderer._draw_path.call_count == renderer._draw_lane_lines.call_count == 3
  assert renderer._draw_lead_indicator.call_count == 0


def render(car, setting, draw=None):
  """Three pictures. Returns the renderer and how often the line was drawn."""
  renderer = native.ModelRenderer()
  renderer._path = native.ModelPoints(raw_points=FLAT.astype(np.float32))
  renderer._transform_dirty = False
  renderer._update_leads, renderer._draw_lead_indicator, renderer._update_model = Mock(), Mock(), Mock()
  renderer._draw_lane_lines, renderer._draw_path = Mock(), Mock()
  renderer.set_transform(TRANSFORM)
  renderer._transform_dirty = False
  sm = messages()
  sm |= {'carOutput': NS(actuatorsOutput=NS(torque=0.)), 'extrinsicsCalibration': NS(height=[1.4]), 'modelV2': NS()}
  sm['selfdriveState'].experimentalMode = False
  sm.updated = dict.fromkeys((*sm, 'carParams'), False)
  sm.recv_frame = dict.fromkeys(sm, 2)
  ui = NS(sm=sm, started_frame=1, status=native.UIStatus.ENGAGED, CP=NS(carFingerprint=car, openpilotLongitudinalControl=True))
  with patch.object(native, 'ui_state', ui), patch.object(native.gui_app, '_target_fps', 60, create=True), \
       patch.object(native.followed_car, 'draw', draw or Mock()) as drawn, \
       patch.object(native.ModelRenderer, 'render', autospec=True, side_effect=lambda self, rect: self._render(rect)):
    for _ in range(3):
      renderer.render_with_lead(rl.Rectangle(0, 0, 476, 240), setting)
  return renderer, drawn.call_count
