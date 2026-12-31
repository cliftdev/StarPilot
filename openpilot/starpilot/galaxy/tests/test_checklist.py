"""The trailer checklist: the list and its changes, and taps that come late, twice or in another order."""

import itertools
import json
from pathlib import Path
import random
import subprocess
import tempfile
import types
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import checklist as module
from openpilot.starpilot.galaxy.checklist import MAX_STEPS, STEPS, Checklist
from openpilot.starpilot.galaxy.tests.test_truck_direct import OWN_WIFI, ask, comes_from, comma
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages

BOAT, FLATBED = 1, 2
TRAILERS = {BOAT: 'Boat', FLATBED: 'Flatbed'}
SECRET = 'Zanzibar straps'
CHECKLIST = '/api/truck/checklist'


def tick(step, time, done=True):
  return {'step': step, 'done': done, 'time': time}


def taps(*ticks, trailer=0, fresh=None):
  return {'action': 'tick', 'list': trailer, 'ticks': list(ticks), 'fresh': fresh}


class Case(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / 'checklist.jsonl'
    self.own = Checklist(self.path)

  def change(self, action, **payload):
    return self.own.change({'action': action} | payload, TRAILERS)

  def names(self, own=None):
    return [(step['step'], step['name']) for step in (own or self.own).steps()]

  def lines(self):
    return self.path.read_bytes().splitlines() if self.path.exists() else []


class ListTest(Case):
  def test_the_list_until_somebody_changes_it(self):
    self.assertEqual(self.names(), list(STEPS))
    self.assertTrue(5 <= len(STEPS) <= 8 and all(len(name) <= 28 for _, name in STEPS))  # one screen, one line each
    self.assertEqual(self.own.page({}, None), {'trailer': None, 'trailers': [], 'steps': [{'id': step, 'name': name, 'trailer': None} for step, name in STEPS],
                                               'ticks': [], 'fresh': None})
    self.assertEqual(self.lines(), [])  # looking writes nothing

  def test_adding_changing_removing_and_the_order(self):
    self.assertEqual(self.change('add', name='  Tow   mirrors out ', trailer=None), {'saved': True, 'step': 101})
    self.assertEqual(self.change('add', name='Ramps up', trailer=FLATBED), {'saved': True, 'step': 102})
    self.change('change', step=1, name='Coupler locked', trailer=BOAT)
    self.change('remove', step=5)
    steps = [step['step'] for step in self.own.steps()]
    self.assertEqual(steps, [1, 2, 3, 4, 6, 7, 8, 101, 102])
    self.change('order', steps=[101, *steps[:7], 102])
    before = self.own.steps()
    self.assertEqual(before[:2], [{'key': 'step 101', 'kind': 'step', 'step': 101, 'name': 'Tow mirrors out', 'trailer': None, 'gone': False},
                                  {'key': 'step 1', 'kind': 'step', 'step': 1, 'name': 'Coupler locked', 'trailer': BOAT, 'gone': False}])
    self.assertEqual(Checklist(self.path).steps(), before)
    self.change('restore', step=5)
    self.assertEqual(self.names()[-1], (5, 'Jack up, chocks away'))  # the order was made without it
    self.assertEqual(self.change('remove', step=102), {'saved': True})
    self.assertEqual(self.change('add', name='Spare tire', trailer=None)['step'], 103)  # a number is never used again

  def test_only_what_changes_something_is_written(self):
    self.change('order', steps=[step for step, _ in STEPS])
    self.change('change', step=1, name=STEPS[0][1], trailer=None)
    self.assertEqual(self.lines(), [])

  def test_an_order_from_a_phone_that_does_not_know_everything(self):
    self.change('add', name='Tow mirrors out', trailer=None)
    self.change('order', steps=[8, 8, 77, 1])
    self.assertEqual([step for step, _ in self.names()], [8, 1, 2, 3, 4, 5, 6, 7, 101])

  def test_what_is_refused(self):
    self.change('remove', step=2)
    steps = [step['step'] for step in self.own.steps()]
    kept = self.lines()
    for payload in (None, [], {}, {'action': ['add']}, {'action': 'add'}, {'action': 'steal', 'step': 1}, {'action': 'remove', 'step': 1, 'more': 1},
                    {'action': '__init__', 'path': 1},
                    *({'action': 'add', 'name': name, 'trailer': None}
                      for name in ('', '   ', 7, None, 'x' * 41, '\u202e', 'HITCH  locked, pin in', SECRET * 9)),
                    *({'action': 'add', 'name': SECRET, 'trailer': trailer} for trailer in (3, 0, -1, True, '1', 1.0, [1])),
                    {'action': 'change', 'step': 1, 'name': 'Tire pressure', 'trailer': BOAT}, {'action': 'change', 'step': 2, 'name': SECRET, 'trailer': None},
                    {'action': 'remove', 'step': 2}, {'action': 'remove', 'step': 99}, {'action': 'remove', 'step': [1]}, {'action': 'restore', 'step': 1},
                    *({'action': 'order', 'steps': steps} for steps in (None, 5, [None], [True], [0], ['1'], list(range(1, 100)))),
                    *(taps(one) for one in (None, {}, tick(0, 5.0), tick(1, None), tick(1, -1), tick(1, float('nan')), tick(1, 1e11), tick(1, True),
                                            tick(1, 5.0, 1), tick('1', 5.0), tick(1, 5.0) | {'x': 1})),
                    *(taps(tick(1, 5.0), trailer=trailer) for trailer in (None, -1, True, '0', 0.5)), taps(*(tick(1, 5.0) for _ in range(61))),
                    *(taps(fresh=fresh) for fresh in (0, {}, {'until': 1}, {'until': None, 'time': 1}, {'until': 1, 'time': 'x'},
                                                      {'until': 1, 'time': 1, 'list': 1})),
                    {'action': 'tick', 'list': 0, 'ticks': 'x', 'fresh': None}):
      with self.assertRaises(ValueError) as caught:
        self.own.change(payload, TRAILERS)
      self.assertNotIn('Zanzibar', str(caught.exception))
    self.assertEqual((self.lines(), [step['step'] for step in self.own.steps()]), (kept, steps))

  def test_the_same_words_for_two_trailers(self):
    self.change('add', name='Ramps up', trailer=BOAT)
    self.assertEqual(self.change('add', name='Ramps up', trailer=FLATBED)['step'], 102)
    with self.assertRaisesRegex(ValueError, 'already on the list'):
      self.change('add', name='ramps up', trailer=None)
    self.change('remove', step=101)
    self.change('add', name='ramps UP', trailer=BOAT)
    with self.assertRaisesRegex(ValueError, 'already on the list'):
      self.change('restore', step=101)

  def test_there_is_an_end_to_it(self):
    for number in range(MAX_STEPS - len(STEPS)):
      self.change('add', name=f'Step {number}', trailer=None)
    with self.assertRaisesRegex(ValueError, 'room for 30'):
      self.change('add', name='One more', trailer=None)
    self.change('remove', step=1)
    self.change('add', name='One more', trailer=None)
    with self.assertRaisesRegex(ValueError, 'room for 30'):
      self.change('restore', step=1)


class TicksTest(Case):
  def shown(self, trailer=None, own=None):
    page = (own or self.own).page(TRAILERS, trailer)
    return {item['step']: (item['done'], item['time']) for item in page['ticks']}, page['fresh']

  def test_each_trailer_has_its_own(self):
    self.own.change(taps(tick(1, 100.5), tick(2, 101.25)), TRAILERS)
    self.own.change(taps(tick(1, 200.0), trailer=BOAT, fresh={'until': 150.0, 'time': 199.0}), TRAILERS)
    self.assertEqual(self.shown(), ({1: (True, 100.5), 2: (True, 101.25)}, None))
    self.assertEqual(self.shown(BOAT), ({1: (True, 200.0)}, {'until': 150.0, 'time': 199.0}))
    self.assertEqual(self.shown(FLATBED), ({}, None))
    self.assertEqual(self.shown(BOAT, Checklist(self.path)), self.shown(BOAT))

  def test_any_order_and_any_number_of_times(self):
    """Two phones, one of them without a connection for a while, and each request may come twice. The newest tap of a step counts, always."""
    changes = [taps(tick(1, 10.0), tick(2, 11.0)), taps(tick(1, 12.0, False)), taps(tick(1, 14.0), tick(3, 13.0)), taps(fresh={'until': 0.0, 'time': 15.0}),
               taps(tick(2, 11.5, False), fresh={'until': 9.0, 'time': 9.5})]
    expected = ({1: (True, 14.0), 2: (False, 11.5), 3: (True, 13.0)}, {'until': 0.0, 'time': 15.0})
    for number, order in enumerate(itertools.permutations(changes)):
      own = Checklist(self.path.with_name(f'{number}.jsonl'))
      for change in random.Random(number).choices(order, k=3) + list(order):
        own.change(change, TRAILERS)
      self.assertEqual(self.shown(own=own), expected)
      self.assertEqual(self.shown(own=Checklist(own.store.path)), expected)

  def test_sent_once_more_writes_nothing(self):
    change = taps(*(tick(step, 100.0 + step) for step, _ in STEPS), fresh={'until': 1.0, 'time': 100.0})
    self.own.change(change, TRAILERS)
    self.assertEqual(len(self.lines()), len(STEPS) + 1)
    for _ in range(3):
      self.own.change(change, TRAILERS)
    self.assertEqual(len(self.lines()), len(STEPS) + 1)

  def test_a_step_that_was_removed_meanwhile(self):
    """The other taps of the same request still count, and the phone doesn't send it forever."""
    self.change('remove', step=2)
    self.assertEqual(self.own.change(taps(tick(1, 10.0), tick(2, 11.0), tick(500, 11.0)), TRAILERS), {'saved': True})
    self.assertEqual((self.shown(), len(self.lines())), (({1: (True, 10.0)}, None), 2))

  def test_the_card_is_full_in_the_middle(self):
    """What was saved is saved. The rest comes again with the same request."""
    change, append, calls = taps(tick(1, 10.0), tick(2, 11.0), tick(3, 12.0)), self.own.store.append, []
    def full(record):
      calls.append(record)
      if len(calls) == 2:
        raise OSError(28, 'No space left on device')
      append(record)
    with mock.patch.object(self.own.store, 'append', full), self.assertRaises(OSError):
      self.own.change(change, TRAILERS)
    self.own.change(change, TRAILERS)
    self.assertEqual(self.shown()[0], {1: (True, 10.0), 2: (True, 11.0), 3: (True, 12.0)})
    self.assertEqual(len(self.lines()), 3)

  def test_the_power_can_go_at_any_byte(self):
    self.change('add', name='Ramps up', trailer=BOAT)
    self.own.change(taps(tick(1, 10.0), tick(101, 11.0), fresh={'until': 3.0, 'time': 9.0}), TRAILERS)
    self.change('order', steps=[101, 1])
    whole = self.path.read_bytes()
    for cut in range(len(whole)):
      self.path.write_bytes(whole[:cut])
      own = Checklist(self.path)
      self.assertTrue({step for step, _ in STEPS} <= {step for step, _ in self.names(own)})
      own.page(TRAILERS, BOAT)
      own.change(taps(tick(8, 20.0)), TRAILERS)
      self.assertEqual(self.shown(own=Checklist(self.path))[0][8], (True, 20.0))

  def test_damaged_lines_and_ones_of_a_later_version(self):
    good = {'kind': 'tick', 'list': 0, 'step': 1, 'done': True, 'time': 5.0}
    lines = [good | {'version': 9, 'photo': 'x'},
             *(good | {key: value} for key, value in (('step', 0), ('step', None), ('time', 'x'), ('list', -1), ('kind', 'photo'))),
             {'kind': 'step', 'step': 3, 'name': ''}, {'kind': 'step', 'step': 4, 'name': 'Lights', 'trailer': 'x', 'gone': 1},
             {'kind': 'order', 'steps': [4, 'x', None, 2]}, {'kind': 'order', 'steps': 4},
             {'kind': 'fresh', 'list': 0, 'time': 5.0}, []]
    self.path.write_bytes(b'\xff\xfe{\n' + b''.join(json.dumps(line).encode() + b'\n' for line in lines))
    own = Checklist(self.path)
    self.assertEqual(self.names(own)[:3], [(4, 'Lights'), (2, STEPS[1][1]), (1, STEPS[0][1])])
    self.assertEqual(self.shown(own=own), ({1: (True, 5.0)}, None))

  def test_years_of_towing(self):
    """200 times a year for ten years, each time all of it, some of it twice: about 1.6 MB, read in a moment."""
    with mock.patch('os.fsync'):
      for number in range(2000):
        ticks = [tick(step, number * 1e4 + step) for step, _ in STEPS]
        self.own.change(taps(*ticks, trailer=number % 2, fresh={'until': number * 1e4, 'time': number * 1e4}), TRAILERS)
    self.assertLess(self.path.stat().st_size, 2.5e6)
    self.assertEqual(self.shown(BOAT, Checklist(self.path)), self.shown(BOAT))


class PagesTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    history = types.SimpleNamespace(root=self.folder, snapshot=lambda: {'routes': []})
    log = TripLog(lambda: FINGERPRINT, lambda: True, store=self.folder / 'trip-log.jsonl', history=history)
    self.pages = TruckPages(log, self.folder / 'fuel-prices.jsonl')

  def test_every_change_is_on_the_page_at_once(self):
    body = lambda: self.pages.page('checklist')['checklist']  # noqa: E731
    self.assertEqual((body()['trailer'], len(body()['steps'])), (None, len(STEPS)))  # also before the first drive
    self.pages.check(taps(tick(1, 100.0)))
    self.assertEqual(body()['ticks'], [tick(1, 100.0)])
    boat = self.pages.trailer({'action': 'add', 'name': 'Boat'})['trailer']
    self.pages.trailer({'action': 'now', 'trailer': boat})
    self.assertEqual((body()['trailer'], body()['trailers'], body()['ticks']), (boat, [{'id': boat, 'name': 'Boat'}], []))
    step = self.pages.check({'action': 'add', 'name': 'Drain plug in', 'trailer': boat})['step']
    self.pages.trailer({'action': 'remove', 'trailer': boat})
    self.assertEqual((body()['trailer'], body()['steps'][-1]), (None, {'id': step, 'name': 'Drain plug in', 'trailer': boat}))
    with self.assertRaisesRegex(ValueError, 'This trailer was removed'):
      self.pages.check({'action': 'add', 'name': 'Straps', 'trailer': boat})

  def test_the_page_script_takes_what_this_sends(self):
    self.pages.check(taps(tick(1, 100.25), tick(2, 101.0, False), fresh={'until': 50.0, 'time': 60.0}))
    script = Path(module.__file__).parent / 'web/js/checklist.js'
    program = f'import {{ validChecklist }} from {json.dumps(script.as_uri())}; if (!validChecklist(JSON.parse(process.argv[1]))) process.exit(3)'
    result = subprocess.run(['node', '--input-type=module', '-e', program, json.dumps(self.pages.page('checklist'))],
                            capture_output=True, text=True, timeout=60, check=False)
    self.assertEqual(result.returncode, 0, result.stderr)


class HTTPTest(unittest.TestCase):
  def test_only_in_park_and_only_directly(self):
    values = {}
    with comma(values=values, off=lambda: values.get('gear') is None and values['off']) as it:
      cookie, file = ask(it.local, '/api/auth/session')[2], it.root / 'checklist.jsonl'
      here = lambda payload: ask(it.local, CHECKLIST, payload, cookie=cookie)[:2]  # noqa: E731
      for gear, off in (('D', False), ('R', False), ('N', True), (None, False)):
        values.update(gear=gear, off=off)
        self.assertEqual(here(taps(tick(1, 5.0))), (409, {'error': 'The checklist can be changed while the truck is parked'}))
        self.assertEqual(ask(it.local, CHECKLIST, cookie=cookie)[0], 200)
      self.assertFalse(file.exists())
      for number, (gear, off) in enumerate((('P', False), (None, True))):
        values.update(gear=gear, off=off)
        self.assertEqual(here(taps(tick(1, 5.0 + number))), (200, {'saved': True}))
      self.assertEqual(here({'action': 'add', 'name': 'x' * 50, 'trailer': None}), (400, {'error': 'Use 1 to 40 characters'}))
      with mock.patch.object(module.ChecklistStore, 'append', side_effect=OSError(28, 'No space left on device')):
        self.assertEqual(here(taps(tick(1, 9.0))), (503, {'error': 'It could not be saved'}))
      kept = file.read_bytes()
      login, away = it.sign_in()
      for prefix in it.prefixes:
        self.assertEqual(ask(it.remote, prefix + CHECKLIST, cookie=login, **away)[0], 200)
        for payload in (taps(tick(1, 50.0)), {'action': 'add', 'name': 'x', 'trailer': None}, {'action': 'remove', 'step': 1}, {}):
          self.assertEqual(ask(it.remote, prefix + CHECKLIST, payload, cookie=login, **away)[:2],
                           (403, {'error': 'The checklist can only be changed with a direct connection to the comma', 'code': 'local_only'}))
      self.assertEqual(ask(it.local, CHECKLIST, taps(tick(1, 50.0)), cookie='nobody')[0], 401)
      self.assertEqual(ask(it.remote, CHECKLIST, cookie='nobody', **away)[0], 401)
      self.assertEqual(file.read_bytes(), kept)
      for peer, destination in (OWN_WIFI, ('10.99.0.3', '10.99.0.20')):  # and a VPN
        comes_from(it.local, peer, destination)
        host = f'{destination}:{it.local.server_port}'
        own = ask(it.local, '/api/auth/session', host=host)[2]
        self.assertEqual(ask(it.local, CHECKLIST, taps(tick(2, 60.0)), cookie=own, host=host)[0], 200)


if __name__ == '__main__':
  unittest.main()
