"""Ram 2500 HD: openpilot leaves the truck's own adaptive cruise alone while openpilot is disengaged.

Upstream openpilot presses Cancel on stock ACC whenever ACC is on and openpilot is not engaged, so the two always switch
on and off together. On this truck that cost Dalton his cruise control whenever openpilot refused to engage. On 12-07,
during a one-minute driver-monitoring lockout, every ACC set was cancelled about ten times in a row. His rule
(2026-12-09): "if it's disabled let me keep my acc".

Only the cancel request changes. openpilot still doesn't steer while it's disengaged or locked out, and still shows its
alerts. The driver's own Cancel button, the brake and ACC main all work as before. The Chrysler carcontroller's separate
AOL "pause longitudinal" button action (a deliberate driver choice) is unchanged.
"""


def keeps_stock_acc(CP) -> bool:
  """True when openpilot must not cancel stock ACC just because openpilot is disengaged.

  RamPilot gas/brake (opendbc chrysler/ram_hd_long.py) keeps openpilotLongitudinalControl False: the camera keeps
  running the cruise and openpilot only replaces its engine/brake request while engaged, so this still holds."""
  return (str(CP.carFingerprint) == "RAM_HD_5TH_GEN" and bool(CP.pcmCruise) and
          not bool(CP.openpilotLongitudinalControl))


def acc_drives(CS) -> bool:
  """The truck's own ACC drives. Never with the driver's foot on the brake (9 presses in 178 recorded minutes: off within 0.14 s each time).
  But it's the camera that says so, and if that message hangs at "on", or the camera is gone, the brake must still end the red alarm."""
  return bool(CS.cruiseState.enabled and not CS.brakePressed)


class RedAlarmHold:
  """dmonitoringd: the red driver alarm ("DISENGAGE IMMEDIATELY") lasts as long as the truck's own ACC drives or openpilot steers.

  Driver monitoring drops every alarm once openpilot is off and nothing steers. Upstream presses Cancel on ACC at that
  moment; here ACC stays on, so the alarm stopped after 0.1 s with the truck driving on: with the steering paused, with
  a steering box that refuses (drive 1b1), or when the steering was lost during the alarm. The brake, Cancel and ACC
  on/off all end ACC, and the alarm with it."""
  RELEASE_FRAMES = 3  # at 20 Hz: "ACC off" for a moment while the card process restarts, or a late message about the steering

  def __init__(self):
    self.off_frames = self.RELEASE_FRAMES

  def update(self, red_alarm: bool, driving: bool) -> bool:
    self.off_frames = 0 if driving else self.off_frames + 1
    return bool(red_alarm and self.off_frames < self.RELEASE_FRAMES)


def cancel_stock_acc(CP, cruise_enabled: bool, openpilot_enabled: bool) -> bool:
  """controlsd's cruiseControl.cancel with the HD exception applied."""
  cancel = bool(cruise_enabled and (not openpilot_enabled or not CP.pcmCruise))
  return cancel and not keeps_stock_acc(CP)
