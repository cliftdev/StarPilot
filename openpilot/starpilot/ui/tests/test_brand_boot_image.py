import os

from openpilot.starpilot.ui import brand


def _png(path, width=2160, height=1080, extra=b""):
  ihdr = width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00"
  path.write_bytes(b"\x89PNG\r\n\x1a\n" + (13).to_bytes(4, "big") + b"IHDR" + ihdr + b"\x00\x00\x00\x00" + extra)
  return path


def test_display_name():
  assert brand.DISPLAY_NAME == "RamPilot"


def test_missing_override_keeps_stock(tmp_path):
  assert brand.boot_image_override(str(tmp_path / "boot.png")) is None


def test_valid_png_is_used(tmp_path):
  p = _png(tmp_path / "boot.png")
  assert brand.boot_image_override(str(p)) == str(p)


def test_non_png_is_ignored(tmp_path):
  p = tmp_path / "boot.png"
  p.write_bytes(b"GIF89a" + b"\x00" * 64)
  assert brand.boot_image_override(str(p)) is None


def test_symlink_is_ignored(tmp_path):
  real = _png(tmp_path / "real.png")
  link = tmp_path / "boot.png"
  os.symlink(real, link)
  assert brand.boot_image_override(str(link)) is None


def test_oversize_is_ignored(tmp_path):
  p = _png(tmp_path / "boot.png", extra=b"\x00" * (brand.BOOT_IMAGE_MAX_BYTES + 1))
  assert brand.boot_image_override(str(p)) is None


def test_absurd_dimensions_are_ignored(tmp_path):
  p = _png(tmp_path / "boot.png", width=0, height=1080)
  assert brand.boot_image_override(str(p)) is None
  p = _png(tmp_path / "boot2.png", width=100000, height=1080)
  assert brand.boot_image_override(str(p)) is None


def test_directory_is_ignored(tmp_path):
  (tmp_path / "boot.png").mkdir()
  assert brand.boot_image_override(str(tmp_path / "boot.png")) is None
