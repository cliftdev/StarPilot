"""How long the transmission takes to shift up, for a line on Trends. A worn one takes longer, or lets the engine race between two gears.

Message 0x144 of the transmission (68RFE), fifty times a second: the gear it wants and the gear it is in (the two halves of byte 1), the speed of its
output (bytes 3-4) and of its input, the converter's turbine (bytes 5-6). Checked on 90 recorded drives: input over output is the gear's own ratio within
1% of the gear it names.

The time goes from the moment it wants the next gear until that begins to take over: input over output has come a tenth of the way to the next ratio. How
long that usually is depends on the gear, the pull, the speed and the oil's temperature. So each shift is compared with the usual one of its kind, which
comes out of one half of these drives (MODEL). Tried on the other half: the middle of a drive scatters by 2.2%. What is kept of a drive is that middle in
percent of usual, the same for each pair of gears, and how often the engine raced: 200 rpm and more above the gear it was leaving, in two messages in a
row. That never happened in 2,560 shifts, the most was 99.
"""

from statistics import median


GEARS = {1: 1, 2: 2, 9: 3, 3: 4, 4: 5, 5: 6}  # how the message names them
RATIOS = (3.231, 1.837, 1.410, 1.0, .816, .625)
# Seconds for the shift out of gear 1, 2.. 5: at 300 lb-ft, 1,000 rpm of the output and 160 F, then for 300 lb-ft more, its square, 1,000 rpm more and 20 F more
MODEL = ((.8984, -.1344, -.1029, .4873, .0156), (.4779, -.0596, -.2238, .0979, .0078), (.5031, -.0114, .0506, -.039, -.013),
         (.3453, -.0615, .1286, .0351, -.0091), (.563, -.0564, -.0844, -.0064, .013))
WARM_F, TORQUE, LEAST_MPH = 130, (120, 450), 3.0
LONGEST_NS, HOLE_NS, BEFORE_NS, LATER_NS = 6_000_000_000, 100_000_000, 500_000_000, 1_000_000_000
HIGHEST_RPM, TURNING_RPM = 9000, 60
RACING_RPM, MOVED, STILL_NS = 200, .1, 100_000_000  # so long after the next gear began to take over the engine is still looked at
MOST_SHIFTS = 400  # of each kind, more than ten hours of town


class Shifts:
  FRAMES = {0x144: 7, 0x178: 2}

  def __init__(self):
    self.codes = self.last = self.hole = self.data = None
    self.drive, self.mph, self.fluid = False, 0.0, None
    self.torques: list[float] = []
    self.open: list[dict] = []
    self.waits: list[list[float]] = [[] for _ in MODEL]  # in percent of usual
    self.ups = self.raced = 0

  def sample(self, stamp, step, speed, gallons, values, power):
    self.drive, self.mph = str(values['gear']).startswith('D'), speed or 0.0
    self.torques = [*self.torques[-2:], values['torqueLbFt']]

  def frame(self, stamp, address, data):
    if address == 0x144 and data[1] == self.codes and not self.open and 0 < stamp - self.last <= HOLE_NS:
      self.last, self.data = stamp, data  # nearly always
      return
    if address != 0x144:
      self.fluid = (data[1] - 50) * 1.8 + 32 if data[1] < 0xfe else None
      return
    if self.last is not None and not 0 < stamp - self.last <= HOLE_NS:
      self.hole = stamp
      self.open.clear()
    for shift in tuple(self.open):
      self._follow(shift, stamp, data)
    if data[1] != self.codes:
      if self.codes is not None and data[1] >> 4 != self.codes >> 4:
        self._begin(stamp, data)
      self.codes = data[1]
    self.last, self.data = stamp, data

  def _begin(self, stamp, data):
    gear, before, now = GEARS.get(data[1] & 15), _speeds(self.data), _speeds(data)
    if gear is not None and GEARS.get(data[1] >> 4) == gear + 1 and self.drive and before and now and \
       (self.hole is None or stamp - self.hole > BEFORE_NS):
      self.open.append({'since': stamp, 'from': gear, 'usual': self._usual(gear, now[1]), 'in': None, 'moved': None, 'racing': 0, 'over': 0,
                        'ratios': [before[0] / before[1], now[0] / now[1]], 'way': []})

  def _usual(self, gear, output) -> float | None:
    """Seconds this shift usually takes. None: not one of those that are alike."""
    if self.fluid is None or self.fluid < WARM_F or self.mph <= LEAST_MPH or not self.torques or None in self.torques:
      return None
    torque = sum(self.torques) / len(self.torques)
    if not TORQUE[0] < torque < TORQUE[1]:
      return None
    pull = torque / 300 - 1
    return max(.05, sum(part * value for part, value in zip(MODEL[gear - 1], (1, pull, pull * pull, output / 1000 - 1, (self.fluid - 160) / 20), strict=True)))

  def _follow(self, shift, stamp, data):
    gear, wants, speeds, next_one = GEARS.get(data[1] & 15), GEARS.get(data[1] >> 4), _speeds(data), shift['from'] + 1
    if speeds is None or shift['in'] is None and gear != next_one and (wants != next_one or stamp - shift['since'] >= LONGEST_NS):
      self.open.remove(shift)  # it thought better of it
      return
    if shift['in'] is None and gear == next_one:
      shift['in'] = stamp
    (turbine, output), (old, new) = speeds, RATIOS[shift['from'] - 1:next_one]
    over, ratios = turbine - old * output, [*shift['ratios'], turbine / output]
    if shift['moved'] is None:
      # The middle of three, so that a single wrong message moves nothing. It belongs to the message before this one.
      place = (sorted(ratios)[1] - old) / (new - old)
      if place >= MOVED:
        shift['moved'] = _crossing(shift['way'], self.last, place)
      shift['way'] = [self.last, place]
    shift['ratios'] = ratios[1:]
    shift['racing'], shift['over'] = max(shift['racing'], min(over, shift['over'])), over
    if shift['in'] is not None and (stamp - shift['in'] >= LATER_NS or shift['moved'] is not None and stamp - shift['moved'] >= STILL_NS):
      self.open.remove(shift)
      self._done(shift)

  def _done(self, shift):
    waits = self.waits[shift['from'] - 1]
    self.ups += 1
    self.raced += shift['racing'] >= RACING_RPM
    if shift['usual'] is not None and shift['moved'] is not None and len(waits) < MOST_SHIFTS:
      waits.append((shift['moved'] - shift['since']) / 1e7 / shift['usual'])

  def result(self) -> dict | None:
    """wait: in percent of usual, and the same for each pair of gears with how many shifts there were of it."""
    if not self.ups:
      return None
    every = [wait for waits in self.waits for wait in waits]
    middle = lambda waits: round(median(waits), 1) if waits else None  # noqa: E731
    return {'shifts': len(every), 'wait': round(median(every), 2) if every else None, 'pairs': [[len(waits), middle(waits)] for waits in self.waits],
            'ups': self.ups, 'raced': self.raced}


def _speeds(data) -> tuple[int, int] | None:
  """Of the transmission's input and output."""
  turbine, output = data[5] << 8 | data[6], data[3] << 8 | data[4]
  return (turbine, output) if turbine <= HIGHEST_RPM and TURNING_RPM < output <= HIGHEST_RPM else None


def _crossing(way, after, place) -> float:
  """When it had come a tenth of the way, between the two messages around that. way: when the one before came, and how far it was."""
  return way[0] + (after - way[0]) * (MOVED - way[1]) / (place - way[1]) if way else after
