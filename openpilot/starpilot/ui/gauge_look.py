"""Comma four: the gauge look. Other colors and letters for what is on the screen anyway, as on a dashboard: a silver path, a silver
moon and the letters of road signs. Nothing is added, nothing is left out.

What warns or tells who steers stays as it is: the border, every alert, the driver monitoring icon, the lines beside the truck, the
torque bar, the confidence dot, the distance icon and the speed limit sign.

While an alert is drawn over the road the path below it is the usual one: alerts are see-through, and their letters stay as easy to
read as before. In the dark the silver gets weaker together with the screen's own brightness.

The path is silver only where it would be the plain green one. Experimental mode's colors, the gray path when openpilot takes the foot
off the gas, and a path color or Rainbow Road chosen in Colors & Layout stay. Nothing saved is changed: without the look the screen is
the same as before.

The choice (Visuals, "Gauge look") is a file next to the settings, as for the small notices, so an older version ignores it. It is
off without a choice and whenever the choice can't be read.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from openpilot.starpilot.saved_document import commit_exact
from openpilot.starpilot.saved_source import read_saved
from openpilot.starpilot.ui.presentation import BitmapFonts, FontRole

KEY = "GaugeLook"
STYLE = "gauge"  # in the small screen's road colors, only in memory: how strong the silver is, 1.0 by day

# Bottom, middle and top of the path. Denser ahead than the green one, which silver needs in the sun; the road still shows through.
PATH = ((220, 235, 250, 179), (220, 235, 250, 179), (220, 235, 250, 26))
# In the dark the full silver would be a large bright area, with three times the light of the green path. At 0.6 it is about the same.
NIGHT = 0.6
NIGHT_LEVEL, DAY_LEVEL = 30.0, 80.0  # brightness of the screen in %, from night_screen.py: it moves slowly, without a step
MOON = (190, 205, 220, 255)
TITLE = (240, 246, 251, 240)
TEXT = (226, 235, 243, 235)
QUIET = (138, 152, 166, 255)
# The letters are narrower than the usual ones: in one line a size more than 18 needs the same room.
MODE_SIZE = 19


class _ChoicePath:
  def __init__(self, params: Any):
    namespace = Path(params.get_param_path("OnroadCustomizations")).parent
    self.root = namespace.parent
    self.destination = self.root / f".starpilot-{namespace.name}-gauge-look"

  def get_param_path(self, key: str) -> Path:
    if key != KEY:
      raise ValueError("Unknown look preference")
    return self.destination


def read_choice(params: Any) -> tuple[bytes | None, bool]:
  try:
    return read_saved(_ChoicePath(params), KEY, 1)
  except (AttributeError, OSError, TypeError, ValueError):
    return None, False


def write_choice(params: Any, on: bool, expected: bytes | None, authorized: Callable[[], bool]) -> bool:
  path = _ChoicePath(params)
  result = commit_exact(path, key=KEY, max_bytes=1, raw=b"1" if on else b"0", expected=expected,
                        authorized=authorized, temp_prefix=".gauge-look-", lock_root=path.root)
  return result.committed and result.verified


def current_choice(params: Any) -> bool:
  return read_choice(params) == (b"1", True)


def apply(document: dict, on: bool) -> dict:
  """The saved layout, marked for the small screen's path; the saved document itself stays as it is."""
  if not on:
    return document
  roads = document["roadColors"]
  return {**document, "roadColors": {**roads, "compact": {**roads["compact"], STYLE: 1.0}}}


def road_style(style: dict, alert: bool, screen_level: float | None) -> dict:
  """The small screen's road colors for this picture. screen_level: None when the brightness doesn't follow the night curve."""
  if STYLE not in style:
    return style
  if alert:
    return {key: value for key, value in style.items() if key != STYLE}
  if screen_level is None:
    return style
  share = min(max((screen_level - NIGHT_LEVEL) / (DAY_LEVEL - NIGHT_LEVEL), 0.0), 1.0)
  return {**style, STYLE: round(NIGHT + (1.0 - NIGHT) * share, 2)}


def path(strength: float) -> list[tuple[int, int, int, int]]:
  return [(red, green, blue, round(alpha * strength)) for red, green, blue, alpha in PATH]


def role(fonts: BitmapFonts, on: bool, standard: FontRole, text: str) -> FontRole:
  """The letters for a text. Without the look nothing is asked of the fonts: the usual screen can't depend on any of this."""
  return fonts.gauge_role(standard, text) if on else standard
