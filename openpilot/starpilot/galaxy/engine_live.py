"""What the gauge in the OBD port asks the engine, live for the Dashboard's page Engine. Only for looking, never a warning.

Nothing is ever asked here, see truck_engine: the gauge asks for each value twice a second and the answers pass the comma anyway. They are looked
for in the messages truck_live has read already, only while a phone shows that page. An answer says itself which value it is, so the gauge's
questions aren't needed. Without the gauge there are no answers, and the page says so.

Behind each number is what was usual: where nine in ten moments of 93 recorded drives lay (26 hours, 23 to 102 F outside, without filter
cleanings). One range for the whole drive would say nothing: of the moments over 200 hp not one in a hundred would lie in that of boost or turbo. So:
- boost, turbo, exhaust and transmission pressure: at the same power, the mean of the last two seconds. Of drives that were left out of the table 87
  to 94% lie in it once the engine is warm, over 200 hp 86 to 91%. In the second after a kick on the pedal only 55 to 76%: the turbo needs that long.
- fuel rail: around what the engine asks for right then. 90% lie in it, over 200 hp 87%.
- exhaust temperature: at the same power over the last 30 seconds, because this sensor lags: of spans from 2 seconds to 5 minutes that one gave the
  narrowest range. Of left-out drives 93% lie in it, over 200 hp 91%, on a cold engine 79%. Over 170 hp for so long there were only 9 drives, so
  then it has none.
- transmission temperature: what it was after a quarter of an hour. A cold one lies under it.
It is the exhaust behind the turbo, 519 F at the most. The one before it, which gauges call EGT, comes from a sensor of their own and isn't on the
truck's network.
While the filter cleans itself the vanes stay open: then only 36% of the pressures before the turbo and 72% of the temperatures behind it would lie
in their ranges, so they have none.
"""

from collections import deque
import math
from struct import Struct, error as StructError
import threading

from openpilot.cereal import log
from openpilot.starpilot.galaxy.filter_live import CLEANING, FilterTruckLive, _Reader as _FilterReader
from openpilot.starpilot.galaxy.truck_engine import ANSWERS, answer
from openpilot.starpilot.galaxy.truck_live import CLIENT_IDLE_S, MAX_EVENTS, _places, _start, boot_ns


ADDRESS = ANSWERS[1].to_bytes(4, 'little')
TRANSMISSION = bytes((5, 0x62, 0xb0, 0x10))  # degrees Fahrenheit x 64, the same as the truck's own 0x178
FRESH_NS = 1_500_000_000  # a round of the gauge takes .5 s, .6 at most. Older values are left out, never held.
LISTEN_NS, SILENT_NS = 2_500_000_000, 5_000_000_000  # so long until it is said that nothing comes: at the start, and after the last answer
POWER_ROWS, POWER_LEAST, LAG_ROWS = 20, 5, 300  # of power, ten a second: for most ranges, the least for them, and for the exhaust temperature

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


class Listener:
  """The newest value of each kind with the time of its message. One for all phones: written by truck_live's worker, read by whoever asks."""

  def __init__(self, clock_ns=boot_ns):
    self.clock_ns, self.lock = clock_ns, threading.Lock()
    self.forget()

  def forget(self):
    self.mute()
    with self.lock:
      self.powers: deque[float] = deque(maxlen=LAG_ROWS)

  def mute(self):
    """No phone shows the page any more."""
    with self.lock:
      self.values: dict[str, tuple[int, float]] = {}
      self.since = self.heard = None  # listening since, and the last answer that was understood

  def add_power(self, power: float | None):
    """The truck's own horsepower with each row of the Dashboard, whatever page it shows. So the range of the exhaust temperature is there at once."""
    with self.lock:
      if power is None:
        self.powers.clear()
      else:
        self.powers.append(power)

  def read(self, messages, parse):
    """Raw `can` messages, the oldest first. The same one twice does no harm."""
    found, now = {}, self.clock_ns()
    for message in messages:
      if ADDRESS not in message:
        continue
      if (known := answers_in(message)) is None:
        event = parse(message)
        known = int(event.logMonoTime), [bytes(event.can[place].dat) for place in reversed([*_places(message, event.can, _start(message, event.can), ANSWERS)])]
      if known[0] > now:
        continue  # one message in 26 recorded hours had a time a year ahead. It mustn't stand in for the answers before it.
      for data in known[1]:
        value = ('transmissionF', (data[4] << 8 | data[5]) / 64) if data[:4] == TRANSMISSION and len(data) >= 6 else answer(data)
        if value is not None:
          found[value[0]] = known[0], value[1]
    with self.lock:
      if self.since is None:
        self.since = now
      self.values.update(found)
      if found:
        self.heard = max(stamp for stamp, _ in found.values())

  def now(self, cleaning: bool = False) -> dict:
    """heard: whether answers come, None while it is too early to say. What isn't fresh is None, and so is its usual range."""
    now = self.clock_ns()
    with self.lock:
      fresh = {name: value for name, (stamp, value) in self.values.items() if now - stamp <= FRESH_NS}
      powers, since, heard = list(self.powers), self.since, self.heard
    if heard is not None and now - heard <= SILENT_NS:
      heard = True
    else:
      heard = None if since is None or now - since < LISTEN_NS else False
    if 'beforeTurbo' in fresh and 'outsidePsi' in fresh:
      fresh['exhaust'] = max(0.0, fresh['beforeTurbo'] - fresh['outsidePsi'])
    power, ranges = None, {'transmissionF': list(USUAL_TRANSMISSION_F)}
    if len(powers) >= POWER_LEAST:
      power = sum(powers[-POWER_ROWS:]) / len(powers[-POWER_ROWS:])
      ranges |= {name: usual(power, rows) for name, rows in USUAL.items()}
    if len(powers) == LAG_ROWS and (long := sum(powers) / LAG_ROWS) <= EXHAUST_MOST_HP:
      ranges['exhaustF'] = usual(long, USUAL_EXHAUST_F)
    if cleaning:
      ranges = {name: span for name, span in ranges.items() if name not in ('exhaust', 'exhaustF')}
    if 'asked' in fresh:
      ranges['rail'] = [round(fresh['asked'] + most) for most in USUAL_RAIL]
    return {'heard': heard, 'power': None if power is None else round(power),
            'values': {name: round(fresh[name], digits or None) if name in fresh else None for name, digits in DIGITS.items()},
            'usual': {name: ranges.get(name) if name in fresh else None for name in DIGITS if name != 'asked'}}


class _Reader(_FilterReader):
  def row(self):
    known = len(self.seen)
    row = super().row()
    self.truck.listener.add_power(row and row['horsepower'])
    if self.truck.engine_wanted():
      # Everything once more in the rare case that the oldest were dropped
      self.truck.listener.read(self.seen[known:] if len(self.seen) < MAX_EVENTS else self.seen, self.messaging.log_from_bytes)
    elif self.truck.listener.since is not None:
      self.truck.listener.mute()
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
    return self.listener.now(cleaning=self.exhaust_filter()[1] == CLEANING)
