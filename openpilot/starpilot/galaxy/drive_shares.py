"""How much of a recorded drive the car steered and held its speed itself."""

from openpilot.starpilot.galaxy.lateral_stats import ControlSamples, aol_statistics

SHARE_KEYS = ('steeringSeconds', 'steeringPercent', 'cruiseSeconds', 'cruisePercent', 'takeovers')
MIN_TAKEOVER_SPEED_MPS = 2.2  # 5 mph. Cruise that ends in a standstill is not somebody taking over.


class DriveShares:
  """Unknown stays None: a gap in the recorded samples never counts as switched off."""

  def __init__(self):
    self.steering, self.cruise = ControlSamples(), ControlSamples()
    self.takeovers = 0
    self.cruise_on = False

  def add_control(self, stamp, lateral_active):
    self.steering.append(stamp, True, bool(lateral_active))

  def add_car(self, stamp, cruise_on, speed):
    self.takeovers += self.cruise_on and not cruise_on and speed > MIN_TAKEOVER_SPEED_MPS
    self.cruise_on = bool(cruise_on)
    self.cruise.append(stamp, True, self.cruise_on)

  def result(self, first, last, *, max_pair_seconds):
    steering = aol_statistics(self.steering, first, last, max_pair_seconds=max_pair_seconds)
    cruise = aol_statistics(self.cruise, first, last, max_pair_seconds=max_pair_seconds)
    return {'steeringSeconds': steering['aolSeconds'], 'steeringPercent': steering['aolPercent'],
            'cruiseSeconds': cruise['aolSeconds'], 'cruisePercent': cruise['aolPercent'],
            'takeovers': self.takeovers if cruise['aolSeconds'] is not None else None}


def valid_shares(record):
  """Older saved records have none of these keys; a present value has to be possible for the length of the drive."""
  if all(record.get(key) is None for key in SHARE_KEYS):
    return True
  duration = record.get('durationSeconds')
  if type(duration) not in (int, float):
    return False
  for seconds, percent in (('steeringSeconds', 'steeringPercent'), ('cruiseSeconds', 'cruisePercent')):
    pair = record.get(seconds), record.get(percent)
    if (pair[0] is None) != (pair[1] is None):
      return False
    if pair[0] is not None and not (all(type(value) in (int, float) for value in pair) and 0 <= pair[0] <= duration and 0 <= pair[1] <= 100):
      return False
  takeovers = record.get('takeovers')
  return takeovers is None or type(takeovers) is int and takeovers >= 0
