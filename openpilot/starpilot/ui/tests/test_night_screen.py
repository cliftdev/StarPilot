import importlib.util
import math
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import pytest

from openpilot.cereal import log, messaging
from openpilot.cereal.services import SERVICE_LIST
from opendbc.car.structs import CarParams, CarState
from openpilot.selfdrive.selfdrived import events
from openpilot.starpilot.ui import calm_notices, night_screen
from openpilot.starpilot.ui.appearance_preferences import OnroadAppearance
from openpilot.starpilot.ui.calm_notices import STEER_OR_PENDING
from openpilot.starpilot.ui.night_screen import NightScreen, daylight_level, needs_light, target_level
from openpilot.starpilot.ui.onroad_state import AlertSize, BorderSignals, OnroadAlert, OnroadState, SpeedLimitObservation

NAMES = {value: name for name, value in log.OnroadEvent.EventName.schema.enumerants.items()}
NIGHT = 15.0  # % exposure of the wide camera, median behind this truck's headlights with the sun 12 degrees down


def drive(screen, exposures, start=0.0, step=0.05):
  levels = []
  for index, exposure in enumerate(exposures):
    levels.append(screen.update(exposure, start + index * step))
  return levels


def message(alert_type="", size="none", status="normal", sound="none", text="", enabled=True):
  state = log.SelfdriveState.new_message()
  state.enabled = enabled
  state.alertType, state.alertSize, state.alertStatus, state.alertSound = alert_type, size, status, sound
  state.alertText1 = text
  return state


def lane_change(state="off", direction="none"):
  return NS(meta=NS(laneChangeState=state, laneChangeDirection=direction))


def car(left=False, right=False, signal=None):
  return NS(leftBlindspot=left, rightBlindspot=right, leftBlinker=signal == "left", rightBlinker=signal == "right")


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
  dark, count = set(), 0
  for kind, alert in comma_four_alerts():
    shown = message(kind, alert.alert_size, alert.alert_status, alert.audible_alert, alert.alert_text_1)
    count += 1
    if not needs_light(shown):
      dark.add(kind.split("/")[0])
      assert shown.alertStatus == "normal" and shown.alertSound == "none"
  assert count >= 155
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
  (message("preLaneChangeLeft/warning", "mid", text="Steer Left"), True),
  (message("preLaneChangeRight/warning", "mid", text="Automatic Lane Change Pending"), True),
  (message("preLaneChangeRight/warning", "mid", text="Car Detected in Blindspot"), True),
  (message("preLaneChangeLeft/warning", "mid", text="Automatic Change Unavailable"), True),
  (message("laneChangeBlocked/warning", "small", text="Car in Blindspot"), True),
])
def test_needs_light(alert, expected):
  assert needs_light(alert) is expected


@pytest.fixture(autouse=True)
def small_signs(monkeypatch):
  """No small signs, until a test or the real calm_notices.py says so."""
  monkeypatch.setattr(night_screen, "small_wordings", frozenset())


@pytest.mark.parametrize("kind, text, expected", [
  ("preLaneChangeLeft/warning", "Automatic Lane Change Pending", False),
  ("preLaneChangeRight/warning", "Automatic Lane Change Pending", False),
  ("preLaneChangeLeft/warning", "Steer Left", False),
  ("preLaneChangeRight/warning", "Steer Right", False),
  ("preLaneChangeLeft/warning", "Car Detected in Blindspot", True),
  ("preLaneChangeLeft/warning", "Automatic Change Unavailable", True),
  ("preLaneChangeLeft/warning", "Lane Change Pending", True),
  ("preLaneChangeLeft/warning", "Automatic Lane Change Pending!", True),
  ("preLaneChangeLeft/warning", "automatic lane change pending", True),
  ("preLaneChangeLeft/warning", "Steer Left to Start Lane Change Once Safe", True),
  ("preLaneChangeLeft/warning", "", True),
  ("laneChangeBlocked/warning", "Automatic Lane Change Pending", True),
  ("somethingNew/warning", "Automatic Lane Change Pending", True),
])
def test_only_these_exact_wordings_are_information_and_only_while_small(monkeypatch, kind, text, expected):
  assert needs_light(message(kind, "mid", text=text)) is True  # full size
  monkeypatch.setattr(night_screen, "small_wordings", STEER_OR_PENDING)
  assert needs_light(message(kind, "mid", text=text)) is expected
  assert needs_light(message(kind, "mid", status="userPrompt", text=text)) and needs_light(message(kind, "mid", sound="prompt", text=text))


BRIGHT = round(daylight_level(NIGHT, 30.0))  # what openpilot shows without a night mode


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
  state = NS(started=True, light_sensor=100.0 - NIGHT, CP=NS(carFingerprint=night_screen.NIGHT_CAR))
  state.sm = Messages(selfdriveState=message(), carState=car(), modelV2=lane_change(), carControl=NS(latActive=True))
  state.sm.alive = {'selfdriveState': True}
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
  return NS(device=device, state=state, run=run, native=native, clock=clock, graphics=graphics)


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
  assert screen.run(1 / 60) == (BRIGHT, 0)
  screen.state.sm['selfdriveState'] = message()
  assert screen.run(1 / 60)[0] == 30


def test_a_car_beside_the_truck_lights_the_screen_when_the_signal_points_at_it(screen):
  """The screen warns with a red edge by itself, also when selfdrived shows nothing or only "changing lanes"."""
  screen.run(300)
  screen.state.sm['carState'] = car(left=True, right=True)
  assert screen.run(1 / 60)[0] == 30  # passing traffic: no signal, no lane change
  for beside, model in ((car(left=True, signal="left"), lane_change()), (car(right=True, signal="right"), lane_change()),
                        (car(left=True), lane_change("preLaneChange", "left")), (car(right=True), lane_change("laneChangeStarting", "right"))):
    screen.state.sm['carState'], screen.state.sm['modelV2'] = beside, model
    assert screen.run(1 / 60) == (BRIGHT, 0)
    screen.state.sm['carState'] = car(left=not beside.leftBlindspot, right=not beside.rightBlindspot, signal="left" if beside.leftBlinker else None)
    screen.state.sm['modelV2'] = model if model.meta.laneChangeState != "off" else lane_change()
    assert screen.run(1 / 60)[0] == 30  # the car is on the other side


@pytest.mark.parametrize("enabled, alert, model", [
  (True, message("preLaneChangeRight/warning", "mid", text="Steer Right"), lane_change("preLaneChange", "right")),
  (False, message(enabled=False), lane_change("preLaneChange", "left")),  # only the steering is on: the screen draws "steer left" itself
])
def test_steer_left_or_right_lights_the_screen_at_once(screen, enabled, alert, model):
  screen.run(300)
  screen.state.sm['selfdriveState'], screen.state.sm['modelV2'] = alert, model
  assert screen.run(1 / 60) == (BRIGHT, 0) and screen.run(30) == (BRIGHT, 0)
  screen.state.sm['selfdriveState'], screen.state.sm['modelV2'] = message("laneChange/warning", "small", enabled=enabled), lane_change("laneChangeStarting")
  assert screen.run(1 / 60)[0] == 30  # changing lanes is plain information
  screen.state.sm['selfdriveState'], screen.state.sm['modelV2'] = message(enabled=False), model
  screen.state.sm['carControl'].latActive = False
  assert screen.run(5)[0] == 30  # nothing is steering, so nothing is asked


CARS = {None: (False, False), "left": (True, False), "right": (False, True)}


def pictures(screen, calm, text, seconds, beside=None, kind=None, on=True):
  """What the driver sees, picture by picture, from the real brightness and the real small signs, in the screen's own order."""
  kind = kind or ("laneChange/warning" if text == "Changing Lanes" else "preLaneChangeLeft/warning")
  screen.state.sm['selfdriveState'] = message(kind, "mid", text=text) if text else message()
  screen.state.sm['modelV2'] = lane_change("laneChangeStarting" if text == "Changing Lanes" else "preLaneChange" if text else "off", "left")
  screen.state.sm['carState'] = car(*CARS[beside], signal="left")
  seen = []
  for _ in range(round(seconds * 60)):
    brightness = screen.run(1 / 60)
    alert = OnroadAlert(AlertSize.MID, text, alert_type=kind) if text else OnroadAlert()
    view = OnroadState(True, True, 30.0, 112.0, SpeedLimitObservation(), appearance=OnroadAppearance(calm_notices=on), alert=alert,
                       observed_ns=int(screen.clock.now * 1e9), border_signals=BorderSignals(True, False, *CARS[beside]))
    seen.append((brightness, "small" if calm.take(view)[1] is not None else "full" if text else ""))
  return seen


AUTOMATIC = (("Steer Left", .05), ("Automatic Lane Change Pending", .95), ("Changing Lanes", 5.0), ("", 1.0))


def test_the_screen_stays_dark_through_an_automatic_lane_change(screen):
  calm = calm_notices.CalmNotices(Mock())
  dark = screen.run(300)
  pictures(screen, calm, "", .1)
  for _ in range(3):
    seen = [picture for text, seconds in AUTOMATIC for picture in pictures(screen, calm, text, seconds)]
    assert {brightness for brightness, _ in seen} == {dark}
    assert "full" not in {size for _, size in seen}


@pytest.mark.parametrize("full_size, on", [(True, True), (False, False)])
def test_at_full_size_the_lane_change_notices_are_as_bright_as_before(screen, monkeypatch, full_size, on):
  monkeypatch.setattr(calm_notices, "PENDING_FULL_SIZE", full_size)
  calm = calm_notices.CalmNotices(Mock())
  screen.run(300)
  pictures(screen, calm, "", .1, on=on)
  for text, seconds in AUTOMATIC[:2]:
    seen = pictures(screen, calm, text, seconds, on=on)
    assert {brightness for brightness, _ in seen} == {(BRIGHT, 0)}
  assert {size for _, size in seen} == {"full"}


def test_a_steer_that_waits_is_bright_as_soon_as_it_is_at_full_size(screen):
  calm = calm_notices.CalmNotices(Mock())
  dark = screen.run(300)
  pictures(screen, calm, "", .1)
  seen = pictures(screen, calm, "Steer Left", 5)
  full = [size for _, size in seen].index("full")
  assert full <= 20 and {size for _, size in seen[full:]} == {"full"}
  assert {brightness for brightness, _ in seen[:full]} == {dark}
  assert {brightness for brightness, _ in seen[full + 1:]} == {(BRIGHT, 0)}  # the brightness of a picture is set before it is drawn


@pytest.mark.parametrize("before", ["Steer Left", "Automatic Lane Change Pending"])
def test_a_car_that_appears_in_the_last_second_is_bright_and_full_size_in_the_first_picture(screen, before):
  calm = calm_notices.CalmNotices(Mock())
  dark = screen.run(300)
  pictures(screen, calm, "", .1)
  assert set(pictures(screen, calm, before, .1)) == {(dark, "small")}
  assert set(pictures(screen, calm, before, .1, beside="right")) == {(dark, "small")}  # the other side is no reason
  assert set(pictures(screen, calm, before, .1, beside="left")) == {((BRIGHT, 0), "full")}  # the old words still stand
  for kind, text in (("laneChangeBlocked/warning", "Car in Blindspot"), (None, "Car Detected in Blindspot"), (None, "Automatic Change Unavailable"),
                     (None, "Lane Change Pending"), (None, "something new")):
    for beside in ("left", None):
      pictures(screen, calm, before, .05)
      assert set(pictures(screen, calm, text, .5, beside=beside, kind=kind)) == {((BRIGHT, 0), "full")}
  pictures(screen, calm, "Automatic Lane Change Pending", 1 / 60)
  assert set(pictures(screen, calm, "Automatic Lane Change Pending", .5)) == {(dark, "small")}  # gone again


def test_an_error_in_the_small_signs_brings_the_light_back(screen):
  calm = calm_notices.CalmNotices(Mock())
  screen.run(300)
  pictures(screen, calm, "Automatic Lane Change Pending", .2)
  with patch.object(calm_notices, "notice_for", side_effect=RuntimeError("broken")):
    seen = pictures(screen, calm, "Automatic Lane Change Pending", .2)
  assert {size for _, size in seen} == {"full"} and {brightness for brightness, _ in seen[1:]} == {(BRIGHT, 0)}
  assert set(pictures(screen, calm, "Automatic Lane Change Pending", .2)) == {((BRIGHT, 0), "full")}


def test_a_silent_selfdrived_lights_the_screen(screen):
  screen.run(300)
  screen.state.sm.alive['selfdriveState'] = False
  assert screen.run(1 / 60) == (BRIGHT, 0)


def test_hand_set_brightness_other_cars_and_parked_stay_as_they_are(screen):
  screen.run(300)
  screen.device._display_preferences = screen.native.DisplayPreferences(enabled=True, driving_brightness=55)
  assert screen.run(120) == (55, 0)
  screen.device._display_preferences = screen.native.DisplayPreferences()
  screen.state.CP = NS(carFingerprint="RAM_1500_5TH_GEN")
  assert screen.run(120) == (round(daylight_level(NIGHT, 18.0)), 0)
  for unknown in (None, NS(carFingerprint="", notCar=False), NS(carFingerprint="MOCK", notCar=False)):
    screen.state.CP = unknown
    assert screen.run(120) == (BRIGHT, 0)  # not known yet, or not recognized: as before
  screen.state.CP = NS(carFingerprint=night_screen.NIGHT_CAR)
  screen.state.started = False
  assert screen.run(120) == (65, 0)
  screen.device._awake = False
  assert screen.run(1) == (0, 0)


class Before:
  """The brightness of the version without any night mode, picture by picture."""
  def __init__(self):
    from openpilot.common.filter_simple import FirstOrderFilter
    self.filter = FirstOrderFilter(65, 10.0, 1 / 60)

  def update(self, light):
    level = 65
    if light >= 0:
      level = 30 + 70 * (light / 903.3 if light <= 8 else ((light + 16.0) / 116.0) ** 3)
    return round(self.filter.update(level))


# every way the light reading can fail or go wrong, as ui_state.light_sensor
READINGS = {"fine": 100.0 - NIGHT, "camera silent or invalid": -1, "not a number": math.nan, "covered camera": 0.0, "blinded camera": 100.0}


class Messages(dict):
  """Empty messages of every kind, enough for the alerts that a function words from them."""
  def __missing__(self, key):
    self[key] = getattr(messaging.new_message(key, 1 if key in ("pandaStates", "onroadEvents") else None), key)
    return self[key]

  @property
  def data(self):
    return self


def comma_four_alerts():
  """(event/type, alert) for everything selfdrived can show on a comma four, where several have other words than on a PC."""
  spec = importlib.util.spec_from_file_location("events_on_a_comma_four", events.__file__)
  module = importlib.util.module_from_spec(spec)
  with patch.object(type(events.HARDWARE), "get_device_type", return_value="mici"):
    spec.loader.exec_module(module)
    for event, types in module.EVENTS.items():
      for kind, alert in types.items():
        if not isinstance(alert, module.Alert):
          sm = Messages()
          sm.alive = sm.valid = sm.freq_ok = dict.fromkeys(SERVICE_LIST, True)
          alert = alert(CarParams.new_message(), CarState.new_message(), sm, False, 100, log.LongitudinalPersonality.standard)
        if int(alert.alert_size):
          yield f"{NAMES[event]}/{kind}", alert


def warnings():
  """Every alert that isn't plain information, with selfdrived's own wordings and what the screen shows by itself."""
  for name, alert in comma_four_alerts():
    if name.split("/")[0] not in night_screen.INFORMATION and alert.alert_text_1 not in STEER_OR_PENDING:
      yield name, {'selfdriveState': message(name, alert.alert_size, alert.alert_status, alert.audible_alert, alert.alert_text_1)}
  for text in ("Car Detected in Blindspot", "Automatic Change Unavailable", "Lane Change Pending", "other words"):
    yield text, {'selfdriveState': message("preLaneChangeLeft/warning", "mid", text=text)}
  yield "steer left, only the steering on", {'selfdriveState': message(enabled=False), 'modelV2': lane_change("preLaneChange", "left")}
  yield "red edge", {'carState': car(left=True, signal="left")}


def test_no_warning_is_darker_than_before_from_the_first_picture_on(screen, monkeypatch):
  monkeypatch.setattr(night_screen, "small_wordings", STEER_OR_PENDING)
  before = Before()
  for _ in range(300 * 60):
    before.update(screen.state.light_sensor)
  assert screen.run(300)[0] == 30
  settled = dict(screen.state.sm), before.filter.x, screen.device._brightness_filter.x, vars(screen.device._night_screen).copy()
  assert settled[1] == settled[2]
  shown = 0
  for name, messages in warnings():
    for reading, light in READINGS.items():
      screen.state.sm.update(settled[0] | messages)
      before.filter.x, screen.device._brightness_filter.x, screen.state.light_sensor = settled[1], settled[2], light
      screen.device._night_screen = NightScreen(0.0)
      vars(screen.device._night_screen).update(settled[3])
      for picture in range(60):
        expected = before.update(light)
        assert screen.run(1 / 60) >= (expected, 0) and screen.graphics._dim_alpha == 0, (name, reading, picture)
      shown += 1
  assert shown >= 150 * len(READINGS) and not screen.device._night_failed


def test_the_light_reading_fails_and_comes_back(screen):
  before = Before()
  for _ in range(300 * 60):
    before.update(screen.state.light_sensor)
  screen.run(300)
  for light in (-1, 100.0 - NIGHT, math.nan, 100.0 - NIGHT, -1):
    screen.state.light_sensor = light
    first = screen.run(1 / 60)
    assert first[0] >= before.update(light) - 1 and first[1] == 0  # no darker without the reading, and no jump down when it is back
    screen.run(5)
    for _ in range(5 * 60):
      before.update(light)
  assert screen.run(120) == (65, 0)  # for good: the parked brightness


NUMBERS = ["NightScreen.brightness", "NightScreen.update", "target_level", "daylight_level"]
FAULTS = [(name, RuntimeError("broken")) for name in (*NUMBERS, "NightScreen", "warns", "needs_light", "asks_to_steer", "car_beside")]


@pytest.mark.parametrize("broken, fault", FAULTS + [(name, value) for name in NUMBERS for value in (math.nan, math.inf, None)] +
                         [("NightScreen.brightness", value) for value in (-1.0, 5.0, 101.0)])
def test_an_error_in_the_night_screen_leaves_the_brightness_of_before(screen, broken, fault):
  before = Before()
  for _ in range(300 * 60):
    before.update(screen.state.light_sensor)
  screen.run(300)
  screen.state.light_sensor = 99.9 if broken == "daylight_level" else screen.state.light_sensor
  if broken == "NightScreen":
    screen.device._night_screen = None
  owner, name = (NightScreen, broken.split(".")[1]) if "." in broken else (night_screen, broken)
  with (patch.object(owner, name, **({"side_effect": fault} if isinstance(fault, Exception) else {"return_value": fault})),
        patch.object(screen.native.cloudlog, "exception") as noted):
    for _ in range(120):
      expected = before.update(screen.state.light_sensor)
      screen.run(1 / 60)
      assert (screen.device._brightness_target, screen.graphics._dim_alpha) == (expected, 0)
    if screen.device._night_failed:
      noted.assert_called_once()  # not sixty times a second
    assert screen.device._night_failed or not isinstance(fault, Exception)
  if isinstance(fault, Exception):
    assert screen.run(5) == (screen.device._brightness_target, 0)  # and it stays that way


def test_the_camera_gone_falls_back_to_the_parked_brightness(screen):
  screen.run(300)
  screen.state.light_sensor = -1
  assert screen.run(120) == (65, 0)
