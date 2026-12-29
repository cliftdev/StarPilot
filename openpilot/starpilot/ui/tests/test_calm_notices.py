"""Comma four: plain notices become a small sign, everything else keeps its full-size alert."""
from dataclasses import replace
import importlib.util
from pathlib import Path
import tempfile
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, Mock, patch

from PIL import Image, ImageChops
import pytest

from openpilot.cereal import log
from opendbc.car.structs import CarParams
from openpilot.common.params import Params
from openpilot.starpilot.lateral.lane_change_status_wire import Phase, alert_wording
from openpilot.starpilot.ui import calm_notices, night_screen
from openpilot.starpilot.ui.appearance_owner import AppearanceOwner
from openpilot.starpilot.ui.appearance_preferences import CameraViewChoice, OnroadAppearance
from openpilot.starpilot.ui.calm_notices import NOTICES, CalmNotices, Notice, calm_notices_on, current_choice, notice_for, read_choice, write_choice
from openpilot.starpilot.ui.feature_settings_state import FeatureSettingsRequest
from openpilot.starpilot.ui.navigation_state import NavigationDisplay
from openpilot.starpilot.ui.onroad import OnroadView
from openpilot.starpilot.ui.onroad_customization import default_document
from openpilot.starpilot.ui.onroad_state import AlertSize, BorderSignals, ObservationKind, OnroadAlert, OnroadState, SpeedLimitObservation
from openpilot.starpilot.ui.presentation import BitmapFonts, Profile, default_font_directory
from openpilot.starpilot.ui.raylib import rl
from openpilot.starpilot.ui.runtime_snapshot import RuntimeSnapshotAdapter
from openpilot.starpilot.ui.shell import ShellMode
from openpilot.starpilot.ui.tests.test_night_screen import comma_four_alerts
from openpilot.starpilot.ui.tests.test_runtime_snapshot import NOW, ui_fake

NAMES = {value: name for name, value in log.OnroadEvent.EventName.schema.enumerants.items()}
RAM = NS(carFingerprint="RAM_HD_5TH_GEN")
LEFT, RIGHT = BorderSignals(True, False, False, False), BorderSignals(False, True, False, False)
SIZES = (AlertSize.NONE, AlertSize.SMALL, AlertSize.MID, AlertSize.FULL)


@pytest.fixture(scope="module")
def comma_four_events():
  """The alert table as the comma four builds it: several alerts have other words there than on a PC."""
  from openpilot.selfdrive.selfdrived import events
  spec = importlib.util.spec_from_file_location("events_on_a_comma_four", events.__file__)
  module = importlib.util.module_from_spec(spec)
  with patch.object(type(events.HARDWARE), "get_device_type", return_value="mici"):
    spec.loader.exec_module(module)
  return module


@pytest.fixture(autouse=True)
def small_signs(monkeypatch):
  monkeypatch.setattr(night_screen, "small_wordings", frozenset())


def state(alert=None, **values):
  base = {"engaged": True, "camera_available": True, "speed_mps": 30.0, "cruise_kph": 112.0, "speed_limit": SpeedLimitObservation(),
          "lateral_active": True, "longitudinal_active": True, "appearance": OnroadAppearance(calm_notices=True)}
  return OnroadState(**{**base, **values}, alert=alert or OnroadAlert())


def shown(kind, text, size=AlertSize.SMALL, **values):
  return OnroadAlert(size, text, alert_type=kind, **values)


CHANGING = shown("laneChange/warning", "Changing Lanes")


def test_only_silent_ordinary_alerts_of_the_real_table_become_small(comma_four_events):
  small = set()
  for event, kinds in comma_four_events.EVENTS.items():
    for kind, alert in kinds.items():
      if not isinstance(alert, comma_four_events.Alert):
        continue
      name = f"{NAMES[event]}/{kind}"
      status = int(alert.alert_status)
      view = OnroadAlert(SIZES[int(alert.alert_size)], alert.alert_text_1, alert.alert_text_2, status == 2, name, status == 1, int(alert.visual_alert))
      if notice_for(view, state(view)) is not None:
        small.add((name, alert.alert_text_1))
        assert status == 0 and int(alert.visual_alert) == 0 and int(alert.audible_alert) == 0, name
  # everything on the list exists with exactly these words, except the automatic change, which selfdrived words itself
  automatic = {key for key in NOTICES if key[1] == "Automatic Lane Change Pending"}
  assert small == set(NOTICES) - automatic | {("userBookmark/permanent", "Bookmark Saved")}


def test_a_lane_change_that_cannot_go_ahead_stays_big():
  """selfdrived puts these words into the "steer left" alert: they must not shrink to an arrow."""
  model = NS(frameId=1, timestampEof=1, meta=NS(laneChangeDirection="left"))
  small = []
  for phase in Phase:
    with patch("openpilot.starpilot.lateral.lane_change_status_wire.fresh_for_model", return_value=True):
      wording = alert_wording(NS(phase=phase), model, 0, 0)
    if wording is not None and notice_for(shown("preLaneChangeLeft/warning", *wording[:1], AlertSize.MID), state()) is not None:
      small.append(phase)
  assert small == [Phase.WAITING_FOR_DELAY]
  for text in ("Car Detected in Blindspot", "Automatic Change Unavailable", "Lane Change Pending", "", "Changing Lanes"):
    assert notice_for(shown("preLaneChangeRight/warning", text), state()) is None
  assert notice_for(shown("laneChangeBlocked/warning", "Car in Blindspot"), state()) is None


def test_a_listed_alert_that_got_serious_stays_big():
  assert notice_for(CHANGING, state()) is not None
  for serious in ({"critical": True}, {"user_prompt": True}, {"visual_alert": 1}):
    assert notice_for(replace(CHANGING, **serious), state()) is None
  assert notice_for(replace(CHANGING, size=AlertSize.NONE), state()) is None
  assert notice_for(replace(CHANGING, alert_type="laneChange/softDisable"), state()) is None


@pytest.mark.parametrize("alert, signals, expected", [
  (CHANGING, LEFT, Notice("", -1)), (CHANGING, RIGHT, Notice("", 1)),
  (shown("preLaneChangeLeft/warning", "Steer Left"), None, Notice("steer", -1)),
  (shown("preLaneChangeRight/warning", "Automatic Lane Change Pending"), None, Notice("check", 1)),
  (shown("reverseGear/permanent", "Reverse", AlertSize.FULL), None, Notice("reverse")),
  (shown("userBookmark/permanent", "Bookmark #12 Saved"), None, Notice("bookmark #12")),
])
def test_what_the_sign_says(alert, signals, expected):
  calm = CalmNotices(Mock())
  left, notice = calm.take(state(alert, border_signals=signals))
  assert left == OnroadAlert() and notice == expected


def test_arrow_outlives_the_turn_signal_and_is_never_missing():
  calm = CalmNotices(Mock())
  with patch.object(calm, "_arrow"), patch.object(calm, "_text"):
    assert calm.take(state(CHANGING))[1] == Notice("changing lanes")
    current = state(CHANGING, border_signals=RIGHT)
    calm.render(state(), calm.take(current)[1])
    assert calm.take(state(CHANGING))[1] == Notice("", 1)


def test_switched_off_or_undecided_speed_limit_keeps_the_alert():
  calm = CalmNotices(Mock())
  current = state(CHANGING, border_signals=LEFT)
  assert calm.take(replace(current, appearance=OnroadAppearance())) == (CHANGING, None)
  # its buttons don't react during an alert, so they must not appear
  waiting = SpeedLimitObservation(kind=ObservationKind.VALID, speed_limit_mps=20.0, pending_speed_limit_mps=25.0, action_enabled=True,
                                  session_id="s", decision_id=1, presentation_id=1)
  assert calm.take(replace(current, speed_limit=waiting)) == (CHANGING, None)


def lane_change(calm, texts, start_ns=5_000_000_000):
  """(text, seconds) as recorded, at 60 pictures a second: what was small, what was full size."""
  now, seen = start_ns, []
  for text, seconds in texts:
    kind = "laneChange/warning" if text == "Changing Lanes" else "preLaneChangeLeft/warning"
    for _ in range(round(seconds * 60)):
      now += 16_666_667
      alert, notice = calm.take(state(shown(kind, text, AlertSize.MID), border_signals=LEFT, observed_ns=now))
      if (step := (text, "full" if notice is None else notice.text or "arrow")) not in seen:
        seen.append(step)
      assert (notice is None) == (alert.size == AlertSize.MID)
  return seen


def test_a_request_to_steer_that_stays_is_shown_at_full_size():
  automatic = [("Steer Left", .05), ("Automatic Lane Change Pending", .95), ("Changing Lanes", 5.0)]
  calm = CalmNotices(Mock())
  small = [("Steer Left", "steer"), ("Automatic Lane Change Pending", "check"), ("Changing Lanes", "arrow")]
  assert lane_change(calm, automatic) == small  # the truck does it by itself: nothing to do, nothing big
  waiting = [("Steer Left", 4.0), ("Changing Lanes", 5.0)]
  assert lane_change(calm, waiting, 20_000_000_000) == [("Steer Left", "steer"), ("Steer Left", "full"), ("Changing Lanes", "arrow")]
  assert lane_change(calm, automatic, 40_000_000_000) == small  # and the next one starts over
  assert lane_change(calm, automatic, 1_000_000_000) == small  # clock went back
  refused = [("Steer Left", .05), ("Automatic Change Unavailable", 2.0)]
  assert lane_change(calm, refused, 60_000_000_000) == [("Steer Left", "steer"), ("Automatic Change Unavailable", "full")]


def test_a_request_to_steer_stands_at_full_size_for_all_but_its_first_moment():
  calm, sizes = CalmNotices(Mock()), []
  for index in range(120):
    sizes.append(calm.take(state(shown("preLaneChangeRight/warning", "Steer Right", AlertSize.MID), observed_ns=10**9 + index * 16_666_667))[0].size)
  assert sizes.index(AlertSize.MID) <= 20 and set(sizes[sizes.index(AlertSize.MID):]) == {AlertSize.MID}


def test_a_real_alert_removes_the_sign_at_once():
  calm = CalmNotices(Mock())
  with patch.object(calm, "_arrow") as arrow:
    current = state(CHANGING, border_signals=LEFT)
    for _ in range(30):
      calm.render(state(), calm.take(current)[1])
    assert arrow.call_count > 25
    arrow.reset_mock()
    serious = state(shown("steerSaturated/warning", "Take Control", AlertSize.MID, user_prompt=True))
    left, notice = calm.take(serious)
    assert left == serious.alert and notice is None and not calm.covers(154, 0, 168, 44)
    calm.render(serious, notice)
    arrow.assert_not_called()


def view_of():
  """The comma four's driving view with everything around the alerts left out: only take(), the alert's own renderer and the sign."""
  fonts = Mock(profile=Profile.COMPACT, measure=lambda *_args, **_kwargs: NS(width=50, height=30))
  view = OnroadView(fonts, Path("openpilot/selfdrive/assets"), camera_layer=lambda *_: None)
  view._prepare_compact_fade = view._driving_mode = view._clock = view._weather = view._preview_badge = Mock()
  view.navigation, view.compact_sidebar, view.compact_hud = Mock(), Mock(), Mock()
  view.torque_bar, view.alert = Mock(), Mock()
  return view


@pytest.fixture
def no_graphics():
  with (patch("openpilot.starpilot.ui.onroad.rl", MagicMock()), patch("openpilot.starpilot.ui.onroad.clip"),
        patch("openpilot.starpilot.ui.onroad.render_rear_fog"), patch("openpilot.starpilot.ui.onroad.render_compact_half_borders")):
    yield


def drawn(view, current):
  """The alerts given to the alert renderer for one picture."""
  view.alert.render.reset_mock()
  view._compact(current)
  return [call.args[1] for call in view.alert.render.call_args_list if call.args[1].size != AlertSize.NONE]


def test_every_alert_that_is_not_on_the_list_reaches_the_screen_untouched(no_graphics):
  view, count = view_of(), 0
  with patch.object(CalmNotices, "_arrow"), patch.object(CalmNotices, "_text"):
    for name, alert in comma_four_alerts():
      status = int(alert.alert_status)
      real = OnroadAlert(SIZES[int(alert.alert_size)], alert.alert_text_1, alert.alert_text_2, status == 2, name, status == 1, int(alert.visual_alert))
      small = (real.alert_type, real.text1) in NOTICES or real.alert_type == "userBookmark/permanent"
      assert drawn(view, state(real)) == ([] if small else [real])
      count += not small
    for text in ("Car Detected in Blindspot", "Automatic Change Unavailable", "Lane Change Pending"):
      real = shown("preLaneChangeLeft/warning", text, AlertSize.MID)
      assert drawn(view, state(real)) == [real]
    unresponsive = OnroadAlert(AlertSize.FULL, "TAKE CONTROL IMMEDIATELY", "System Unresponsive", True)  # the screen's own
    assert drawn(view, state(unresponsive)) == [unresponsive]
  assert count >= 149


def test_a_real_alert_is_on_the_picture_exactly_as_without_small_notices():
  owns_context = not rl.is_window_ready()
  if owns_context:
    rl.init_window(128, 128, "Small notices")
  try:
    target = rl.load_render_texture(536, 240)
    real = OnroadAlert(AlertSize.FULL, "TAKE CONTROL IMMEDIATELY", "Camera Malfunction", True, "cameraMalfunction/immediateDisable")
    with BitmapFonts(Profile.COMPACT, default_font_directory()) as fonts:
      frames = []
      for calm, alert in ((True, real), (False, real), (True, OnroadAlert())):
        view = OnroadView(fonts, Path("openpilot/selfdrive/assets"), camera_layer=lambda *_: rl.draw_rectangle(0, 0, 476, 240, rl.DARKGRAY))
        frames.append(pixels(view, state(alert, appearance=OnroadAppearance(calm_notices=calm)), target))
        view.close()
    rl.unload_render_texture(target)
    assert ImageChops.difference(frames[0], frames[1]).getbbox() is None
    red = sum(1 for r, g, b in frames[0].getdata() if r > 120 and g < 60 and b < 60)
    white = sum(1 for r, g, b in frames[0].getdata() if min(r, g, b) > 200)
    assert red > 20_000 and white > 1_000, (red, white)
    assert ImageChops.difference(frames[0], frames[2]).getbbox() is not None
  finally:
    if owns_context:
      rl.close_window()


@pytest.mark.parametrize("broken", ["_take", "_covers_place", "_render", "_arrow", "_text", "notice_for", "manual_slc_confirmation"])
def test_an_error_in_the_small_notices_gives_the_full_size_alert_in_the_same_picture(broken, no_graphics):
  steer = (shown("reverseGear/permanent", "Reverse", AlertSize.FULL) if broken == "_text" else  # a sign without an arrow
           shown("preLaneChangeLeft/warning", "Steer Left", AlertSize.MID))
  view = view_of()
  view.navigation.render = lambda current: view.calm_notices.covers(154, 0, 168, 44)
  owner = CalmNotices if hasattr(CalmNotices, broken) else calm_notices
  others = [patch.object(CalmNotices, name) for name in ("_arrow", "_text") if name != broken]
  with patch.object(owner, broken, side_effect=RuntimeError("broken")), patch.object(calm_notices.cloudlog, "exception") as noted:
    for other in others:
      other.start()
    try:
      seen = [drawn(view, state(steer, border_signals=LEFT, observed_ns=10**9 + index)) for index in range(1 + 10)]
    finally:
      for other in others:
        other.stop()
    first = next(index for index, alerts in enumerate(seen) if alerts)
    assert first <= (1 if broken in ("_covers_place", "_arrow", "_text") else 0)  # its sign was still fading in, or stood
    assert all(alerts == [steer] for alerts in seen[first:])
    noted.assert_called_once()  # not sixty times a second
  # and it stays like this for other notices and real alerts
  assert drawn(view, state(CHANGING, border_signals=LEFT)) == [CHANGING]
  serious = shown("steerSaturated/warning", "Take Control", AlertSize.MID, user_prompt=True)
  assert drawn(view, state(serious)) == [serious] and not view.calm_notices.covers(154, 0, 168, 44)


def test_an_unreadable_choice_gives_full_size_alerts():
  for broken in ("read_choice", "calm_notices_on"):
    with patch.object(calm_notices, broken, side_effect=RuntimeError("broken")):
      assert current_choice(None, RAM) is False


@pytest.mark.parametrize("text", ["Steer {}", "Automatic Lane Change Pending"])
@pytest.mark.parametrize("side", ["Left", "Right"])
def test_a_car_on_that_side_brings_the_full_size_at_once(text, side):
  notice = shown(f"preLaneChange{side}/warning", text.format(side), AlertSize.MID)
  for left, right in ((False, False), (True, False), (False, True), (True, True)):
    current = state(notice, border_signals=BorderSignals(side == "Left", side == "Right", left, right))
    assert (notice_for(notice, current) is None) == (left if side == "Left" else right)


@pytest.mark.parametrize("full_size", [False, True])
def test_the_automatic_change_is_one_constant(full_size):
  pending = shown("preLaneChangeRight/warning", "Automatic Lane Change Pending", AlertSize.MID)
  with patch.object(calm_notices, "PENDING_FULL_SIZE", full_size):
    alert, notice = CalmNotices(Mock()).take(state(pending))
    assert (alert, notice) == ((pending, None) if full_size else (OnroadAlert(), Notice("check", 1)))
    assert notice_for(CHANGING, state()) is not None
  assert calm_notices.PENDING_FULL_SIZE is False


def test_the_sign_fades_out():
  calm = CalmNotices(Mock())
  with patch.object(calm, "_arrow") as arrow:
    for _ in range(30):
      calm.render(state(), calm.take(state(CHANGING, border_signals=LEFT))[1])
    arrow.reset_mock()
    for _ in range(60):
      calm.render(state(), calm.take(state())[1])
    assert 5 < arrow.call_count < 40 and not calm.covers(154, 0, 168, 44)
    assert arrow.call_args_list[0].args[1] > arrow.call_args_list[-1].args[1]


def pixels(view, current, target, frames=40):
  for index in range(frames):
    current = replace(current, observed_ns=1_000_000_000 + index * 16_666_667)
    rl.begin_texture_mode(target)
    rl.clear_background(rl.BLACK)
    view.render(current)
    rl.end_texture_mode()
  image = rl.load_image_from_texture(target.texture)
  try:
    rl.image_flip_vertical(image)
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / "frame.png"
      rl.export_image(image, str(path))
      with Image.open(path) as frame:
        return frame.convert("RGB")
  finally:
    rl.unload_image(image)


def test_the_road_speed_sign_and_steering_stay_on_the_screen():
  document = default_document()
  document["layouts"]["compact"]["driving_mode_descriptions"]["enabled"] = True
  plain = state(customization=document, speed_limit=SpeedLimitObservation(kind=ObservationKind.VALID, speed_limit_mps=31.29))
  notice = replace(plain, alert=shown("reverseGear/permanent", "Reverse", AlertSize.FULL))
  owns_context = not rl.is_window_ready()
  if owns_context:
    rl.init_window(128, 128, "Small notices")
  try:
    target = rl.load_render_texture(536, 240)
    with BitmapFonts(Profile.COMPACT, default_font_directory()) as fonts:
      frames = []
      for current in (plain, notice):
        view = OnroadView(fonts, Path("openpilot/selfdrive/assets"), camera_layer=lambda *_: rl.draw_rectangle(0, 0, 476, 240, rl.DARKGRAY))
        view.alert.render = Mock()
        frames.append(pixels(view, current, target))
        assert view.alert.render.call_args.args[1] == OnroadAlert()
        view.close()
    rl.unload_render_texture(target)
    changed = ImageChops.difference(*frames).point(lambda value: 255 if value > 3 else 0)
    left, top, right, bottom = changed.getbbox()  # the word took the place of the driving mode line, and nothing else moved
    assert left >= 154 and right <= 322 and bottom <= 80 and right - left > 60
  finally:
    if owns_context:
      rl.close_window()


def test_sign_fits_between_the_set_speed_and_the_speed_limit():
  owns_context = not rl.is_window_ready()
  if owns_context:
    rl.init_window(128, 128, "Small notices")
  try:
    with BitmapFonts(Profile.COMPACT, default_font_directory()) as fonts:
      calm = CalmNotices(fonts)
      texts = [Notice(word, direction or 1 if not word else direction or 0) for word, direction in NOTICES.values()]
      with (patch.object(fonts, "draw") as draw, patch.object(rl, "draw_texture_pro") as picture,
            patch("openpilot.system.ui.lib.application.gui_app.texture", return_value=NS(width=104, height=96))):
        for notice in [*texts, Notice("bookmark #1234"), Notice("changing lanes")]:
          draw.reset_mock()
          picture.reset_mock()
          for _ in range(30):
            calm.render(state(), notice)
          if notice.text:
            text, role, size, x, y, _color = draw.call_args.args
            assert size >= 20 and x >= 163 and x + fonts.measure(text, role, size).width <= 325 and y >= 4, notice
          if notice.direction:
            place = picture.call_args.args[2]
            assert 154 <= place.x and place.x + place.width <= 331 and place.y >= 4 and place.y + place.height <= 82, notice
          assert bool(notice.text) == draw.called and bool(notice.direction) == picture.called
  finally:
    if owns_context:
      rl.close_window()


def test_the_navigation_card_gives_way_to_the_sign_as_to_an_alert():
  view = OnroadView(Mock(profile=Profile.COMPACT), Path("openpilot/selfdrive/assets"))
  current = state(navigation=NavigationDisplay(("drive", 1), "Main Street", "turn", "left", 300.0, 5000.0, 600.0))
  assert view.navigation.bounds(current) is not None
  view.calm_notices.take(replace(current, alert=CHANGING))
  assert view.navigation.bounds(current) is None
  view.calm_notices.take(current)
  assert view.navigation.bounds(current) is not None


def test_driver_camera_and_every_other_view_draw():
  owns_context = not rl.is_window_ready()
  if owns_context:
    rl.init_window(128, 128, "Small notices")
  try:
    target = rl.load_render_texture(536, 240)
    with BitmapFonts(Profile.COMPACT, default_font_directory()) as fonts:
      for camera in CameraViewChoice:
        view = OnroadView(fonts, Path("openpilot/selfdrive/assets"), camera_layer=lambda *_: None)
        view.alert.render = Mock()
        pixels(view, state(shown("reverseGear/permanent", "Reverse", AlertSize.FULL), engaged=False, reversing=True,
                           appearance=OnroadAppearance(calm_notices=True, camera_view=camera)), target, frames=3)
        view.close()
    rl.unload_render_texture(target)
  finally:
    if owns_context:
      rl.close_window()


def test_on_in_the_ram_hd_and_off_in_other_cars_without_a_choice():
  assert calm_notices_on(None, True, RAM) and calm_notices_on(None, False, RAM)
  for other in (None, NS(carFingerprint="RAM_1500_5TH_GEN"), NS()):
    assert not calm_notices_on(None, True, other)
  assert not calm_notices_on(b"0", True, RAM)
  assert calm_notices_on(b"1", True, None)
  assert calm_notices_on(b"x", True, RAM) and not calm_notices_on(b"x", True, None)


def test_choice_is_a_file_beside_the_settings_and_reaches_the_screen(tmp_path):
  ui = ui_fake()
  ui.params, ui.CP = Params(str(tmp_path)), CarParams.new_message(carFingerprint=RAM.carFingerprint)
  before = {path.name for path in Path(ui.params.get_param_path("IsMetric")).parent.iterdir()}
  adapter = RuntimeSnapshotAdapter(ui)

  def on():
    adapter.invalidate_appearance()
    return adapter.build(ShellMode.ONROAD, now_ns=NOW).onroad.appearance.calm_notices

  assert on()
  assert not write_choice(ui.params, False, None, lambda: False) and on()  # not while the settings may not be changed
  assert write_choice(ui.params, False, None, lambda: True) and not on()
  assert not write_choice(ui.params, True, None, lambda: True)  # someone else changed it meanwhile
  assert read_choice(ui.params) == (b"0", True)
  assert write_choice(ui.params, True, b"0", lambda: True) and on()
  assert {path.name for path in Path(ui.params.get_param_path("IsMetric")).parent.iterdir()} == before  # no new setting key


def test_the_switch_is_on_the_commas_own_page_only(tmp_path):
  params = Params(str(tmp_path))
  owner = AppearanceOwner(params, lambda: True, car_params=lambda: RAM)

  def row(source=owner, profile=Profile.COMPACT):
    return next((row for row in source.snapshot(profile).rows if row.key == "CalmNotices"), None)

  assert row().value == row().default_value == "On" and row().available
  request = FeatureSettingsRequest(key="CalmNotices", value="Off", expected=row().source)
  assert owner.apply(request) and row().value == "Off"
  assert not owner.apply(request)  # an old request
  assert not owner.apply(replace(request, value="Maybe", expected=b"0"))
  assert row(profile=Profile.LARGE) is None
  assert row(AppearanceOwner(params, lambda: True)) is None
  assert calm_notices.DEFAULT_ON_CAR == RAM.carFingerprint
