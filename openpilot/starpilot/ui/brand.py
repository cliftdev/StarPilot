"""User-facing identity (RamPilot on the Ram HD fork), separate from upstream build metadata."""

from pathlib import Path
import re


DISPLAY_VERSION = "7.0.2"
DISPLAY_NAME = "RamPilot"

# Boot / spinner image kept on the device, not in the repo (it may carry a vehicle maker's logo). Used when it is a
# plain PNG file no larger than BOOT_IMAGE_MAX_BYTES; otherwise the bundled StarPilot image stays.
BOOT_IMAGE_OVERRIDE = "/data/rampilot/boot.png"
BOOT_IMAGE_MAX_BYTES = 4 * 1024 * 1024
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def boot_image_override(path: str | None = None) -> str | None:
  """Return the device-local boot image path if it is usable, else None."""
  p = Path(path or BOOT_IMAGE_OVERRIDE)
  try:
    if p.is_symlink() or not p.is_file():
      return None
    size = p.stat().st_size
    if size < 33 or size > BOOT_IMAGE_MAX_BYTES:
      return None
    with p.open("rb") as f:
      head = f.read(24)
  except OSError:
    return None
  if head[:8] != _PNG_MAGIC or head[12:16] != b"IHDR":
    return None
  width, height = int.from_bytes(head[16:20], "big"), int.from_bytes(head[20:24], "big")
  if not (0 < width <= 8192 and 0 < height <= 8192):
    return None
  return str(p)


def read_display_version(root: str) -> str:
  """Read an installed or staged release label without executing its source."""
  for file, name in (
    ("openpilot/starpilot/ui/brand.py", "DISPLAY_VERSION"),
    ("selfdrive/ui/lib/starpilot_version.py", "STARPILOT_DISPLAY_VERSION"),
  ):
    try:
      text = (Path(root) / file).read_text(encoding="utf-8")
    except (OSError, UnicodeError):
      continue
    versions = re.findall(rf"""^{name} = (["'])([1-9][0-9]*\.[0-9]+\.[0-9]+)\1[ \t]*$""", text, re.MULTILINE)
    if len(versions) == 1:
      return versions[0][1]
  return ""


def home_description(updater_description: str) -> str:
  """Keep branch/detail suffixes without showing the upstream base version."""
  if not updater_description:
    return DISPLAY_VERSION
  parts = updater_description.split(" / ")
  parts[0] = DISPLAY_VERSION
  return " / ".join(parts)
