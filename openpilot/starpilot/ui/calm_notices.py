"""Comma four: notices that only confirm what the driver just did become a small sign, and the road stays visible.

The little screen draws every alert over its full height. On this truck's drives two thirds of the time it was covered went
to pure information: "Changing Lanes", "Steer Left", "Reverse", "System Initializing", "Bookmark Saved". Only the notices
listed here are drawn small, only with exactly this wording, and only while they are silent and ordinary. Everything else
looks as before: warnings, driver monitoring, faults, "take control", and any alert this list doesn't know. The wording
matters: selfdrived also writes "Car Detected in Blindspot" and "Automatic Change Unavailable" into the "steer left" alert.

"Steer Left" is information only while it passes: an automatic lane change starts with it for one frame of the driving model
(0.05 s in all 15 recorded ones). When it stays, the truck waits for the driver's push and won't change lanes by itself, for
example with cruise off. Then it is shown at full size as before. "Automatic Lane Change Pending" is one constant below. With a car
beside the truck on that side both are at full size at once. At night the screen stays dark for them only while they are small.

An error in here must not cost an alert or the screen: the first one switches the signs off until the display starts again.

The choice (Visuals, "small notices") is kept in a file next to the settings, as the large screen's wheel rotation is, so
an older version ignores it. Without a choice it is on in the Ram HD and off in every other car.
"""

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
import re
from typing import Any

from openpilot.common.filter_simple import FirstOrderFilter
from openpilot.common.swaglog import cloudlog
from openpilot.starpilot.saved_document import commit_exact
from openpilot.starpilot.saved_source import read_saved
from openpilot.starpilot.ui import night_screen
from openpilot.starpilot.ui.onroad_state import AlertSize, OnroadAlert, OnroadState, manual_slc_confirmation
from openpilot.starpilot.ui.presentation import BitmapFonts, FontRole, Profile
from openpilot.starpilot.ui.raylib import rl

DEFAULT_ON_CAR = "RAM_HD_5TH_GEN"
_KEY = "CalmNotices"

# "Automatic Lane Change Pending / Check surroundings; steer to confirm now": the second (up to 5 s, as set) before an automatic lane
# change. False: a small arrow with "check", and at night the screen stays dark. True: the full-size notice, bright, as before.
PENDING_FULL_SIZE = False
PENDING = "Automatic Lane Change Pending"

# (alert, its wording): (word on the sign, arrow: -1 left, 1 right, None as the turn signal, 0 no arrow)
NOTICES = {
  ("laneChange/warning", "Changing Lanes"): ("", None),
  ("preLaneChangeLeft/warning", "Steer Left"): ("steer", -1),
  ("preLaneChangeRight/warning", "Steer Right"): ("steer", 1),
  ("preLaneChangeLeft/warning", PENDING): ("check", -1),
  ("preLaneChangeRight/warning", PENDING): ("check", 1),
  ("reverseGear/permanent", "Reverse"): ("reverse", 0),
  ("selfdriveInitializing/permanent", "System Initializing"): ("starting", 0),
}
STEER_OR_PENDING = frozenset(("Steer Left", "Steer Right", PENDING))
ASKS = "steer"
ASKS_AFTER_NS = 300_000_000
BOOKMARK = "userBookmark/permanent"
BOOKMARK_TEXT = re.compile(r"(bookmark(?: #\d{1,4})?) saved")

# One place for all of them, in the sky: between the set speed (ends at 162) and the speed limit sign (starts at 326)
CENTER_X, CENTER_Y = 243, 42
MAX_WIDTH = 152
ARROW_HEIGHT = 76
TEXT_SIZE, WORD_SIZE = 32, 28
WORD_GAP = -6  # the arrow's picture has a wide, faint glow around it


class _ChoicePath:
  def __init__(self, params: Any):
    namespace = Path(params.get_param_path("OnroadCustomizations")).parent
    self.root = namespace.parent
    self.destination = self.root / f".starpilot-{namespace.name}-calm-notices"

  def get_param_path(self, key: str) -> Path:
    if key != _KEY:
      raise ValueError("Unknown notice preference")
    return self.destination


def read_choice(params: Any) -> tuple[bytes | None, bool]:
  try:
    return read_saved(_ChoicePath(params), _KEY, 1)
  except (AttributeError, OSError, TypeError, ValueError):
    return None, False


def write_choice(params: Any, on: bool, expected: bytes | None, authorized: Callable[[], bool]) -> bool:
  path = _ChoicePath(params)
  result = commit_exact(path, key=_KEY, max_bytes=1, raw=b"1" if on else b"0", expected=expected,
                        authorized=authorized, temp_prefix=".calm-notices-", lock_root=path.root)
  return result.committed and result.verified


def current_choice(params: Any, car_params: Any) -> bool:
  try:
    return calm_notices_on(*read_choice(params), car_params)
  except Exception:
    return False  # full-size alerts


def calm_notices_on(raw: bytes | None, readable: bool, car_params: Any) -> bool:
  if readable and raw in (b"0", b"1"):
    return raw == b"1"
  return getattr(car_params, "carFingerprint", None) == DEFAULT_ON_CAR


@dataclass(frozen=True)
class Notice:
  text: str = ""
  direction: int = 0  # -1 left, 1 right: a turn arrow


def notice_for(alert: OnroadAlert, state: OnroadState) -> Notice | None:
  """The small sign for a silent, ordinary notice; None keeps the alert as it is."""
  if alert.size == AlertSize.NONE or alert.critical or alert.user_prompt or alert.visual_alert != 0:
    return None
  if alert.alert_type == BOOKMARK:
    wording = BOOKMARK_TEXT.fullmatch(alert.text1.lower())
    return Notice(wording[1]) if wording else None
  if (known := NOTICES.get((alert.alert_type, alert.text1))) is None or PENDING_FULL_SIZE and alert.text1 == PENDING:
    return None
  word, direction = known
  signals = state.border_signals
  if alert.text1 in STEER_OR_PENDING and signals is not None and (signals.left_blindspot if direction < 0 else signals.right_blindspot):
    return None  # selfdrived is about to say so
  if direction is None:
    direction = 0 if signals is None else int(signals.right_blinker) - int(signals.left_blinker)
  return Notice(word, direction)


class CalmNotices:
  def __init__(self, fonts: BitmapFonts):
    self.fonts = fonts
    self._alpha = FirstOrderFilter(0.0, 0.08, 1 / 60)
    self._notice: Notice | None = None
    self._covers = False
    self._asked_ns: int | None = None
    self._failed = False

  def _guarded(self, step: Callable, otherwise: Any, *args: Any) -> Any:
    if self._failed:
      return otherwise
    try:
      return step(*args)
    except Exception:
      self._failed = True
      night_screen.small_wordings = frozenset()
      cloudlog.exception("small notices failed, every alert at full size")
      return otherwise

  def take(self, state: OnroadState) -> tuple[OnroadAlert, Notice | None]:
    """The alert left to draw at full size, and the notice to draw small instead."""
    return self._guarded(self._take_and_tell, (state.alert, None), state)

  def covers(self, x: float, y: float, width: float, height: float) -> bool:
    """Widgets that sit where the sign is drawn step aside for it, as they do for every alert."""
    return self._guarded(self._covers_place, False, x, y, width, height)

  def render(self, state: OnroadState, notice: Notice | None) -> bool:
    """False: it could not be drawn, and the alert it stands for has to be shown."""
    return self._guarded(self._render, False, state, notice)

  def _take_and_tell(self, state: OnroadState) -> tuple[OnroadAlert, Notice | None]:
    """Also tells the night screen what is drawn small, already before it comes: the brightness of a picture is set before drawing it."""
    alert, notice = self._take(state)
    small = STEER_OR_PENDING if state.appearance.calm_notices and not PENDING_FULL_SIZE else frozenset()
    night_screen.small_wordings = small if notice is not None else small - {state.alert.text1}
    return alert, notice

  def _take(self, state: OnroadState) -> tuple[OnroadAlert, Notice | None]:
    self._covers = self._notice is not None and state.alert.size == AlertSize.NONE  # still fading out
    notice = notice_for(state.alert, state) if state.appearance.calm_notices else None
    if notice is None or notice.text != ASKS:
      self._asked_ns = None
    elif self._asked_ns is None or state.observed_ns < self._asked_ns:
      self._asked_ns = state.observed_ns
    elif state.observed_ns - self._asked_ns > ASKS_AFTER_NS:
      notice = None  # it waits for the driver
    # Speed limit buttons don't work during an alert, so they mustn't appear under a small one either.
    if notice is None or manual_slc_confirmation(Profile.COMPACT, replace(state, alert=OnroadAlert())):
      return state.alert, None
    if notice == Notice():  # changing lanes with the turn signal already off: the arrow stays as it was, or it says so
      notice = Notice("", self._notice.direction) if self._notice is not None and self._notice.direction else Notice("changing lanes")
    self._covers = True
    return OnroadAlert(), notice

  def _covers_place(self, x: float, y: float, width: float, height: float) -> bool:
    return self._covers and (x < CENTER_X + MAX_WIDTH / 2 and CENTER_X - MAX_WIDTH / 2 < x + width and
                             y < CENTER_Y + ARROW_HEIGHT / 2 and CENTER_Y - ARROW_HEIGHT / 2 < y + height)

  def _render(self, state: OnroadState, notice: Notice | None) -> bool:
    if notice is not None:
      self._notice = notice
    if notice is None and state.alert.size != AlertSize.NONE:
      self._notice, self._alpha.x = None, 0.0  # a real alert took over: gone at once
    alpha = self._alpha.update(1.0 if notice is not None else 0.0)
    if self._notice is None or alpha <= 0.02:
      if notice is None:
        self._notice = None
      return True
    if self._notice.direction:
      self._arrow(self._notice, alpha)
    elif self._notice.text:
      size = TEXT_SIZE
      while size > 20 and self.fonts.measure(self._notice.text, FontRole.MEDIUM, size).width > MAX_WIDTH:
        size -= 1
      self._text(self._notice.text, size, CENTER_X - self.fonts.measure(self._notice.text, FontRole.MEDIUM, size).width / 2, alpha)
    return True

  def _arrow(self, notice: Notice, alpha: float) -> None:
    from openpilot.system.ui.lib.application import gui_app
    texture = gui_app.texture("icons_mici/onroad/turn_signal_left.png", 104, 96, flip_x=notice.direction > 0)
    width = ARROW_HEIGHT * texture.width / texture.height
    word = self.fonts.measure(notice.text, FontRole.MEDIUM, WORD_SIZE).width + WORD_GAP if notice.text else 0
    left = CENTER_X - (width + word) / 2
    rl.draw_texture_pro(texture, rl.Rectangle(0, 0, texture.width, texture.height),
                        rl.Rectangle(left if notice.direction < 0 else left + word, CENTER_Y - ARROW_HEIGHT / 2, width, ARROW_HEIGHT),
                        rl.Vector2(0, 0), 0, rl.Color(255, 255, 255, int(235 * alpha)))
    if notice.text:
      self._text(notice.text, WORD_SIZE, left + width + WORD_GAP if notice.direction < 0 else left, alpha)

  def _text(self, text: str, size: float, x: float, alpha: float) -> None:
    top, bottom = self.fonts.vertical_ink("x", FontRole.MEDIUM, size)  # the same line for every word
    y = CENTER_Y - (top + bottom) / 2
    self.fonts.draw(text, FontRole.MEDIUM, size, x + 1, y + 1, rl.Color(0, 0, 0, int(190 * alpha)))
    self.fonts.draw(text, FontRole.MEDIUM, size, x, y, rl.Color(255, 255, 255, int(230 * alpha)))
