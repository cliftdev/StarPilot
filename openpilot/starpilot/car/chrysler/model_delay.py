"""Extra steering delay told to the driving model on the lifted Ram 2500 HD (this fork's truck only).

The HD's actual lateral accel follows the request as a ~0.5 s first-order lag (96% of it on 20+ drives), and its yaw
follows the steering a further ~0.24 s: desired-to-yaw is about 0.85-1.0 s, while lagd's 0.62 s (steerActuatorDelay
0.42 + 0.2) is what the model plans with. Planning for a faster truck, the model's own lane corrections arrive late and
overshoot: the 5-6 s sway. In closed-loop replays of the truck's drives (real WMI model on the comma, re-rendered camera
frames), telling only the model 1.0 s cut the 4-8 s steering sway 15-23% with the same lane position. On sunnypilot,
lagd's 0.59-0.66 s also swayed less than 0.40 s on the road (2026-11-02).
The torque controller and Lane Centering keep lagd's delay: aligning the controller to 1.0 s makes it far worse.
Since 2026-12-16 (RamPilot) lagd's delay on the HD is 0.40 s (steerActuatorDelay 0.20): shorter, not longer, won in
the calibrated closed-loop sims for both Off Policy v9 and WMI v11, as long as the controller and Lane Centering get it
too. The per-model extras below are on top of that.
"""

RAM_HD_MODEL_EXTRA_DELAY_S = 0.38
# The best extra delay depends on the model (closed-loop replays on 8 drives, 2026-12-13): Off Policy v9 (opv93) holds
# the lane best with lagd's 0.62 s as is, and the extra 0.38 s undoes its gain; Off Policy v5 does better with it.
# WMI v11 (wmi1123, sunnypilot's model) with Off Policy v9's damper tuning also does best without it (10 drives,
# 2026-12-16, linear torque map: centring 3.5-9% behind v9 with 27-32% less 1-2.5 s wiggle, 20-27% less in curves;
# with the extra delay and the default damper, centring 11-38% behind and ~0.13 m left of centre).
PER_MODEL_EXTRA_DELAY_S = {"opv93": 0., "wmi1123": 0.}


def seconds(cp, model_id=None) -> float:
  """Seconds added to the lateral delay the driving model is given (not the controller's)."""
  try:
    if str(cp.carFingerprint) != "RAM_HD_5TH_GEN" or cp.notCar or cp.dashcamOnly:
      return 0.
  except AttributeError:
    return 0.
  return PER_MODEL_EXTRA_DELAY_S.get(str(model_id), RAM_HD_MODEL_EXTRA_DELAY_S)
