"""The page Engine: made-up drives with known answers. What a drive itself says: test_truck_engine."""

import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import unittest

from openpilot.starpilot.galaxy import engine, service_log, trip_merge
from openpilot.starpilot.galaxy.engine import DIGITS, LAST, LISTED, NAMES, SYSTEMS, cycles, judge, overview, parse_engine, percentile
from openpilot.starpilot.galaxy.tests.test_truck_pages import line, name, ready
from openpilot.starpilot.galaxy.trip_log import TRIP_VERSION, TripStore
from openpilot.starpilot.galaxy.truck_engine import DIGITS as KEPT, PEAKS, SHOWN

USUAL = {'turbo': 94.8, 'compressor': 63.0, 'vanes': 77.0, 'air': 78.0, 'cooler': 89.0, 'exhaust': 2.0, 'filter': .56, 'fluid': 72.5, 'rail': 370,
         'line': 158.0, 'converter': 12.0}
# The least change worth a word
LEAST = {'turbo': .5, 'compressor': 1.5, 'vanes': 1, 'air': 3, 'cooler': 1.5, 'exhaust': .08, 'filter': .05, 'fluid': 2, 'rail': 100, 'line': 2, 'converter': 5}
MOMENT = {'rpm': 2600, 'mph': 60, 'boost': 25.0, 'turbo': 108.0, 'vanes': 50, 'exhaust': 32.0, 'asked': 28000, 'rail': 27800, 'exhaustF': 380, 'timing': 12.0,
          'airFuel': 21.0}


def heard(number=0, pull=None, cruise=None, seconds=1000, looks=200, **values):
  """What truck_engine kept of one drive, a little different each time, as real ones are."""
  kept = {key: round(value * (1 + .002 * (number % 5 - 2)), KEPT[key]) for key, value in USUAL.items()} | values
  return {'seconds': seconds, 'systems': {key: [value, looks] for key, value in kept.items() if value is not None},
          'pull': MOMENT | {'horsepower': 300 + number % 7, 'cleaning': False} | (pull or {}), 'cruise': MOMENT | {'looks': 300} | (cruise or {}),
          'peaks': {'boost': 27.0, 'turbo': 112.0, 'exhaust': 40.0, 'rail': 28000, 'exhaustF': 400}, 'locked': [98, 100]}


def one(number, kept=None, step=0, outside=45, cleaning=0, on=None, **values):
  return line(number, on, changes={'engine': heard(number, **values) if kept is None else kept, 'filterStart': step, 'filterEnd': step,
                                   'cleaningSeconds': cleaning,
                                   'whole': {'outsideF': outside}})


def page(*lines, entries=()) -> dict:
  return overview(ready(*lines), entries)


def system(key, *lines, entries=()) -> dict:
  return next(item for item in page(*lines, entries=entries)['systems'] if item['id'] == key)


def verdicts(values, least=1.5) -> str:
  """After each value: s for same, m for more, l for less, a dot for too early."""
  return ''.join((judge(values[:end], least)['verdict'] or '.')[0] for end in range(1, len(values) + 1))


class SystemTest(unittest.TestCase):
  def test_nothing_changed(self):
    result = page(*(one(number) for number in range(40)))
    self.assertEqual([item['id'] for item in result['systems']], list(SYSTEMS))
    for item in result['systems']:
      self.assertEqual((item['verdict'], item['drives'], len(item['points']), item['day'], item['drive']), ('same', 40, 40, '2026-11-13', name(39)), item['id'])
      self.assertAlmostEqual(item['value'], USUAL[item['id']], delta=USUAL[item['id']] * .012)
      self.assertLessEqual(item['usual'][0], USUAL[item['id']] * 1.001)
      self.assertGreaterEqual(item['usual'][1], USUAL[item['id']] * .999)
    self.assertEqual((result['plugged'], result['drives'], result['seconds'], result['locked']), (True, 40, 40000, 98.0))

  def test_too_few_drives_say_nothing(self):
    for count in (1, 10, 11, 19, 20, 24, 25):
      for item in page(*(one(number) for number in range(count)))['systems']:
        early = count < (20 if item['id'] == 'filter' else 25)
        self.assertEqual([item[key] is None for key in ('verdict', 'usual', 'first', 'change', 'value')], [early] * 4 + [False], (item['id'], count))

  def test_a_drive_with_too_few_looks_does_not_count(self):
    for key in SYSTEMS:
      looks = {'exhaust': 20, 'filter': 20, 'fluid': 60, 'rail': 10, 'converter': 30}.get(key, 15)
      for count in (looks - 1, looks):
        self.assertEqual(key in parse_engine(heard(looks=count))['systems'], count >= looks)
    old = [one(number) for number in range(30)]
    item = system('turbo', *old, one(30, turbo=None), one(31, turbo=None))
    self.assertEqual((item['day'], item['drive'], item['drives'], item['silent']), ('2026-11-03', name(29), 30, None))  # the last one that knows it
    self.assertIsNone(system('turbo', *(one(number, turbo=None) for number in range(30)))['value'])

  def test_what_changed_and_by_how_much(self):
    for key, usual in USUAL.items():
      least = LEAST[key]
      for sign, word in ((1, 'more'), (-1, 'less')):
        def lately(by):
          return system(key, *(one(number) for number in range(30)), *(one(30 + number, **{key: round(usual + by, 4)}) for number in range(LAST)))  # noqa: B023
        item = lately(sign * (least + usual * .02))
        self.assertEqual(item['verdict'], word, key)
        self.assertAlmostEqual(item['change'], sign * (least + usual * .02), delta=max(usual * .003, 10 ** -DIGITS[key] * .06))
        self.assertEqual(lately(sign * least * .9)['verdict'], 'same', f'{key}: too little to be worth a word')
        flat = [usual] * 30 + [usual + sign * least * 1.1] * LAST  # and outside of all there was before
        self.assertEqual(judge(flat, SYSTEMS[key][1])['verdict'], word, key)
        self.assertEqual(judge([usual] * 30 + [usual + sign * least * .9] * LAST, SYSTEMS[key][1])['verdict'], 'same', key)

  def test_a_fault_that_stays_is_told_as_long_as_it_stays(self):
    """What it is compared with never takes the fault in, however long that goes on, whether it came after thirty drives or after ninety."""
    usual = [89 + .1 * (number % 7) for number in range(100)]
    for start in (30, 90):
      found = verdicts(usual[:start] + [80.0] * 400)
      self.assertEqual(found, '.' * 24 + 's' * (start - 20) + 'l' * 396)
    item = system('cooler', *(one(number) for number in range(40)), *(one(40 + number, cooler=80.0) for number in range(60)))
    self.assertEqual((item['verdict'], item['since'], item['usual']), ('less', '2026-11-14', [89, 89]))
    self.assertEqual(item['first'], {'drives': 35, 'from': '2026-10-05', 'until': '2026-11-08'})  # none since it was told
    # Gone again: then it is as it was, and the range goes on to sixty and stays there.
    after = [*(one(number) for number in range(40)), *(one(40 + number, cooler=80.0) for number in range(20)), *(one(60 + number) for number in range(90))]
    item = system('cooler', *after)
    self.assertEqual((item['verdict'], item['since'], item['first']['drives']), ('same', None, 60))

  def test_a_slow_change_is_told(self):
    """A tenth in 300 drives, too slow for a range that moves along."""
    pick = random.Random(4)
    found = verdicts([89 - 9 * number / 300 + pick.gauss(0, 1.5) for number in range(400)])
    self.assertEqual(set(found[:80]), {'.', 's'})
    self.assertEqual(set(found[250:]), {'l'})

  def test_which_sixty(self):
    values = [float(number % 20) for number in range(200)]
    self.assertEqual(judge(values, 1)['usual'], list(range(60)))
    self.assertEqual(judge(values[:25], 1)['usual'], list(range(15)))
    self.assertEqual(judge(values[:24], 1)['usual'], [])
    found = judge([10.0] * 50 + [12.0] * 3 + [10.0] * 3 + [12.0] * 9, 1)
    self.assertEqual((found['verdict'], found['since'], found['change']), ('more', 50, 2.0))

  def test_a_line_without_new_values(self):
    """A part that gives none any more is not as always. Short drives often have none, so they don't count."""
    old = [one(number) for number in range(40)]
    for count, miles, silent in ((7, 10.0, None), (8, 8.0, 8), (30, 10.0, 30), (30, 7.9, None)):
      rest = [one(40 + number, fluid=None) | {'miles': miles} for number in range(count)]
      item = system('fluid', *old, *rest)
      self.assertEqual((item['silent'], item['day']), (silent, '2026-11-13'), (count, miles))
      self.assertIsNone(system('turbo', *old, *rest)['silent'])
    self.assertIsNone(system('fluid', *old, *rest, one(80))['silent'])  # and there it is again
    unplugged = [one(40 + number, {'seconds': 0}) for number in range(30)]
    self.assertEqual({item['silent'] for item in page(*old, *unplugged)['systems']}, {None})
    self.assertIsNone(system('fluid', *(one(number, fluid=None) for number in range(30)))['silent'])  # never had one: that says "nothing yet"
    item = system('filter', *old, *(one(40 + number, filter=None, step=2) for number in range(45)))
    self.assertEqual((item['silent'], item['neverEmpty']), (45, None))  # one reason is enough

  def test_a_filter_takes_fewer_drives(self):
    """Only one drive in four has it empty."""
    some = lambda count, **now: [one(number, step=2 * (number % 4 > 0), **now) for number in range(count)]  # noqa: E731
    for count, drives, verdict in ((73, 19, None), (77, 20, 'same')):
      item = system('filter', *some(count))
      self.assertEqual((item['drives'], item['verdict'], item['takes']), (drives, verdict, 20))
    self.assertEqual({key: system(key, one(1))['takes'] for key in SYSTEMS}, dict.fromkeys(SYSTEMS, 25) | {'filter': 20})
    # A fifth tighter for good, after forty drives: ten with it empty.
    item = system('filter', *some(40), *(one(40 + number, step=2 * (number % 4 > 0), filter=.56 * 1.2) for number in range(40)))
    self.assertEqual((item['verdict'], item['since'], item['first']['drives']), ('more', '2026-11-14', 10))

  def test_a_filter_that_is_never_empty(self):
    old = [one(number) for number in range(30)]
    for count, found in ((39, None), (40, {'drives': 40, 'since': '2026-11-03'})):
      item = system('filter', *old, *(one(30 + number, step=2) for number in range(count)))
      self.assertEqual((item['neverEmpty'], item['silent']), (found, None))
    self.assertIsNone(system('turbo', *old, *(one(30 + number, step=2) for number in range(40)))['neverEmpty'])

  def test_other_weather_than_in_the_first_drives(self):
    first = [one(number, outside=30 + number % 21) for number in range(50)]  # 30 to 50 F
    for key, value, word, outside, other, enough in (
        # Fresh air, six points more: it takes 34 degrees to make that.
        ('air', 84, 'more', 45, None, False), ('air', 84, 'more', 55, None, False), ('air', 84, 'more', 56, 'warmer', False),
        ('air', 84, 'more', 72, 'warmer', False),
        ('air', 84, 'more', 75, 'warmer', True), ('air', 84, 'more', 25, None, False), ('air', 84, 'more', 5, 'colder', False),
        ('air', 72, 'less', 75, 'warmer', False), ('air', 72, 'less', 5, 'colder', True), ('air', 81.1, 'more', 58, 'warmer', True),
        # A cooler that lets heat through isn't the weather, at no temperature.
        ('cooler', 80, 'less', 95, 'warmer', False), ('cooler', 80, 'less', 0, 'colder', False)):
      item = system(key, *first, *(one(50 + number, outside=outside, **{key: value}) for number in range(12)))
      self.assertEqual(item['verdict'], word)
      self.assertEqual(item['weather'], {'low': 30, 'high': 50, 'now': outside, 'other': other, 'enough': enough}, (key, value, outside))
    self.assertIsNone(system('air', *first, *(one(50 + number, outside=None) for number in range(12)))['weather'])
    self.assertEqual(set(engine.WEATHER), set(SYSTEMS))

  def test_weather_can_be_enough_inside_of_what_it_was(self):
    wide = [one(number, outside=10 + number * 13 % 61) for number in range(61)]  # 10 to 70 F, the middle 40
    item = system('air', *wide, *(one(61 + number, outside=68, air=82.0) for number in range(12)))
    self.assertEqual((item['verdict'], item['weather']), ('more', {'low': 10, 'high': 70, 'now': 68, 'other': 'warmer', 'enough': True}))

  def test_the_converter_was_locked_in_the_last_ten(self):
    slipping = [one(number) for number in range(50)]
    for item in slipping[40:]:
      item['truck']['engine']['locked'] = [30, 100]
    self.assertEqual(page(*slipping)['locked'], 30)

  def test_an_entry_in_the_service_log_starts_a_line_anew(self):
    entry = lambda text, day: {'name': text, 'day': day}  # noqa: E731
    lines = [*(one(number, cooler=80.0) for number in range(40)), *(one(40 + number) for number in range(30))]  # a new one on November 13
    self.assertEqual(system('cooler', *lines)['verdict'], 'more')
    for text in ('Charge cooler', 'charge COOLER'):
      item = system('cooler', *lines, entries=[entry(text, '2026-10-20'), entry(text, '2026-11-13'), entry(text, '2026-11-01')])
      self.assertEqual((item['verdict'], item['drives'], item['anew'], len(item['points'])), ('same', 30, '2026-11-13', 70))
      self.assertEqual(item['first'], {'drives': 20, 'from': '2026-11-14', 'until': '2026-12-03'})
      self.assertEqual([own for _, _, own in item['points']], [False] * 40 + [True] * 30)
    item = system('cooler', *lines, entries=[entry('Charge cooler', '2026-12-01')])
    self.assertEqual((item['verdict'], item['usual'], item['drives'], item['value']), (None, None, 12, system('cooler', *lines)['value']))
    for other in ('Transmission fluid and filters', 'Fuel filters', 'Cooler', 'Turbo speed'):
      self.assertEqual(system('cooler', *lines, entries=[entry(other, '2026-11-13')])['verdict'], 'more')
    self.assertIsNone(system('line', *lines, entries=[entry('Transmission fluid and filters', '2026-11-13')])['anew'])

  def test_one_odd_drive_is_no_change(self):
    for odd in range(30, 40):
      self.assertEqual(system('cooler', *(one(number, **({'cooler': 60.0} if number == odd else {})) for number in range(40)))['verdict'], 'same')
    half = [one(number, **({'cooler': 60.0} if number >= 36 else {})) for number in range(40)]
    self.assertEqual(system('cooler', *half)['verdict'], 'same')
    most = [one(number, **({'cooler': 60.0} if number >= 34 else {})) for number in range(40)]
    self.assertEqual(system('cooler', *most)['verdict'], 'less')

  def test_drives_scatter(self):
    """A hundred times the real scatter without any change: hardly ever a word. And what was usual is where 90% of the drives are."""
    pick, words = random.Random(3), 0
    for _ in range(100):
      values = [round(pick.gauss(89, 1.9), 1) for _ in range(40)]
      words += judge(values, SYSTEMS['cooler'][1])['verdict'] != 'same'
    self.assertLessEqual(words, 3)
    spread = [one(number, vanes=50.0 + number * 7 % 40) for number in range(50)]  # the forty before the last ten: 50 to 89
    self.assertEqual(system('vanes', *spread)['usual'], [52, 87])
    values = list(range(101))
    self.assertEqual([percentile(values, share) for share in (0, .05, .5, .95, 1)], [0, 5, 50, 95, 100])
    self.assertEqual(percentile([7], .95), 7)
    self.assertEqual(percentile([1, 2], .25), 1.25)

  def test_the_weather_is_taken_out_of_the_exhaust_pressure(self):
    # Forty drives that get colder, and nothing else: .0052 for each degree
    cooling = [one(number, outside=80 - number, exhaust=round(2.0 + .0052 * (35 - number), 3)) for number in range(60)]
    item = system('exhaust', *cooling)
    self.assertEqual(item['verdict'], 'same')
    self.assertEqual({value for _, value, _ in item['points']}, {2.0})
    self.assertIsNone(system('exhaust', one(0, outside=None))['value'])

  def test_only_an_empty_filter_is_compared(self):
    def months(last):
      """Four times the filter fills up, from .56 to .80, and is cleaned."""
      found, number = [], 0
      for cycle in range(4):
        for step, psi in ((0, .56), (0, .57), (0, .55), (0, .56), (0, .58), (0, .55), (0, .56), (1, .63), (2, .68), (3, .75), (4, .80)):
          found.append(one(number, step=step, filter=psi if cycle < 3 or step else last))
          number += 1
        if cycle < 3:
          found.append(one(number, step=2, cleaning=1800, filter=None))
          number += 1
      return found
    drives = months(.56)
    item = system('filter', *drives)
    self.assertEqual((item['drives'], item['verdict'], len(item['points'])), (28, 'same', 44))
    self.assertEqual(item['usual'], [.55, .58])
    self.assertEqual(item['first'], {'drives': 18, 'from': '2026-10-05', 'until': '2026-11-01'})
    self.assertEqual(item['value'], .8)  # the newest drive, filling up: that is no change
    self.assertEqual([own for _, _, own in item['points'][-5:]], [True, False, False, False, False])
    result = page(*drives)
    self.assertEqual([(own['psi'], own['drives']) for own in result['cycles']], [(.56, 7)] * 4)
    self.assertEqual([own['day'] for own in result['cycles']], [None, *result['cleanings']])
    self.assertEqual(len(result['cleanings']), 3)
    self.assertEqual(system('filter', *months(.70))['verdict'], 'more')  # what stays in it for good: seven of the last ten empty drives
    self.assertEqual(page(*months(.70))['cycles'][-1]['psi'], .7)
    self.assertEqual(cycles(ready()), [])

  def test_a_cleaning_that_still_goes_on_is_not_a_line_yet(self):
    for until, days in ((10.0, []), (4.0, ['2026-10-08'])):  # ten miles
      on = {'engine': heard(), 'cleaningSeconds': 900, 'cleaningMiles': 4.0, 'cleaningFrom': 0.0, 'cleaningUntil': until}
      self.assertEqual(page(*(one(number) for number in range(3)), line(3, changes=on))['cleanings'], days)

  def test_empty_means_all_the_way(self):
    for changes, drives_ in (({}, 1), ({'filterStart': 1}, 0), ({'filterEnd': 1}, 0), ({'cleaningSeconds': 60}, 0), ({'filterStart': None}, 0)):
      own = line(0, changes={'engine': heard(), 'filterStart': 0, 'filterEnd': 0, 'cleaningSeconds': 0} | changes)
      self.assertEqual(system('filter', own)['drives'], drives_, changes)

  def test_the_page_stays_small(self):
    lines = [one(number, on=number / 4) for number in range(1000)]
    result = page(*lines)
    self.assertEqual({len(item['points']) for item in result['systems']}, {LISTED})
    self.assertLess(len(json.dumps(result)), 75_000)


class DriveTest(unittest.TestCase):
  def test_the_newest_drive(self):
    last = page(one(0), one(1, pull={'boost': 30.0, 'horsepower': 350}))['last']
    self.assertEqual((last['id'], last['day'], last['time'], last['pull']['boost'], last['pull']['horsepower'], last['cruise']['mph'], last['step']),
                     (name(1), '2026-10-06', '08:00', 30.0, 350, 60, 0))
    self.assertIsNone(page(one(0, cruise={'looks': 59}))['last']['cruise'])
    self.assertIsNotNone(page(one(0, cruise={'looks': 60}))['last']['cruise'])
    kept = heard()
    self.assertIsNone(page(one(0, kept | {'pull': None}))['last']['pull'])

  def test_without_the_gauge(self):
    nothing = {'seconds': 0}
    self.assertEqual(page(one(0, nothing)), page(one(0, nothing)) | {'last': None, 'drives': 0, 'since': None, 'systems': [], 'plugged': False, 'pulls': [],
                                                                     'best': [], 'locked': None})
    unplugged = page(one(0), one(1, nothing))
    self.assertEqual((unplugged['plugged'], unplugged['drives'], unplugged['last']['id']), (False, 1, name(0)))
    # A drive that the version before has read says nothing about the gauge.
    older = page(one(0), line(1))
    self.assertEqual((older['plugged'], older['last']['id']), (True, name(0)))
    self.assertEqual(page(line(0), line(1))['last'], None)
    self.assertEqual(page(line(0), one(1, nothing), one(2), one(3))['since'], '2026-10-07')  # not the trip log's first day

  def test_the_hardest_pulls_and_the_highest_of_all(self):
    lines = [one(number, pull={'horsepower': 200 + 10 * number}) for number in range(8)]
    lines.append(one(8, heard() | {'pull': None}))
    lines.append(one(9, pull={'horsepower': None}))
    lines.append(one(10, heard(10, pull={'horsepower': 100}) | {'peaks': {'boost': 33.0, 'turbo': None, 'exhaust': 1, 'rail': 1, 'exhaustF': 1}}))
    result = page(*lines)
    self.assertEqual([pull['horsepower'] for pull in result['pulls']], [270, 260, 250, 240, 230])
    self.assertEqual({item['id']: (item['value'], item['day']) for item in result['best']},
                     {'boost': (33.0, '2026-10-15'), 'turbo': (112.0, '2026-10-05'), 'exhaust': (40.0, '2026-10-05'), 'rail': (28000, '2026-10-05'),
                      'exhaustF': (400, '2026-10-05')})

  def test_nothing_of_a_damaged_line_becomes_a_number(self):
    for wrong in (None, 7, 'x', [], {}, {'seconds': -1}, {'seconds': 'x'}, {'seconds': True}):
      self.assertIsNone(parse_engine(wrong), wrong)
    bare = parse_engine({'seconds': 5})
    self.assertEqual((bare['systems'], bare['pull'], bare['cruise'], bare['locked'], set(bare['peaks'].values())), ({}, None, None, [0, 0], {None}))
    good = heard()
    self.assertEqual(set(parse_engine(good)['systems']), set(SYSTEMS))
    for wrong in (94.8, [94.8], [94.8, 200, 1], ['94.8', 200], [94.8, 20.5], [94.8, True], [True, 200], [float('nan'), 200], [float('inf'), 200], [1e9, 200],
                  [-5, 200], None):
      self.assertNotIn('turbo', parse_engine(good | {'systems': good['systems'] | {'turbo': wrong}})['systems'], wrong)
    for key in MOMENT:
      for wrong in ('1', None, 1e9, -1e9, [1], True, float('nan')):
        self.assertIsNone(parse_engine(good | {'pull': good['pull'] | {key: wrong}})['pull'][key], key)
    for wrong in ([1], [1, 'x'], [-1, 5], 7, [True, 5]):
      self.assertEqual(parse_engine(good | {'locked': wrong})['locked'], [0, 0])
    self.assertEqual(json.loads(json.dumps(page(one(0, good | {'extra': 1}))))['drives'], 1)

  def test_the_page_script_takes_what_this_sends(self):
    node = shutil.which(os.environ.get('STARPILOT_NODE') or 'node')
    self.assertIsNotNone(node, 'Node.js is required')
    many = [one(number, step=number % 4, cleaning=1800 * (number % 12 == 11)) for number in range(60)]
    pages = [page(), page(line(0)), page(one(0, {'seconds': 0})), page(one(0, {'seconds': 5})), page(*many), page(*many, one(60, {'seconds': 0})),
             page(*many[:5]), page(*many, *(one(60 + number, outside=90, cooler=70.0, fluid=None, step=2) for number in range(50))),
             page(*many, entries=[{'name': 'Turbo speed', 'day': '2026-10-20'}]),
             page(one(0, {'seconds': 9, 'systems': {'turbo': [94.8, 20]}, 'pull': {}, 'cruise': {'looks': 99}, 'locked': [0, 0]}))]
    self.assertEqual([len(found['cleanings']) for found in pages], [0, 0, 0, 0, 5, 5, 0, 5, 5, 0])
    script = """
import { readFileSync } from 'node:fs'
import { NAMES, validEngine } from './web/js/engine.js'
const { names, pages } = JSON.parse(readFileSync(0, 'utf8'))
for (const [id, name] of Object.entries(names)) if (NAMES[id].name !== name) { console.log(id); process.exit(1) }
for (const engine of pages)
  if (!validEngine({ schemaVersion: 1, state: 'ready', pending: 0, since: '2026-10-05', until: '2026-10-05', engine })) {
    console.log(JSON.stringify(engine))
    process.exit(1)
  }"""
    result = subprocess.run([node, '--input-type=module', '-e', script], cwd=Path(engine.__file__).parent,
                            input=json.dumps({'names': NAMES, 'pages': pages}, allow_nan=False),
                            capture_output=True, text=True, timeout=60)
    self.assertEqual(result.returncode, 0, result.stdout[:1500] + result.stderr[:1500])

  def test_old_drives_get_it_by_a_file(self):
    """The comma knows the drive, also how it got warm, only not this. What it read itself stays."""
    warming, own, other = {'oil': [59, 640, 1], 'transmission': None}, heard(1), heard(3)
    with tempfile.TemporaryDirectory() as folder:
      path = Path(folder) / 'trip-log.jsonl'
      mine = line(1, changes={'warming': warming, 'oilLife': 7}) | {'version': TRIP_VERSION}
      def theirs(kept):
        return json.dumps(line(1, changes={'warming': None, 'oilLife': 3, 'engine': kept}) | {'version': TRIP_VERSION}).encode() + b'\n'
      TripStore(path).append(mine)
      self.assertEqual(trip_merge.merge(TripStore(path), theirs(own))['completed'], 1)
      self.assertEqual(trip_merge.merge(TripStore(path), theirs(other)), {'added': 0, 'completed': 0, 'there': 1, 'damaged': 0})
      self.assertEqual(json.loads(TripStore(path).records[name(1)]['truck']), mine['truck'] | {'engine': own})

  def test_both_sides_know_the_same_values(self):
    self.assertEqual(set(SYSTEMS), set(KEPT))
    self.assertEqual(set(DIGITS), set(KEPT))
    self.assertEqual(list(NAMES), list(SYSTEMS))
    self.assertFalse(set(NAMES.values()) & set(service_log.NAMES.values()))  # the usual work starts nothing anew
    self.assertEqual(set(engine.MOMENT), set(SHOWN) | {'airFuel'})
    self.assertEqual(engine.PEAKS, tuple(PEAKS))

  def test_it_only_looks(self):
    """Nothing here or in the recorder's part can send a message, and no position is read."""
    for module in ('engine', 'truck_engine'):
      source = Path(engine.__file__).with_name(f'{module}.py').read_text()
      for word in ('sendcan', 'PubMaster', 'pub_sock', 'can_send', 'new_message', 'latitude', 'longitude', 'gps', 'socket', 'subprocess'):
        self.assertNotIn(word, source, module)


if __name__ == '__main__':
  unittest.main()
