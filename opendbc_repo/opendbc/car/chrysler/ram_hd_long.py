"""RamPilot gas/brake for the Ram 2500 HD (stock-ACC truck, camera-side DAS_3).

The truck's camera (DASM) keeps running its adaptive cruise: on/off, the set speed, the dash, the distance bars,
stop-and-go and collision braking all stay stock. While openpilot is engaged above about 20 mph, the comma stages the
engine-torque or brake request it wants (this module) and the panda writes those values into each camera DAS_3 frame
as it forwards it, keeping the camera's counter (chrysler_ram_hd_long.h). If the comma stops staging, the camera's own
frames pass unchanged within two frames, so any fault falls back to stock cruise.

Truck model, fit on 22.7 h of Dalton's stock-ACC driving (comma-logs tools/rp_study/long_plant.py, R^2 0.92):
  a = kp(v) * T * w / v - c0 - c2 * v^2 - g * sin(pitch)
T is the requested engine torque (Nm), w the engine speed (rad/s), v the speed (m/s). The engine follows the request
in about 0.04 s. Brake requests: truck decel ~= 0.87 * ACC_DECEL, lag about 0.25 s. The controller is the one the
following sim ran on 4.3 h of recorded traffic (tools/rp_study/sim_follow.py): plant feed-forward plus PI on
acceleration, an online mass factor (towing), brakes only when the engine alone can't slow enough, and the camera's
own mode pattern (torque -> brake directly; brake -> one coast frame -> torque). A camera brake request may be
overridden for at most a couple of seconds; after that we follow it (guard(), GUARD_*), or the camera faults.
"""
from dataclasses import dataclass

import numpy as np

DT = 0.02  # one camera DAS_3 frame, 50 Hz

# fitted truck model
KP_BP = [2.5, 7.5, 12.5, 17.5, 22.5, 27.5, 35.0]  # m/s, speed-band centres of the fit
KP_V = [9.236e-05, 1.4721e-04, 1.7427e-04, 1.9553e-04, 1.9827e-04, 2.0441e-04, 2.0528e-04]
C0, C2 = 0.1136, 2.217e-4  # rolling and air resistance
G = 9.81
BRAKE_GAIN = 0.87  # truck decel per unit of ACC_DECEL

# requests (the panda enforces the same bounds)
TORQUE_MIN, TORQUE_MAX = -90.0, 850.0  # Nm; the stock camera uses -87..822
TORQUE_RATE = 400.0  # Nm/s; stock moves at most ~225 Nm/s (p99)
TORQUE_RATE_HARD = 4000.0  # Nm/s, only when a hard stop is wanted
DECEL_REQ_MIN = -3.5  # m/s^2, ACC_DECEL; anything the camera asks beyond this is treated as emergency and passes
DECEL_RATE, DECEL_RATE_HARD = 2.5, 10.0  # m/s^3
DECEL_NONE = 3.994  # ACC_DECEL value meaning "no brake request"

# mode logic
BRAKE_BELOW_FLOOR = 0.1  # brake only when the engine alone can't slow this much more than wanted
BRAKE_ALWAYS = -1.0  # m/s^2: brake for anything harder than this
HARD = -2.0  # m/s^2: switch and ramp fast
BRAKE_DWELL_IN, BRAKE_DWELL_OUT = 0.2, 0.8  # s
I_GAIN, I_LIMIT = 0.6, 0.5
MASS_MIN, MASS_MAX, MASS_RATE = 0.8, 1.8, 0.002

# camera brake guard (2026-12-17, drive 1b0): the camera checks that the truck slows when it asks for brakes, and shuts
# ACC off with "ACC system needs service" when that is ignored too long (30 s in a row did it, 9.7 s did not). We may
# override a camera brake request only briefly (phantom brakes are short), then we follow it, ramped at our brake rate.
GUARD_MARGIN = 0.3  # ACC_DECEL units: within this of the camera's request counts as following it
GUARD_GRACE_BP = [-3.5, -2.5, -1.5]  # camera's ACC_DECEL request
GUARD_GRACE_V = [0.5, 1.0, 2.0]  # s of disagreement allowed before we follow (shorter for harder requests)
GUARD_RELEASE = 0.5  # s with no camera brake request before we drive on our own again

# when openpilot drives the pedals (hysteresis); below this the stock cruise does everything
ENGAGE_SPEED = 22 * 0.44704
RELEASE_SPEED = 18 * 0.44704

MODE_TORQUE, MODE_BRAKE, MODE_COAST = "torque", "brake", "coast"


def kp_at(v: float) -> float:
  return float(np.interp(v, KP_BP, KP_V))


def resistance(v: float, pitch: float) -> float:
  return C0 + C2 * v * v + G * float(np.sin(pitch))


def stock_mode(das_3: dict) -> str:
  if das_3.get("ENGINE_TORQUE_REQUEST_MAX", 0):
    return MODE_TORQUE
  if das_3.get("ACC_DECEL_REQ", 0):
    return MODE_BRAKE
  return MODE_COAST


def stock_allows(das_3: dict) -> bool:
  """The camera's frame must be in a state the panda lets us replace (same rules as chrysler_ram_hd_long.h)."""
  if not das_3:
    return False
  stock_brake = int(das_3.get("ACC_DECEL_REQ", 0))
  return (das_3.get("ACC_AVAILABLE", 0) == 1 and das_3.get("ACC_ACTIVE", 0) == 1 and das_3.get("ACC_FAULTED", 0) == 0 and
          das_3.get("ACC_STANDSTILL", 0) == 0 and das_3.get("ACC_GO", 0) == 0 and das_3.get("COLLISION_BRK_PREP", 0) == 0 and
          stock_brake in (0, 1) and not (stock_brake == 1 and das_3.get("ACC_DECEL", 0.0) < DECEL_REQ_MIN))


@dataclass
class Command:
  mode: str
  torque: float  # Nm (sent in every mode; the flag says whether it applies)
  decel: float  # ACC_DECEL request, m/s^2 (DECEL_NONE unless braking)
  a_pred: float  # what the model expects from this command


class RamHdLongController:
  def __init__(self):
    self.mass = 1.0
    self.i = 0.0
    self.t_req = 0.0
    self.dec = 0.0  # truck decel target while braking (request = dec / BRAKE_GAIN)
    self.mode = MODE_TORQUE
    self.dwell = 0.0
    self.coast_frames = 0
    self.a_pred = 0.0
    self.active = False
    self.guard_t = 0.0  # s of disagreement with a camera brake request (leaky)
    self.following = False  # following the camera's brake request
    self.calm_t = 0.0  # s since the camera last asked for brakes

  def engaged(self, want: bool, v: float) -> bool:
    """openpilot drives the pedals only above ENGAGE_SPEED, and keeps them down to RELEASE_SPEED."""
    if not want:
      return False
    return v >= (RELEASE_SPEED if self.active else ENGAGE_SPEED)

  def torque_for(self, a: float, v: float, w_per_v: float, pitch: float) -> float:
    k = kp_at(v) / self.mass * w_per_v
    return (a + resistance(v, pitch)) / max(k, 1e-6)

  def start(self, das_3: dict, v: float, a_meas: float, w_per_v: float, pitch: float):
    """Take over from the camera without a step: start from what the truck is doing now."""
    self.i, self.dwell, self.coast_frames = 0.0, 0.0, 0
    self.guard_t, self.following, self.calm_t = 0.0, False, 0.0
    if stock_mode(das_3) == MODE_BRAKE:
      self.mode = MODE_BRAKE
      self.dec = min(a_meas, 0.0)
      self.t_req = TORQUE_MIN
    else:
      self.mode = MODE_TORQUE
      self.t_req = float(np.clip(self.torque_for(a_meas, v, w_per_v, pitch), TORQUE_MIN, TORQUE_MAX))
    self.a_pred = a_meas

  def guard(self, a_des: float, das_3: dict) -> float:
    """Follow a camera brake request we have been overriding for too long (GUARD_*). Returns the acceleration to aim
    for: a_des, or the camera's request when that is lower and we are following it."""
    cam_brake = stock_mode(das_3) == MODE_BRAKE
    if not cam_brake:
      self.calm_t += DT
      self.guard_t = max(self.guard_t - DT, 0.0)
      if self.calm_t >= GUARD_RELEASE:
        self.following = False
      return a_des
    self.calm_t = 0.0
    d_cam = float(das_3.get("ACC_DECEL", DECEL_NONE))
    # only our own brake request counts as following it (engine braking alone may not satisfy the camera)
    ours = self.dec / BRAKE_GAIN if self.mode == MODE_BRAKE else 0.0
    if ours > d_cam + GUARD_MARGIN:
      self.guard_t += DT
    else:
      self.guard_t = max(self.guard_t - DT, 0.0)
    if self.guard_t >= float(np.interp(d_cam, GUARD_GRACE_BP, GUARD_GRACE_V)) - 1e-9:
      self.following = True
    return min(a_des, d_cam * BRAKE_GAIN) if self.following else a_des

  def update(self, active: bool, a_des: float, v: float, a_meas: float, engine_rpm: float, pitch: float,
             das_3: dict) -> Command | None:
    """One camera frame. Returns the command to stage, or None to let the camera's frame through."""
    w_per_v = engine_rpm * 2 * np.pi / 60 / max(v, 1.0)
    if not active:
      self.active = False
      return None
    if not self.active:
      self.start(das_3, v, a_meas, w_per_v, pitch)
      self.active = True
    a_des = self.guard(a_des, das_3)

    # mass factor: measured vs predicted acceleration for the last engine command (towing makes the truck slower)
    if self.mode == MODE_TORQUE and v > 8 and abs(self.t_req) > 150:
      ratio = (a_meas + resistance(v, pitch)) / max(self.a_pred + resistance(v, pitch), 0.05)
      if 0.3 < ratio < 3:
        self.mass = float(np.clip(self.mass + MASS_RATE * (1 / ratio - self.mass), MASS_MIN, MASS_MAX))

    k = kp_at(v) / self.mass * w_per_v
    a_floor = k * TORQUE_MIN - resistance(v, pitch)  # slowest the engine alone can do
    # following a camera brake request is always a brake request too (see guard())
    follow_brake = self.following and stock_mode(das_3) == MODE_BRAKE
    want_brake = a_des < a_floor - BRAKE_BELOW_FLOOR or a_des < BRAKE_ALWAYS or follow_brake
    braking = self.mode == MODE_BRAKE
    self.dwell = self.dwell + DT if want_brake != braking else 0.0
    if want_brake != braking and (self.dwell > (BRAKE_DWELL_IN if want_brake else BRAKE_DWELL_OUT) or a_des < HARD):
      self.dwell, self.i = 0.0, 0.0
      if want_brake:
        self.mode = MODE_BRAKE
        self.dec = min(a_meas, 0.0)  # start where the truck already is (no step)
      else:
        self.mode = MODE_COAST  # the camera always passes one coast frame between brake and torque
        self.coast_frames = 1
        self.t_req = float(np.clip(self.torque_for(a_meas, v, w_per_v, pitch), TORQUE_MIN, TORQUE_MAX))

    if self.mode == MODE_BRAKE:
      t_rate = TORQUE_RATE_HARD if a_des < HARD else TORQUE_RATE
      self.t_req += float(np.clip(TORQUE_MIN - self.t_req, -t_rate * DT, t_rate * DT))
      rate = DECEL_RATE_HARD if a_des < HARD else DECEL_RATE
      self.dec += float(np.clip(min(a_des, 0.0) - self.dec, -rate * DT, rate * DT))
      decel = float(np.clip(self.dec / BRAKE_GAIN, DECEL_REQ_MIN, 0.0))
      self.a_pred = k * self.t_req - resistance(v, pitch)
      return Command(MODE_BRAKE, self.t_req, decel, self.a_pred)

    if self.mode == MODE_COAST:
      self.coast_frames -= 1
      if self.coast_frames <= 0:
        self.mode = MODE_TORQUE
      self.a_pred = k * self.t_req - resistance(v, pitch)
      return Command(MODE_COAST, self.t_req, DECEL_NONE, self.a_pred)

    self.i = float(np.clip(self.i + I_GAIN * (a_des - a_meas) * DT, -I_LIMIT, I_LIMIT))
    t_cmd = float(np.clip(self.torque_for(a_des + self.i, v, w_per_v, pitch), TORQUE_MIN, TORQUE_MAX))
    self.t_req += float(np.clip(t_cmd - self.t_req, -TORQUE_RATE * DT, TORQUE_RATE * DT))
    self.t_req = float(np.clip(self.t_req, TORQUE_MIN, TORQUE_MAX))
    self.a_pred = k * self.t_req - resistance(v, pitch)
    return Command(MODE_TORQUE, self.t_req, DECEL_NONE, self.a_pred)


def das_3_values(stock: dict, cmd: Command) -> dict:
  """The camera's latest DAS_3 with our request in it. The panda takes only the request fields from this and keeps
  the camera's state, counter and collision bits."""
  values = dict(stock)
  values.update(
    ENGINE_TORQUE_REQUEST_MAX=1 if cmd.mode == MODE_TORQUE else 0,
    ENGINE_TORQUE_REQUEST=float(np.clip(cmd.torque, TORQUE_MIN, TORQUE_MAX)),
    ACC_DECEL_REQ=1 if cmd.mode == MODE_BRAKE else 0,
    ACC_DECEL=cmd.decel if cmd.mode == MODE_BRAKE else DECEL_NONE,
    DISABLE_FUEL_SHUTOFF=1 if cmd.mode == MODE_TORQUE else 0,  # what the camera does: 1 in torque mode, 0 otherwise
  )
  return values
