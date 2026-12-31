"""The list to tap through before towing. Only for the one who opens it: nothing here ever asks, reminds, or says that something wasn't done.

One list for all trailers. A step can also be only for one of them. The taps belong to the trailer that is behind the truck by the towing log, so
another trailer has a list without ticks. A tick says that somebody tapped, nothing more: the truck can't see a hitch, a chain or a trailer's lights.

Tapping happens at the trailer, where the phone loses the comma now and then. So the phone keeps its taps and sends them again until they are here.
That changes nothing: each has its own time, by the phone's clock, and of one step the newest counts, in whatever order they come and from however
many phones. When a list starts over is worked out on the phone, from the same times.

What is written here is the driver's own business, like the names of trailers: it is only in this file and on the page, never in a log or an error.
"""

from pathlib import Path
import unicodedata

from openpilot.starpilot.galaxy.service_log import _text
from openpilot.starpilot.galaxy.trailers import _same, _trailer
from openpilot.starpilot.galaxy.trip_log import TripStore, _number, parse_json


CHECKLIST_VERSION = 1
MAX_STEPS, MAX_NAME = 30, 40

# The list until somebody changes it, for a bumper pull or a gooseneck, in the order of one walk around: hitch first, load last.
# A number is never used for another step: what the owner changed is kept by it.
STEPS = (
  (1, 'Hitch locked, pin in'),
  (2, 'Chains crossed, hooked'),
  (3, 'Breakaway cable hooked'),
  (4, 'Plugged in, all lights work'),
  (5, 'Jack up, chocks away'),
  (6, 'Tire pressure'),
  (7, 'Load tied, doors shut'),
  (8, 'Trailer brake gain set'),
)
FIRST_OWN = 101
NO_TRAILER = 0  # the ticks without a trailer in the towing log


def valid_name(value) -> str:
  wrong = f'Use 1 to {MAX_NAME} characters'
  name = _text(value, MAX_NAME, wrong)
  if not any(unicodedata.category(char)[0] in 'LNPS' for char in name):
    raise ValueError(wrong)
  return name


# ---- The file

def _list(value) -> int | None:
  return value if type(value) is int and 0 <= value < 1_000_000 else None


def parse_line(line: bytes) -> dict | None:
  """A step, the order of all steps, one tick, or a list that was started over. What this version doesn't know is left out."""
  value = parse_json(line)
  if value is None:
    return None
  kind, step, trailer = value.get('kind'), _trailer(value.get('step')), _list(value.get('list'))
  if kind == 'step' and step is not None:
    try:
      return {'key': f'step {step}', 'kind': kind, 'step': step, 'name': valid_name(value.get('name')), 'trailer': _trailer(value.get('trailer')),
              'gone': value.get('gone') is True}
    except ValueError:
      return None
  if kind == 'order' and type(value.get('steps')) is list:
    return {'key': kind, 'kind': kind, 'steps': [item for item in value['steps'] if _trailer(item) is not None]}
  time = _number(value.get('time'), 0)
  if kind == 'tick' and None not in (step, trailer, time):
    return {'key': f'tick {trailer} {step}', 'kind': kind, 'list': trailer, 'step': step, 'done': value.get('done') is True, 'time': time}
  if kind == 'fresh' and None not in (trailer, time) and _number(value.get('until'), 0) is not None:
    return {'key': f'fresh {trailer}', 'kind': kind, 'list': trailer, 'until': value['until'], 'time': time}
  return None


class ChecklistStore(TripStore):
  """The trip log's kind of file: lines are only added, the newest one counts, a power cut costs at most the last."""
  KEY = 'key'
  parse = staticmethod(parse_line)
  follow = staticmethod(lambda before, record: record)


class Checklist:
  CHANGES = {'tick': {'list', 'ticks', 'fresh'}, 'add': {'name', 'trailer'}, 'change': {'step', 'name', 'trailer'}, 'remove': {'step'}, 'restore': {'step'},
             'order': {'steps'}}

  def __init__(self, path: Path):
    self.store = ChecklistStore(path)

  def _all(self) -> dict[int, dict]:
    """Every step there ever was."""
    first = {step: {'key': f'step {step}', 'kind': 'step', 'step': step, 'name': name, 'trailer': None, 'gone': False} for step, name in STEPS}
    return first | {record['step']: record for record in self.store.records.values() if record['kind'] == 'step'}

  def steps(self) -> list[dict]:
    """The list as it is now. What the order doesn't know, from another phone at the same moment, is at the end."""
    there = {step: record for step, record in self._all().items() if not record['gone']}
    order = self.store.records.get('order', {'steps': [step for step, _ in STEPS]})['steps']
    return [there[step] for step in dict.fromkeys([*(step for step in order if step in there), *sorted(there)])]

  def page(self, names: dict[int, str], now: int | None) -> dict:
    """names, now: the trailers and the one behind the truck, by the towing log. The phone decides which of the ticks still count."""
    steps, mine = self.steps(), now or NO_TRAILER
    ticks = [self.store.records.get(f'tick {mine} {step["step"]}') for step in steps]
    fresh = self.store.records.get(f'fresh {mine}')
    return {'trailer': now, 'trailers': [{'id': trailer, 'name': name} for trailer, name in names.items()],
            'steps': [{'id': step['step'], 'name': step['name'], 'trailer': step['trailer']} for step in steps],
            'ticks': [{key: tick[key] for key in ('step', 'done', 'time')} for tick in ticks if tick is not None],
            'fresh': None if fresh is None else {key: fresh[key] for key in ('until', 'time')}}

  # ---- Changes

  def change(self, payload, trailers) -> dict:
    """One change. trailers: the numbers of the ones there are. Errors never have a name in them."""
    action = payload.get('action') if type(payload) is dict else None
    if type(action) is not str or action not in self.CHANGES or set(payload) != self.CHANGES[action] | {'action'}:
      raise ValueError('Invalid change')
    return {'saved': True} | (getattr(self, '_' + action)(payload, trailers) or {})

  def _append(self, record):
    self.store.append(record | {'version': CHECKLIST_VERSION})

  def _newer(self, record):
    """Sent once more, or passed by a later tap: nothing to write."""
    before = self.store.records.get(record['key'])
    if before is None or before['time'] < record['time']:
      self._append(record)

  def _tick(self, payload, _):
    mine, ticks, fresh = _list(payload['list']), payload['ticks'], payload['fresh']
    if mine is None or type(ticks) is not list or len(ticks) > 2 * MAX_STEPS or \
       any(type(tick) is not dict or set(tick) != {'step', 'done', 'time'} or _trailer(tick['step']) is None or type(tick['done']) is not bool or
           _number(tick['time'], 0) is None for tick in ticks) or \
       fresh is not None and (type(fresh) is not dict or set(fresh) != {'until', 'time'} or None in (_number(fresh['until'], 0), _number(fresh['time'], 0))):
      raise ValueError('Invalid change')
    if fresh is not None:
      self._newer({'key': f'fresh {mine}', 'kind': 'fresh', 'list': mine} | fresh)
    there = {step['step'] for step in self.steps()}
    for tick in ticks:
      if tick['step'] in there:  # another phone can have removed it since
        self._newer({'key': f"tick {mine} {tick['step']}", 'kind': 'tick', 'list': mine} | tick)

  def _known(self, step, *, gone=False) -> dict:
    record = self._all().get(step) if _trailer(step) is not None else None
    if record is None or record['gone'] is not gone:
      raise ValueError('This step was already removed' if not gone else 'Nothing to bring back')
    return record

  def _content(self, payload, trailers, but=None) -> dict:
    name, trailer = valid_name(payload['name']), payload['trailer']
    if trailer is not None and (_trailer(trailer) is None or trailer not in trailers):
      raise ValueError('This trailer was removed')
    self._free(name, trailer, but)
    return {'name': name, 'trailer': trailer}

  def _free(self, name, trailer, but=None):
    """The same words twice on one list are a mistake, or a tap that was sent twice. Two trailers can each have a step of that name."""
    if any(_same(step['name']) == _same(name) and (None in (step['trailer'], trailer) or step['trailer'] == trailer)
           for step in self.steps() if step['step'] != but):
      raise ValueError('This step is already on the list')

  def _room(self):
    if len(self.steps()) >= MAX_STEPS:
      raise ValueError(f'There is room for {MAX_STEPS} steps')

  def _add(self, payload, trailers) -> dict:
    content = self._content(payload, trailers)
    self._room()
    step = max(FIRST_OWN - 1, *self._all()) + 1  # a number is never used again
    self._append({'key': f'step {step}', 'kind': 'step', 'step': step, 'gone': False} | content)
    return {'step': step}

  def _change(self, payload, trailers):
    known = self._known(payload['step'])
    changed = known | self._content(payload, trailers, but=known['step'])
    if changed != known:
      self._append(changed)

  def _remove(self, payload, _):
    self._append(self._known(payload['step']) | {'gone': True})

  def _restore(self, payload, _):
    known = self._known(payload['step'], gone=True)
    self._free(known['name'], known['trailer'])
    self._room()
    self._append(known | {'gone': False})

  def _order(self, payload, _):
    """All of them in their new order. A step another phone added or removed meanwhile does no harm."""
    steps = payload['steps']
    if type(steps) is not list or len(steps) > 2 * MAX_STEPS or any(_trailer(step) is None for step in steps):
      raise ValueError('Invalid change')
    if steps != [step['step'] for step in self.steps()]:
      self._append({'key': 'order', 'kind': 'order', 'steps': steps})
