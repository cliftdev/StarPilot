"""What a drive says about the truck: made-up drives with known answers. The pages made of it: test_truck_pages."""

import hashlib
import json
import unittest
from unittest import mock

from openpilot.starpilot.galaxy import truck_extras
from openpilot.starpilot.galaxy.tests.test_trip_log import drive, frames, summarize, word
from openpilot.starpilot.galaxy.trip_summary import FUEL_FLOW, TRIP_VERSION, TripSummary
from openpilot.starpilot.galaxy.truck_facts import FLUIDS, GEARBOX, PARKED, SERVICE, SOURCES, slow_values
from openpilot.starpilot.galaxy.truck_live import BATTERY, FUEL, GEAR, LITERS_PER_GALLON, TEMPERATURES, TIRES, TRUCK_BUS

GALLONS = 1 / LITERS_PER_GALLON
# What the made-up drive of test_other_numbers_need_another_version looks like in the trip log, by TRIP_VERSION.
FINGERPRINTS = {6: 'ccf162d5a7552025'}
STANDING = {'mph': 0, 'liters_per_hour': 2, 'rpm': 700, 'torque_nm': 50, 'cruise': False}


def more(*, liters_per_hour=20, oil_c=90, pressure=80, gearbox_c=70, cleaning=0, load=1, fluid=60, kilometers=1000, life=80, hours=20, parked=700, gear=6,
         volts=14.1, tank=20):
  """The slow messages. tank: gallons."""
  return ((FUEL_FLOW, (0, 0, pressure, oil_c + 40, *word(liters_per_hour * 128), 0, 0)), (GEARBOX, (0, gearbox_c + 50, 0, 0, 0, 0, 0, 0)),
          (FLUIDS, (cleaning, load, 0, 0, 0, fluid, 0, 0)), (SERVICE, (*word(kilometers), life, *word(hours), 0, 0, 0)),
          (PARKED, (0, 0, 0, 0, 0, 0, *word(parked))), (GEAR, (0, 0, gear << 4, 0, 0, 0, 0, 0)), (BATTERY, (0, 0, 0, 0, 0, 0, round(volts * 10), 0)),
          (FUEL, (0, round(tank * LITERS_PER_GALLON * 2), 0, 0, 0, 0, 0, 0)))


def moment(seconds, slow=None, **changes):
  slow = {'liters_per_hour': changes.get('liters_per_hour', 20)} | (slow or {})
  return seconds, changes | {'extra': more(**slow)}


def facts(*moments, **options):
  return summarize(list(moments), **options)['truck']


class ValueTest(unittest.TestCase):
  def test_units(self):
    values = slow_values(frames(extra=more(oil_c=100, pressure=87, gearbox_c=80, cleaning=1, load=3, fluid=42, kilometers=1609, life=75, hours=112, parked=4080,
                                           gear=5, volts=12.3, tank=20)))
    self.assertAlmostEqual(values.pop('oilMiles'), 1000, delta=.5)
    self.assertAlmostEqual(values.pop('fuelGallons'), 20, delta=.1)
    self.assertEqual(values, {'oilF': 212, 'oilPressure': 87, 'transmissionF': 176, 'filter': 3, 'cleaning': True, 'defPercent': 42, 'oilLife': 75,
                              'oilHours': 112,
                              'parkedMinutes': 4080, 'gear': 5, 'batteryVolts': 12.3})

  def test_what_is_missing_or_not_a_value_is_unknown_and_never_zero(self):
    unknown = dict.fromkeys(slow_values({}))
    self.assertEqual(set(slow_values({}).values()), {None})
    filled = dict.fromkeys(SOURCES, b'\xff' * 8) | {(TRUCK_BUS, FUEL_FLOW): b'\xff' * 8}
    self.assertEqual(slow_values(filled), unknown | {'cleaning': True})  # a flag has no such value
    for gear in (0, 7, 15):
      self.assertIsNone(slow_values(frames(extra=more(gear=gear)))['gear'])


class DriveTest(unittest.TestCase):
  def test_a_drive_with_a_trailer_in_the_middle(self):
    result = facts(moment(600, mph=60), moment(300, {'oil_c': 105, 'gearbox_c': 90, 'gear': 5}, mph=40, tow=True, liters_per_hour=40, torque_nm=1000, rpm=2000,
                                               boost_kpa=200,
                                               coolant_c=97, outside_f=40), moment(300, {'gear': 1}, **STANDING, coolant_c=95))
    whole, tow = result['whole'], result['tow']
    self.assertEqual({key: tow[key] for key in ('coolantMaxF', 'oilMaxF', 'transmissionMaxF', 'boostMaxPsi', 'torqueMaxLbFt', 'horsepowerMax', 'rpmMax',
                                                'speedMaxMph', 'outsideF')},
                     {'coolantMaxF': 207, 'oilMaxF': 221, 'transmissionMaxF': 194, 'boostMaxPsi': 29, 'torqueMaxLbFt': 738, 'horsepowerMax': 281,
                      'rpmMax': 2000,
                      'speedMaxMph': 40, 'outsideF': 40})
    for part, miles, gallons, seconds in ((whole, 10 + 10 / 3, (20 / 6 + 40 / 12 + 2 / 12) * GALLONS, 1200), (tow, 10 / 3, 40 / 12 * GALLONS, 300)):
      self.assertAlmostEqual(part['miles'], miles, delta=.03)
      self.assertAlmostEqual(part['gallons'], gallons, delta=.006)
      self.assertAlmostEqual(part['seconds'], seconds, delta=1)
    self.assertAlmostEqual(whole['idleSeconds'], 300, delta=2)
    self.assertEqual((tow['idleSeconds'], whole['speedMaxMph']), (0, 60))
    self.assertAlmostEqual(tow['hardSeconds'], 300, delta=2)
    self.assertAlmostEqual(whole['hardSeconds'], 300, delta=2)
    self.assertAlmostEqual(whole['gears'][5], 600, delta=2)
    self.assertAlmostEqual(whole['gears'][4], 300, delta=2)
    self.assertEqual((whole['gears'][:4], tow['gears'][5]), ([0] * 4, 0))  # standing in first gear is no driving
    self.assertAlmostEqual(tow['coolantF'], 206.6, delta=.5)

  def test_without_a_trailer_there_is_no_towing_part(self):
    result = facts(moment(60))
    self.assertEqual((result['tow'], result['steadyTow']), (None, None))

  def test_the_exhaust_brake_counts_only_while_it_slows_the_truck(self):
    slowing = {'mph': 40, 'exhaust_brake': True, 'torque_nm': -200, 'liters_per_hour': 0, 'rpm': 2000}
    for expected, changes in ((30, {}), (0, {'exhaust_brake': False}), (0, {'torque_nm': -100}), (0, {'liters_per_hour': 5}), (0, {'mph': 5})):
      self.assertAlmostEqual(facts(moment(20), moment(30, **slowing | changes), moment(20))['whole']['brakingSeconds'], expected, delta=1, msg=changes)

  def test_a_peak_lasts_a_second(self):
    result = facts(moment(20), moment(.1, torque_nm=1100), moment(20))
    self.assertLess(result['whole']['torqueMaxLbFt'], 400)

  def test_temperatures_count_when_everything_is_warm(self):
    cold = facts(moment(300, {'oil_c': 60}, coolant_c=70), moment(30, {'oil_c': 95}, coolant_c=90))
    self.assertEqual((cold['coolantF'], cold['oilF'], cold['transmissionF'], cold['whole']['coolantMaxF']), (None, None, None, 194))
    warm = facts(moment(1000, {'oil_c': 60, 'gearbox_c': 20}, coolant_c=70), moment(200, {'oil_c': 95, 'gearbox_c': 70}, coolant_c=90),
                 moment(200, **STANDING, coolant_c=110))
    self.assertAlmostEqual(warm['coolantF'], 194, delta=.2)  # what it does while standing is not its usual temperature
    self.assertAlmostEqual(warm['oilF'], 203, delta=.2)
    self.assertAlmostEqual(warm['transmissionF'], (100 * 68 + 200 * 158) / 300, delta=2)
    self.assertAlmostEqual(warm['warmSeconds'], 200, delta=2)

  def test_oil_pressure_is_compared_at_the_same_speed_with_warm_oil(self):
    cruise = {'mph': 60, 'rpm': 1700}
    result = facts(moment(60, {'oil_c': 95, 'pressure': 54}, **STANDING), moment(60, {'oil_c': 95, 'pressure': 87}, **cruise),
                   moment(60, {'oil_c': 60, 'pressure': 120}, **cruise),
                   moment(60, {'oil_c': 95, 'pressure': 100}, mph=60, rpm=2200), moment(60, {'oil_c': 95, 'pressure': 0}, **STANDING | {'rpm': 0}))
    self.assertAlmostEqual(result['oilIdle'], 54, delta=.2)
    self.assertAlmostEqual(result['oilCruise'], 87, delta=.8)
    short = facts(moment(15, {'oil_c': 95}, **STANDING), moment(30, {'oil_c': 95}, **cruise))
    self.assertEqual((short['oilIdle'], short['oilCruise']), (None, None))


class EconomyTest(unittest.TestCase):
  def test_only_a_steady_speed_with_a_warm_engine_counts(self):
    result = facts(moment(100, mph=60), moment(100, mph=70, liters_per_hour=30))
    self.assertAlmostEqual(result['steady'][3][0], 98.5 / 60, delta=.02)  # all but the first second
    self.assertAlmostEqual(result['steady'][3][1], 20 * 98.5 / 3600 * GALLONS, delta=.003)
    self.assertAlmostEqual(result['steady'][4][0], 70 * 99 / 3600, delta=.03)
    self.assertEqual([part for index, part in enumerate(result['steady']) if index not in (3, 4)], [[0, 0]] * 4)
    self.assertEqual(facts(moment(200, mph=60, coolant_c=60))['steady'], [[0, 0]] * 6)
    self.assertEqual(facts(*[moment(2, mph=30 + 4 * step) for step in range(10)])['steady'], [[0, 0]] * 6)  # going faster all the time
    self.assertEqual(facts(moment(9, mph=60))['steady'], [[0, 0]] * 6)

  def test_getting_to_a_speed_is_not_blamed_on_it(self):
    # Hard on the gas until the speed is reached: only what comes after the first second counts.
    result = facts(moment(10, mph=0), *[moment(1, {'liters_per_hour': 100}, mph=6 * step, liters_per_hour=100) for step in range(1, 5)], moment(60, mph=30))
    miles, gallons = result['steady'][0]
    self.assertAlmostEqual(gallons / miles, 20 / 30 * GALLONS, delta=.004)
    self.assertAlmostEqual(miles, 30 * 59.5 / 3600, delta=.02)

  def test_a_cold_engine_is_one_below_160_degrees(self):
    for celsius, cold in ((70, True), (72, False), (75, False)):
      result = facts(moment(60, mph=60, coolant_c=celsius))
      self.assertEqual((result['cold'] is not None, result['hot'] is not None, result['steady'][3][0] > 0), (cold, not cold, not cold), celsius)

  def test_with_tow_haul_on_it_goes_to_its_own_list(self):
    result = facts(moment(100, mph=60), moment(100, mph=60, tow=True, liters_per_hour=40))
    self.assertAlmostEqual(result['steady'][3][0], 98.5 / 60, delta=.02)
    self.assertAlmostEqual(result['steadyTow'][3][1], 40 / 36 * GALLONS, delta=.01)

  def test_a_hole_in_the_log_is_no_steady_speed(self):
    trip = TripSummary()
    for start in range(100, 1000, 100):  # eight seconds, again and again
      for item in drive([moment(8, mph=60)], start=start):
        trip.add(item.as_reader())
    self.assertEqual(trip.result()['truck']['steady'], [[0, 0]] * 6)

  def test_a_cold_engine_is_counted_apart(self):
    result = facts(moment(120, mph=30, coolant_c=40, liters_per_hour=30), moment(240, mph=60, coolant_c=90))
    for part, expected in ((result['cold'], (120, 1, 1 * GALLONS)), (result['hot'], (240, 4, 4 / 3 * GALLONS))):
      for value, wanted, delta in zip(part, expected, (2, .03, .01), strict=True):
        self.assertAlmostEqual(value, wanted, delta=delta)

  def test_without_fuel_nothing_about_economy_is_said(self):
    result = facts((100, {'mph': 60, 'without': (FUEL_FLOW,)}))
    self.assertEqual((result['whole']['gallons'], result['steady'], result['cold'], result['hot']), (None, [[0, 0]] * 6, None, None))
    self.assertAlmostEqual(result['whole']['miles'], 100 / 60, delta=.02)


class BatteryTest(unittest.TestCase):
  def test_the_lowest_before_it_charges_and_the_usual_afterwards(self):
    off = STANDING | {'rpm': 0, 'liters_per_hour': 0}
    result = facts(moment(3, {'volts': 12.4}, **off), moment(2, {'volts': 11.2}, **off), moment(5, {'volts': 12.1}, **STANDING), moment(400, {'volts': 14.2}),
                   moment(60, {'volts': 11.0}, **off))
    self.assertEqual(result['batteryStartV'], 11.2)
    self.assertAlmostEqual(result['batteryV'], 14.2, delta=.01)

  def test_a_start_that_was_not_seen_is_unknown(self):
    self.assertIsNone(facts(moment(100, {'volts': 14.1}))['batteryStartV'])  # charging already
    self.assertIsNone(facts(moment(10, {'volts': 12.9}), moment(20, {'volts': 14.1}))['batteryStartV'])  # just switched off a moment ago
    self.assertIsNone(facts(moment(100, {'volts': 12.0}, **STANDING | {'rpm': 0}))['batteryStartV'])  # never started
    self.assertIsNone(facts(moment(100, {'volts': 12.0}, **STANDING | {'rpm': 0}), moment(20, {'volts': 14.1}))['batteryStartV'])  # sat with the key on
    self.assertIsNone(facts(moment(290, {'volts': 14.1}))['batteryV'])  # still filling up from the start


class TireTest(unittest.TestCase):
  def tires(self, *steps):
    result = facts(*[moment(seconds, tires=(60, 61, 56, psi), mph=mph, rpm=700) for seconds, psi, mph in steps])
    return result['tiresStart'][3], result['tiresFilled'][3]

  def test_the_pressure_before_the_drive(self):
    self.assertEqual(facts(moment(20, tires=(60, 61, 56, 57)), moment(60, tires=(64, 65, 60, 61)))['tiresStart'], [60, 61, 56, 57])

  def test_a_sensor_that_still_shows_the_last_drive_makes_the_start_unknown(self):
    self.assertEqual(self.tires((20, 64, 30), (60, 57, 50), (60, 60, 50)), (None, False))
    self.assertEqual(self.tires((20, 57, 30), (60, 60, 50), (60, 58, 50)), (57, False))  # a fall later on is weather

  def test_air_is_seen_as_many_small_steps_while_standing(self):
    pump = [(10, psi, 0) for psi in range(56, 61)]
    self.assertEqual(self.tires((30, 56, 30), *pump, (30, 60, 40)), (56, True))
    self.assertEqual(self.tires((30, 56, 30), (30, 56, 0), (30, 60, 0)), (56, False))  # a sensor that wakes up
    self.assertEqual(self.tires((30, 56, 30), *[(10, psi, 40) for psi in range(56, 61)]), (56, False))  # gets warm on the road
    self.assertEqual(self.tires((30, 56, 30), *[(100, psi, 0) for psi in range(56, 61)]), (56, False))  # or slowly in the sun


class FluidTest(unittest.TestCase):
  def test_a_fill_up_during_the_drive(self):
    result = facts(moment(300, {'tank': 10}), moment(60, {'tank': 9.5}, **STANDING), moment(60, {'tank': 30}, **STANDING), moment(120, {'tank': 29.6}))
    self.assertAlmostEqual(result['fill']['gallons'], 20.5, delta=.3)
    self.assertAlmostEqual(result['fill']['miles'], 5, delta=.05)
    self.assertAlmostEqual(result['fill']['used'], (20 / 12 + 2 * 66 / 3600) * GALLONS, delta=.01)
    self.assertAlmostEqual(result['gaugeStart'], 10, delta=.2)
    self.assertAlmostEqual(result['gaugeEnd'], 29.6, delta=.2)

  def test_fuel_that_moves_in_a_curve_is_no_fill_up(self):
    result = facts(moment(60, {'tank': 10}), moment(30, {'tank': 14}), moment(3, {'tank': 25}), moment(60, {'tank': 9}))
    self.assertIsNone(result['fill'])

  def test_the_exhaust_filter_and_its_cleaning(self):
    result = facts(moment(60, {'load': 4, 'fluid': 50}), moment(120, {'load': 3, 'cleaning': 1, 'fluid': 50}), moment(60, {'load': 0, 'fluid': 49}),
                   moment(60, {'load': 0, 'cleaning': 1, 'fluid': 49}, **STANDING | {'rpm': 0}))
    self.assertAlmostEqual(result['cleaningSeconds'], 120, delta=2)
    self.assertAlmostEqual(result['cleaningMiles'], 2, delta=.1)
    self.assertEqual([result[key] for key in ('filterStart', 'filterEnd', 'defStart', 'defEnd')], [4, 0, 50, 49])
    self.assertAlmostEqual(result['cleaningFrom'], 1, delta=.1)
    self.assertAlmostEqual(result['cleaningUntil'], 3, delta=.1)
    without = facts(moment(60))
    self.assertEqual([without[key] for key in ('cleaningSeconds', 'cleaningFrom', 'cleaningUntil')], [0, None, None])

  def test_oil_life_and_the_time_parked(self):
    result = facts(moment(60, {'kilometers': 1609, 'life': 90, 'hours': 30, 'parked': 700}),
                   moment(60, {'kilometers': 1611, 'life': 89, 'hours': 31, 'parked': 0}))
    self.assertEqual([result[key] for key in ('oilMiles', 'oilLife', 'oilHours', 'parkedMinutes', 'outsideStartF')], [1001, 89, 31, 700, 50])


class SafetyTest(unittest.TestCase):
  def test_a_message_that_never_comes_costs_only_its_own_values(self):
    complete = facts(moment(400, tow=True))
    way = complete.pop('course')
    self.assertEqual(complete['hills'], {'miles': 0, 'towMiles': 0, 'hills': []})  # without a height there is no grade
    unknown = lambda *keys: dict.fromkeys(keys)  # noqa: E731
    for address, missing in ((GEARBOX, unknown('transmissionF') | {'warming': complete['warming'] | {'transmission': None}}),
                             (FLUIDS, unknown('defStart', 'defEnd', 'filterStart', 'filterEnd', 'cleaningSeconds', 'cleaningMiles',
                                              'cleaningFrom', 'cleaningUntil')),
                             (SERVICE, unknown('oilLife', 'oilHours', 'oilMiles')), (PARKED, unknown('parkedMinutes')),
                             (BATTERY, unknown('batteryV', 'batteryStartV')),
                             (FUEL, unknown('gaugeStart', 'gaugeEnd', 'fill')), (TIRES, {'tiresStart': [None] * 4}), (GEAR, {})):
      seconds, changes = moment(400, tow=True)
      result = facts((seconds, changes | {'without': (address,)}))
      no_heat = {'points': [[*point[:3], None, point[4]] for point in way['points']],
                 'peaks': {key: value for key, value in way['peaks'].items() if key != 'transmissionF'}}
      self.assertEqual(result.pop('course'), way | (no_heat if address == GEARBOX else {}), hex(address))
      for part in (result, complete := dict(complete)):
        part['whole'], part['tow'] = ({key: value for key, value in part[name].items() if key not in ('transmissionMaxF', 'gears')} for name in ('whole',
                                                                                                                                                 'tow'))
      self.assertEqual(result, complete | missing, hex(address))
      complete = facts(moment(400, tow=True))
      del complete['course']
    without = facts((100, {'without': (TEMPERATURES, FUEL_FLOW)}))
    self.assertEqual((without['whole']['coolantMaxF'], without['whole']['oilMaxF'], without['coolantF']), (None, None, None))

  def test_an_error_in_it_costs_the_trip_log_nothing(self):
    good = summarize([moment(60)])
    for name in ('add', 'second', 'result'):
      with mock.patch(f'openpilot.starpilot.galaxy.truck_facts.TruckFacts.{name}', side_effect=ZeroDivisionError):
        self.assertEqual(summarize([moment(60)]), good | {'truck': None}, name)

  def test_other_numbers_need_another_version(self):
    """The comma only reads a drive once more when TRIP_VERSION went up. If this fails, a drive now gives other numbers than the lines of this version
    on the comma. Then raise TRIP_VERSION and put the new fingerprint above, or, if no comma has lines of this version yet, only the fingerprint."""
    summary = summarize([moment(30, **STANDING, coolant_c=40), moment(60, mph=30, coolant_c=60, steering=True),
                         moment(120, mph=60, steering=True, counter=1010),
                         moment(90, {'load': 4, 'cleaning': 1, 'gear': 5}, mph=50, tow=True, liters_per_hour=60, torque_nm=1000, rpm=2000, counter=1030),
                         moment(30, mph=40, tow=True, exhaust_brake=True, liters_per_hour=0, torque_nm=-300, cruise=False),
                         moment(40, {'tank': 28, 'fluid': 59}, **STANDING, counter=1050)], bookmarks=(100,))
    self.assertEqual(summary['truck'].pop('warming'), {'oil': [194, None, 1], 'transmission': [158, None, 1]})  # added later: a line without it is no older one
    self.assertEqual(summary['truck'].pop('hills'), {'miles': 0, 'towMiles': 0, 'hills': []})  # the same
    self.assertEqual(summary['truck'].pop('engine'), {'seconds': 0})  # the same, and nobody plugged a gauge in
    self.assertEqual(summary['truck'].pop('atSpeed'), [])  # the same
    self.assertEqual({name: summary['truck'].pop(name) for name in truck_extras.PARTS},  # the same
                     {'weight': {}, 'slowed': [[0, 0, 0, 0], [0, 115, 0, 133]], 'shakes': None, 'shifts': None})
    digest = hashlib.sha256(json.dumps(summary, sort_keys=True).encode()).hexdigest()[:16]
    self.assertEqual(digest, FINGERPRINTS.get(TRIP_VERSION), self._testMethodDoc)

  def test_the_minutes_until_the_oil_and_the_transmission_are_warm(self):
    cold = [moment(300, {'oil_c': 15, 'gearbox_c': 16}, coolant_c=15), moment(200, {'oil_c': 60, 'gearbox_c': 50}, coolant_c=80)]
    result = facts(*cold, moment(100, {'oil_c': 72, 'gearbox_c': 59}), moment(100, {'oil_c': 95, 'gearbox_c': 60}),
                   moment(60, {'oil_c': 60, 'gearbox_c': 50}))['warming']
    self.assertEqual({name: (start, warm) for name, (start, _, warm) in result.items()}, {'oil': (59, 1), 'transmission': (61, 1)})
    self.assertAlmostEqual(result['oil'][1], 500, delta=2)
    self.assertAlmostEqual(result['transmission'][1], 600, delta=2)
    self.assertEqual(facts(*cold)['warming'], {'oil': [59, None, 0], 'transmission': [61, None, 0]})  # never warm
    self.assertEqual(facts(moment(60, {'oil_c': 95, 'gearbox_c': 70}))['warming'], {'oil': [203, None, 1], 'transmission': [158, None, 1]})  # a warm start

  def test_no_minutes_without_the_beginning(self):
    cold, warm = {'oil_c': 15, 'gearbox_c': 16}, {'oil_c': 95, 'gearbox_c': 70}
    whole = list(drive([moment(100, cold), moment(100, warm)]))
    for skipped, expected in ((slice(0), {'oil': [59, 100, 1], 'transmission': [61, 100, 1]}),
                              (slice(300, 1300), {'oil': [59, None, 1], 'transmission': [61, None, 1]})):
      trip, left = TripSummary(), whole[:]
      del left[skipped]  # a hole in the log
      for item in left:
        trip.add(item.as_reader())
      found = trip.result()['truck']['warming']
      self.assertEqual({name: [start, seconds and round(seconds, -1), warm] for name, (start, seconds, warm) in found.items()}, expected, skipped)
    for first, expected in ((0, 59), (2, None)):  # the first logs of the drive are gone
      trip = TripSummary()
      trip.segment = first
      for item in whole:
        trip.add(item.as_reader())
      self.assertEqual([part[0] is None for part in trip.result()['truck']['warming'].values()], [expected is None] * 2)
      self.assertEqual([part[1] is None for part in trip.result()['truck']['warming'].values()], [expected is None] * 2)
    # Later logs of the same drive say nothing about its beginning.
    trip = TripSummary()
    for number, item in enumerate(whole):
      trip.segment = {0: 0, 500: 1}.get(number, trip.segment)
      trip.add(item.as_reader())
    start, seconds, warm = trip.result()['truck']['warming']['oil']
    self.assertEqual((start, round(seconds, -1), warm), (59, 100, 1))

  def test_a_value_that_comes_late_is_not_the_start(self):
    silent = {'without': (FUEL_FLOW, GEARBOX)}
    self.assertEqual(summarize([(60, silent), moment(60, {'oil_c': 15, 'gearbox_c': 16})])['truck']['warming'],
                     {'oil': [None, None, 0], 'transmission': [None, None, 0]})
    self.assertEqual(summarize([(60, silent)])['truck']['warming'], {'oil': None, 'transmission': None})
    # A gap before it got warm: nobody saw when.
    late = summarize([moment(60, {'oil_c': 15, 'gearbox_c': 16}), (60, silent), moment(60, {'oil_c': 95, 'gearbox_c': 70})])['truck']['warming']
    self.assertEqual(late, {'oil': [59, None, 1], 'transmission': [61, None, 1]})

  def test_it_is_small_and_knows_no_place(self):
    result = facts(moment(600, tow=True), moment(60, **STANDING))
    self.assertLess(len(json.dumps(result)), 2900)
    keys = {key.lower() for part in (result, result['whole'], result['tow']) for key in part}
    self.assertFalse([key for key in keys for place in ('latitude', 'longitude', 'position', 'gps', 'place', 'road', 'altitude') if place in key])


if __name__ == '__main__':
  unittest.main()
