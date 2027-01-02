"""More about the truck itself, from messages that come faster than the ten samples a second of truck_facts.

Each part is a class of its own and knows nothing of the others: whatever goes wrong in one costs only that one, and never the
trip log's numbers. It keeps sums, never a list of moments, and it can be saved in the middle of a drive and go on later, so it
holds nothing but numbers, lists and dicts. A part has result(), None without enough to say, and of these what it needs:

  frame(stamp, address, data)                          each message of the truck's bus in its FRAMES: {address: shortest payload}
  motion(at, kind, x, y, z)                            each 'accelerometer' (m/s2) and 'gyroscope' (rad/s), about a hundred a second, in the sensor's
                                                       own axes: x up, y to the left, z to the back. at: seconds, by the sensor's clock
  sample(stamp, step, speed, gallons, values, power)   ten a second, as truck_facts.add gets them
"""

from openpilot.starpilot.galaxy.truck_live import TRUCK_BUS
from openpilot.starpilot.galaxy.truck_shakes import Shakes
from openpilot.starpilot.galaxy.truck_shifts import Shifts


PARTS: dict[str, type] = {'shakes': Shakes, 'shifts': Shifts}  # by their name in the trip log
FRAMES = {(TRUCK_BUS, address): length for part in PARTS.values() for address, length in getattr(part, 'FRAMES', {}).items()}


class Extras:
  def __init__(self):
    self.parts = {name: part() for name, part in PARTS.items()}

  def give(self, call: str, *values):
    for name, part in tuple(self.parts.items()):
      if (take := getattr(part, call, None)) is not None:
        try:
          take(*values)
        except Exception:
          del self.parts[name]

  def result(self) -> dict:
    results = dict.fromkeys(PARTS)
    for name, part in self.parts.items():
      try:
        results[name] = part.result()
      except Exception:
        pass
    return results
