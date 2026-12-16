import ast
import math
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from opendbc.car.chrysler.values import CAR
from openpilot.starpilot.car.chrysler import heading_damper as hd

X = np.linspace(0.0, 100.0, 33)
V = 30.0
DT = 0.01


def cp(fingerprint, **kw):
  return SimpleNamespace(carFingerprint=fingerprint, notCar=kw.get("notCar", False), dashcamOnly=kw.get("dashcamOnly", False))


def model(offset=0.0, heading=0.0, curvature=0.0, probs=(1.0, 0.9, 0.9, 1.0), stds=(0.1, 0.1, 0.1, 0.1), lane_change=0, width=3.6):
  centre = offset + heading * X + 0.5 * curvature * X * X
  return SimpleNamespace(laneLines=[None, SimpleNamespace(x=list(X), y=list(centre - width / 2)),
                                    SimpleNamespace(x=list(X), y=list(centre + width / 2)), None],
                         laneLineProbs=list(probs), laneLineStds=list(stds), meta=SimpleNamespace(laneChangeState=lane_change))


def settle(damper, seconds, yaw=0.0, engaged=True, lanes=True, **kw):
  out = 0.0
  for n in range(int(round(seconds / DT))):
    if lanes and n % 5 == 0:
      assert damper.vision(model(**kw))
    out = damper.update(DT, V, yaw, 0.0, 0.0, 0.0, engaged)
  return out


def test_only_the_ram_hd():
  assert hd.supported(cp(CAR.RAM_HD_5TH_GEN))
  for other in (CAR.RAM_1500_5TH_GEN, CAR.JEEP_GRAND_CHEROKEE, "TOYOTA_RAV4_TSS2", "mock"):
    assert not hd.supported(cp(other))
  assert not hd.supported(cp(CAR.RAM_HD_5TH_GEN, dashcamOnly=True))
  assert not hd.supported(cp(CAR.RAM_HD_5TH_GEN, notCar=True))
  assert not hd.supported(object())


def test_passes_the_request_through_until_it_has_lanes_and_is_engaged():
  d = hd.HeadingDamper()
  assert d.update(DT, V, 0.05, 0.0, 0.0, 1.23e-3, True) == 1.23e-3   # no lane lines yet
  d = hd.HeadingDamper()
  assert settle(d, 3.0, yaw=0.02, engaged=False) == 0.0             # lanes, but not engaged
  d = hd.HeadingDamper()
  d.vision(model())
  assert d.update(DT, 10.0, 0.02, 0.0, 0.0, 0.0, True) == 0.0       # below 15 m/s


def test_centred_straight_and_steady_is_no_correction():
  assert abs(settle(hd.HeadingDamper(), 5.0)) < 1e-9


@pytest.mark.parametrize("sign", (1.0, -1.0))
def test_correction_opposes_the_trucks_own_turn(sign):
  # lane straight and centred, the gyro says the truck is turning: damp it (the gyro rate and curvature share a sign)
  out = settle(hd.HeadingDamper(), 1.0, yaw=sign * 0.01)
  assert sign * out < 0.0
  assert abs(out) * V * V < 0.5


@pytest.mark.parametrize("sign", (1.0, -1.0))
def test_correction_turns_toward_the_lane_heading(sign):
  # the lane runs off to one side (heading in the lane lines' y sign): turn toward it
  out = settle(hd.HeadingDamper(), 2.0, heading=sign * 0.01)
  assert sign * out > 0.0


def test_poor_lanes_are_ignored_and_the_correction_fades_out():
  d = hd.HeadingDamper()
  for bad in (model(probs=(1, 0.5, 0.9, 1)), model(stds=(0.1, 0.1, 0.4, 0.1)), model(lane_change=1), model(width=2.4),
              model(width=5.0)):
    assert not d.vision(bad)
  assert not d.initialized
  on = settle(d, 2.0, yaw=0.01)
  assert abs(on) > 0.0
  # lanes stop: after 0.5 s the damper fades with a 0.5 s time constant
  outs = [d.update(DT, V, 0.01, 0.0, 0.0, 0.0, True) for _ in range(300)]
  assert abs(outs[-1]) < 0.05 * abs(on)
  # disengaging fades it too, without a step
  d = hd.HeadingDamper()
  on = settle(d, 2.0, yaw=0.01)
  first = d.update(DT, V, 0.01, 0.0, 0.0, 0.0, False)
  assert abs(first - on) < 0.05 * abs(on)


def test_size_and_rate_limits():
  d = hd.HeadingDamper()
  prev_accel = 0.0
  for n in range(600):
    if n % 5 == 0:
      d.vision(model())
    out = d.update(DT, V, 0.5, 0.0, 0.0, 0.0, True)   # absurd yaw rate
    assert abs(out) * V * V * hd.PG <= hd.LIMIT + 1e-9
    assert abs(d.accel - prev_accel) <= hd.JERK * DT + 1e-12
    prev_accel = d.accel
  assert abs(out) * V * V * hd.PG == pytest.approx(hd.LIMIT, rel=1e-4)


def test_non_finite_inputs_pass_through_and_reset():
  d = hd.HeadingDamper()
  settle(d, 1.0, yaw=0.01)
  assert d.update(DT, V, math.nan, 0.0, 0.0, 1e-3, True) == 1e-3
  assert not d.initialized
  assert d.update(DT, math.inf, 0.0, 0.0, 0.0, 2e-3, True) == 2e-3


def test_calms_a_lagged_heading_blind_lane_keeper():
  """A toy of the HD's sway: a 'model' that sees the whole offset but a fifth of the heading, 0.3 s late, steering a
  truck whose curvature follows the command with a 0.5 s lag. It weaves; the damper settles it."""
  def run(damped):
    d = hd.HeadingDamper() if damped else None
    y, psi, k_act, k_prev, base, hist, ys = 0.5, 0.0, 0.0, 0.0, 0.0, [], []
    for n in range(12000):
      hist.append((y, psi))
      if n % 5 == 0:
        py, ppsi = hist[max(0, len(hist) - 31)]
        base = (0.03 * py + 0.25 * 0.2 * V * ppsi) / (V * V)
        if d:
          d.vision(model(offset=y, heading=psi))
      yaw = V * hd.PG * k_act
      cmd = d.update(DT, V, yaw, k_act, k_prev, base, True) if d else base
      k_prev = cmd
      k_act += (cmd - k_act) * DT / 0.5
      psi -= yaw * DT
      y += V * psi * DT
      ys.append(y)
    return float(np.std(ys[6000:]))
  plain, damped = run(False), run(True)
  assert plain > 0.05
  assert damped < plain / 3


def test_controlsd_adds_it_after_lane_centering_and_before_the_clip():
  root = Path(__file__).resolve().parents[4]
  source = (root / "selfdrive/controls/controlsd.py").read_text()
  ast.parse(source)
  assert "self.heading_damper = HeadingDamper() if heading_damper_supported(self.CP) else None" in source
  lane = source.index("self.last_lane_centering_result = result")
  hook = source.index("new_desired_curvature = heading_damper.update(")
  clip = source.index("self.desired_curvature, curvature_limited = clip_curvature(")
  assert lane < hook < clip
  assert "self.sm['deviceMotion'].angularVelocityDevice.z" in source
  assert "self.sm.valid['deviceMotion']" in source


def test_telemetry_record_replays_the_correction():
  import json
  d = hd.HeadingDamper()
  out = settle(d, 2.0, yaw=0.01)
  t = d.telemetry()
  json.dumps(t)   # goes to the drive log as JSON
  assert t["init"] and t["engaged"] and t["curv_in"] == 0.0 and t["curv_out"] == out
  assert t["corr_accel"] == pytest.approx(out * V * V, abs=1e-5)
  assert set(t) == {"e", "h", "k_lane", "accel", "weight", "since_vision", "init", "engaged", "curv_in", "curv_out", "corr_accel", "zeta", "h_wash", "h_wash_amax", "h_mean", "ki", "ki_target", "trim"}


def test_controlsd_logs_one_record_per_model_frame_and_modeld_logs_the_delay():
  root = Path(__file__).resolve().parents[4]
  source = (root / "selfdrive/controls/controlsd.py").read_text()
  hook = source.index("new_desired_curvature = heading_damper.update(")
  log = source.index('cloudlog.event("ram_hd_heading_damper"')
  assert hook < log < source.index("previous_curvature = self.desired_curvature")
  assert "if self.sm.updated['modelV2'] and CC.latActive:" in source[hook:log]
  modeld = (root / "selfdrive/modeld/modeld.py").read_text()
  assert 'cloudlog.warning(f"ram_hd_model_delay:' in modeld


def test_damping_is_per_driving_model():
  d = hd.HeadingDamper()
  assert d.zeta == hd.ZETA and d.model_id is None
  assert d.set_model("opv93") and (d.zeta, d.h_wash, d.h_wash_amax, d.ki, d.ki_target) == hd.PER_MODEL_TUNING["opv93"] and d.zeta != hd.ZETA
  assert not d.set_model("opv93")
  assert d.set_model("cheddar") and (d.zeta, d.h_wash, d.h_wash_amax, d.ki, d.ki_target) == (hd.ZETA, hd.H_WASH, hd.H_WASH_AMAX, hd.KI, hd.KI_TARGET)
  assert d.set_model(None) and d.zeta == hd.ZETA
  # WMI v11 (sunnypilot's model) takes Off Policy v9's tuning
  assert d.set_model("wmi1123") and (d.zeta, d.h_wash, d.h_wash_amax, d.ki, d.ki_target) == hd.PER_MODEL_TUNING["opv93"]
  # a heading change, below the limits: the first response scales with the model's zeta (position term negligible)
  outs = {}
  for model_id in ("cheddar", "opv93"):
    d = hd.HeadingDamper()
    d.set_model(model_id)
    d.ki = d.ki_target = 0.0   # damping only (the centre trim has its own tests)
    settle(d, 1.0)
    outs[model_id] = settle(d, 0.3, heading=0.002)
  assert outs["opv93"] / outs["cheddar"] == pytest.approx(hd.PER_MODEL_TUNING["opv93"][0] / hd.ZETA, rel=0.1)
  # a model swap keeps the filter state (no reset)
  d = hd.HeadingDamper()
  settle(d, 2.0, heading=0.002)
  e, h = d.e, d.h
  d.set_model("opv93")
  assert (d.e, d.h) == (e, h) and d.initialized


def test_model_identity_record_names_the_loaded_model():
  from openpilot.starpilot.models.receipt import logged_model_load, recorded_model_message
  from openpilot.starpilot.models.status import ModelLoad, ModelVariant
  load = ModelLoad(4242, 77, 123456789, "opv93", ModelVariant.SMALL, "a" * 64, None)
  back = logged_model_load(recorded_model_message(load))
  assert back is not None and back.model_id == "opv93"
  assert logged_model_load('{"msg":{"event":"modeld.identity-unavailable","sinceMonoNs":5}}') is None


def test_controlsd_sets_the_damper_model_from_model_identity():
  root = Path(__file__).resolve().parents[4]
  source = (root / "selfdrive/controls/controlsd.py").read_text()
  assert "messaging.sub_sock('modelIdentity', conflate=True) if self.heading_damper is not None else None" in source
  hook = source.index("new_desired_curvature = heading_damper.update(")
  ident = source.index("load = logged_model_load(identity.logMessage)")
  setm = source.index("heading_damper.set_model(model_id)")
  assert "model_id = load.model_id if load is not None else None" in source[ident:setm]
  assert source.index("model_entries()") < source.index("def ", source.index("self.model_identity_sock ="))
  assert ident < setm < hook


def test_washout_lets_a_steady_heading_go_but_damps_a_change():
  # a steady turn the lane lines don't show (a gyro bias, say) keeps the heading estimate off: without the washout
  # (Cheddar) the damper pushes on it for good; with it (opv93) the push fades, and a new change is damped again at once
  late = {}
  for model_id in ("cheddar", "opv93"):
    d = hd.HeadingDamper()
    d.set_model(model_id)
    d.ki = d.ki_target = 0.0   # the washout only (the centre trim has its own tests)
    settle(d, 1.0)
    late[model_id] = settle(d, 30.0, yaw=0.002)
  assert abs(late["cheddar"]) > 1e-5
  assert abs(late["opv93"]) < 0.15 * abs(late["cheddar"])
  d = hd.HeadingDamper()
  d.set_model("opv93")
  d.ki = d.ki_target = 0.0
  settle(d, 1.0)
  settle(d, 30.0, yaw=0.002)
  again = settle(d, 0.5, yaw=0.004) - late["opv93"]
  assert np.sign(again) == np.sign(late["cheddar"]) and abs(again) > abs(late["cheddar"]) * 0.2


def test_a_tuning_change_restarts_the_washout():
  d = hd.HeadingDamper()
  d.set_model("opv93")
  settle(d, 5.0, yaw=0.002)
  assert d.h_mean_seeded
  d.set_model("cheddar")
  assert not d.h_mean_seeded
  d.set_model("opv93")
  assert not d.h_mean_seeded
  settle(d, 0.1)
  assert d.h_mean_seeded and d.h_mean == pytest.approx(d.h, abs=1e-3)


def test_model_identity_message_round_trip():
  # as ModelReceiptOwner.publish builds it (an Event carrying logMessage), through capnp bytes, as controlsd reads it
  from openpilot.cereal import log
  from openpilot.starpilot.models.receipt import logged_model_load, recorded_model_message
  from openpilot.starpilot.models.status import ModelLoad, ModelVariant

  def wire(text):
    ev = log.Event.new_message(valid=True, logMonoTime=123)
    ev.logMessage = text
    with log.Event.from_bytes(ev.to_bytes()) as back:
      assert back.which() == "logMessage"
      return logged_model_load(back.logMessage)

  load = wire(recorded_model_message(ModelLoad(4242, 77, 123456789, "opv93", ModelVariant.SMALL, "a" * 64, None)))
  assert load is not None and load.model_id == "opv93"
  assert wire('{"msg":{"event":"modeld.identity-unavailable","sinceMonoNs":5}}') is None


def test_gated_washout_holds_through_curves():
  learned = {}
  for amax in (0.0, 0.3):
    d = hd.HeadingDamper()
    d.set_model("opv93")
    d.h_wash_amax = amax
    settle(d, 5.0)                                  # straight: learns (nothing)
    before = d.h_mean
    settle(d, 10.0, curvature=1e-3, yaw=0.025)      # 0.9 m/s^2 curve, the truck turning a little less than the lane
    learned[amax] = d.h_mean - before
  # gated: only the curve's first moments (lane curvature still filtering in) are learned; ungated learns the curve
  assert abs(learned[0.0]) > 1e-3
  assert abs(learned[0.3]) < 0.2 * abs(learned[0.0])


def trimmed(ki=0.03, target=0.0):
  d = hd.HeadingDamper()
  d.set_model("opv93")
  d.ki, d.ki_target = ki, target
  return d


def test_centre_trim_leans_against_a_steady_offset_on_straights():
  # the truck held 0.15 m right of centre (lane centre to the left, +): the trim grows toward the centre, at ki * e
  d = trimmed()
  settle(d, 20.0, offset=0.15)
  e = 0.15 / hd.G_E
  assert d.trim == pytest.approx(0.03 * e * 20.0, rel=0.1) and d.trim > 0
  assert d.telemetry()["trim"] == pytest.approx(d.trim, abs=1e-5)
  # and it is part of the correction (position and heading terms are tiny here)
  assert d.accel == pytest.approx(d.trim + hd.W * hd.W * d.e, abs=0.02)
  # mirrored offset, mirrored trim
  m = trimmed()
  settle(m, 20.0, offset=-0.15)
  assert m.trim == pytest.approx(-d.trim, rel=1e-6)


def test_centre_trim_is_limited_and_off_by_default():
  d = trimmed(ki=1.0)
  settle(d, 10.0, offset=0.3)
  assert d.trim == pytest.approx(hd.KI_LIM)
  w = hd.HeadingDamper()
  w.set_model("cheddar")
  settle(w, 20.0, offset=0.15)
  assert hd.KI == 0.0 and w.trim == 0.0


def test_centre_trim_holds_in_curves_large_offsets_and_while_disengaged():
  d = trimmed()
  settle(d, 10.0, offset=0.15)
  held = d.trim
  straight = 0.03 * (0.15 / hd.G_E) * 10.0                            # what 10 s on a straight would learn
  settle(d, 10.0, offset=0.15, curvature=1e-3, yaw=V * 1e-3 * hd.PG)   # 0.9 m/s^2 curve: held (but the curvature filter's
  assert abs(d.trim - held) < 0.1 * straight                          # first moments)
  held = d.trim
  settle(d, 5.0, offset=0.6)                                          # 0.6 m off (e 0.86 m): beyond KI_EMAX, held
  assert abs(d.trim - held) < 0.02 * straight
  held = d.trim
  settle(d, 5.0, offset=0.15, engaged=False)                          # disengaged: held, not leaked
  assert d.trim == held
  d.update(DT, V, float("nan"), 0.0, 0.0, 0.0, True)                  # a reset (bad input) keeps it too
  assert d.trim == held and not d.initialized


def test_lanes_back_after_a_lane_change_restart_the_filter():
  # after a lane change the gyro-propagated offset still points at the old lane; the new lane's first frames must
  # restart the filter, not reach the heading through the cross-covariance (both the damper and the trim push on that)
  d = trimmed()
  settle(d, 5.0)
  held = d.trim
  for n in range(300):                                                # 3 s lane change: frames rejected, damper fades
    if n % 5 == 0:
      assert not d.vision(model(lane_change=1))
    d.update(DT, V, 0.0, 0.0, 0.0, 0.0, True)
  assert d.weight < 0.1
  d.e, d.h = -2.3, 0.0                                                # where the propagated filter left the old lane
  settle(d, 0.05)
  assert abs(d.e) < 0.01 and abs(d.h) < 1e-4
  settle(d, 3.0)
  assert abs(d.h) < 1e-3 and abs(d.accel) < 0.01 and d.trim == pytest.approx(held, abs=1e-4)


def test_a_model_change_clears_the_centre_trim():
  d = trimmed()
  settle(d, 10.0, offset=0.15)
  assert d.trim > 0
  d.set_model("cheddar")
  assert d.trim == 0.0 and d.ki == hd.KI


def test_centre_trim_holds_its_target_offset():
  # target 0.05: the trim holds the truck 0.05 m right of centre, so it learns nothing there and pushes from further off
  d = trimmed(target=0.05)
  settle(d, 20.0, offset=0.05 * hd.G_E)          # the camera reports G_E of a real offset
  assert abs(d.trim) < 1e-3
  settle(d, 20.0, offset=0.15 * hd.G_E)
  assert d.trim == pytest.approx(0.03 * 0.10 * 20.0, rel=0.1)


def test_off_policy_v9_trims_to_five_cm_right():
  d = hd.HeadingDamper()
  d.set_model("opv93")
  assert (d.ki, d.ki_target) == (0.03, 0.05)
  settle(d, 20.0, offset=0.16 * hd.G_E)          # the sim's steady 0.16 m right: the trim pulls toward the centre
  assert d.trim > 0.03 * 0.10 * 15.0
