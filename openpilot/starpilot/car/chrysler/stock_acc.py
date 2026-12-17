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

  With RamPilot gas/brake (openpilotLongitudinalControl on the HD) this still holds: the camera keeps running the
  cruise and openpilot only replaces its engine/brake request while engaged (opendbc chrysler/ram_hd_long.py), so a
  disengaged openpilot simply leaves the stock cruise driving."""
  return str(CP.carFingerprint) == "RAM_HD_5TH_GEN" and bool(CP.pcmCruise)


def cancel_stock_acc(CP, cruise_enabled: bool, openpilot_enabled: bool) -> bool:
  """controlsd's cruiseControl.cancel with the HD exception applied."""
  cancel = bool(cruise_enabled and (not openpilot_enabled or not CP.pcmCruise))
  return cancel and not keeps_stock_acc(CP)
