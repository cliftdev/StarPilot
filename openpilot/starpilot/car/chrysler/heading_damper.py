"""Gyro heading damper for the lifted Ram 2500 HD (this fork's truck only).

Why: the truck's 5-6 s sway is the driving model's own steering loop. The model sees a sideways shift quickly but only
about a fifth of a heading change, and late, so its lane corrections have almost no heading damping; the HD's steering
lag (actual lateral accel ~0.5 s behind the request, yaw a further ~0.24 s) turns that into a sway. Lane Centering's
small correction runs in step with the model's sway and adds to it.

What: a small correction added to the desired curvature after Lane Centering, from the truck's heading relative to the
lane. A Kalman filter tracks the lane centre's offset e and the lane's heading h relative to the truck. It is propagated
at 100 Hz with the gyro (deviceMotion.angularVelocityDevice.z, clean and immediate) and the lane curvature, and corrected
at 20 Hz by the camera's lane lines (a quadratic fit of the lane centre out to XFIT m). Before acting, e and h are
predicted TP s ahead with the steering already commanded (measured curvature moving toward the last command, time
constant TC). The correction is a lateral accel W^2*e + 2*ZETA*W*v*h, rate- and size-limited, divided by v^2 and PG
(ZETA, and a heading washout, per driving model: PER_MODEL_TUNING).
With these values the position term is negligible: it is a heading damper. A driving model that holds the truck off the
lane centre on straights (Off Policy v9: ~0.16 m right, where Lane Centering's deadband leaves it) gets a centre trim
(KI): a slow integral on the offset estimate, learned on straights only and held through curves, lane changes and
disengagements, limited to KI_LIM. Signs follow the raw signals: lane-line y,
2*c2, the gyro z rate and curvature all share one sign on this truck (gyro vs curvature*v: correlation +0.94).

Tuning: optimized over 23 of the truck's engaged highway stretches offline, then checked in closed loop with the real
WMI model on re-rendered camera frames (6 runs): with Lane Centering at 1.38 and Lane offset +0.04 m, 1-8 s sway -5 to
-9%, the 1-2.5 s band flat or lower, lane position the same. Python twin: ~/comma-logs/tools/lk_ctl.py (mode "add").
"""
import math

import numpy as np

RAM_HD_FINGERPRINT = "RAM_HD_5TH_GEN"

# lane-line gate (as Lane Centering's)
MIN_LANE_PROB = 0.6
MAX_LANE_STD = 0.3
MIN_LANE_WIDTH = 2.6
MAX_LANE_WIDTH = 4.8

XFIT = 80.0          # m: lane-centre fit range
K_TAU = 0.8          # s: lane-curvature filter
G_E, G_H = 0.7, 0.292           # how much of a real offset / heading change the model's lane lines report
Q_E, Q_H = 0.002, 2.92e-5       # process noise (per s)
R_E, R_H = 0.01, 3.75e-4        # camera noise
W = 0.0757           # rad/s
ZETA = 2.567
H_WASH = 0.0         # s: heading washout time constant (0 = off)
H_WASH_AMAX = 0.0    # m/s^2: learn the steady heading only where the lane's curvature * v^2 is below this (0 = everywhere)
KI = 0.0             # m/s^3 per m: centre trim, an integral on the lane-centre offset (0 = off)
KI_LIM = 0.2         # m/s^2: the trim's size limit
KI_AMAX = 0.3        # m/s^2: the trim learns only where the lane's curvature * v^2 is below this (held through curves)
KI_EMAX = 0.5        # m: and only while the offset estimate is below this (not mid lane change or on a bad lane estimate)
KI_TARGET = 0.0      # m: where the trim holds the lane centre (+ = to the left: the truck that far right of centre)
# Tuning per driving model, for the model modeld actually loaded (closed-loop replays on 8 drives, 2026-12-13):
# Off Policy v9 (opv93) steadies with more heading damping, and the washout keeps that from holding the truck off
# centre (a steady heading estimate, from camera yaw or curve geometry, would otherwise be pushed on all the time).
# Off Policy v9 also holds the truck ~0.16 m right of centre on straights (Lane Centering's deadband leaves it): its
# centre trim (ki 0.03, about 17 s) holds it 0.05 m right instead, about where Cheddar sat; trimming to dead centre
# made the model fight harder (more 1-2.5 s wiggle). Closed loop, 12-13: centring (J) -25%, sway (J0) better.
# WMI v11 (wmi1123) with no extra model delay does best with the same values (10 drives, 2026-12-16: centring
# 3.5-9% behind v9, 27-32% less 1-2.5 s wiggle; the trim takes its +0.15 m left bias to +0.07). Other models keep the
# values above.
# model id -> (ZETA, H_WASH, H_WASH_AMAX, KI, KI_TARGET)
OFF_POLICY_V9_TUNING = (3.85, 5.0, 0.3, 0.03, 0.05)
PER_MODEL_TUNING = {"opv93": OFF_POLICY_V9_TUNING, "wmi1123": OFF_POLICY_V9_TUNING}
TP = 0.876           # s: prediction horizon
TC = 0.508           # s: measured curvature -> command time constant
LIMIT = 1.0          # m/s^2
JERK = 1.05          # m/s^3
BLEND_TAU = 0.5      # s: fade in/out
MIN_SPEED = 15.0     # m/s
FRESH_S = 0.5        # s: lane lines older than this fade the damper out
PG = 1.12            # true path curvature (camera, gyro) per steering-angle curvature on this truck
PREDICT_STEPS = 8


def tuning_for(model_id) -> tuple[float, float, float, float, float]:
  zeta, h_wash, h_wash_amax, ki, ki_target = PER_MODEL_TUNING.get(str(model_id), (ZETA, H_WASH, H_WASH_AMAX, KI, KI_TARGET))
  return float(zeta), float(h_wash), float(h_wash_amax), float(ki), float(ki_target)


def supported(cp) -> bool:
  try:
    return str(cp.carFingerprint) == RAM_HD_FINGERPRINT and not cp.notCar and not cp.dashcamOnly
  except AttributeError:
    return False


class HeadingDamper:
  def __init__(self):
    self.model_id = None
    self.zeta, self.h_wash, self.h_wash_amax, self.ki, self.ki_target = ZETA, H_WASH, H_WASH_AMAX, KI, KI_TARGET
    self.trim = 0.0   # m/s^2, kept through resets and disengagements: the steady offset it learns is the driving model's
    self.reset()

  def set_model(self, model_id) -> bool:
    """Damp for the driving model modeld loaded (from its modelIdentity record). Returns whether it changed."""
    model_id = None if model_id is None else str(model_id)
    if model_id == self.model_id:
      return False
    self.model_id = model_id
    self.zeta, self.h_wash, self.h_wash_amax, self.ki, self.ki_target = tuning_for(model_id)
    self.h_mean_seeded = False   # the washout restarts from the present heading
    self.trim = 0.0              # and the centre trim from nothing: another model has its own offset
    return True

  def reset(self):
    self.e = self.h = 0.0
    self.h_mean = 0.0
    self.h_mean_seeded = False
    self.p_ee, self.p_eh, self.p_hh = 1.0, 0.0, 1e-3
    self.initialized = False
    self.k_lane = 0.0
    self.accel = 0.0
    self.weight = 0.0
    self.since_vision = 99.0
    self.last_input = self.last_output = 0.0
    self.last_engaged = False
    self.last_v2 = 1.0

  def telemetry(self) -> dict:
    """One record per model frame for the drive log (cloudlog -> logMessage in the rlog): enough to replay the damper."""
    return {"e": round(self.e, 5), "h": round(self.h, 7), "k_lane": round(self.k_lane, 8), "accel": round(self.accel, 5),
            "weight": round(self.weight, 4), "since_vision": round(min(self.since_vision, 99.0), 3), "init": self.initialized,
            "engaged": self.last_engaged, "curv_in": self.last_input, "curv_out": self.last_output, "zeta": self.zeta, "h_wash": self.h_wash, "h_wash_amax": self.h_wash_amax,
            "h_mean": round(self.h_mean, 7), "ki": self.ki, "ki_target": self.ki_target, "trim": round(self.trim, 5),
            "corr_accel": round((self.last_output - self.last_input) * self.last_v2, 5)}

  def vision(self, model) -> bool:
    """Camera update, once per new modelV2. Returns whether the lane lines qualified."""
    try:
      if int(model.meta.laneChangeState.raw if hasattr(model.meta.laneChangeState, "raw") else model.meta.laneChangeState) != 0:
        return False
      probs, stds = model.laneLineProbs, model.laneLineStds
      if not (probs[1] > MIN_LANE_PROB and probs[2] > MIN_LANE_PROB and stds[1] < MAX_LANE_STD and stds[2] < MAX_LANE_STD):
        return False
      x = np.asarray(model.laneLines[1].x, dtype=float)
      l1 = np.asarray(model.laneLines[1].y, dtype=float)
      l2 = np.asarray(model.laneLines[2].y, dtype=float)
    except (AttributeError, IndexError, TypeError, ValueError):
      return False
    if len(x) < 3 or len(l1) != len(x) or len(l2) != len(x) or not (np.isfinite(l1).all() and np.isfinite(l2).all()):
      return False
    if not MIN_LANE_WIDTH < float(l2[0] - l1[0]) < MAX_LANE_WIDTH:
      return False
    sel = x <= XFIT
    if np.count_nonzero(sel) < 3:
      return False
    xs = x[sel]
    c0, c1, c2 = np.linalg.lstsq(np.vstack([np.ones_like(xs), xs, xs * xs]).T, (l1[sel] + l2[sel]) / 2, rcond=None)[0]
    if not self.initialized or self.since_vision > FRESH_S:
      # first lanes, or lanes back after a gap (a lane change: the gyro-propagated offset still points at the old lane,
      # about a lane width away, and a Kalman update would push that through the cross-covariance into the heading):
      # start again from the camera
      self.e, self.h = c0 / G_E, c1 / G_H
      self.p_ee, self.p_eh, self.p_hh = R_E, 0.0, R_H
      self.k_lane = 2 * c2
      self.initialized = True
    else:
      # 2x2 Kalman update, measurement z = diag(G_E, G_H) @ [e, h] + noise
      s11 = G_E * G_E * self.p_ee + R_E
      s12 = G_E * G_H * self.p_eh
      s22 = G_H * G_H * self.p_hh + R_H
      det = s11 * s22 - s12 * s12
      i11, i12, i22 = s22 / det, -s12 / det, s11 / det
      # K = P @ Hm @ inv(S)
      ph11, ph12 = self.p_ee * G_E, self.p_eh * G_H
      ph21, ph22 = self.p_eh * G_E, self.p_hh * G_H
      k11, k12 = ph11 * i11 + ph12 * i12, ph11 * i12 + ph12 * i22
      k21, k22 = ph21 * i11 + ph22 * i12, ph21 * i12 + ph22 * i22
      r1, r2 = c0 - G_E * self.e, c1 - G_H * self.h
      self.e += k11 * r1 + k12 * r2
      self.h += k21 * r1 + k22 * r2
      # P = (I - K @ Hm) @ P
      a11, a12 = 1.0 - k11 * G_E, -k12 * G_H
      a21, a22 = -k21 * G_E, 1.0 - k22 * G_H
      p_ee = a11 * self.p_ee + a12 * self.p_eh
      p_eh = a11 * self.p_eh + a12 * self.p_hh
      p_he = a21 * self.p_ee + a22 * self.p_eh
      p_hh = a21 * self.p_eh + a22 * self.p_hh
      self.p_ee, self.p_eh, self.p_hh = p_ee, 0.5 * (p_eh + p_he), p_hh
      self.k_lane += (2 * c2 - self.k_lane) * min(1.0, 0.05 / max(K_TAU, 0.05))
    self.since_vision = 0.0
    return True

  def update(self, dt, v_ego, yaw_rate, measured_curvature, previous_curvature, desired_curvature, engaged) -> float:
    """At 100 Hz: the desired curvature with the damping correction added (unchanged when not engaged)."""
    values = (dt, v_ego, yaw_rate, measured_curvature, previous_curvature, desired_curvature)
    if not all(math.isfinite(float(value)) for value in values):
      self.reset()
      return desired_curvature
    v = max(float(v_ego), 1.0)
    self.last_v2 = v * v
    self.last_engaged = bool(engaged)
    self.last_input = desired_curvature
    if self.initialized:
      # predict: e += v*h*dt, h += (v*k_lane - yaw)*dt; P = F P F' + Q
      self.e += v * self.h * dt
      self.h += (v * self.k_lane - yaw_rate) * dt
      f = v * dt
      p_ee = self.p_ee + 2 * f * self.p_eh + f * f * self.p_hh
      p_eh = self.p_eh + f * self.p_hh
      self.p_ee, self.p_eh, self.p_hh = p_ee + Q_E * dt, p_eh, self.p_hh + Q_H * dt
    self.since_vision += dt
    want = 1.0 if (engaged and self.initialized and self.since_vision < FRESH_S and v > MIN_SPEED) else 0.0
    self.weight += (want - self.weight) * dt / BLEND_TAU
    e, h = self.e, self.h
    tau = TP / PREDICT_STEPS
    for j in range(PREDICT_STEPS):
      k = previous_curvature + (measured_curvature - previous_curvature) * math.exp(-(j + 0.5) * tau / TC)
      e += v * h * tau
      h += v * (self.k_lane - PG * k) * tau
    if self.h_wash > 0:   # damp heading changes only (washout)
      # with H_WASH_AMAX: the steady heading is learned on straights only and held through curves, so a long curve's
      # heading isn't remembered past its exit (that pushed the truck off centre for ~10 s after it)
      straight = self.h_wash_amax <= 0 or abs(self.k_lane) * v * v < self.h_wash_amax
      if not self.h_mean_seeded and straight:   # from the first update after a reset or a tuning change
        self.h_mean, self.h_mean_seeded = self.h, True
      if self.h_mean_seeded:
        if straight:
          self.h_mean += (self.h - self.h_mean) * dt / self.h_wash
        h -= self.h_mean
    if self.ki > 0 and want > 0:   # centre trim: learn the model's steady offset from the lane centre on straights
      e_t = self.e - self.ki_target
      if abs(self.k_lane) * v * v < KI_AMAX and abs(e_t) < KI_EMAX:
        self.trim = min(max(self.trim + self.ki * e_t * dt, -KI_LIM), KI_LIM)
    target = min(max(W * W * (e - self.ki_target) + 2 * self.zeta * W * v * h + self.trim, -LIMIT), LIMIT)
    step = JERK * dt
    self.accel += min(max(target - self.accel, -step), step)
    self.last_output = desired_curvature + self.weight * self.accel / (v * v * PG)
    return self.last_output
