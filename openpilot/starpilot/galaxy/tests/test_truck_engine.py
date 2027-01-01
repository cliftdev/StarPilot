"""What the gauge's answers say about a drive: made-up rounds with answers worked out by hand. The page made of it: test_engine."""

import json
import pickle
import random
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import trip_reader
from openpilot.starpilot.galaxy.tests.test_trip_log import drive, event
from openpilot.starpilot.galaxy.tests.test_truck_facts import more as slow
from openpilot.starpilot.galaxy.trip_summary import TripSummary
from openpilot.starpilot.galaxy.truck_engine import ANSWERS, SHOWN, VALUES, Engine, answer

# One moment in what the gauge gets, as raw numbers by name: boost 138 kPa (20.0 psi) over 84 kPa of air, 162 g/s of it, steady.
# Everything that is expected below was worked out from these by hand, in SI units.
STRONG = {'air': 16200, 'outsidePsi': 84, 'timing': 27904, 'rpm': 19200, 'mph': 13184, 'boost': 8832, 'turbo': 12160, 'vanes': 8320, 'beforeTurbo': 6000,
          'density': 3891,
          'compressedF': 160, 'cooledF': 2240, 'manifoldF': 5120, 'exhaustF': 450, 'asked': 232000, 'rail': 230000, 'filter': 200, 'fluid': 584,
          'outsideF': 3200,
          'slip': 0xfffc, 'line': 158}
# Cruising at 1,600 rpm, 64 mph and 41 kPa (5.9 psi) of boost, 120 g/s of air.
CRUISE = STRONG | {'air': 12000, 'rpm': 12800, 'boost': 2624, 'turbo': 7040, 'vanes': 9856, 'beforeTurbo': 3260, 'compressedF': 65, 'cooledF': 1280,
                   'exhaustF': 360, 'filter': 96, 'line': 90,
                   'asked': 140000, 'rail': 138000}
ALL = {'turbo', 'compressor', 'vanes', 'air', 'cooler', 'exhaust', 'filter', 'fluid', 'rail', 'line', 'converter'}
KEYS = {kind[0]: (key, kind[1]) for key, kind in VALUES.items()}
ORDER = list(KEYS)


def message(name, number) -> bytes:
  (service, identifier), size = KEYS[name]
  code = bytes([service]) + identifier.to_bytes(1 if service == 0x41 else 2, 'big') + number.to_bytes(size, 'big')
  return (bytes([len(code)]) + code).ljust(8, b'\0')


def run(*moments, engine=None, start=100.0, between=lambda at: (), **truck):
  """moments: (seconds, raw numbers, changes of what the truck says). The gauge asks for one value after the other, once around in half a second."""
  engine, at, number = engine or Engine(), start, 0
  for seconds, values, *changes in moments:
    says = {'liters': 40.0, 'torque': 500, 'horsepower': 300, 'coolant': 190, 'cleaning': 0} | truck | (changes[0] if changes else {})
    names = [name for name in ORDER if name in values]
    for _ in range(round(seconds * 10)):
      stamp = round(at * 1e9)
      for name in names[len(names) * (number % 5) // 5:len(names) * (number % 5 + 1) // 5]:
        engine.answer(stamp, message(name, values[name]))
      for data in between(at):
        engine.answer(stamp, data)
      gallons = None if says['liters'] is None else says['liters'] / 36000 / 3.785411784
      engine.truck(stamp + 1, .1, gallons, {'torqueLbFt': says['torque'], 'coolantF': says['coolant']}, [says['horsepower'], says['torque']],
                   None if says['cleaning'] is None else bytes([says['cleaning']]))
      at, number = at + .1, number + 1
  return engine


def systems(*moments, **truck) -> dict:
  return {name: value for name, (value, _) in run(*moments, **truck).result()['systems'].items()}


class AnswerTest(unittest.TestCase):
  def test_where_they_come_from(self):
    self.assertEqual(ANSWERS, (0, 0x7e8))  # the truck's own bus, the engine computer

  def test_real_answers(self):
    # Out of a recording, the truck standing with the engine on. The values were worked out by hand from the scales
    for data, name, value in (('0762a055000015c7', 'rpm', 696.9), ('0441100809000000', 'air', 2.72), ('0341335700000000', 'outsidePsi', 12.62),
                              ('04415d6798000000', 'timing', -2.81),
                              ('0762a0670000ce90', 'rail', 5992), ('0762a06a0000d23e', 'asked', 6099), ('0562a0e403d90000', 'turbo', 7.7),
                              ('0562a0e629b30000', 'vanes', 83.4),
                              ('0562a0ee06fe0000', 'cooledF', 82.3), ('0562a0f000270000', 'compressedF', 102.2), ('0762a0bd0000009d', 'exhaustF', 157),
                              ('0762a10c000006a6', 'beforeTurbo', 12.34),
                              ('0562b0160a400000', 'outsideF', 41.0), ('0562b02800080000', 'slip', 8), ('0562b028fff70000', 'slip', -9),
                              ('0462b02c3d000000', 'line', 61),
                              ('0762a1130000024b', 'fluid', 85.1), ('0562a0ba000c0000', 'filter', .0544), ('0562a0e90fc10000', 'density', .985),
                              ('0562a05b1a7a0000', 'manifoldF', 127.3)):
      found = answer(bytes.fromhex(data))
      self.assertEqual(found[0], name)
      self.assertAlmostEqual(found[1], value, delta=max(.006, abs(value) * .002), msg=name)

  def test_anything_else_is_nothing(self):
    for data in ('100c620013005014', '21008001ff011100',  # both halves of a long answer
                 '2162a05400000000', '1062a05400000000',  # halves that look like a value
                 '037f223100000000', '037f223300000000',  # refused
                 '0462a0000b000000', '0762a066006c8000', '0562b01222c00000', '0462a09801000000',  # asked for, but not used
                 '0661f18600000000', '0343010100000000', '0641000000000000', '0450031f00000000',  # another device: other services
                 '0662a05400000000', '0462a05400000000', '0562a055000015c7', '03411008', '0241100000000000',  # another length than it has
                 '0562a0', '05', '', '00', 'ff' * 8, '0862a05400000000'):
      self.assertIsNone(answer(bytes.fromhex(data)), data)

  def test_noise(self):
    pick = random.Random(1)
    engine = run((20, STRONG), between=lambda at: [pick.randbytes(pick.randrange(9)) for _ in range(3)])
    self.assertFalse(engine.broken)
    for _ in range(20_000):
      answer(pick.randbytes(pick.randrange(9)))


class SystemTest(unittest.TestCase):
  def test_by_hand(self):
    found = systems((30, STRONG))
    # inlet 84000 / 287.05 / .9500 = 308.04 K; ratio 222 / 84 = 2.6429, so 308.04 * (2.6429 ** .2857 - 1) = 98.60 K of work
    # the same for 20 psi at 298.15 K and 12.2 psi: 298.15 * (2.6393 ** .2857 - 1) = 95.31
    self.assertAlmostEqual(found['turbo'], 95.0 * (95.31 / 98.60) ** .5, delta=.05)
    self.assertAlmostEqual(found['compressor'], 98.60 / (433.15 - 308.04) * 100, delta=.1)
    self.assertAlmostEqual(found['cooler'], (320 - 95) / (320 - 50) * 100, delta=.1)  # F: 160 C, 35 C, outside 50
    self.assertAlmostEqual(found['rail'], 2000 / 128 * 14.503774, delta=.6)
    self.assertEqual((found['line'], found['converter']), (158, 4))  # -4 rpm of slip
    self.assertEqual(set(found), ALL - {'vanes', 'exhaust', 'air', 'filter', 'fluid'})
    found = systems((30, CRUISE))
    self.assertEqual(found['vanes'], 77)
    self.assertAlmostEqual(found['exhaust'], (163 - 84) / 41, delta=.001)
    # 125 kPa at 313.15 K in 6.69 liters, 800 times a minute: 1.3906 * .00669 * 13.333 = 124.04 g/s
    self.assertAlmostEqual(found['air'], 12000 / 124.04, delta=.1)
    self.assertAlmostEqual(found['filter'], 3 / 6.894757 / 120 * 20 * 453.59237 / 60, delta=.001)
    self.assertEqual(set(found), {'vanes', 'exhaust', 'air', 'filter', 'line', 'converter'})
    self.assertEqual(systems((70, STRONG))['fluid'], 72.5)  # 584 - 84 kPa

  def test_only_what_is_alike_counts(self):
    both = (70, STRONG), (30, CRUISE)
    self.assertEqual(set(systems(*both)), ALL)
    for cleaning in (0x50, 1, None):  # None: nobody knows whether it did
      result = run(*both, cleaning=cleaning).result()
      self.assertEqual((result['systems'], result['locked'], result['cruise']), ({}, [0, 0], None))  # never while the filter cleans itself
    for coolant in (150, None):
      self.assertEqual(set(systems(*both, coolant=coolant)), {'line', 'rail', 'converter'})
    for base, changes, gone in ((STRONG, {'boost': 3500}, {'turbo', 'compressor'}), (STRONG, {'boost': 2600}, {'turbo', 'compressor', 'cooler'}),
                                (STRONG, {'air': 14200}, {'turbo'}), (STRONG, {'air': 17800}, {'turbo'}),  # another place on the map
                                (STRONG, {'mph': 11800}, {'cooler'}), (STRONG, {'mph': 16600}, {'cooler'}),
                                (STRONG, {'compressedF': 12}, {'cooler', 'compressor'}),
                                (STRONG, {'asked': 193000}, {'rail'}), (STRONG, {'slip': 40}, {'line'}), (STRONG, {'slip': 0xffd8}, {'line'}),
                                (STRONG, {'mph': 2000}, {'line', 'cooler', 'converter'}), (STRONG, {'mph': 10000}, {'cooler', 'converter'}),
                                (CRUISE, {'rpm': 11900}, {'vanes', 'air', 'exhaust'}),
                                (CRUISE, {'rpm': 14100}, {'vanes', 'air', 'exhaust'}),
                                (CRUISE, {'boost': 1700}, {'vanes', 'air', 'exhaust'}), (CRUISE, {'boost': 3600}, {'vanes', 'air', 'exhaust'}),
                                (CRUISE, {'mph': 11200}, {'filter'}), (CRUISE, {'air': 9900}, {'filter'}), (CRUISE, {'air': 20100}, {'filter'}),
                                (CRUISE, {'exhaustF': 325}, {'filter'}), (CRUISE, {'exhaustF': 405}, {'filter'})):
      self.assertEqual(set(systems((30, base))) - set(systems((30, base | changes))), gone, changes)
    self.assertEqual(set(systems((30, STRONG))) - set(systems((30, STRONG), torque=390)), {'line'})
    self.assertEqual(set(systems((30, STRONG))) - set(systems((30, STRONG), torque=290)), {'line', 'converter'})

  def test_the_pump_of_the_exhaust_fluid(self):
    """It waits for a hot exhaust. Then it has pressure, and when it hasn't, that counts as well."""
    self.assertNotIn('fluid', systems((59, STRONG)))
    self.assertIn('fluid', systems((70, STRONG)))
    for raw, psi in ((584, 72.5), (400, round(316 / 6.894757, 1)), (200, round(116 / 6.894757, 1)), (84, 0), (80, 0)):  # a weak one, a dead one
      self.assertEqual(systems((100, STRONG | {'fluid': raw}))['fluid'], psi)
    off = STRONG | {'fluid': 84}
    self.assertEqual(systems((55, off), (60, STRONG))['fluid'], 72.5)  # before that it may still be off
    for changes, truck in (({'exhaustF': 295}, {}), ({}, {'coolant': 150}), ({'outsideF': 19 * 64}, {})):  # the fluid can be frozen
      self.assertNotIn('fluid', systems((100, STRONG | changes), **truck))
    self.assertEqual(systems((70, STRONG), (100, off | {'exhaustF': 250}))['fluid'], 72.5)  # off again with a cool exhaust
    self.assertEqual(systems((70, STRONG), (100, off, {'coolant': None}))['fluid'], 72.5)
    self.assertNotIn('fluid', systems((100, off | {'exhaustF': 250}), (50, off)))  # only the time with a hot one counts
    self.assertNotIn('fluid', systems((100, off, {'coolant': 150}), (50, off)))

  def test_the_converter(self):
    for slip, rpm in ((4, 4), (0xfffc, 4), (40, 40), (150, 150), (199, 199), (700, 200)):
      self.assertEqual(systems((30, STRONG | {'slip': slip}))['converter'], rpm)
    gears = [(.5, STRONG | {'slip': 4 + 300 * (number % 8 == 7)}) for number in range(80)]  # it opens in a gear change
    self.assertEqual(systems(*gears)['converter'], 4)

  def test_pressure_under_load(self):
    """While cruising the rail keeps up with any filter. What is behind under load shows, a demand that jumps doesn't count."""
    self.assertNotIn('rail', systems((60, CRUISE)))
    self.assertAlmostEqual(systems((60, CRUISE), (20, STRONG | {'rail': 212000}))['rail'], 20000 / 128 * 14.503774, delta=1)
    self.assertNotIn('rail', systems(*[(.5, STRONG | {'asked': 232000 + 6000 * (number % 2)}) for number in range(60)]))  # 680 psi
    self.assertIn('rail', systems(*[(.5, STRONG | {'asked': 232000 + 4500 * (number % 2)}) for number in range(60)]))  # 510 psi

  def test_an_air_pressure_that_cant_be_costs_only_its_moment(self):
    for wrong in (0, 10, 48):  # kPa
      engine = run((30, STRONG), (2, STRONG | {'outsidePsi': wrong}), (30, STRONG))
      self.assertFalse(engine.broken, wrong)
      found = engine.result()
      self.assertAlmostEqual(found['systems']['turbo'][0], systems((30, STRONG))['turbo'], delta=.1)
      self.assertEqual(found['peaks']['exhaust'], round((300 - 84) / 6.894757, 1))

  def test_only_what_is_steady_counts(self):
    def swinging(base, name, by):
      return [(.5, base | ({name: base[name] + by} if number % 2 else {})) for number in range(60)]
    calm, steady = set(systems((30, STRONG))), set(systems((30, CRUISE)))
    self.assertEqual(calm - set(systems(*swinging(STRONG, 'turbo', 400))), {'turbo'})
    self.assertEqual(steady - set(systems(*swinging(CRUISE, 'turbo', 400))), {'vanes', 'exhaust', 'air'})
    self.assertEqual(calm - set(systems(*swinging(STRONG, 'boost', 750))), {'turbo', 'compressor', 'cooler'})
    self.assertEqual(calm - set(systems(*swinging(STRONG, 'asked', 6000))), {'rail'})
    self.assertEqual(set(systems(*swinging(STRONG, 'boost', 20))), calm)
    # The air's temperatures need three seconds, the turbo's speed only half of one.
    self.assertEqual(calm - set(systems(*swinging(STRONG, 'slip', -60))), {'converter'})
    short = [moment for _ in range(8) for moment in ((2.5, STRONG), (1, STRONG | {'boost': 5000, 'turbo': 9000}))]
    self.assertEqual(calm - set(systems(*short)), {'compressor', 'cooler'})
    # Torque that only just came: the line's pressure isn't there yet.
    self.assertNotIn('line', systems(*[(.5, STRONG | {'line': 90}, {'torque': 500 * (number % 2)}) for number in range(40)]))

  def test_every_value_that_is_missing_costs_only_what_is_made_of_it(self):
    needs = {'turbo': {'air', 'outsidePsi', 'mph', 'boost', 'turbo', 'density'}, 'compressor': {'outsidePsi', 'mph', 'boost', 'density', 'compressedF'},
             'cooler': {'outsidePsi', 'mph', 'boost', 'compressedF', 'cooledF', 'outsideF'}, 'rail': {'asked', 'rail'}, 'line': {'line', 'slip', 'mph'},
             'converter': {'slip', 'mph'}, 'fluid': {'fluid', 'outsidePsi', 'exhaustF', 'outsideF'},
             'vanes': {'outsidePsi', 'mph', 'boost', 'turbo', 'rpm', 'vanes'},
             'exhaust': {'outsidePsi', 'mph', 'boost', 'turbo', 'rpm', 'beforeTurbo'}, 'air': {'outsidePsi', 'mph', 'boost', 'turbo', 'rpm', 'air',
                                                                                               'manifoldF'},
             'filter': {'filter', 'exhaustF', 'air', 'mph'}}
    easy = {'liters': 10}
    whole = run((3, STRONG, easy), (70, STRONG), (20, CRUISE)).result()
    self.assertEqual(set(whole['systems']), ALL)
    for name in ORDER:
      less = [{key: number for key, number in values.items() if key != name} for values in (STRONG, CRUISE)]
      engine = run((3, less[0], easy), (70, less[0]), (20, less[1]))
      result = engine.result()
      self.assertFalse(engine.broken, name)
      self.assertEqual(set(whole['systems']) - set(result['systems']), {system for system, parts in needs.items() if name in parts}, name)
      for system, value in result['systems'].items():
        self.assertAlmostEqual(value[0], whole['systems'][system][0], delta=abs(whole['systems'][system][0]) * .002, msg=f'{system} without {name}')
      shown = {'exhaust': {'beforeTurbo', 'outsidePsi'}, 'airFuel': {'air'}}
      for key, value in result['pull'].items():
        self.assertEqual(value is None, name in shown.get(key, {key} & set(SHOWN)), f'{key} without {name}')


class DriveTest(unittest.TestCase):
  def test_without_the_gauge_there_is_only_that(self):
    self.assertEqual(run((60, {})).result(), {'seconds': 0})
    self.assertEqual(Engine().result(), {'seconds': 0})

  def test_unplugged_on_the_way_and_plugged_in_again(self):
    once = run((30, STRONG))
    self.assertAlmostEqual(once.result()['seconds'], 30, delta=1.5)
    half = run((30, STRONG), (600, {}))
    self.assertEqual(half.result()['systems'], run((30, STRONG), (1, {})).result()['systems'])
    self.assertAlmostEqual(half.result()['seconds'], 30, delta=2)
    again = run((30, STRONG), (600, {}), (30, CRUISE)).result()
    self.assertAlmostEqual(again['seconds'], 60, delta=3)
    self.assertEqual(again['systems']['vanes'][0], 77)
    self.assertEqual(again['pull'], once.result()['pull'])

  def test_a_hole_in_the_log_is_not_bridged(self):
    engine = Engine()
    for number in range(30):
      start = 100.0 + 10 * number
      for key, raw in STRONG.items():
        engine.answer(round(start * 1e9), message(key, raw))
      run((1.3, STRONG), engine=engine, start=start)
    result = engine.result()
    self.assertIsNone(result['pull'])
    self.assertNotIn('compressor', result['systems'])
    self.assertEqual(result['seconds'], 30)  # one second of each: what was before the first look nobody knows

  def test_seconds_are_those_of_the_log(self):
    engine, at = Engine(), 100.0
    for _ in range(200):
      engine.answer(round(at * 1e9), message('boost', 1000))
      engine.truck(round(at * 1e9), .3, None, {'torqueLbFt': None, 'coolantF': None}, None, None)
      at += .3
    self.assertAlmostEqual(engine.result()['seconds'], 60, delta=1)

  def test_another_device_that_asks_other_things(self):
    other = [bytes.fromhex(data) for data in ('037f223100000000', '0641000000000000', '100c620013005014', '21008001ff011100', '0662f19041424344')]
    self.assertEqual(run((30, STRONG), between=lambda at: other).result(), run((30, STRONG)).result())
    # One that asks for the same things in between: the truth doesn't change by it.
    both = run((30, STRONG), between=lambda at: [message('boost', STRONG['boost']), message('air', STRONG['air'])]).result()
    self.assertEqual({key: value[0] for key, value in both['systems'].items()}, {key: value[0] for key, value in run((30, STRONG)).result()['systems'].items()})

  def test_the_pull_is_the_one_with_the_most_fuel(self):
    harder = STRONG | {'boost': 9000, 'vanes': 6400}
    # A gear change: for a moment the torque is wrong and the engine gets less fuel.
    pull = run((20, CRUISE, {'liters': 20, 'horsepower': 120}), (4, harder, {'liters': 70.0, 'horsepower': 350}),
               (3, STRONG, {'liters': 55, 'horsepower': 440}), (20, CRUISE, {'liters': 15})).result()['pull']
    self.assertEqual((pull['horsepower'], pull['vanes'], pull['cleaning']), (350, 50, False))
    self.assertAlmostEqual(pull['boost'], 9000 / 64 / 6.894757, delta=.06)
    self.assertAlmostEqual(pull['airFuel'], 162 * 3.6 / (70 * .8412), delta=.06)
    self.assertEqual((pull['asked'], pull['rail'], pull['rpm'], pull['mph'], pull['exhaustF'], pull['timing']), (26288, 26061, 2400, 64, 450, 8.0))
    self.assertAlmostEqual(pull['exhaust'], (300 - 84) / 6.894757, delta=.06)
    self.assertTrue(run((20, STRONG), cleaning=0x50).result()['pull']['cleaning'])
    self.assertFalse(run((20, STRONG), cleaning=None).result()['pull']['cleaning'])  # nobody says so

  def test_two_seconds_and_nothing_shorter(self):
    short = run((20, CRUISE, {'liters': 30}), (1, STRONG, {'liters': 90}), (20, CRUISE, {'liters': 30})).result()['pull']
    self.assertLess(short['airFuel'], 120 * 3.6 / (30 * .8412))
    self.assertGreater(short['vanes'], 66)  # mixed with the looks around it
    self.assertIsNone(run((30, CRUISE), liters=19).result()['pull'])
    self.assertIsNone(run((30, STRONG), liters=None).result()['pull'])
    self.assertIsNone(run(*[moment for _ in range(20) for moment in ((.5, STRONG), (2, {}))]).result()['pull'])  # a hole isn't bridged
    unknown = run(*[moment for _ in range(20) for moment in ((1, STRONG), (1, STRONG, {'liters': None}))])
    self.assertIsNone(unknown.result()['pull'])  # and no second without the fuel either

  def test_steady_cruise_and_peaks(self):
    result = run((60, CRUISE | {'mph': 14400}, {'liters': 16}), (1, STRONG | {'boost': 9600}), (5, CRUISE | {'mph': 14400}, {'liters': 16})).result()
    self.assertEqual((result['cruise']['mph'], result['cruise']['vanes']), (70, 77))
    self.assertAlmostEqual(result['cruise']['rpm'], 1600, delta=8)  # one look lies half in the next moment
    self.assertGreater(result['cruise']['looks'], 110)
    self.assertAlmostEqual(result['cruise']['airFuel'], 120 * 3.6 / (16 * .8412), delta=.1)
    self.assertEqual(result['peaks']['boost'], round(150 / 6.894757, 1))
    self.assertEqual(result['peaks']['turbo'], 95)
    self.assertIsNone(run((60, CRUISE | {'mph': 14400}), coolant=120).result()['cruise'])
    self.assertIsNone(run((60, CRUISE | {'mph': 14400}), cleaning=0x50).result()['cruise'])
    self.assertIsNone(run((60, CRUISE | {'mph': 16000})).result()['cruise'])
    speeding = [(.5, CRUISE | {'mph': 14000 + 400 * (number % 2)}) for number in range(100)]  # 68 and 70 mph
    self.assertIsNone(run(*speeding).result()['cruise'])
    for mph, slip, share in ((13184, 300, 0), (13184, 0xff00, 0), (13184, 3, 1), (10000, 3, None)):  # 64 and 49 mph
      locked, looks = run((60, CRUISE | {'mph': mph, 'slip': slip})).result()['locked']
      self.assertEqual(looks and locked / looks, 0 if share is None else share)
      self.assertEqual(looks > 100, share is not None)

  def test_size(self):
    self.assertLess(len(json.dumps(run((60, STRONG), (60, CRUISE | {'mph': 14400})).result(), separators=(',', ':'))), 820)


class TripTest(unittest.TestCase):
  """Through the same way as in the truck: raw messages of the bus."""

  @staticmethod
  def events(gauge=STRONG, bus=ANSWERS[0], seconds=60):
    names = list(gauge)
    for number, item in enumerate(drive([(seconds, {'boost_kpa': 138, 'torque_nm': 700, 'rpm': 2400, 'extra': slow(liters_per_hour=60)})])):
      yield item
      if item.which() == 'can' and gauge:
        part = names[len(names) * (number // 2 % 5) // 5:len(names) * (number // 2 % 5 + 1) // 5]
        more = event('can', item.logMonoTime / 1e9 + .004, len(part) + 1)
        for slot, name in enumerate(part):
          more.can[slot].src, more.can[slot].address, more.can[slot].dat = bus, ANSWERS[1], message(name, gauge[name])
        # What the gauge asks is not an answer.
        more.can[len(part)].src, more.can[len(part)].address, more.can[len(part)].dat = bus, 0x7e0, b'\x03\x22\xa0\x54\0\0\0\0'
        yield more

  def summary(self, events, raw=True):
    trip = TripSummary()
    for item in events:
      if raw:
        trip.take(item.which(), item.to_bytes())
      else:
        trip.add(item.as_reader())
    return trip.result()

  def test_a_drive(self):
    with_it, without = self.summary(self.events()), self.summary(self.events(gauge={}))
    engine = with_it['truck'].pop('engine')
    self.assertEqual(without['truck'].pop('engine'), {'seconds': 0})
    self.assertEqual(with_it, without)  # and every other number of the drive stays
    self.assertAlmostEqual(engine['systems']['turbo'][0], 93.4, delta=.1)
    self.assertAlmostEqual(engine['pull']['airFuel'], 162 * 3.6 / (60 * .8412), delta=.1)
    self.assertEqual(engine, self.summary(self.events(), raw=False)['truck']['engine'])
    self.assertEqual(self.summary(self.events(bus=2))['truck']['engine'], {'seconds': 0})  # the same number on another bus is something else

  def test_an_error_in_it_costs_nothing_else(self):
    good = self.summary(self.events(gauge={}))
    for name in ('_look', '_pull', '_shown', '_at_speed'):
      with mock.patch.object(Engine, name, side_effect=ZeroDivisionError):
        broken = self.summary(self.events())
        self.assertEqual([broken['truck'].pop(key) for key in ('engine', 'atSpeed')], [None, None], name)
        self.assertEqual(broken['truck'], {key: value for key, value in good['truck'].items() if key not in ('engine', 'atSpeed')})
    with mock.patch('openpilot.starpilot.galaxy.truck_engine.answer', side_effect=KeyError):
      self.assertIsNone(self.summary(self.events())['truck']['engine'])

  def test_saved_and_gone_on_in_another_process(self):
    whole, half = TripSummary(), TripSummary()
    events = [(item.which(), item.to_bytes()) for item in self.events()]
    for number, (kind, raw) in enumerate(events):
      whole.take(kind, raw)
      half.take(kind, raw)
      if number == len(events) // 2:
        import io
        half = trip_reader._Unpickler(io.BytesIO(pickle.dumps(half, protocol=5))).load()
    self.assertEqual(half.result(), whole.result())


if __name__ == '__main__':
  unittest.main()
