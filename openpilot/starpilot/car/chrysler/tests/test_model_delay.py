import ast
from pathlib import Path
from types import SimpleNamespace

from opendbc.car.chrysler.values import CAR
from openpilot.starpilot.car.chrysler.model_delay import PER_MODEL_EXTRA_DELAY_S, RAM_HD_MODEL_EXTRA_DELAY_S, seconds


def cp(fingerprint, **kw):
  return SimpleNamespace(carFingerprint=fingerprint, notCar=kw.get("notCar", False), dashcamOnly=kw.get("dashcamOnly", False))


def test_only_the_ram_hd_gets_extra_model_delay():
  assert seconds(cp(CAR.RAM_HD_5TH_GEN)) == RAM_HD_MODEL_EXTRA_DELAY_S == .38
  for other in (CAR.RAM_1500_5TH_GEN, CAR.JEEP_GRAND_CHEROKEE, "TOYOTA_RAV4_TSS2", "mock"):
    assert seconds(cp(other)) == 0.


def test_dashcam_or_not_car_gets_none():
  assert seconds(cp(CAR.RAM_HD_5TH_GEN, dashcamOnly=True)) == 0.
  assert seconds(cp(CAR.RAM_HD_5TH_GEN, notCar=True)) == 0.
  assert seconds(object()) == 0.


def test_modeld_adds_it_to_the_model_delay_and_controlsd_does_not():
  root = Path(__file__).resolve().parents[4]
  modeld = (root / "selfdrive/modeld/modeld.py").read_text()
  controlsd = (root / "selfdrive/controls/controlsd.py").read_text()
  ast.parse(modeld)
  delay_line = next(line for line in modeld.splitlines() if line.strip().startswith('lat_delay = sm["lateralDelay"]'))
  assert delay_line.rstrip().endswith("+ ram_hd_tau")
  assert "ram_hd_model_delay(CP, ram_hd_model_id)" in modeld
  assert "model_delay" not in controlsd   # the controller and Lane Centering keep lagd's delay


def test_extra_delay_is_per_model():
  hd = cp(CAR.RAM_HD_5TH_GEN)
  assert seconds(hd, "opv93") == PER_MODEL_EXTRA_DELAY_S["opv93"] == 0.
  assert seconds(hd, "wmi1123") == PER_MODEL_EXTRA_DELAY_S["wmi1123"] == 0.
  for model_id in ("op523", "cheddar", None, ""):
    assert seconds(hd, model_id) == RAM_HD_MODEL_EXTRA_DELAY_S
  assert seconds(cp(CAR.RAM_1500_5TH_GEN), "wmi1123") == 0.
