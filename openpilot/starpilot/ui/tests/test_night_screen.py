import math
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from openpilot.cereal import log
from openpilot.selfdrive.selfdrived.events import EVENTS, Alert
from openpilot.starpilot.ui import night_screen
from openpilot.starpilot.ui.night_screen import NightScreen, daylight_level, needs_light, target_level

NAMES = {value: name for name, value in log.OnroadEvent.EventName.schema.enumerants.items()}
NIGHT = 15.0  # % exposure of the wide camera, median behind this truck's headlights with the sun 12 degrees down


def drive(screen, exposures, start=0.0, step=0.05):
  levels = []
  for index, exposure in enumerate(exposures):
    levels.append(screen.update(exposure, start + index * step))
  return levels


def message(alert_type="", size="none", status="normal", sound="none", text=""):
  state = log.SelfdriveState.new_message()
  state.alertType, state.alertSize, state.alertStatus, state.alertSound = alert_type, size, status, sound
  state.alertText1 = text
  return state


def lane_change(state="off", direction="none"):
  return NS(meta=NS(laneChangeState=state, laneChangeDirection=direction))


NO_CAR_BESIDE = NS(leftBlindspot=False, rightBlindspot=False)


def test_daylight_is_unchanged_and_night_is_a_third():
  for exposure in (0.0, 0.1, 0.5, 1.0):
    assert abs(target_level(exposure) - daylight_level(exposure, 30.0)) < 1.0
  assert daylight_level(NIGHT, 30.0) > 74  # what openpilot does behind the headlights
  assert daylight_level(NIGHT, 18.0) > 70  # its night mode as well
  assert 24 <= target_level(NIGHT) <= 28
  assert target_level(100.0) == night_screen.FLOOR


def test_curve_has_no_jumps_and_never_rises_with_darkness():
  exposures = [index / 20 for index in range(2401)]
  levels = [target_level(exposure) for exposure in exposures]
  assert all(later <= earlier for earlier, later in zip(levels, levels[1:], strict=False))
  assert max(earlier - later for earlier, later in zip(levels, levels[1:], strict=False)) < 1.6
  assert min(levels) == night_screen.FLOOR and max(levels) <= 100.0


def test_a_night_drive_is_dim_within_twenty_seconds_and_stays_calm_under_street_lights():
  screen = NightScreen(65.0)
  levels = drive(screen, [NIGHT] * 400)
  assert levels[0] == 65.0 and levels[-1] < 40
  drive(screen, [NIGHT] * 3000, start=20.0)
  # a lamp or an oncoming car every 4 s halves the exposure for a second
  levels = drive(screen, [NIGHT / 2 if index % 80 < 20 else NIGHT for index in range(2400)], start=170.0)
  assert max(levels) < 31
  assert max(levels[-400:]) - min(levels[-400:]) < 1.0


def test_daylight_after_a_tunnel_comes_back_quickly():
  screen = NightScreen(98.0)
  assert drive(screen, [NIGHT] * 1200)[-1] < 40
  levels = drive(screen, [0.1] * 200, start=60.0)
  assert levels[100] > 85 and levels[-1] > 95


def test_odd_input_keeps_the_level():
  screen = NightScreen(50.0)
  assert screen.update(NIGHT, 100.0) == 50.0
  assert screen.update(math.nan, 100.1) == 50.0
  assert screen.update(NIGHT, 90.0) == 50.0  # clock went back
  assert 45 < screen.update(NIGHT, 5000.0) < 50  # a long pause counts as one second
  assert 18 <= NightScreen(50.0).update(1e9, 0.0) <= 100


def test_every_alert_that_asks_for_something_lights_the_screen():
  dark = set()
  for event, types in EVENTS.items():
    for event_type, alert in types.items():
      if not isinstance(alert, Alert) or alert.alert_size == log.SelfdriveState.AlertSize.none:
        continue
      name = NAMES[event]
      shown = message(f"{name}/{event_type}", alert.alert_size, alert.alert_status, alert.audible_alert, alert.alert_text_1)
      if not needs_light(shown):
        dark.add(name)
        assert shown.alertStatus == "normal" and shown.alertSound == "none"
  assert "laneChange" in dark and dark <= night_screen.INFORMATION
  assert not any("driver" in name.lower() or "distract" in name.lower() for name in dark)


@pytest.mark.parametrize("alert, expected", [
  (message(), False),
  (message("laneChange/warning", "small"), False),
  (message("laneChange/warning", "small", sound="prompt"), True),
  (message("laneChange/warning", "small", status="userPrompt"), True),
  (message("driverDistracted1/permanent", "small", sound="preAlert"), True),
  (message("driverUnresponsive1/permanent", "small"), True),
  (message("steerSaturated/warning", "mid", "userPrompt"), True),
  (message("somethingNew/warning", "small"), True),
  (message("", "small"), True),
  (message("preLaneChangeLeft/warning", "mid", text="Steer Left"), False),
  (message("preLaneChangeRight/warning", "mid", text="Automatic Lane Change Pending"), False),
  (message("preLaneChangeRight/warning", "mid", text="Car Detected in Blindspot"), True),
  (message("preLaneChangeLeft/warning", "mid", text="Automatic Change Unavailable"), True),
  (message("laneChangeBlocked/warning", "small", text="Car in Blindspot"), True),
])
def test_needs_light(alert, expected):
  assert needs_light(alert) is expected


@pytest.fixture
def screen(monkeypatch):
  from openpilot.common.filter_simple import FirstOrderFilter
  from openpilot.selfdrive.ui import ui_state as native
  from openpilot.system.ui.lib.application import GuiApplication

  device = object.__new__(native.Device)
  device._offroad_brightness, device._last_brightness, device._awake = 65, -1, True
  device._brightness_filter = FirstOrderFilter(65, 10.0, 1 / 60)
  device._brightness_event = Mock()
  device._display_preferences = native.DisplayPreferences()
  class Messages(dict):
    alive = {'selfdriveState': True}
  state = NS(started=True, light_sensor=100.0 - NIGHT, CP=NS(carFingerprint=night_screen.NIGHT_CAR))
  state.sm = Messages(selfdriveState=message(), carState=NO_CAR_BESIDE, modelV2=lane_change())
  graphics = object.__new__(GuiApplication)
  clock = NS(now=1000.0)
  monkeypatch.setattr(native, 'ui_state', state)
  monkeypatch.setattr(native, 'gui_app', graphics)
  monkeypatch.setattr(native, 'MICI_NIGHT_MODE', True)
  monkeypatch.setattr(native.time, 'monotonic', lambda: clock.now)

  def run(seconds):
    for _ in range(round(seconds * 60)):
      clock.now += 1 / 60
      device._update_brightness()
    return device._brightness_target, graphics._dim_alpha
  return NS(device=device, state=state, run=run, native=native)


def test_the_truck_dims_backlight_first_then_the_picture(screen):
  backlight, darkened = screen.run(300)
  assert backlight == 30  # the lowest level this backlight shows properly
  assert 20 <= darkened <= 60  # about 26% in all
  screen.state.light_sensor = 99.95
  backlight, darkened = screen.run(15)
  assert backlight >= 95 and darkened == 0


@pytest.mark.parametrize("alert", [
  message("driverDistracted1/permanent", "small", sound="preAlert"),
  message("driverDistracted2/permanent", "mid", "userPrompt", "promptDistracted"),
  message("driverUnresponsive1/permanent", "small"),
  message("driverDistracted3/permanent", "full", "critical", "warningImmediate"),
])
def test_an_alert_is_as_bright_as_before_in_the_first_frame(screen, alert):
  screen.run(300)
  screen.state.sm['selfdriveState'] = alert
  before = daylight_level(NIGHT, 30.0)
  assert screen.run(1 / 60) == (round(before), 0)
  screen.state.sm['selfdriveState'] = message()
  assert screen.run(1 / 60)[0] == 30


def test_a_blocked_lane_change_lights_the_screen_while_only_the_steering_is_on(screen):
  """selfdrived shows nothing then, the screen draws this warning by itself."""
  screen.run(300)
  screen.state.sm['modelV2'] = lane_change("preLaneChange", "left")
  assert screen.run(1 / 60)[0] == 30
  screen.state.sm['carState'] = NS(leftBlindspot=False, rightBlindspot=True)
  assert screen.run(1 / 60)[0] == 30
  screen.state.sm['carState'] = NS(leftBlindspot=True, rightBlindspot=False)
  assert screen.run(1 / 60) == (round(daylight_level(NIGHT, 30.0)), 0)
  screen.state.sm['modelV2'] = lane_change("laneChangeStarting", "left")
  assert screen.run(1 / 60)[0] == 30


def test_a_silent_selfdrived_lights_the_screen(screen):
  screen.run(300)
  with patch.object(type(screen.state.sm), 'alive', {'selfdriveState': False}):
    assert screen.run(1 / 60) == (round(daylight_level(NIGHT, 30.0)), 0)


def test_hand_set_brightness_other_cars_and_parked_stay_as_they_are(screen):
  screen.run(300)
  screen.device._display_preferences = screen.native.DisplayPreferences(enabled=True, driving_brightness=55)
  assert screen.run(120) == (55, 0)
  screen.device._display_preferences = screen.native.DisplayPreferences()
  screen.state.CP = NS(carFingerprint="RAM_1500_5TH_GEN")
  assert screen.run(120) == (round(daylight_level(NIGHT, 18.0)), 0)
  screen.state.CP = None
  assert screen.run(120) == (round(daylight_level(NIGHT, 18.0)), 0)
  screen.state.CP = NS(carFingerprint=night_screen.NIGHT_CAR)
  screen.state.started = False
  assert screen.run(120) == (65, 0)
  screen.device._awake = False
  assert screen.run(1) == (0, 0)


def test_the_camera_gone_falls_back_to_the_parked_brightness(screen):
  screen.run(300)
  screen.state.light_sensor = -1
  assert screen.run(120) == (65, 0)
