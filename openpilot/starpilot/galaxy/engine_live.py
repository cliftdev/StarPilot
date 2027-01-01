"""What the gauge in the OBD port asks the engine, live for the Dashboard's page Engine. Only for looking, never a warning.

Nothing is ever asked here, see truck_engine: the gauge asks for each value twice a second and the answers pass the comma anyway. They are looked
for in the messages truck_live has read already, only while a phone shows that page. An answer says itself which value it is, so the gauge's
questions aren't needed. Without the gauge there are no answers, and the page says so.

Behind each number is what was usual: where nine in ten moments of 93 recorded drives lay (26 hours, 23 to 102 F outside, without filter
cleanings). One range for the whole drive would say nothing: of the moments over 200 hp not one in a hundred would lie in that of boost or turbo. So:
- boost, turbo, exhaust and transmission pressure: at the same power, the mean of the last two seconds. In the second after a kick on the pedal only
  55 to 76% lie in it: the turbo needs that long.
- fuel rail: around what the engine asks for right then.
- exhaust temperature: at the same power over the last 30 seconds, because this sensor lags: of spans from 2 seconds to 5 minutes that one gave the
  narrowest range. Over 170 hp for so long there were only 9 drives, so then it has none.
- transmission temperature: what it was after a quarter of an hour. A cold one lies under it.
It is the exhaust behind the turbo, 519 F at the most. The one before it, which gauges call EGT, comes from a sensor of their own and isn't on the
truck's network.
Some have no range where it wouldn't be true. Tried with drives that were left out of the table:
- Everything around the turbo while the filter cleans itself (the vanes stay open: 36 to 82% would lie in it) and in thin air, under 85 kPa, about
  4,900 feet (52 to 70%, from two drives up to 7,400 feet). In a hard pull the air's pressure falls below that for a second or two in many drives, and
  there the ranges hold (80 to 88%): so only when it was under it for 20 seconds.
- Turbo speed and exhaust temperature under 140 F of coolant (59 and 76%).
Of what is left 89 to 95% lie in the range, over 200 hp 85 to 93%.
"""

from collections import deque
import math
from struct import Struct, error as StructError
import threading

from openpilot.cereal import log
from openpilot.starpilot.galaxy.filter_live import CLEANING, FilterTruckLive, _Reader as _FilterReader
from openpilot.starpilot.galaxy.truck_engine import ANSWERS, LEAST_AIR_PSI, answer
from openpilot.starpilot.galaxy.truck_live import CLIENT_IDLE_S, KPA_PER_PSI, MAX_EVENTS, _places, _start, boot_ns


ADDRESS = ANSWERS[1].to_bytes(4, 'little')
# Degrees Fahrenheit, and so many steps in one. Read with a sign. Whether cold comes with one isn't proven, the coldest exhaust so far was 28 F. Without
# a sign it would be far over the limit. The transmission's are the same as the truck's own 0x178.
TEMPERATURES = {bytes((5, 0x62, 0xb0, 0x10)): ('transmissionF', 64), bytes((7, 0x62, 0xa0, 0xbd)): ('exhaustF', 1)}
# What can't be is no value. The same as on the page after the drive (engine.MOMENT), then what the other sensors can say at all.
LIMITS = {'boost': (-5, 80), 'turbo': (0, 200), 'exhaust': (-5, 200), 'asked': (0, 50_000), 'rail': (0, 50_000), 'exhaustF': (-60, 2000),
          'beforeTurbo': (LEAST_AIR_PSI, 215), 'outsidePsi': (LEAST_AIR_PSI, 16), 'line': (0, 254), 'transmissionF': (-60, 400)}
FRESH_NS = 1_500_000_000  # a round of the gauge takes .5 s, .6 at most. Older values are left out, never held.
LISTEN_NS, SILENT_NS = 2_500_000_000, 5_000_000_000  # so long until it is said that nothing comes: at the start, and after the last answer
POWER_NS, LAG_NS, POWER_LEAST = 2_000_000_000, 30_000_000_000, 5  # of power, ten a second: for most ranges, for the exhaust temperature, and how many at least
THICK_PSI, THIN_NS = 84.5 / KPA_PER_PSI, 20_000_000_000  # the gauge says whole kPa
WARM_F = 140

WORD = 8
MARK = ADDRESS + bytes((0, 0, ANSWERS[0], 0))  # address, time, bus and padding of an entry in the list of frames, then comes the pointer to its payload
EVENT_WORDS = log.Event.schema.node.struct.dataWordCount
_near, _number, _stamp, _payload = Struct('<i').unpack_from, Struct('<I').unpack_from, Struct('<Q').unpack_from, Struct('<iI').unpack_from

KNOT_HP = 20  # from one entry to the next. Behind the last one it stays as it is, but not for the exhaust temperature
USUAL = {
  'boost': ((0.0, 0.0, 0.2, 1.0, 2.4, 3.9, 5.9, 7.6, 9.2, 10.7, 11.9, 13.1, 14.4, 15.9, 17.7, 19.8, 21.7, 23.1, 23.9),
            (0.9, 1.9, 3.4, 4.5, 6.0, 8.0, 10.1, 12.0, 14.0, 16.2, 18.1, 20.6, 23.6, 26.3, 28.4, 29.9, 30.6, 30.4, 29.6)),
  'turbo': ((4, 9, 19, 30, 39, 49, 57, 64, 70, 74, 78, 81, 84, 87, 91, 95, 99, 101, 102),
            (27, 36, 46, 51, 58, 65, 71, 77, 82, 88, 92, 98, 104, 109, 113, 114, 114, 114, 113)),
  'exhaust': ((0.0, 0.0, 1.2, 3.1, 5.6, 8.3, 11.6, 13.6, 14.7, 14.3, 15.7, 17.0, 18.5, 20.3, 22.5, 24.6, 25.7, 26.4, 26.7),
              (2.1, 4.1, 7.4, 9.2, 12.0, 17.1, 22.5, 26.2, 29.3, 32.1, 33.6, 36.2, 40.5, 44.6, 47.2, 48.1, 46.4, 42.6, 39.5)),
  'line': ((59, 59, 59, 61, 81, 101, 118, 120, 129, 149, 152, 153, 153, 152, 152, 152, 152, 154, 154),
           (125, 136, 127, 134, 149, 159, 161, 162, 162, 162, 162, 162, 163, 163, 163, 163, 163, 163, 163)),
}
USUAL_EXHAUST_F = (88, 149, 227, 276, 310, 336, 339, 345, 339), (256, 287, 329, 360, 386, 410, 454, 471, 486)
EXHAUST_MOST_HP = 170
AROUND_TURBO = ('boost', 'turbo', 'exhaust', 'exhaustF')
USUAL_RAIL = -930, 1080  # psi, against what is asked
USUAL_TRANSMISSION_F = 144, 179
DIGITS = {'boost': 1, 'turbo': 1, 'exhaust': 1, 'exhaustF': 0, 'rail': 0, 'asked': 0, 'line': 0, 'transmissionF': 0}


def usual(power: float, rows) -> list[float]:
  """Lowest and highest usual value at this horsepower."""
  place = min(max(power, 0) / KNOT_HP, len(rows[0]) - 1)
  index = min(int(place), len(rows[0]) - 2)
  return [round(row[index] + (row[index + 1] - row[index]) * (place - index), 1) for row in rows]


def answers_in(raw: bytes) -> tuple[int, list[bytes]] | None:
  """Time of a raw `can` message and every answer in it, straight from its bytes as in log_follow.can_frames: a fifth of what opening it costs, and
  sixty a second have one. None: not laid out as cereal does it today, or not certain. Then it is opened."""
  try:
    root = _near(raw, WORD)[0]
    body = (2 + (root >> 2)) * WORD
    place = body + EVENT_WORDS * WORD
    offset, size = _payload(raw, place)
    start = place + (1 + (offset >> 2)) * WORD  # of the list: a word about it, then two words for each frame
    count, layout = _payload(raw, start)
    end = start + (1 + (count >> 2) * 2) * WORD
    if _number(raw, 0)[0] or root & 3 or offset & 3 != 1 or size & 7 != 7 or layout != 0x00010001 or not body < start < end <= len(raw):
      return None
    found, at = [], start
    while (at := raw.find(MARK, at, end)) >= 0:
      near, kind = _payload(raw, at + WORD)
      data, length = at + (2 + (near >> 2)) * WORD, kind >> 3
      # Whatever else looks like the mark fails here, and then the message is opened.
      if near & 3 != 1 or kind & 7 != 2 or not end <= data <= len(raw) - length:
        return None
      found.append(raw[data:data + length])
      at += WORD
    return _stamp(raw, body)[0], found
  except StructError:
    return None


def reading(data: bytes) -> tuple[str, float | None] | None:
  """Name and value of an answer, without the value if that can't be. None for everything else that can be there."""
  if (kind := TEMPERATURES.get(data[:4])) and len(data) > data[0]:
    number = data[4:data[0] + 1]
    name, value = kind[0], math.inf if number == b'\xff' * len(number) else int.from_bytes(number, 'big', signed=True) / kind[1]
  elif (found := answer(data)) is not None:
    name, value = found
  else:
    return None
  low, high = LIMITS.get(name, (0, -1))  # of the others nothing is shown
  return name, value if low <= value <= high else None


def _mean(powers, since) -> float:
  recent = [power for stamp, power in powers if stamp > since]
  return sum(recent) / len(recent)


class Listener:
  """The newest value of each kind with the time of its message. One for all phones: written by truck_live's worker, read by whoever asks."""

  def __init__(self, clock_ns=boot_ns):
    self.clock_ns, self.lock = clock_ns, threading.Lock()
    self.forget()

  def forget(self):
    """The key was off or nobody looked: what comes now begins anew."""
    self.mute()
    with self.lock:
      self.powers: deque[tuple[int, float]] = deque()  # with the time of each, without a hole, and one from before LAG_NS once there is one

  def mute(self):
    """No phone shows the page any more."""
    with self.lock:
      self.values: dict[str, tuple[int, float | None]] = {}
      self.since = self.heard = None  # listening since, and the last answer that was understood
      self.thick = None  # the last time the air wasn't thin

  def add_power(self, power: float | None):
    """The truck's own horsepower with each row of the Dashboard, whatever page it shows. So the range of the exhaust temperature is there at once."""
    now = self.clock_ns()
    with self.lock:
      if power is None or self.powers and now - self.powers[-1][0] > FRESH_NS:
        self.powers.clear()
      if power is not None:
        self.powers.append((now, power))
      while len(self.powers) > 1 and self.powers[1][0] <= now - LAG_NS:
        self.powers.popleft()

  def read(self, messages, parse):
    """Raw `can` messages, the oldest first. The same one twice does no harm."""
    found, now, heard, thick = {}, self.clock_ns(), None, None
    for message in messages:
      if ADDRESS not in message:
        continue
      if (known := answers_in(message)) is None:
        event = parse(message)
        known = int(event.logMonoTime), [bytes(event.can[place].dat) for place in reversed([*_places(message, event.can, _start(message, event.can), ANSWERS)])]
      if known[0] > now:
        continue  # one message in 26 recorded hours had a time a year ahead. It mustn't stand in for the answers before it.
      for data in known[1]:
        if (value := reading(data)) is None:
          continue
        heard, found[value[0]] = known[0], (known[0], value[1])
        if value[0] == 'outsidePsi' and value[1] is not None and value[1] >= THICK_PSI:
          thick = known[0]
    with self.lock:
      if self.since is None:
        self.since = now
      self.values.update(found)
      self.heard, self.thick = heard or self.heard, thick or self.thick

  def now(self, cleaning: bool = False, warm: bool = True) -> dict:
    """heard: whether answers come, None while it is too early to say. What isn't fresh is None, and so is its usual range."""
    now = self.clock_ns()
    with self.lock:
      fresh = {name: value for name, (stamp, value) in self.values.items() if now - stamp <= FRESH_NS and value is not None}
      powers, since, heard, thick = list(self.powers), self.since, self.heard, self.thick
    if heard is not None and now - heard <= SILENT_NS:
      heard = True
    else:
      heard = None if since is None or now - since < LISTEN_NS else False
    if 'beforeTurbo' in fresh and 'outsidePsi' in fresh:
      over, (low, high) = fresh['beforeTurbo'] - fresh['outsidePsi'], LIMITS['exhaust']
      if low <= over <= high:
        fresh['exhaust'] = max(0.0, over)
    ranges = {'transmissionF': list(USUAL_TRANSMISSION_F)}
    if len(powers) >= POWER_LEAST and now - (last := powers[-1][0]) <= FRESH_NS:
      power = _mean(powers, last - POWER_NS)
      ranges |= {name: usual(power, rows) for name, rows in USUAL.items()}
      if powers[0][0] <= last - LAG_NS and (long := _mean(powers, last - LAG_NS)) <= EXHAUST_MOST_HP:
        ranges['exhaustF'] = usual(long, USUAL_EXHAUST_F)
    untrue = AROUND_TURBO if cleaning or thick is None or now - thick > THIN_NS else () if warm else ('turbo', 'exhaustF')
    ranges = {name: span for name, span in ranges.items() if name not in untrue}
    if 'asked' in fresh:
      ranges['rail'] = [round(fresh['asked'] + most) for most in USUAL_RAIL]
    return {'heard': heard,
            'values': {name: round(fresh[name], digits or None) if name in fresh else None for name, digits in DIGITS.items()},
            'usual': {name: ranges.get(name) if name in fresh else None for name in DIGITS if name != 'asked'}}


class _Reader(_FilterReader):
  def row(self):
    known, listener = len(self.seen), self.truck.listener
    row = super().row()
    try:
      if row is None:
        listener.forget()
      else:
        listener.add_power(row['horsepower'])
        if self.truck.engine_wanted():
          # Everything once more in the rare case that the oldest were dropped
          listener.read(self.seen[known:] if len(self.seen) < MAX_EVENTS else self.seen, self.messaging.log_from_bytes)
        elif listener.since is not None:
          listener.mute()
    except Exception:
      listener.mute()  # costs the page Engine its values and the rows nothing
    return row

  def forget(self):
    super().forget()
    self.truck.listener.forget()


class EngineTruckLive(FilterTruckLive):
  """filter_live's with the gauge. In a file of its own: the trip log reads drives again after a change in truck_live."""

  def __init__(self, vehicle, reader_factory=None, **more):
    super().__init__(vehicle, **more)
    self.reader_factory = reader_factory or (lambda: _Reader(self))
    self.listener, self.engine_asked = Listener(), -math.inf

  def engine_wanted(self) -> bool:
    return self.clock() - self.engine_asked < CLIENT_IDLE_S

  def engine(self) -> dict:
    """For a phone that shows the page Engine. Asking makes the reader look, so the first answer is a moment late."""
    self.engine_asked = self.clock()
    with self.lock:
      coolant = self.values and self.values['coolantF']
    return self.listener.now(cleaning=self.exhaust_filter()[1] == CLEANING, warm=coolant is not None and coolant >= WARM_F)
