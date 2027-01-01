"""Comma four: the gauge look changes the path, the moon and the letters, nothing that warns, and nothing at all while it is off."""
import ast
import copy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

import numpy as np
import pytest

from opendbc.car.structs import CarParams
from openpilot.common.params import Params
from openpilot.selfdrive.ui.mici.onroad import model_renderer
from openpilot.selfdrive.ui.ui_state import UIStatus
from openpilot.starpilot.analytics.settings import _owner_rows
from openpilot.starpilot.galaxy.onroad_layout import OnroadLayoutOwner
from openpilot.starpilot.ui import gauge_look, home, onroad, onroad_compact_widgets, startup
from openpilot.starpilot.ui.appearance_owner import AppearanceOwner
from openpilot.starpilot.ui.feature_settings_state import FeatureSettingsRequest
from openpilot.starpilot.ui.home import HomeView
from openpilot.starpilot.ui.home_state import HomeMode
from openpilot.starpilot.ui.onroad_customization import PARAM_KEY, default_document, validate_document
from openpilot.starpilot.ui.night_screen import NightScreen
from openpilot.starpilot.ui.onroad_state import OnroadAlert, OnroadState
from openpilot.starpilot.ui.presentation import USUAL_ROLES, BitmapFonts, FontRole, Profile, default_font_directory, font_filename, validate_bitmap_font
from openpilot.starpilot.ui.raylib import rl
from openpilot.starpilot.ui.runtime_snapshot import RuntimeSnapshotAdapter
from openpilot.starpilot.ui.shell import ShellMode
from openpilot.starpilot.ui.tests.test_runtime_snapshot import NOW, ui_fake
from openpilot.system.ui.lib.multilang import multilang

KEY = gauge_look.KEY
RAM = NS(carFingerprint="RAM_HD_5TH_GEN")
MODES = ("ACC - Override", "Switchback Mode", "Traffic Mode", "ACC - Experimental", "ACC - Chill", "Always On Lateral", "AOL Armed",
         "Stock ACC", "Disengaged")


@pytest.fixture(scope="module")
def fonts():
  rl.init_window(128, 128, "Gauge look")
  with BitmapFonts(Profile.COMPACT, default_font_directory()) as result:
    yield result
  rl.close_window()


def rgba(colors):
  return [(color.r, color.g, color.b, color.a) for color in colors]


# --- the choice ---

def test_off_without_a_choice_in_every_car_and_it_reaches_both_screens(tmp_path):
  ui = ui_fake()
  ui.params, ui.CP = Params(str(tmp_path)), CarParams.new_message(carFingerprint=RAM.carFingerprint)
  settings = Path(ui.params.get_param_path("IsMetric")).parent
  before = {path.name for path in settings.iterdir()}
  adapter = RuntimeSnapshotAdapter(ui)

  def on():
    adapter.invalidate_appearance()
    driving = adapter.build(ShellMode.ONROAD, now_ns=NOW).onroad
    parked = adapter.build(ShellMode.HOME, now_ns=NOW).home
    marked = gauge_look.STYLE in driving.customization["roadColors"]["compact"]
    assert driving.appearance.gauge_look == parked.gauge_look == marked
    assert gauge_look.STYLE not in driving.customization["roadColors"]["large"]
    return marked

  assert not on()
  assert not gauge_look.write_choice(ui.params, True, None, lambda: False) and not on()  # not while the settings may not be changed
  assert gauge_look.write_choice(ui.params, True, None, lambda: True) and on()
  assert not gauge_look.write_choice(ui.params, False, None, lambda: True) and on()  # someone else changed it meanwhile
  assert gauge_look.write_choice(ui.params, False, b"1", lambda: True) and not on()
  assert {path.name for path in settings.iterdir()} == before  # no new setting key: an older version has nothing to trip over


def test_the_choice_is_read_once_a_second_and_not_for_every_picture(tmp_path):
  ui = ui_fake()
  ui.params, ui.CP = Params(str(tmp_path)), CarParams.new_message(carFingerprint=RAM.carFingerprint)
  adapter = RuntimeSnapshotAdapter(ui)
  with patch.object(gauge_look, "read_choice", wraps=gauge_look.read_choice) as read:
    for picture in range(60):
      adapter.build(ShellMode.ONROAD, now_ns=NOW + picture * 16_000_000)
    assert read.call_count == 1
    adapter.build(ShellMode.ONROAD, now_ns=NOW + 1_000_000_000)
    assert read.call_count == 2


def test_whatever_is_wrong_with_the_choice_it_is_off(tmp_path):
  params = Params(str(tmp_path))
  path = gauge_look._ChoicePath(params).destination
  for content in (b"", b"0", b"x", b"11", b"\xff"):
    path.write_bytes(content)
    assert gauge_look.current_choice(params) is False
  path.write_bytes(b"1")
  assert gauge_look.current_choice(params) is True
  path.rename(path.with_name("elsewhere"))
  path.symlink_to(path.with_name("elsewhere"))
  assert gauge_look.current_choice(params) is False
  path.unlink()
  path.mkdir()
  assert gauge_look.current_choice(params) is False
  assert gauge_look.current_choice(NS()) is False


def test_the_saved_layout_is_never_changed():
  saved = default_document()
  saved["roadColors"]["compact"] = {"laneLines": "#112233FF"}
  before = copy.deepcopy(saved)
  assert gauge_look.apply(saved, False) is saved
  shown = gauge_look.apply(saved, True)
  assert saved == before
  assert shown["roadColors"] == {"large": {}, "compact": {"laneLines": "#112233FF", gauge_look.STYLE: True}}
  assert {key: value for key, value in shown.items() if key != "roadColors"} == {key: value for key, value in saved.items() if key != "roadColors"}
  with pytest.raises(ValueError):
    validate_document(shown)  # the mark can't be saved by mistake


def test_the_switch_is_on_the_comma_and_in_galaxy_but_not_in_the_statistics(tmp_path):
  params = Params(str(tmp_path))

  def row(rows):
    return next((row for row in rows if row.key == KEY), None)

  comma, phone = AppearanceOwner(params, lambda: True, car_params=lambda: RAM), AppearanceOwner(params, lambda: True)
  for owner, more in ((comma, {}), (phone, {"include_large": True})):
    current = row(owner.snapshot(Profile.COMPACT, **more).rows)
    assert (current.label, current.choices, current.value, current.default_value, current.available) == ("Gauge look", ("Off", "On"), "Off", "Off", True)
    request = FeatureSettingsRequest(key=KEY, value="On", expected=current.source)
    assert owner.apply(request) and row(owner.snapshot(Profile.COMPACT, **more).rows).value == "On"
    assert not owner.apply(request)  # an old request
    assert not owner.apply(replace(request, value="Maybe", expected=b"1"))
    assert owner.apply(replace(request, value="Off", expected=b"1"))
    gauge_look._ChoicePath(params).destination.unlink()
  assert row(comma.snapshot(Profile.LARGE).rows) is None and row(phone.snapshot(Profile.COMPACT).rows) is None
  assert KEY not in {row.key for _, row in _owner_rows(params, CarParams.new_message(carFingerprint=RAM.carFingerprint), Profile.COMPACT)}
  driving = AppearanceOwner(params, lambda: False, car_params=lambda: RAM)
  assert not row(driving.snapshot(Profile.COMPACT).rows).available
  assert not driving.apply(FeatureSettingsRequest(key=KEY, value="On", expected=None)) and not gauge_look.current_choice(params)


def test_a_damaged_choice_can_be_repaired_from_the_page(tmp_path):
  params = Params(str(tmp_path))
  gauge_look._ChoicePath(params).destination.write_bytes(b"x")
  owner = AppearanceOwner(params, lambda: True, car_params=lambda: RAM)
  broken = next(row for row in owner.snapshot(Profile.COMPACT).rows if row.key == KEY)
  assert (broken.value, broken.repair_value, broken.available) == ("Invalid saved choice", "Off", True)
  assert owner.apply(FeatureSettingsRequest(key=KEY, value="Off", expected=broken.source))
  assert gauge_look.read_choice(params) == (b"0", True)


def test_galaxy_saves_it_beside_the_layout_and_not_in_it(tmp_path):
  params = Params(str(tmp_path))
  owner = OnroadLayoutOwner(params, lambda: True)
  snapshot = owner.snapshot()
  shown = next(row for row in snapshot["display"]["rows"] if row["key"] == KEY)
  assert (shown["label"], shown["group"], shown["available"]) == ("Gauge look", "Look (Small layout)", True)
  assert shown["reason"].startswith("Silver path and road-sign letters")
  payload = {"revision": snapshot["revision"], "document": {**snapshot["document"], "display": {**snapshot["display"]["values"], KEY: "On"}}}
  saved = owner.save(payload, session_valid=lambda: True)
  assert saved["failed"] == [] and saved["display"]["values"][KEY] == "On" and gauge_look.current_choice(params)
  assert KEY.encode() not in Path(params.get_param_path(PARAM_KEY)).read_bytes() and gauge_look.STYLE not in str(saved["document"]["roadColors"])


# --- the path ---

@pytest.mark.parametrize("gauge", [False, True])
def test_only_the_plain_green_path_becomes_silver(monkeypatch, gauge):
  renderer = model_renderer.ModelRenderer.__new__(model_renderer.ModelRenderer)
  renderer._path, renderer._rect = NS(projected_points=np.ones((4, 2), dtype=np.float32)), NS(x=0, y=0, width=476, height=240)
  renderer._longitudinal_control, renderer._experimental_mode = True, False
  renderer._rainbow_path = Mock()
  renderer._exp_gradient = NS(colors=[1, 2])
  renderer._visual_status = Mock(return_value=UIStatus.ENGAGED)
  monkeypatch.setattr(model_renderer, "ui_state", NS(display_time_ns=lambda: 1, started_frame=0))
  draw = Mock()
  monkeypatch.setattr(model_renderer, "draw_polygon", draw)
  sm = Mock(valid={}, alive={})
  sm.__class__.__getitem__ = lambda _, key: NS(allowThrottle=True)

  def drawn(share=1.0, **style):
    renderer.road_style = {**style, **({gauge_look.STYLE: 1.0} if gauge else {})}
    renderer._blend_filter = Mock(x=share)
    renderer._draw_path(sm)
    return draw.call_args

  silver = drawn().kwargs["gradient"]
  assert rgba(silver.colors) == (list(gauge_look.PATH) if gauge else rgba(model_renderer.THROTTLE_COLORS))
  assert (silver.start, silver.end, silver.stops) == ((0.0, 1.0), (0.0, 0.0), [0.0, 0.5, 1.0])
  assert drawn().kwargs["gradient"] is silver  # made once, not for every picture
  # the look switched while the screen is running
  renderer.road_style = {} if gauge else {gauge_look.STYLE: 1.0}
  renderer._draw_path(sm)
  assert rgba(draw.call_args.kwargs["gradient"].colors) == (rgba(model_renderer.THROTTLE_COLORS) if gauge else list(gauge_look.PATH))

  assert rgba(drawn(0.0).kwargs["gradient"].colors) == rgba(model_renderer.NO_THROTTLE_COLORS)  # foot off the gas
  assert rgba(drawn(pathMode="color", path="#102030FF").kwargs["gradient"].colors)[0] == (16, 32, 48, 255)  # a color of the driver's own
  assert drawn(pathMode="rainbow").kwargs["gradient"] is renderer._rainbow_path.gradient()
  renderer._experimental_mode = True
  assert drawn().kwargs["gradient"] is renderer._exp_gradient
  renderer._experimental_mode = False
  renderer._visual_status.return_value = UIStatus.DISENGAGED
  assert rgba([drawn().args[2]]) == [(0, 0, 0, 90)]


def light(colors):
  """Of a path over a black road, near the truck: 1 = a white screen."""
  red, green, blue, alpha = colors[1]
  return sum(weight * (value / 255 * alpha / 255) ** 2.2 for weight, value in zip((0.2126, 0.7152, 0.0722), (red, green, blue), strict=True))


@pytest.mark.parametrize("size", list(onroad.AlertSize))
@pytest.mark.parametrize("gauge", [False, True])
def test_under_every_alert_the_path_is_the_usual_one(gauge, size):
  """Through the screen program's own call for the small screen: what it hands to the path for a picture."""
  from openpilot.starpilot.ui import runtime_app
  saved = validate_document(default_document())
  state = OnroadState(True, True, 25.0, 100.0, None, customization=gauge_look.apply(saved, gauge),
                      alert=OnroadAlert(size=size, text1="a", text2="b"))
  camera, device = Mock(), NS(night_level=None)
  with patch.object(runtime_app, "BitmapFonts"), patch.object(runtime_app, "PiPRenderer"), patch.object(runtime_app, "native_device", device), \
       patch.object(runtime_app, "ShellView", side_effect=InterruptedError) as shell:
    with pytest.raises(InterruptedError):
      runtime_app.StarShellSession(Profile.COMPACT, camera)
    for level, strength in ((None, 1.0), (99.0, 1.0), (25.0, gauge_look.NIGHT)):
      device.night_level = level
      shell.call_args.kwargs["camera_layer"](None, state)
      silver = {gauge_look.STYLE: strength} if gauge and size == onroad.AlertSize.NONE else {}
      assert camera.render_camera_model_layer.call_args.kwargs["road_style"] == {**saved["roadColors"]["compact"], **silver}
  assert saved == validate_document(default_document())


def test_the_silver_gets_weaker_with_the_screen_and_without_a_step():
  def strength(level):
    return gauge_look.road_style({gauge_look.STYLE: 1.0}, False, level)[gauge_look.STYLE]

  levels = [strength(level / 10) for level in range(180, 1001)]  # all the night curve can say
  assert levels[0] == gauge_look.NIGHT and levels[-1] == 1.0 and strength(None) == 1.0
  assert all(0 <= after - before <= 0.011 for before, after in zip(levels, levels[1:], strict=False))
  green = light(rgba(model_renderer.THROTTLE_COLORS))
  assert light(gauge_look.path(1.0)) > 2.5 * green  # by day it has to stand up to the sun
  assert green < light(gauge_look.path(gauge_look.NIGHT)) < 1.7 * green


def test_the_night_curve_is_only_followed_while_the_screen_follows_it():
  from openpilot.selfdrive.ui.ui_state import Device
  device = Device.__new__(Device)
  assert device.night_level is None
  device._night_screen = curve = NightScreen(25.0)
  before = dict(vars(curve))
  assert device.night_level == 25.0
  assert device._night_screen is curve and vars(curve) == before  # looked at, not touched
  device._night_failed = True
  assert device.night_level is None


def test_the_silver_is_not_the_gray_of_a_foot_off_the_gas():
  gray = rgba(model_renderer.NO_THROTTLE_COLORS)
  assert light(gauge_look.PATH) > 2.5 * light(gray)


def test_the_road_still_shows_through_the_silver():
  assert all(alpha <= 0.71 * 255 for *_, alpha in gauge_look.PATH) and gauge_look.PATH[2][3] <= 0.11 * 255


def test_the_large_screen_keeps_its_letters():
  fonts = Mock(profile=Profile.LARGE)
  fonts.measure.return_value, fonts.vertical_ink.return_value = NS(width=10, height=10), (0, 10)
  view = onroad.OnroadView.__new__(onroad.OnroadView)
  view.fonts, view._under_notice, view.projection_viewport = fonts, lambda *_: False, None
  state = NS(customization=default_document(), alert=NS(size=onroad.AlertSize.NONE), reverse_driver_camera=False,
             appearance=NS(camera_view=None, gauge_look=True))
  state.customization["layouts"]["large"][onroad.MODE_WIDGET]["enabled"] = True
  with patch.object(onroad, "driving_mode_description", return_value="ACC - Chill"), patch.object(onroad, "slc_action_occludes", return_value=False):
    view._driving_mode(state)
  assert {call.args[1:3] for call in fonts.draw.call_args_list} == {(FontRole.SEMI_BOLD, 40)}
  fonts.gauge_role.assert_not_called()


def test_what_warns_or_tells_who_steers_does_not_know_the_look():
  folder = Path(gauge_look.__file__).parent
  native = Path(model_renderer.__file__).parent
  for path in (folder / "onroad_border.py", folder / "onroad_torque.py",
               folder / "onroad_alerts.py", folder / "onroad_lane_alerts.py", folder / "onroad_dm.py", folder / "calm_notices.py", folder / "followed_car.py",
               native / "alert_renderer.py", native / "driver_state.py", native / "torque_bar.py", native / "confidence_ball.py"):
    assert "gauge" not in path.read_text(encoding="utf-8").lower(), path.name

  def uses(module):
    return {node.name for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8")))
            if isinstance(node, ast.FunctionDef) and "gauge_look" in ast.unparse(node)}
  assert uses(model_renderer) == {"_draw_path"}  # not the lane lines
  assert uses(onroad) == {"_driving_mode"}  # not the border, and nothing on the large screen
  assert uses(onroad_compact_widgets) == {"render_max_speed", "_conditional", "_chill_icon"}  # not the dot, the wheel or the distance icon


@pytest.mark.parametrize("gauge", [False, True])
def test_the_moon_is_silver_on_both_screens_only_with_the_look(monkeypatch, gauge):
  driving, parked = Mock(), Mock()
  monkeypatch.setattr(onroad_compact_widgets, "draw_moon", driving)
  monkeypatch.setattr(home, "draw_moon", parked)
  rail = onroad_compact_widgets.MiciSidebarWidgets.__new__(onroad_compact_widgets.MiciSidebarWidgets)
  rail.fonts = None
  state = NS(appearance=NS(gauge_look=gauge), visual_preview=None, conditional_configured=None, conditional_effective=None, experimental_enabled=False)
  for name in ("stop_active", "stop_observed", "curve_controlling", "conditional_status"):
    monkeypatch.setattr(onroad_compact_widgets, name, Mock(return_value=None))
  rail._conditional(rl.Rectangle(476, 80, 60, 80), state)
  view = HomeView.__new__(HomeView)
  view.fonts, view._text, view._icon, view._measure = Mock(), Mock(), Mock(), Mock(return_value=NS(width=10))
  view._compact(NS(version="7", branch="a", commit_date="Sep 30", network="none", network_strength=0, model_label="b", gauge_look=gauge,
                   bluetooth="", mode=HomeMode.CHILL, gpu_present=False, gpu_state="disconnected", jetlink="off", recording_audio=False))
  for moon in (driving, parked):
    color = moon.call_args.args[1]
    assert (rgba([color])[0] == gauge_look.MOON) if gauge else color is None


@pytest.mark.parametrize("gauge", [False, True])
def test_max_has_the_new_letters_and_the_set_speed_keeps_its_own(monkeypatch, gauge):
  monkeypatch.setattr(onroad_compact_widgets.rl, "draw_circle_gradient", Mock())
  hud = onroad_compact_widgets.CompactHudRenderer.__new__(onroad_compact_widgets.CompactHudRenderer)
  hud.fonts, hud._set_speed_opacity = Mock(), Mock(return_value=1.0)
  hud.fonts.measure.return_value = NS(width=100)
  hud.fonts.gauge_role.return_value = FontRole.GAUGE
  hud.render_max_speed(NS(observed_ns=1, cruise_kph=112.0, metric=False, customization=default_document(), appearance=NS(gauge_look=gauge)))
  assert {call.args[0]: call.args[1] for call in hud.fonts.draw.call_args_list} == {
    "70": FontRole.SET_SPEED, "MAX": FontRole.GAUGE if gauge else FontRole.SEMI_BOLD}


# --- the letters ---

def test_the_letters_are_the_reviewed_files_and_are_not_needed_to_start(monkeypatch):
  filename = font_filename(Profile.COMPACT, FontRole.GAUGE)
  path = default_font_directory() / filename
  validate_bitmap_font(path)
  points = {int(line.split("id=")[1].split()[0]) for line in path.read_text().splitlines() if line.startswith("char id=")}
  assert set(range(32, 127)) <= points and {ord("•"), ord("…")} <= points
  checked = []
  monkeypatch.setattr(startup, "validate_bitmap_font", lambda file: checked.append(file.name))
  startup.validate_fonts(Profile.COMPACT, None)
  assert checked and filename not in checked
  assert set(USUAL_ROLES) == set(FontRole) - {FontRole.GAUGE}


def test_off_asks_nothing_of_the_fonts_and_loads_nothing(fonts):
  assert gauge_look.role(None, False, FontRole.ROMAN, "MAX") == FontRole.ROMAN
  assert font_filename(Profile.COMPACT, FontRole.GAUGE) not in fonts._fonts


@pytest.mark.parametrize("failure", ["file", "graphics memory", "no letters", "later"])
def test_letters_that_fail_cost_only_the_letters(fonts, failure):  # fonts: one window for all tests in this file
  def fail(answer):
    def step(*args):
      tries.append(args)
      if isinstance(answer, Exception):
        raise answer
      return answer
    return step

  tries: list = []
  with BitmapFonts(Profile.COMPACT, default_font_directory()) as own:
    if failure == "file":
      broken = patch("openpilot.starpilot.ui.presentation.validate_bitmap_font", side_effect=fail(ValueError("differs from the reviewed file")))
    elif failure == "later":
      broken = patch.object(own, "covers", side_effect=fail(RuntimeError("closed")))
    else:  # Raylib doesn't raise: it answers with a font without a texture, or without letters
      empty = NS(texture=NS(id=0 if failure == "graphics memory" else 77), glyphCount=0 if failure == "no letters" else 103)
      broken = patch.object(rl, "load_font", side_effect=fail(empty))
    with broken:
      assert [gauge_look.role(own, True, FontRole.SEMI_BOLD, "MAX") for _ in range(3)] == [FontRole.SEMI_BOLD] * 3
    assert len(tries) == 1  # not again for every picture
    assert gauge_look.role(own, True, FontRole.SEMI_BOLD, "MAX") == FontRole.SEMI_BOLD
    own.draw("MAX", FontRole.SEMI_BOLD, 36, 0, 0)


def test_the_letters_are_loaded_once_for_all_pictures(fonts):
  with BitmapFonts(Profile.COMPACT, default_font_directory()) as own, patch.object(rl, "load_font", wraps=rl.load_font) as load:
    for text in ("MAX", "ACC - Chill", "MAX", "StarPilot") * 50:
      assert gauge_look.role(own, True, FontRole.SEMI_BOLD, text) == FontRole.GAUGE
      own.draw(text, FontRole.GAUGE, 20, 0, 0)
  assert load.call_count == 1


def test_a_text_with_one_letter_too_many_is_drawn_as_before(fonts):
  assert gauge_look.role(fonts, True, FontRole.SEMI_BOLD, "ACC - Chill") == FontRole.GAUGE
  assert gauge_look.role(fonts, True, FontRole.ROMAN, "Modèle") == FontRole.ROMAN
  assert gauge_look.role(fonts, True, FontRole.ROMAN, "モデル") == FontRole.ROMAN


def test_no_text_of_any_language_needs_more_room_than_today(fonts):
  """The driving mode as it is really drawn: how many lines, how wide, how high."""
  before = multilang._language
  view = onroad.OnroadView.__new__(onroad.OnroadView)
  view.fonts, view._under_notice = fonts, lambda *_: False
  state = NS(customization=default_document(), alert=NS(size=onroad.AlertSize.NONE), reverse_driver_camera=False,
             appearance=NS(camera_view=None, gauge_look=False))
  state.customization["layouts"]["compact"][onroad.MODE_WIDGET]["enabled"] = True
  changed = 0

  def drawn(text, gauge):
    state.appearance.gauge_look = gauge
    calls = []
    with (patch.object(onroad, "driving_mode_description", return_value=text), patch.object(onroad, "slc_action_occludes", return_value=False),
          patch.object(fonts, "draw", side_effect=lambda text, role, size, x, y, *_, **__: calls.append((text, role, size, x, y)))):
      view._driving_mode(state)
    lines = {text: (role, size) for text, role, size, _, _ in calls}
    return lines, max(fonts.measure(text, role, size).width for text, (role, size) in lines.items()), max(size for _, size in lines.values())

  try:
    for language in multilang.languages.values():
      multilang._language = language
      multilang.setup()
      for mode in MODES:
        (usual, width, size), (gauge, gauge_width, gauge_size) = drawn(mode, False), drawn(mode, True)
        assert len(gauge) <= len(usual), (language, mode)
        assert gauge_width <= max(width, 164), (language, mode)
        assert gauge_size == size or len(gauge) == 1 and gauge_size == gauge_look.MODE_SIZE, (language, mode)
        changed += gauge != usual
      role = gauge_look.role(fonts, True, FontRole.SEMI_BOLD, "MAX")
      assert fonts.measure("MAX", role, 36).width <= fonts.measure("MAX", FontRole.SEMI_BOLD, 36).width, language
    assert changed > len(MODES)
  finally:
    multilang._language = before
    multilang.setup()


def test_without_the_look_the_parked_screen_is_drawn_as_before(fonts):
  view = HomeView.__new__(HomeView)
  view.fonts, view._text, view._icon = fonts, Mock(), Mock(side_effect=InterruptedError)
  state = NS(version="7.0.2", branch="ram-hd", commit_date="Dec 31", network="none", network_strength=0, model_label="Cheddar", gauge_look=False)
  with pytest.raises(InterruptedError):
    view._compact(state)
  date_x = 6 + fonts.measure("7.0.2  ram-hd", FontRole.ROMAN, 30).width + 16
  assert [(*call.args[:5], *rgba(call.args[5:])) for call in view._text.call_args_list] == [
    ("StarPilot", FontRole.BRAND, 64, 6, 8, (255, 255, 255, 229)),
    ("7.0.2  ram-hd", FontRole.ROMAN, 30, 6, 98, (130, 130, 130, 255)),
    ("Dec 31", FontRole.ROMAN, 30, date_x, 98, (130, 130, 130, 255)),
    ("Cheddar", FontRole.ROMAN, 30, 6, 140, (255, 255, 255, 229)),
  ]


@pytest.mark.parametrize("gauge", [False, True])
def test_long_names_on_the_home_screen_stay_inside(fonts, gauge):
  view = HomeView.__new__(HomeView)
  view.fonts, view._text, view._icon = fonts, Mock(), Mock(side_effect=InterruptedError)
  state = NS(version="7.0.2-beta-candidate", branch="a-branch-with-quite-a-long-name-that-goes-on", commit_date="Sep 30", network="none", network_strength=0,
             model_label="Wonderfully Wide Model Name MMMM • 0123456/Another Wonderfully Wide Name WWWW • 7654321", gauge_look=gauge)
  with pytest.raises(InterruptedError):
    view._compact(state)
  rows = {}
  for text, role, size, x, y, _ in (call.args for call in view._text.call_args_list):
    assert x + fonts.measure(text, role, size).width <= 536, text
    assert (role == FontRole.GAUGE) == gauge, text
    rows.setdefault(y, []).append((x, x + fonts.measure(text, role, size).width))
  version, date = sorted(rows[98])
  assert version[1] < date[0]

  view._text.reset_mock()
  name = "Wonderfully Wide Model Name MM • 0123456"
  with pytest.raises(InterruptedError):
    view._compact(NS(**{**vars(state), "model_label": name}))
  text, _, size, *_ = next(call.args for call in view._text.call_args_list if call.args[4] == 140)
  assert text == name and 22 <= size < 30  # a little too long: smaller, not cut
