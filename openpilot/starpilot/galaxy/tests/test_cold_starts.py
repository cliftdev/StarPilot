"""Cold starts: made-up mornings with known answers."""

import ast
import json
from pathlib import Path
import random
from statistics import median
import unittest

from openpilot.starpilot.galaxy import cold_starts, truck_facts
from openpilot.starpilot.galaxy.cold_starts import LAST, LISTED, LONGEST_STAND, OTHER_GALLONS, as_if, change, overview, parse_warming, starts
from openpilot.starpilot.galaxy.tests.test_truck_pages import day, line, ready, today
from openpilot.starpilot.galaxy.truck_pages import COLD_COOLANT_F, _weeks


def morning(number, engine=60, road=45, gallons=None, seconds=360, miles=1.7, volts=11.5, parked=900, warm=True, changes=None, **own):
  """One cold start a day. Without gallons it takes exactly what these temperatures take, .21 as if at 60 and 45 F."""
  gallons = .21 - .0016 * ((engine or 60) - 60) - .0010 * (road - 45) if gallons is None else gallons
  truck = {'cold': [seconds, miles, round(gallons, 4)], 'hot': [900, 8.0, .4] if warm else None, 'batteryStartV': volts, 'parkedMinutes': parked,
           'whole': {'outsideF': road}}
  counter = {'counterStart': 1000 + number * 100, 'counterEnd': 1100 + number * 100}
  return line(number, changes=truck | (changes or {}), **({'coolantStartF': engine} | counter | own))


def page(*lines):
  trips = ready(*lines)
  return overview(trips, _weeks(trips, today(trips)), COLD_COOLANT_F)


def rows(*lines):
  return starts(ready(*lines), COLD_COOLANT_F)


class StartTest(unittest.TestCase):
  def test_one_start(self):
    [row] = rows(morning(0, 57, 29, volts=11.1, parked=4080))
    self.assertEqual({key: row[key] for key in ('time', 'engineF', 'roadF', 'parkedMinutes', 'seconds', 'miles', 'volts')},
                     {'time': '08:00', 'engineF': 57, 'roadF': 29, 'parkedMinutes': LONGEST_STAND, 'seconds': 360, 'miles': 1.7, 'volts': 11.1})
    self.assertAlmostEqual(row['same'], .21, 3)

  def test_a_warm_engine_is_no_cold_start(self):
    self.assertEqual([row['engineF'] for row in rows(morning(0, 109), morning(1, 110), morning(2, 185), morning(3, None))], [109])

  def test_warm_means_the_same_as_for_the_fuel(self):
    self.assertEqual(cold_starts.WARM_F, truck_facts.COLD_ENGINE_F)

  def test_never_warm_or_never_seen_is_unknown(self):
    for own in ({'warm': False}, {'changes': {'cold': None}}, {'changes': {'cold': [360, 1.7]}}):
      [row] = rows(morning(0, **own))
      self.assertEqual((row['engineF'], row['seconds'], row['miles'], row['gallons'], row['same']), (60, None, None, None, None), own)
    [row] = rows(morning(0, changes={'whole': {'outsideF': None}}))
    self.assertEqual((row['roadF'], row['same'], row['seconds']), (None, None, 360))
    [row] = rows(line(0, truck=None, coolantStartF=50))
    self.assertEqual([row[key] for key in ('roadF', 'parkedMinutes', 'seconds', 'gallons', 'volts')], [None] * 5)
    self.assertIsNone(rows(morning(0, gallons=0))[0]['gallons'])

  def test_the_oil_and_the_transmission(self):
    keys = ('oilF', 'oilSeconds', 'transmissionSeconds', 'notWarm')
    nothing = [None, None, None, []]
    for warming, expected in (({'oil': [59, 640, 1], 'transmission': [61, 700, 1]}, [59, 640, 700, []]),
                              ({'oil': [59, 640, 1], 'transmission': [61, None, 0]}, [59, 640, None, ['transmission']]),
                              ({'oil': [59, None, 1], 'transmission': None}, [59, None, None, []]), (None, nothing), ({}, nothing), ('no', nothing)):
      [row] = rows(morning(0, changes={'warming': warming}))
      self.assertEqual([row[key] for key in keys], expected, warming)
    never = {'warming': {'oil': [59, None, 0], 'transmission': [61, None, 0]}, 'whole': {'outsideF': 40, 'coolantMaxF': 150}}
    [row] = rows(morning(0, warm=False, seconds=540, changes=never))
    self.assertEqual((row['notWarm'], row['driven'], row['seconds']), (['engine', 'oil', 'transmission'], 1200, None))
    [row] = rows(morning(0, changes={'hot': None, 'whole': {'outsideF': 40, 'coolantMaxF': 190}}))  # it got warm, only its fuel isn't known
    self.assertEqual((row['notWarm'], row['seconds']), ([], None))

  def test_nothing_of_a_damaged_line_becomes_a_number(self):
    good = {'oil': [59, 640, 1], 'transmission': [61, None, 0]}
    self.assertEqual(parse_warming(good), {'oil': (59, 640, True), 'transmission': (61, None, False)})
    for wrong in ([59, 640], [59, 640, 2], [59, 640, True], [59, 640, None], '59', {}, 7):
      self.assertIsNone(parse_warming(good | {'oil': wrong})['oil'], wrong)
    for wrong, expected in (([900, -5, 1], (None, None, True)), (['59', 1.5, 1], (None, None, True)), ([True, 1e9, 0], (None, None, False))):
      self.assertEqual(parse_warming(good | {'oil': wrong})['oil'], expected, wrong)

  def test_a_recording_without_its_first_minutes_has_no_start(self):
    late = {'oil': [None, None, 1], 'transmission': [None, None, 1]}
    self.assertEqual([row['engineF'] for row in rows(morning(0, 60), morning(1, 100, changes={'warming': late}), morning(2, 62))], [60, 62])
    self.assertEqual(len(rows(morning(0, changes={'warming': late | {'oil': [59, 640, 1]}}))), 1)

  def test_volts_while_charging_begins_are_not_the_battery(self):
    self.assertEqual([row['volts'] for row in rows(*(morning(number, volts=volts) for number, volts in enumerate((11.1, 12.0, 12.4, 12.7, None))))],
                     [11.1, 12.0, None, None, None])

  def test_a_recording_that_begins_anew_is_no_start(self):
    again = morning(1, 80, parked=900, startTime=day(0) + 1260, counterStart=1100, counterEnd=1200)  # a minute after the first one ended, the same 900 minutes
    self.assertEqual([row['engineF'] for row in rows(morning(0, 60), again)], [60])
    self.assertEqual(len(rows(morning(0, parked=4080), morning(5, parked=4080, counterStart=1100))), 2)  # two long stands
    self.assertEqual(len(rows(morning(0, parked=1400), morning(1, parked=1400))), 2)  # the same minutes by chance

  def test_a_recording_that_begins_on_the_way_has_no_start(self):
    self.assertEqual([row['engineF'] for row in rows(morning(0, 60), morning(1, 100, counterStart=1105), morning(2, 62))], [60, 62])
    self.assertEqual(len(rows(morning(0), morning(1, counterStart=1101))), 2)  # the first tenth goes by before the comma records
    self.assertEqual(len(rows(morning(0), morning(1, counterStart=None))), 2)
    self.assertEqual(len(rows(morning(0), morning(9))), 2)  # eighty miles nobody recorded, and then a real start


class CompareTest(unittest.TestCase):
  def test_the_weather_is_no_change(self):
    """Warm days first, then colder ones: more fuel, and nothing to say."""
    trips = [morning(number, 90 - number, 60 - number) if number < 20 else morning(number, 95 - number, 65 - number) for number in range(30)]
    own = [row['gallons'] for row in rows(*trips)]
    self.assertGreater(median(own[20:]), median(own[:20]) + .02)
    self.assertAlmostEqual(change(rows(*trips)), 0, 3)
    self.assertEqual(page(*trips)['verdict'], 'same')

  def test_more_and_less_fuel(self):
    for share, word in ((1.15, 'more'), (1.05, 'same'), (.95, 'same'), (.85, 'less')):
      body = page(*(morning(number, gallons=.21 * (share if number >= 20 else 1)) for number in range(30)))
      self.assertEqual(body['verdict'], word, share)
      self.assertAlmostEqual(body['change'], .21 * (share - 1), 2)

  def test_too_early(self):
    self.assertIsNone(page(*(morning(number) for number in range(19)))['verdict'])
    self.assertEqual(page(*(morning(number) for number in range(20)))['verdict'], 'same')

  def test_colder_than_ever_isnt_compared(self):
    """The two numbers per degree are only known where they were measured."""
    before = [morning(number, 60 + number % 9, 40 + number % 9) for number in range(20)]
    self.assertIsNotNone(change(rows(*before, *(morning(20 + number, 57, 37) for number in range(10)))))
    for engine, road in ((10, 45), (62, 0), (-10, -10)):
      self.assertIsNone(change(rows(*before, *(morning(20 + number, engine, road, gallons=.5) for number in range(10)))), (engine, road))
    # Five of the last ten in the cold: the other five are too few.
    self.assertIsNone(change(rows(*before, *(morning(20 + number, 10 if number % 2 else 62, gallons=None) for number in range(10)))))

  def test_scatter_like_the_real_one_never_makes_a_word(self):
    pick, wrong, furthest, looked = random.Random(4), 0, 0.0, 0
    for _ in range(40):
      own = [{'engineF': engine, 'roadF': road, 'gallons': max(.01, .21 - .0016 * (engine - 60) - .0010 * (road - 45) + pick.gauss(0, .008))}
             for engine, road in ((pick.uniform(55, 100), pick.uniform(28, 65)) for _ in range(120))]
      own = [row | {'same': as_if(row)} for row in own]
      for count in range(2 * LAST, len(own)):
        if (value := change(own[:count])) is not None:
          furthest, wrong, looked = max(furthest, abs(value)), wrong + (abs(value) >= OTHER_GALLONS), looked + 1
    self.assertGreater(looked, 3000)
    self.assertEqual(wrong, 0)
    self.assertLess(furthest, .015)


class PageTest(unittest.TestCase):
  def test_everything_on_it(self):
    warming = {'oil': [54, 640, 1], 'transmission': [57, 720, 1]}
    body = page(morning(0, 73, seconds=934, volts=11.9), morning(1, 64, volts=None),
                morning(8, 55, 32, volts=11.1, changes={'warming': warming}), morning(9, 70, warm=False, volts=11.6))
    self.assertEqual((body['count'], body['measured'], body['last']['engineF'], [row['engineF'] for row in body['starts']]), (4, 3, 70, [70, 55, 64, 73]))
    self.assertEqual((body['coldest']['engineF'], body['longest']['seconds'], body['lowest']['volts']), (55, 934, 11.1))
    self.assertEqual(body['weeks'], [{'week': '2026-10-05', 'starts': 2, 'coldest': 64, 'seconds': 647, 'volts': 11.9},
                                     {'week': '2026-10-12', 'starts': 2, 'coldest': 55, 'seconds': 360, 'volts': 11.1}])
    self.assertEqual([body['usual'][key] for key in ('seconds', 'oilSeconds', 'transmissionSeconds')], [360, 640, 720])
    self.assertEqual((body['limits']['oil'], body['limits']['transmission']), (160, 140))
    self.assertEqual([point[0] for point in body['line']], [55, 73])
    self.assertAlmostEqual(body['line'][0][1] - body['line'][1][1], 18 * .0016, 4)
    self.assertAlmostEqual(page(*(morning(number, 60, 25) for number in range(3)))['line'][0][1], .23, 3)  # a cold road takes more
    self.assertEqual((body['change'], body['verdict']), (None, None))

  def test_weeks_without_a_start_are_left_out(self):
    self.assertEqual([week['week'] for week in page(morning(0), morning(21))['weeks']], ['2026-10-05', '2026-10-26'])

  def test_no_cold_start(self):
    body = page(line(0, coolantStartF=180), line(1, coolantStartF=None))
    self.assertEqual([body[key] for key in ('count', 'last', 'starts', 'weeks', 'line', 'coldest', 'lowest')], [0, None, [], [], None, None, None])
    json.dumps(body, allow_nan=False)

  def test_only_so_many_are_sent(self):
    body = page(*(morning(number) for number in range(LISTED + 30)))
    self.assertEqual((body['count'], len(body['starts']), body['starts'][0]['day']), (LISTED + 30, LISTED, body['last']['day']))
    self.assertLess(len(json.dumps(body)), 40_000)

  def test_the_line_goes_through_the_middle(self):
    own = [morning(number, 55 + number, 45) for number in range(21)]
    body = page(*own)
    [low, first], [high, last] = body['line']
    self.assertAlmostEqual((first + last) / 2, median(row['gallons'] for row in body['starts']), 3)
    self.assertEqual((low, high), (55, 75))

  def test_nothing_here_can_make_a_sound_or_write(self):
    source = Path(cold_starts.__file__).read_text()
    imported = {node.module or '' for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ImportFrom)}
    self.assertEqual(imported, {'datetime', 'statistics', 'openpilot.starpilot.galaxy.truck_facts'})
    self.assertNotIn('open(', source)


if __name__ == '__main__':
  unittest.main()
