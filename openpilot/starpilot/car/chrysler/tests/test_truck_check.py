"""Every install runs tools/ram_hd_check.py on the comma and goes back by itself if that fails, so it has to pass here first."""
import importlib.util
from pathlib import Path


def test_the_check_every_install_runs_on_the_comma():
  path = Path(__file__).resolve().parents[5] / "tools/ram_hd_check.py"
  spec = importlib.util.spec_from_file_location("ram_hd_check", path)
  module = importlib.util.module_from_spec(spec)
  spec.loader.exec_module(module)
  module.main()
