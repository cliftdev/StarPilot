"""Trip log: made-up drives with known answers, a store that survives power cuts, and when it has them read. The reading itself: test_trip_reader."""

from datetime import UTC, date, datetime
import http.client
import json
import math
from pathlib import Path
import tempfile
import threading
import types
import unittest
from unittest import mock
from urllib.parse import quote
from zoneinfo import ZoneInfo

import zstandard

from openpilot.cereal import messaging
from openpilot.starpilot.galaxy import trip_log
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.log_follow import BLOCK_BYTES
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.trip_log import PERIODS, READ_WHILE_DRIVING, TripLog, TripStore, _dated, parse_record, view
from openpilot.starpilot.galaxy.trip_reader import read_drive
from openpilot.starpilot.galaxy.trip_summary import (COUNTER_ZERO, DASH_FITS, DASH_TOLERANCE, FUEL_FLOW, FUEL_FLOW_LITERS_PER_HOUR, GAUGE_FELL_FASTER,
                                                     SENT_BUS, SIGNALS, SUMMARY_KEYS, TRIP_VERSION, WANTED, OtherVehicle, TripSummary, counter_of)
from openpilot.starpilot.galaxy.truck_extras import PARTS
from openpilot.starpilot.galaxy.truck_live import (BOOST, CAMERA_BUS, CRUISE, ENGINE, FINGERPRINT, FUEL, OUTSIDE, SPEED, TEMPERATURES, TIRES,
                                                   TRANSMISSION, TRUCK_BUS)

ROUTE = '0000002a--0123456789'
WALL = 1_796_000_000  # 2026-11-29 in Boise
MPH = 1.609344 / .0078125


def word(value):
  return round(value) >> 8, round(value) & 0xff


def odometer(counter):
  """The tank gauge's message without a tank, with the odometer at so many tenths of a mile above 140,000 miles."""
  return 0, 0xff, 0, *round((counter + COUNTER_ZERO) * 1.609344).to_bytes(4, 'big'), 0


def frames(*, mph=60, liters_per_hour=20, rpm=1600, torque_nm=400, boost_kpa=69, exhaust_brake=False, tow=False, coolant_c=90, outside_f=50,
           tires=(60, 61, 56, 57), counter=1000, cruise=True, openpilot_speed=False, gear=4, without=(), extra=()):
  """One moment of a made-up drive, as the truck would send it. extra: more messages of the truck's bus, or others than these, as (address, data) pairs."""
  torque = round((torque_nm + 500) / .25)
  result = {
    (TRUCK_BUS, SPEED): (0, 0, 0, 0, *word(mph * MPH), 0, 0),
    (TRUCK_BUS, FUEL_FLOW): (0, 0, 0, 0, *word(liters_per_hour * 128), 0, 0),
    (TRUCK_BUS, ENGINE): (*word(rpm), torque >> 8, torque & 0xff, 0, 0, 0, 0),
    (TRUCK_BUS, TRANSMISSION): (gear << 2, 2 * tow, 0, 0, 0, 0, 0, 0),
    (TRUCK_BUS, BOOST): (0, 0, 0x80 * exhaust_brake, 0, 0, 0, boost_kpa, 0),
    (TRUCK_BUS, TEMPERATURES): (60, coolant_c + 40, 0, 0, 0, 0, 0, 0),
    (TRUCK_BUS, OUTSIDE): (outside_f + 40, round((outside_f - 32) / 1.8) + 40, 0, 0),
    (TRUCK_BUS, TIRES): (0, 0, 0, *tires, 255),
    (TRUCK_BUS, FUEL): odometer(counter),
    (CAMERA_BUS, CRUISE): (0x91, 0xb2, 0x30 if cruise else 0x10, 0xfd, 0, 0, 0x70, 0xf7),
    (SENT_BUS, CRUISE): (0x8e, 0x95, 0x30 if cruise else 0x10, 0xfd, 0, 0, 0x70, 0xf5) if openpilot_speed else
                        (0x91, 0xb2, 0x30 if cruise else 0x10, 0xfd, 0, 0, 0x70, 0xf7),
  }
  result |= {(TRUCK_BUS, address): data for address, data in extra}
  return {key: bytes(data) for key, data in result.items() if key[1] not in without}


def event(kind, seconds, size=None, valid=True):
  message = messaging.new_message(kind, size, valid=valid)
  message.logMonoTime = round(seconds * 1e9)
  return message


def drive(moments, *, start=100.0, steering=False, fingerprint=FINGERPRINT, clock=True, bookmarks=()):
  """moments: (seconds, changes) pairs. Every tenth of a second one bus message and one control message.

  Changes are those of frames(), and steering. longActive is always off, as on the truck. bookmarks: seconds after the start with a swipe on the comma.
  """
  car = event('carParams', start)
  car.carParams.carFingerprint = fingerprint
  yield car
  if clock:
    early, late = event('clocks', start, valid=False), event('clocks', start + .05)
    early.clocks.wallTimeNanos, late.clocks.wallTimeNanos = 1_774_000_000 * 10**9, round((WALL + .05) * 1e9)
    yield early
    yield late
  at, bookmarks = start, sorted(bookmarks)
  for seconds, changes in moments:
    changes = {'steering': steering} | changes
    active = changes.pop('steering')
    items = frames(**changes)
    for _ in range(round(seconds * 10)):
      while bookmarks and at >= start + bookmarks[0] - .01:
        bookmarks.pop(0)
        yield event('bookmarkButton', at + .002)
        yield event('userBookmark', at + .002)
      can = event('can', at, len(items) + 1)
      can.can[0].src, can.can[0].address, can.can[0].dat = CAMERA_BUS, SPEED, b'\xff' * 8  # the same number on another bus is something else
      for slot, ((bus, address), data) in enumerate(items.items(), 1):
        can.can[slot].src, can.can[slot].address, can.can[slot].dat = bus, address, data
      yield can
      control = event('carControl', at + .001)
      control.carControl.latActive = active
      yield control
      at += .1


def summarize(*args, **kwargs):
  trip = TripSummary()
  for item in drive(*args, **kwargs):
    trip.add(item.as_reader())
  return trip.result()


class SummaryTest(unittest.TestCase):
  def test_standing_with_the_engine_off_is_not_idling(self):
    standing = {'mph': 0, 'torque_nm': 0, 'cruise': False}
    summary = summarize([(60, standing | {'rpm': 0, 'liters_per_hour': 0}), (60, standing | {'rpm': 250, 'liters_per_hour': 1}),  # key on, then the starter
                         (120, standing | {'rpm': 700, 'liters_per_hour': 2}), (60, standing | {'rpm': 0, 'liters_per_hour': 0})])
    self.assertAlmostEqual(summary['seconds'], 300, delta=.2)
    self.assertAlmostEqual(summary['idleSeconds'], 120, delta=.2)
    self.assertAlmostEqual(summary['idleGallons'], 2 / 30 / 3.785411784, delta=.0005)
    self.assertAlmostEqual(summary['gallons'], (1 / 60 + 2 / 30) / 3.785411784, delta=.0005)

  def test_an_hour_of_known_values(self):
    summary = summarize([(600, {'counter': 1000}), (600, {'mph': 0, 'liters_per_hour': 2, 'rpm': 700, 'torque_nm': 50, 'counter': 1100, 'cruise': False}),
                         (600, {'mph': 30, 'tow': True, 'exhaust_brake': True, 'liters_per_hour': 0, 'torque_nm': -200, 'counter': 1150, 'cruise': False,
                                'outside_f': 40, 'boost_kpa': 0})], steering=True)
    self.assertAlmostEqual(summary['miles'], 10 + 5, delta=.02)
    self.assertAlmostEqual(summary['seconds'], 1800, delta=.2)
    self.assertAlmostEqual(summary['gallons'], (20 + 2) / 6 / 3.785411784, delta=.003)
    self.assertAlmostEqual(summary['idleSeconds'], 600, delta=.2)
    self.assertAlmostEqual(summary['idleGallons'], 2 / 6 / 3.785411784, delta=.001)
    for key in ('tow', 'exhaustBrake'):
      self.assertAlmostEqual(summary[f'{key}Miles'], 5, delta=.01)
      self.assertAlmostEqual(summary[f'{key}Seconds'], 600, delta=.2)
    self.assertAlmostEqual(summary['steeringSeconds'], 1800, delta=.2)
    self.assertAlmostEqual(summary['cruiseSeconds'], 600, delta=.2)
    self.assertEqual({key: summary[key] for key in ('takeovers', 'coolantMaxF', 'coolantStartF', 'boostMaxPsi', 'horsepowerMax', 'torqueMaxLbFt',
                                                    'outsideMinF', 'outsideMaxF', 'tiresPsi', 'counterStart', 'counterEnd')},
                     {'takeovers': 0, 'coolantMaxF': 194, 'coolantStartF': 194, 'boostMaxPsi': 10, 'horsepowerMax': 90, 'torqueMaxLbFt': 295,
                      'outsideMinF': 40, 'outsideMaxF': 50, 'tiresPsi': [60, 61, 56, 57], 'counterStart': 1000, 'counterEnd': 1150})
    # The wrong time from before the comma knew it is not used.
    self.assertAlmostEqual(summary['startTime'], WALL, delta=.2)
    self.assertEqual(set(summary), {*SUMMARY_KEYS, 'startTime', 'marks', 'parked', 'statistics', 'report', 'truck'})

  def test_what_was_never_seen_is_unknown_and_never_zero(self):
    for address, keys in ((FUEL_FLOW, ('gallons', 'idleGallons')), (ENGINE, ('idleSeconds', 'horsepowerMax', 'torqueMaxLbFt')),
                          (BOOST, ('boostMaxPsi', 'exhaustBrakeMiles')), (TRANSMISSION, ('towMiles', 'towSeconds')),
                          (TEMPERATURES, ('coolantMaxF', 'coolantStartF')), (OUTSIDE, ('outsideMinF', 'outsideMaxF')),
                          (TIRES, ('tiresPsi',)), (FUEL, ('counterStart', 'counterEnd')), (CRUISE, ('cruiseSeconds', 'takeovers'))):
      summary = summarize([(90, {'without': (address,)})])
      self.assertEqual({key: summary[key] for key in keys}, dict.fromkeys(keys), hex(address))
      self.assertAlmostEqual(summary['miles'], 1.5, delta=.01)
    self.assertIsNone(summarize([(5, {})], clock=False)['startTime'])
    self.assertEqual(TripSummary().result(), dict.fromkeys((*SUMMARY_KEYS, 'startTime', 'statistics', 'report', 'truck')) | {'marks': [], 'parked': False})

  def test_the_odometer(self):
    # Two real messages, July and December 2026. On December 18 the owner said the dash shows about 148,000 miles.
    for data, miles in (('00bf200023b07807', 145334.7), ('00c4200024ac0f07', 149336.8)):
      self.assertAlmostEqual((counter_of(bytes.fromhex(data)) + COUNTER_ZERO) / 10, miles, delta=.1)
    for wrong in ('ff' * 8, '00' * 8, '00c420ffffffff07', '00c42000ffffff07'):
      self.assertIsNone(counter_of(bytes.fromhex(wrong)), wrong)
    unknown = (0, 0xff, 0, 0xff, 0xff, 0xff, 0xff, 0xff)
    late = summarize([(30, {'extra': ((FUEL, unknown),)}), (30, {'counter': 93000}), (30, {'counter': 93005}), (30, {'extra': ((FUEL, unknown),)})])
    self.assertEqual((late['counterStart'], late['counterEnd']), (93000, 93005))
    for data in (unknown, (0, 40, 0, 0, 0x24)):  # one with the gauge and half an odometer
      summary = summarize([(60, {'extra': ((FUEL, data),)})])
      self.assertEqual((summary['counterStart'], summary['counterEnd'], round(summary['miles'])), (None, None, 1))
    # 150,000 miles go by in the middle of a drive
    self.assertEqual({key: value for key, value in summarize([(30, {'counter': 99990}), (30, {'counter': 100010})]).items() if key.startswith('counter')},
                     {'counterStart': 99990, 'counterEnd': 100010})

  def test_a_damaged_odometer_value_is_no_beginning_and_no_end(self):
    def ends(*moments):
      """(seconds, counter) pairs. None: for that long the truck sends no odometer, it comes only once a second."""
      summary = summarize([(seconds, {'without': (FUEL,)} if counter is None else {'counter': counter}) for seconds, counter in moments])
      return summary['counterStart'], summary['counterEnd']
    drive_ = ((.1, 1000), (60, 1003), (60, 1010), (60, 1020))
    self.assertEqual(ends(*drive_), (1000, 1020))
    for wrong in (-1_300_000, 4_000_000):
      damaged = ((.1, wrong), (2, None))
      self.assertEqual(ends(*damaged, *drive_), (1000, 1020))
      self.assertEqual(ends(*drive_, *damaged), (1000, 1020))
      self.assertEqual(ends(*drive_[:2], *damaged, *drive_[2:3], *damaged, *drive_[3:]), (1000, 1020))
    self.assertEqual(ends((60, 1000), (60, 9000)), (1000, 9000))  # a hole of many miles in the recording is no damage

  def test_a_hole_in_the_log_is_not_bridged(self):
    trip = TripSummary()
    for part in (drive([(60, {})], start=100), drive([(60, {})], start=1000)):
      for item in part:
        trip.add(item.as_reader())
    summary = trip.result()
    self.assertAlmostEqual(summary['seconds'], 120, delta=.3)
    self.assertAlmostEqual(summary['miles'], 2, delta=.01)
    self.assertEqual(summary['takeovers'], 0)

  def test_only_cruise_that_ends_while_moving_is_a_takeover(self):
    off = {'cruise': False}
    self.assertEqual(summarize([(5, {}), (5, off), (5, {}), (5, off)])['takeovers'], 2)
    self.assertEqual(summarize([(5, {}), (5, {'mph': 0}), (5, {'mph': 0, **off})])['takeovers'], 0)

  def test_the_highest_coolant_and_boost_not_the_last_or_lowest(self):
    summary = summarize([(5, {'coolant_c': 60, 'boost_kpa': 20}), (5, {'coolant_c': 100, 'boost_kpa': 140}), (5, {'coolant_c': 80, 'boost_kpa': 60})])
    self.assertEqual((summary['coolantStartF'], summary['coolantMaxF'], summary['boostMaxPsi']), (140, 212, 20))

  def test_outside_temperature_waits_for_the_engine_heat_to_blow_away(self):
    self.assertIsNone(summarize([(30, {'outside_f': 90})])['outsideMaxF'])
    summary = summarize([(50, {'outside_f': 90}), (60, {'outside_f': 40}), (60, {'outside_f': 60, 'mph': 0})])
    self.assertEqual((summary['outsideMinF'], summary['outsideMaxF']), (40, 40))

  def test_peaks_last_a_second_and_a_tire_keeps_its_lowest_value_and_place(self):
    warm = {'tires': (67, 61, 58, 61)}
    summary = summarize([(10, warm), (.1, warm | {'torque_nm': 1100}), (10, {'tires': (62, 65, 60, 56), 'torque_nm': -300}), (5, {'tires': (0, 0, 0, 255)})])
    self.assertEqual(summary['horsepowerMax'], round((9 * 90 + 247) / 10))
    self.assertEqual(summary['tiresPsi'], [62, 61, 58, 56])

  def test_another_vehicle_is_refused(self):
    with self.assertRaises(OtherVehicle):
      summarize([(1, {})], fingerprint='RAM_1500_5TH_GEN')


def write_segment(root, number, events, *, route=ROUTE):
  folder = root / f'{route}--{number}'
  folder.mkdir()
  data = zstandard.ZstdCompressor().compress(b''.join(item.to_bytes() for item in events))
  (folder / 'rlog.zst').write_bytes(data)


class SignalTest(unittest.TestCase):
  """What the fuel count was checked against, and that the page promises no more than that."""

  def test_every_message_has_its_check_in_the_table(self):
    self.assertEqual(set(SIGNALS), set(WANTED))
    self.assertTrue(all(meaning and check for meaning, check in SIGNALS.values()))
    self.assertIn('Our own decoding', SIGNALS[TRUCK_BUS, FUEL_FLOW][0])

  def test_the_fuel_scale_stays_within_what_the_dash_said(self):
    for miles, milliliters in DASH_FITS:
      self.assertLess(abs(milliliters / 1000 / FUEL_FLOW_LITERS_PER_HOUR - 1), DASH_TOLERANCE, miles)
    # An hour at 60 mph on four gallons is 15 mpg, on the bus and on the page.
    stored = trip(name(1)) | summarize([(3600, {'liters_per_hour': 4 * 3.785411784})])
    self.assertAlmostEqual(stored['gallons'], 4, delta=.01)
    self.assertEqual(trip_log.mpg([stored]), 15.0)

  def test_the_page_names_both_checks(self):
    page = (Path(trip_log.__file__).parent / 'web/js/trips.js').read_text()
    self.assertIn(f"matches the dash's average within {DASH_TOLERANCE:.0%}.", page)
    self.assertIn(f'the gauge fell {GAUGE_FELL_FASTER:.0%} faster', page)


class ReadTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.root = Path(folder.name)

  def test_a_missing_beginning_and_a_damaged_middle_leave_the_rest(self):
    for number in (2, 3, 4):
      write_segment(self.root, number, drive([(60, {'counter': 1000 + 10 * number})], start=60 * number + .1))
    (self.root / f'{ROUTE}--3' / 'rlog.zst').write_bytes(b'\0' * 5000)
    summary = read_drive(self.root, ROUTE)
    self.assertAlmostEqual(summary['miles'], 2, delta=.01)
    self.assertEqual((summary['counterStart'], summary['counterEnd']), (1020, 1040))

  def test_the_last_log_counts_up_to_the_moment_the_key_went_off(self):
    write_segment(self.root, 0, drive([(60, {})]))
    write_segment(self.root, 1, [])
    path = self.root / f'{ROUTE}--1' / 'rlog.zst'
    compressor = zstandard.ZstdCompressor().compressobj()
    data = b''.join(item.to_bytes() for item in drive([(60, {})], start=160))
    written = b''.join(compressor.compress(data[at:at + 4096]) + compressor.flush(zstandard.COMPRESSOBJ_FLUSH_BLOCK) for at in range(0, len(data), 4096))
    def seconds(share, garbage=b''):
      path.write_bytes(written[:round(len(written) * share)] + garbage)
      return read_drive(self.root, ROUTE)['seconds']
    read = [seconds(share) for share in (0, .4, .6, .8, 1)]
    write_segment(self.root, 2, [])
    (self.root / f'{ROUTE}--2' / 'rlog.zst').write_bytes(b'')  # one more was just begun
    self.assertEqual(seconds(.6), read[2])
    self.assertAlmostEqual(read[0], 60, delta=.3)
    self.assertAlmostEqual(read[-1], 120, delta=.3)
    self.assertEqual(read, sorted(set(read)))
    for garbage in (b'\0' * 4096, b'\xff' * 4096):  # what a file system can leave behind the last good block
      piece = 60 * BLOCK_BYTES / len(written)  # at most one block less, a fiftieth of a second in a real log
      self.assertTrue(read[2] - piece - .2 <= seconds(.6, garbage) <= read[2], (piece, read[2]))

  def test_nothing_of_another_vehicle_or_an_unreadable_drive(self):
    write_segment(self.root, 0, drive([(5, {})], fingerprint='TOYOTA_PRIUS'))
    self.assertIsNone(read_drive(self.root, ROUTE))
    (self.root / f'{ROUTE}--0' / 'rlog.zst').write_bytes(b'not a log')
    self.assertIsNone(read_drive(self.root, ROUTE))


def trip(identifier, **changes):
  """A stored drive of ten miles in twenty minutes on one gallon."""
  number = int(identifier[:8], 16)
  return {'routeId': identifier, 'version': TRIP_VERSION, 'segments': 20, 'startTime': WALL + number * 86400, 'miles': 10.0, 'seconds': 1200.0, 'gallons': 1.0,
          'idleSeconds': 60.0, 'idleGallons': .01, 'towMiles': 0.0, 'towSeconds': 0.0, 'exhaustBrakeMiles': 0.0, 'exhaustBrakeSeconds': 0.0,
          'steeringSeconds': 600.0, 'cruiseSeconds': 300.0, 'takeovers': 1,
          'coolantMaxF': 199, 'coolantStartF': 60, 'boostMaxPsi': 20, 'horsepowerMax': 300, 'torqueMaxLbFt': 700,
          'outsideMinF': -5, 'outsideMaxF': 50, 'tiresPsi': [60, 61, 56, 57], 'counterStart': number * 100, 'counterEnd': number * 100 + 100,
          'marks': [], 'parked': None, 'statistics': None, 'report': None} | changes


def name(number):
  return f'{number:08x}--0123456789'


def report(*, sway=1.0, own=900, software='aaaaaaaaaa', **changes):
  """A drive's report: ten minutes of straight road, swaying so many times as much as the driver's own hands, and so many seconds of his own."""
  rows = lambda seconds, level: [[1000, round(4e4 * level * level * (.8 + .1 * (index % 5))), 1] for index in range(seconds // 10)]  # noqa: E731
  return {'miles': {'steering': 6.0, 'slow': 1.0, 'openpilot': 0.0, 'cruise': 5.0}, 'hands': 1, 'why': {'swing': 1},
          'gas': 0, 'brake': 0, 'itself': 0, 'attention': 0, 'unknown': 0,
          'step': 1, 'strip': [[2, 1, 1200]], 'speed': [60] * 120, 'places': [{'t': 30, 'until': 30, 'mph': 60, 'n': 1, 'kind': 'swing'}],
          'windows': {'openpilot': rows(600, sway), 'you': rows(own, 1.0)}, 'software': software} | changes


class StoreTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / 'galaxy' / 'trip-log.jsonl'

  def test_drives_survive_a_restart_and_the_newest_line_counts(self):
    store = TripStore(self.path)
    for record in (trip(name(1)), trip(name(2)), trip(name(1), miles=12.0)):
      store.append(record)
    again = TripStore(self.path)
    self.assertEqual(again.records, store.records)
    self.assertEqual([again.records[name(number)]['miles'] for number in (1, 2)], [12.0, 10.0])
    self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

  def test_a_power_cut_at_any_byte_costs_only_the_line_being_written(self):
    TripStore(self.path).append(trip(name(1)))
    before = self.path.read_bytes()
    TripStore(self.path).append(trip(name(2)))
    line = self.path.read_bytes()[len(before):]
    for cut in range(len(line)):
      for rest in (b'', b'\0' * 7):  # some file systems fill the tail with zeros
        self.path.write_bytes(before + line[:cut] + rest)
        store = TripStore(self.path)
        self.assertEqual(store.records[name(1)]['miles'], 10.0)
        self.assertLessEqual(set(store.records), {name(1), name(2)})
        store.append(trip(name(3)))
        after = TripStore(self.path).records
        self.assertEqual((after[name(1)]['miles'], after[name(3)]['miles']), (10.0, 10.0), (cut, rest))
        self.assertEqual(name(2) in after, name(2) in store.records)

  def test_a_failed_write_is_reported_and_the_next_one_is_clean(self):
    store = TripStore(self.path)
    store.append(trip(name(1)))
    with mock.patch.object(trip_log.os, 'fsync', side_effect=OSError('disk full')), self.assertRaises(OSError):
      store.append(trip(name(2)))
    store.append(trip(name(3)))
    self.assertIn(name(3), TripStore(self.path).records)

  def test_older_and_newer_summaries_load(self):
    old = {'routeId': name(1), 'version': 0, 'miles': 5.0, 'seconds': 600.0}
    new = trip(name(2), version=99, somethingNew={'a': 1})
    self.path.parent.mkdir()
    self.path.write_text(json.dumps(old) + '\n' + json.dumps(new) + '\n')
    records = TripStore(self.path).records
    self.assertEqual(records[name(1)], dict.fromkeys((*SUMMARY_KEYS, 'startTime', 'parked', 'statistics', 'report', 'truck')) | {'segments': 0,
                                                                                                                                 'marks': []} | old)
    self.assertEqual(records[name(2)]['miles'], 10.0)
    self.assertNotIn('somethingNew', records[name(2)])
    # An old summary counts with what it knows and spoils nothing it doesn't.
    week = view([records[name(1)] | {'startTime': WALL}, trip(name(2), startTime=WALL)], ZoneInfo('UTC'), datetime.fromtimestamp(WALL, UTC).date())['weeks'][-1]
    self.assertEqual({key: week[key] for key in ('drives', 'miles', 'gallons', 'mpg', 'steeringPercent')},
                     {'drives': 2, 'miles': 15.0, 'gallons': 1.0, 'mpg': 10.0, 'steeringPercent': 50})

  def test_damaged_and_impossible_values_are_unknown(self):
    for line in (b'', b'[]', b'null', b'{"miles":1}', b'{"routeId":""}', b'{"routeId":7}', b'\xff\xfe', b'{"routeId":"a"', b'[' * 100_000):
      self.assertIsNone(parse_record(line), line[:20])
    record = parse_record(json.dumps(trip(name(1), miles=-1, gallons='1', seconds=True, takeovers=1e99, tiresPsi=[1, 2, 3], startTime=[])).encode())
    self.assertEqual([record[key] for key in ('miles', 'gallons', 'seconds', 'takeovers', 'tiresPsi', 'startTime')], [None] * 6)
    self.assertEqual(record['outsideMinF'], -5)
    self.assertIsNone(parse_record(b'{"routeId":"a","miles":NaN}')['miles'])

  def test_no_place_can_be_stored(self):
    places = ('latitude', 'longitude', 'position', 'gps', 'place', 'road', 'name')
    self.assertFalse([key for key in SUMMARY_KEYS if any(part in key.lower() for part in places)])
    store = TripStore(self.path)
    store.append(trip(name(1)))
    self.assertEqual(set(store.records[name(1)]), {*SUMMARY_KEYS, 'routeId', 'startTime', 'version', 'segments', 'marks', 'parked', 'statistics', 'report',
                                                   'truck'})


class ViewTest(unittest.TestCase):
  today = date(2026, 12, 2)  # a Wednesday
  zone = ZoneInfo('America/Boise')

  def at(self, *when):
    return datetime(*when, tzinfo=self.zone).timestamp()

  def test_weeks_and_months_follow_the_viewers_calendar(self):
    trips = [trip(name(1), startTime=self.at(2026, 11, 29, 23, 59)), trip(name(2), startTime=self.at(2026, 11, 30, 0, 1)),
             trip(name(3), startTime=self.at(2026, 12, 1, 0, 1))]
    result = view(trips, self.zone, self.today)
    self.assertEqual([(week['start'], week['end'], week['drives']) for week in result['weeks'][-2:]],
                     [('2026-11-23', '2026-11-29', 1), ('2026-11-30', '2026-12-06', 2)])
    self.assertEqual([(month['start'], month['end'], month['drives']) for month in result['months'][-2:]],
                     [('2026-11-01', '2026-11-30', 2), ('2026-12-01', '2026-12-31', 1)])
    self.assertEqual([item['id'] for item in result['drives']], [name(3), name(2), name(1)])
    self.assertEqual(view(trips, ZoneInfo('UTC'), self.today)['weeks'][-1]['drives'], 3)

  def test_periods_begin_with_the_first_drive_and_never_exceed_ten(self):
    self.assertEqual([len(view([], self.zone, self.today)[key]) for key in ('weeks', 'months')], [5, 5])
    result = view([trip(name(1), startTime=self.at(2026, 10, 5))], self.zone, self.today)
    self.assertEqual((len(result['weeks']), result['weeks'][0]['start'], len(result['months'])), (9, '2026-10-05', 5))
    result = view([trip(name(1), startTime=self.at(2020, 1, 1))], self.zone, self.today)
    self.assertEqual((len(result['weeks']), len(result['months']), result['months'][0]['start'], result['drives']), (PERIODS, PERIODS, '2026-03-01', []))

  def test_sums_extremes_and_shares(self):
    trips = [trip(name(1), startTime=self.at(2026, 12, 1, 8)),
             trip(name(2), startTime=self.at(2026, 12, 1, 9), miles=30.0, gallons=2.0, seconds=2400.0, steeringSeconds=0.0,
                  outsideMinF=20, outsideMaxF=70, horsepowerMax=370)]
    week = view(trips, self.zone, self.today)['weeks'][-1]
    expected = {'drives': 2, 'miles': 40.0, 'gallons': 3.0, 'mpg': 13.3, 'steeringPercent': 17, 'cruisePercent': 17, 'takeovers': 2,
                'outsideMinF': -5, 'outsideMaxF': 70, 'horsepowerMax': 370}
    self.assertEqual({key: week[key] for key in expected}, expected)
    # A few hundred feet have no miles per gallon.
    alone = view([trip(name(1), startTime=self.at(2026, 12, 1), miles=.5)], self.zone, self.today)['weeks'][-1]
    self.assertEqual((alone['mpg'], alone['miles']), (None, .5))

  def test_miles_nobody_recorded_show_up_and_a_smaller_counter_does_not(self):
    start = self.at(2026, 12, 1)
    def missed(*counters):
      trips = [trip(name(number), startTime=start + number, counterStart=first, counterEnd=last) for number, (first, last) in enumerate(counters)]
      return view(trips, self.zone, self.today)['weeks'][-1]['unrecordedMiles']
    self.assertEqual(missed((1000, 1100), (1100, 1200)), 0)
    self.assertEqual(missed((1000, 1100), (1185, 1300)), 8.5 + 1.5)
    self.assertEqual(missed((1000, 1099), (1099, 1199)), 0)
    self.assertEqual(missed((None, None), (1000, 1100)), 0)

  def test_a_drive_that_ended_before_the_comma_knew_the_time_takes_the_next_ones_day(self):
    start = self.at(2026, 12, 1, 8)
    trips = [trip(name(1), startTime=None), trip(name(2), startTime=start), trip(name(3), startTime=None)]
    result = view(trips, self.zone, self.today)
    self.assertEqual([(item['id'], item['time'], item['day']) for item in result['drives']], [(name(2), '08:00', '2026-12-01'), (name(1), None, '2026-12-01')])

  def january(self, version):
    """Six drives of 20 miles past 150,000 miles, 3 miles between them, as this version or one before 5 writes them: that one's counter starts over."""
    lines = [trip(name(number), version=version, startTime=self.at(2027, 1, 20 + number), miles=20.0, counterStart=99700 + 230 * number,
                  counterEnd=99900 + 230 * number) for number in range(6)]
    return [line | {key: line[key] % 100_000 for key in ('counterStart', 'counterEnd')} for line in lines] if version < 5 else lines

  def test_the_old_counter_starts_over_at_150_000_miles(self):
    today = date(2027, 1, 28)
    before = trip(name(0), version=4, startTime=self.at(2027, 1, 19), miles=20.0, counterStart=99400, counterEnd=99600)
    results = []
    for mixed in ([4] * 6, [5] * 6, [5, 5, 4, 4, 5, 5], [4, 4, 5, 5, 4, 4]):
      drives = [self.january(version)[number] for number, version in enumerate(mixed)]
      parsed = [parse_record(json.dumps(line).encode()) for line in [before | {'routeId': name(99)}, *drives]]
      self.assertEqual([record['counterStart'] for record in parsed], [99400, *range(99700, 100900, 230)], mixed)
      result = view(parsed, self.zone, today)
      results.append(result)
      self.assertEqual([item['id'] for item in result['drives']], [name(number) for number in (5, 4, 3, 2, 1, 0, 99)])
      self.assertEqual([month['unrecordedMiles'] for month in result['months'] if month['miles']], [10 + 5 * 3])
      # One without a clock: between two of them it takes the next one's day, after the last one it waits.
      for counter, day in ((100_410, '2027-01-24'), (101_100, None)):
        short = trip(name(50), version=mixed[-1], startTime=None, miles=1.0, counterStart=counter % 100_000 if mixed[-1] < 5 else counter,
                     counterEnd=(counter + 10) % 100_000 if mixed[-1] < 5 else counter + 10)
        found = [item['day'] for item in view([*parsed, parse_record(json.dumps(short).encode())], self.zone, today)['drives'] if item['id'] == name(50)]
        self.assertEqual(found, [day] if day else [], (mixed, counter))
    self.assertTrue(all(result == results[0] for result in results))

  def test_the_old_counter_starts_over_in_the_middle_of_a_drive(self):
    old = {'version': 4, 'miles': 20.0, 'counterStart': 99900, 'counterEnd': 100}
    record = parse_record(json.dumps(trip(name(1)) | old).encode())
    self.assertEqual((record['counterStart'], record['counterEnd']), (99900, 100100))
    # This version's numbers are meant as they are, and so is one nobody knows.
    for line, expected in ((old | {'version': 5}, (99900, 100)), (old | {'counterStart': None, 'counterEnd': None}, (None, None)),
                           (old | {'counterStart': 93380, 'counterEnd': 93580}, (93380, 93580))):
      record = parse_record(json.dumps(trip(name(1)) | line).encode())
      self.assertEqual((record['counterStart'], record['counterEnd']), expected)

  def test_another_instrument_cluster(self):
    """Its odometer can stand anywhere. The drives stay in their order and nobody drove the difference."""
    for zero in (-1_400_000, 500_000, 200_000):
      drives = [trip(name(number), startTime=self.at(2026, 12, number), counterStart=90000 + 100 * number, counterEnd=90100 + 100 * number)
                for number in (1, 2, 3)]
      drives += [trip(name(number), startTime=self.at(2026, 12, number), counterStart=zero + 100 * number, counterEnd=zero + 100 * number + 100)
                 for number in (4, 5, 6)]
      drives += [trip(name(50), startTime=None, counterStart=zero + 350, counterEnd=zero + 380, miles=3.0),
                 trip(name(51), startTime=None, counterStart=90210, counterEnd=90230, miles=2.0), trip(name(52), startTime=None, counterStart=zero + 510,
                                                                                                          counterEnd=zero + 540, miles=3.0)]
      result = view(reversed(drives), self.zone, date(2026, 12, 7))
      self.assertEqual([(int(item['id'][:8], 16), item['day'][-2:]) for item in result['drives']],
                       [(6, '06'), (52, '06'), (5, '05'), (4, '04'), (50, '04'), (3, '03'), (51, '03'), (2, '02'), (1, '01')], zero)
      self.assertLess(sum(month['unrecordedMiles'] for month in result['months']), 20)
      trips = _dated(drives)
      self.assertEqual((trips[2]['odometer'], trips[-1]['odometer']), (149_023, (zero + 700 + COUNTER_ZERO) // 10))
      starts = [trip['counterStart'] for trip in trips]
      self.assertEqual((starts, trips[-1]['counterEnd'] - starts[0]), (sorted(starts), 300 + 350), zero)

  def test_the_newest_drive_without_a_clock_waits_for_the_next_one(self):
    """Also after another instrument cluster: it doesn't slip in front of all drives."""
    drives = [trip(name(1), startTime=self.at(2026, 12, 1), counterStart=90000, counterEnd=90100),
              trip(name(2), startTime=self.at(2026, 12, 2), counterStart=100, counterEnd=200)]
    newest = trip(name(3), startTime=None, counterStart=210, counterEnd=240, miles=3.0)
    self.assertEqual([trip['routeId'] for trip in _dated([newest, *drives])], [name(1), name(2)])

  def test_a_long_trip_without_the_comma_is_still_seen(self):
    drives = [trip(name(1), startTime=self.at(2026, 12, 1), counterStart=90000, counterEnd=90100),
              trip(name(2), startTime=self.at(2026, 12, 5), counterStart=115100, counterEnd=115200)]
    self.assertEqual(view(drives, self.zone, self.today)['months'][-1]['unrecordedMiles'], 2500)

  def test_a_clock_that_was_behind_does_not_change_the_order(self):
    drives = [trip(name(number), startTime=self.at(2026, 12, number), counterStart=100 * number, counterEnd=100 * number + 100) for number in range(1, 6)]
    drives[3]['startTime'] = self.at(2026, 11, 20)
    self.assertEqual([trip['routeId'] for trip in _dated(drives)], [name(number) for number in range(1, 6)])
    self.assertEqual(sum(month['unrecordedMiles'] for month in view(drives, self.zone, self.today)['months']), 0)

  def test_a_drive_that_does_not_know_the_odometer_goes_by_its_time(self):
    drives = [trip(name(number), startTime=self.at(2026, 12, number), counterStart=100 * number, counterEnd=100 * number + 100) for number in range(1, 5)]
    drives[2] |= {'counterStart': None, 'counterEnd': None}
    for order in (drives, drives[::-1]):
      trips = _dated(order)
      self.assertEqual(([trip['routeId'] for trip in trips], trips[2]['odometer']), ([name(number) for number in range(1, 5)], None))
    alone = [drive | {'counterStart': None, 'counterEnd': None} for drive in drives[::-1]]
    self.assertEqual([trip['routeId'] for trip in _dated(alone)], [name(number) for number in range(1, 5)])

  def test_day_and_time_of_a_drive_are_in_the_same_time_zone(self):
    evening = trip(name(1), startTime=self.at(2026, 12, 1, 20, 22))
    for zone, day, clock in (('America/Boise', '2026-12-01', '20:22'), ('UTC', '2026-12-02', '03:22'), ('Asia/Tokyo', '2026-12-02', '12:22')):
      item = view([evening], ZoneInfo(zone), self.today)['drives'][0]
      self.assertEqual((item['day'], item['time']), (day, clock))
      self.assertNotIn('startTime', item)

  def test_moving_the_truck_in_the_driveway_is_no_drive_but_its_fuel_counts(self):
    start = self.at(2026, 12, 1)
    result = view([trip(name(1), startTime=start), trip(name(2), startTime=start, miles=.1, gallons=.05)], self.zone, self.today)
    self.assertEqual((result['weeks'][-1]['drives'], result['weeks'][-1]['gallons'], len(result['drives'])), (1, 1.05, 1))

  def test_a_long_history_stays_a_small_answer(self):
    start = self.at(2026, 12, 1)
    result = view([trip(name(number), startTime=start - number * 3600) for number in range(1000)], self.zone, self.today)
    self.assertEqual((len(result['drives']), result['drivesLeftOut']), (trip_log.MAX_DRIVES, 800))
    self.assertLess(len(json.dumps(result)), 150_000)


class ReportViewTest(unittest.TestCase):
  """The page of one drive, and what it compares it with."""
  zone = ZoneInfo('America/Boise')

  def records(self, *drives):
    """Stored drives 1, 2, 3 and so on, each a day after the last. A number is one with a report that swayed so much, None one without."""
    made = [item if isinstance(item, dict) else {'report': None if item is None else report(sway=item)} for item in drives]
    return [parse_record(json.dumps(trip(name(number), **item)).encode()) for number, item in enumerate(made, 1)]

  def show(self, records, number=None, notes=None):
    return trip_log.report_view(records, self.zone, number and name(number), notes)

  def test_the_newest_drive_or_the_one_asked_for(self):
    records = self.records(1, 1, 1, {'miles': .1, 'report': report()})  # the last one only moved the truck in the driveway
    self.assertEqual([(answer['drive']['id'], answer['newest']) for answer in
                      (self.show(records), self.show(records, 3), self.show(records, 1), self.show(records, 4))],
                     [(name(3), True), (name(3), True), (name(1), False), (name(4), False)])
    with self.assertRaises(LookupError):
      self.show(records, 9)
    self.assertEqual(self.show([])['drive'], None)
    with self.assertRaises(LookupError):
      self.show([], 1)

  def test_a_drive_from_before_there_were_reports_still_has_its_numbers(self):
    answer = self.show(self.records(1, None))
    self.assertEqual((answer['drive']['miles'], answer['report'], answer['calm']), (10.0, None, None))
    self.assertEqual([(item['steeringMiles'], item['calm'] and item['calm']['word']) for item in answer['trend']], [(6.0, 'same'), (None, None)])
    damaged = self.show(self.records(1, {'report': report(hands=-1)}))
    self.assertEqual((damaged['report'], damaged['calm']), (None, None))

  def test_only_this_drive_and_the_ones_before_it_count(self):
    records = self.records(1, 1.5, .5, 1, 2)
    answer = self.show(records, 3)
    self.assertEqual([item['id'] for item in answer['trend']], [name(1), name(2), name(3)])
    self.assertEqual((answer['calm']['word'], [round(value, 1) for value in answer['before']]), ('calmer', [1.0, 1.5]))
    self.assertEqual([item['calm']['word'] for item in self.show(records)['trend']], ['same', 'more', 'calmer', 'same', 'more'])

  def test_his_own_hands_come_from_this_drive_or_earlier_ones_and_never_later_ones(self):
    first, second = {'report': report(sway=1.5, own=0)}, {'report': report(sway=1.5)}
    self.assertEqual([self.show(self.records(*order), 2)['calm']['word'] for order in ((first, second), (second, first))], ['more', 'more'])
    self.assertEqual(self.show(self.records(first, second), 1)['calm'], {'word': 'short', 'minutes': 10.0, 'ratio': None})

  def test_the_last_ten_real_drives(self):
    answer = self.show(self.records(*[1] * 12, {'miles': 2.0, 'report': report()}, {'miles': 1.0, 'report': report()}))
    self.assertEqual([item['id'] for item in answer['trend']], [name(number) for number in (*range(4, 13), 14)])
    self.assertEqual(len(answer['before']), 5)

  def test_a_line_where_the_software_changed(self):
    new = {'report': report(software='bbbbbbbbbb')}
    lines = lambda *drives: [item['newSoftware'] for item in self.show(self.records(*drives))['trend']]  # noqa: E731
    self.assertEqual(lines(1, 1, new, new, 1), [False, False, True, False, True])
    self.assertEqual(lines(1, None, new), [False, False, True])  # also across a drive without a report
    self.assertEqual(lines(1, {'report': report(software=None)}, new), [False, False, True])  # or one that doesn't know its software
    self.assertEqual(lines(None, 1, {'report': report(software=None)}, 1), [False] * 4)
    self.assertEqual(lines(1, *[new] * 10), [True] + [False] * 9)  # the drive before the first one shown counts too

  def test_the_marks_of_this_drive_with_their_words(self):
    mark = {'monoNs': 7, 'source': 'phone', 'wallTime': WALL, 'speedMph': 60, 'driving': None, 'before': None, 'beforeSeconds': None, 'atSeconds': 61.7}
    records = self.records({'marks': [mark, mark | {'monoNs': 8, 'atSeconds': 90}]}, 1)
    self.assertEqual(self.show(records, 1, {f'{name(1)}:7': {'word': 'jerky'}})['marks'],
                     [{'id': f'{name(1)}:7', 't': 61, 'word': 'jerky'}, {'id': f'{name(1)}:8', 't': 90, 'word': ''}])
    self.assertEqual(self.show(records)['marks'], [])

  def test_the_answer_is_small_and_keeps_the_measurements_to_itself(self):
    answer = self.show(self.records(*[1] * 30))
    self.assertFalse({'windows', 'software'} & set(answer['report']))
    self.assertLess(len(json.dumps(answer)), 8_000)
    self.assertEqual(set(answer), {'drive', 'newest', 'report', 'calm', 'before', 'trend', 'marks', 'slowed'})


class LogTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder = Path(folder.name)
    self.routes, self.allowed, self.vehicle, self.read, self.now = {}, True, FINGERPRINT, [], 0.0
    self.live, self.begun, self.forgotten, self.answers, self.asked, self.closed = None, set(), [], [], [], 0
    self.history = types.SimpleNamespace(root=self.folder, snapshot=mock.Mock(side_effect=lambda: {'routes': list(self.routes.values())}))
    self.results = {}

  def recorded(self, number, logs=20):
    self.routes[name(number)] = {'routeId': name(number), 'segments': [
      {'number': index, 'segmentName': f'{name(number)}--{index}', 'files': {'rlog': True}} for index in range(logs)]}

  # The road and the reader's side of the process, both as TripLog sees them.
  def look(self):
    pass

  def driving(self):
    return self.live is not None

  def pace(self, off, while_driving):
    self.switch = while_driving
    return 'parked' if off else 'slowly' if while_driving and self.live else 'stop'

  def turn(self, pace, live, old, marks):
    self.asked.append((pace, live, tuple(old)))
    if pace == 'stop' or not old:
      return [self.answers.pop(0)] if self.answers else []
    route = old[0]
    self.read.append(route)
    files = len(self.routes[route]['segments'])
    return [{'kind': 'done', 'route': route, 'files': files, 'summary': self.results.get(route, {'miles': 10.0, 'seconds': 60.0 * files})}]

  def unfinished(self):
    return set(self.begun)

  def forget(self, route):
    self.begun.discard(route)
    self.forgotten.append(route)

  def close(self):
    self.closed += 1

  def log(self):
    log = TripLog(lambda: self.vehicle, lambda: self.allowed, store=self.folder / 'trip-log.jsonl', history=self.history, reader=self, road=self,
                  marks=types.SimpleNamespace(route=lambda: self.live, times=lambda route: [], records=dict), clock=lambda: WALL, monotonic=self.tick)
    self.addCleanup(log.close)
    return log

  @staticmethod
  def scan(log):
    for _ in range(80):  # each look takes a second here, so that is more than one whole round
      log.turn()

  def tick(self):
    self.now += 1
    return self.now

  def test_every_drive_is_read_once_newest_first_and_outlives_its_recording(self):
    self.recorded(1)
    self.recorded(2)
    log = self.log()
    self.scan(log)
    self.assertEqual(self.read, [name(2), name(1)])
    self.scan(log)
    self.scan(self.log())
    self.assertEqual(len(self.read), 2)
    self.recorded(1, logs=5)  # the comma is making room
    del self.routes[name(2)]
    again = self.log()
    self.scan(again)
    self.assertEqual(len(self.read), 2)
    self.assertEqual([again.store.records[name(number)]['seconds'] for number in (1, 2)], [1200, 1200])

  def test_clips_are_put_away_only_in_park_and_after_the_drives_are_read(self):
    asked, paces = [], ['parked']
    keeper = types.SimpleNamespace(turn=lambda may, marks, live: asked.append((may, live, len(self.read))) or busy, close=mock.Mock(),
                                   state=lambda: {'kept': 3})
    busy = False
    log = self.log()
    log.keeper = keeper
    self.assertEqual(log.snapshot()['clips'], {'kept': 3})
    for number in (1, 2):
      self.recorded(number)
    self.scan(log)
    first = asked.index((True, None, 2))
    self.assertEqual(({ask[0] for ask in asked[:first]}, {ask[0] for ask in asked[first:]}), ({False}, {True}))
    self.vehicle = 'HONDA_CIVIC'
    log.asked_at = -100
    log.turn()
    self.assertFalse(asked[-1][0])
    self.vehicle = FINGERPRINT

    # Driving, then Park with the engine on: first this drive is read, because swipes on the comma are only known then.
    self.live, self.allowed, self.pace = name(3), False, lambda off, while_driving: paces[0]
    paces[0] = 'stop'
    self.scan(log)
    self.assertEqual(asked[-1][:2], (False, name(3)))
    paces[0] = 'parked'
    log.turn()
    self.assertFalse(asked[-1][0])
    self.answers.append({'kind': 'park', 'route': name(3), 'files': 3, 'summary': {'miles': 1.0, 'seconds': 180.0}})
    log.turn()
    self.assertEqual(asked[-1][:2], (True, name(3)))
    paces[0] = 'stop'
    log.turn()
    self.assertFalse(asked[-1][0])

    # The next drive, and a reader that never gets through: the clips don't wait forever.
    self.live, paces[0] = name(4), 'parked'
    begun = self.now
    while not asked[-1][0] or asked[-1][1] != name(4):
      log.turn()
      self.assertLess(self.now - begun, 1000)
    self.assertGreaterEqual(self.now - begun, trip_log.PATIENCE_S)
    log.live, log.asked_at = None, math.inf  # nobody knows which drive is being recorded
    log.turn()
    self.assertFalse(asked[-1][0])

    # With something to do it is asked a few times a second, so it stops at once when the truck leaves Park. Its troubles are its own.
    self.live, log.asked_at = None, -100
    self.allowed = True
    self.assertEqual(log.turn(), trip_log.LOOK_INTERVAL_S)
    busy = True
    self.assertEqual(log.turn(), trip_log.TURN_INTERVAL_S)
    keeper.turn = mock.Mock(side_effect=OSError('disk'))
    self.assertEqual(log.turn(), trip_log.LOOK_INTERVAL_S)
    keeper.close.assert_not_called()
    log.start()
    log.close()
    keeper.close.assert_called_once()

  def test_clips_do_not_wait_for_drives_that_are_only_read_once_more(self):
    for number in (1, 2):
      self.recorded(number)
    with mock.patch.object(trip_log, 'TRIP_VERSION', TRIP_VERSION - 1):
      self.scan(self.log())
    log, asked = self.log(), []
    log.keeper = types.SimpleNamespace(turn=lambda may, marks, live: asked.append((may, len(self.read))) and False, close=mock.Mock(), state=lambda: None)
    log.turn()
    self.assertEqual((asked[-1][0], len(log.old)), (True, 1))
    self.assertEqual(self.read, [name(2), name(1), name(2)])
    # But they do for one with more logs than were read, and for a new one: their marks aren't known yet.
    for number, logs in ((2, 25), (3, 5)):
      self.recorded(number, logs=logs)
      before = len(self.read)
      self.turn, self_turn = lambda *arguments: [], self.turn
      log.scan_at = -math.inf
      log.turn()
      self.assertEqual((asked[-1][0], len(self.read)), (False, before), number)
      del self.turn
      self.assertEqual(self.turn, self_turn)
      self.scan(log)
      self.assertTrue(asked[-1][0])

  def test_both_kinds_of_marks_get_a_clip(self):
    log = self.log()
    log.marks.records = lambda: {f'{name(9)}:5': {}}
    log.store.append(trip(name(1)) | {'marks': [{'monoNs': 7, 'atSeconds': 1.0}, {'monoNs': 8, 'atSeconds': 2.0}]})
    self.assertEqual(log.marked(), {f'{name(9)}:5', f'{name(1)}:7', f'{name(1)}:8'})

  def test_nothing_is_touched_while_the_truck_is_on(self):
    self.recorded(1)
    self.allowed = False
    log = self.log()
    self.scan(log)
    self.history.snapshot.assert_not_called()
    self.assertEqual((self.read, log.snapshot()['state']), ([], 'ready'))
    self.allowed = True
    log.permitted = mock.Mock(side_effect=OSError('no evidence'))
    with self.assertRaises(OSError):
      self.scan(log)
    self.history.snapshot.assert_not_called()

  def test_starting_the_truck_stops_after_the_drives_already_saved(self):
    for number in (1, 2, 3):
      self.recorded(number)
    log, keep = self.log(), TripLog._keep
    def keep_then_start(log, route, files, summary):
      keep(log, route, files, summary)
      self.allowed, self.live = False, name(9)
    with mock.patch.object(TripLog, '_keep', keep_then_start):
      self.scan(log)
    self.assertEqual((set(TripStore(log.store.path).records), log.reading, self.forgotten), ({name(3)}, False, [name(3)]))
    self.allowed, self.live = True, None
    self.scan(log)
    self.assertEqual(len(TripStore(log.store.path).records), 3)

  def test_more_logs_or_a_newer_version_read_a_drive_again_but_never_make_it_shorter(self):
    self.recorded(1, logs=10)
    log = self.log()
    self.scan(log)
    self.recorded(1, logs=11)
    self.scan(log)
    self.assertEqual((len(self.read), log.store.records[name(1)]['seconds']), (2, 660))
    with mock.patch.object(trip_log, 'TRIP_VERSION', TRIP_VERSION + 1):
      self.results[name(1)] = {'miles': 1.0, 'seconds': 60.0}
      self.scan(log)
      self.scan(log)
      self.assertEqual((len(self.read), log.store.records[name(1)]['seconds'], log.store.records[name(1)]['version']), (3, 660, TRIP_VERSION + 1))
    with mock.patch.object(trip_log, 'TRIP_VERSION', TRIP_VERSION + 2):
      self.recorded(1, logs=4)
      self.scan(log)
      self.assertEqual(len(self.read), 3)

  def test_a_report_is_added_to_older_drives_and_never_lost_again(self):
    short, long = report(hands=2), report(hands=5)
    self.recorded(1)
    with mock.patch.object(trip_log, 'TRIP_VERSION', TRIP_VERSION - 1):
      self.scan(self.log())
    log = self.log()
    self.results[name(1)] = {'miles': 5.0, 'seconds': 600.0, 'startTime': WALL, 'report': short}  # some of its logs can't be read any more
    self.scan(log)
    self.assertEqual((log.store.records[name(1)]['seconds'], json.loads(log.store.records[name(1)]['report'])), (1200, short))
    self.assertIsNone(log.report()['drive'])  # nothing says when it was
    for version, seconds, kept in ((1, 1500.0, long), (2, 900.0, long)):
      with mock.patch.object(trip_log, 'TRIP_VERSION', TRIP_VERSION + version):
        self.results[name(1)] = {'miles': 5.0, 'seconds': seconds, 'startTime': WALL, 'report': long if version == 1 else short}
        self.scan(log)
      self.assertEqual(json.loads(log.store.records[name(1)]['report']), kept)
      self.assertEqual(TripStore(log.store.path).records, log.store.records)
    self.assertEqual(log.report()['report']['hands'], 5)

  def test_a_look_of_the_same_length_fills_in_what_a_shorter_one_may_not(self):
    for seconds, gallons, cruise, truck in ((1199.0, .5, 300.0, {'oilLife': 75}), (900.0, None, None, None)):
      with self.subTest(seconds), tempfile.TemporaryDirectory() as folder:
        store = TripStore(Path(folder) / 'trip-log.jsonl')
        store.append({'routeId': name(1), 'miles': 10.0, 'seconds': 1200.0, 'startTime': WALL, 'version': TRIP_VERSION - 1, 'segments': 1})
        log = types.SimpleNamespace(store=store, lock=threading.Lock(), cached=None, kept=0)
        TripLog._keep(log, name(1), 1, {'miles': 9.0, 'seconds': seconds, 'gallons': .5, 'cruiseSeconds': 300.0, 'truck': {'oilLife': 75}})
        record = TripStore(store.path).records[name(1)]
        self.assertEqual((record['miles'], record['seconds'], record['gallons'], record['cruiseSeconds'], record['truck'] and json.loads(record['truck'])),
                         (10.0, 1200.0, gallons, cruise, truck))
        self.assertEqual((record, log.kept, record['version']), (store.records[name(1)], 1, TRIP_VERSION))

  def test_an_older_version_in_between_costs_no_facts_about_the_truck(self):
    self.recorded(1)
    self.results[name(1)] = {'miles': 5.0, 'seconds': 600.0, 'startTime': WALL, 'truck': {'oilLife': 75}}
    log = self.log()
    self.scan(log)
    for seconds, facts in ((630.0, {'oilLife': 75}), (1200.0, None)):  # twice as long: the facts would be those of the first half
      with log.store.path.open('ab') as target:  # the older version knows no facts
        target.write(json.dumps({'routeId': name(1), 'miles': 5.1, 'seconds': seconds, 'version': TRIP_VERSION - 1, 'segments': 1}).encode() + b'\n')
      record = TripStore(log.store.path).records[name(1)]
      self.assertEqual((record['seconds'], record['truck'] and json.loads(record['truck'])), (seconds, facts))

  def test_an_older_version_of_the_same_lines_costs_none_of_the_later_values(self):
    """After the way back the last drive is read once more at the next start, by a program that doesn't know them."""
    hills, warming = {'miles': 9.0, 'towMiles': 0.0, 'hills': []}, {'oil': [59, 640, 1], 'transmission': None}
    more = {'engine': {'seconds': 60.0}, 'atSpeed': [[4, 1, 30]], **{name: {'some': 1} for name in PARTS}}
    mine = {'routeId': name(1), 'miles': 29.0, 'seconds': 1740.0, 'version': TRIP_VERSION, 'segments': 29,
            'truck': {'oilLife': 75, 'hills': hills, 'warming': warming} | more}
    own = {'miles': 1.0}
    for changes, facts in (({'seconds': 1800.0, 'segments': 30}, {'oilLife': 74, 'hills': hills, 'warming': warming} | more),
                           ({'seconds': 1800.0, 'truck': {'oilLife': 74, 'warming': None}}, {'oilLife': 74, 'hills': hills, 'warming': warming} | more),
                           ({'seconds': 1800.0, 'truck': {'oilLife': 74, 'hills': own}}, {'oilLife': 74, 'hills': own, 'warming': warming} | more),
                           ({'seconds': 2400.0}, {'oilLife': 74}), ({'seconds': 900.0}, {'oilLife': 74}), ({'truck': None}, mine['truck'])):
      with self.subTest(changes), tempfile.TemporaryDirectory() as folder:
        store = TripStore(Path(folder) / 'trip-log.jsonl')
        store.append(mine)
        store.append(mine | {'truck': {'oilLife': 74}} | changes)
        again = TripStore(store.path).records[name(1)]
        self.assertEqual((json.loads(again['truck']), again), (facts, store.records[name(1)]))
        self.assertEqual(again['seconds'], changes.get('seconds', 1740.0))

  def test_drives_the_version_before_has_read_get_their_report(self):
    self.recorded(1)
    log = self.log()
    log.store.append(trip(name(1), version=2))  # the last one without reports
    self.scan(log)
    self.assertEqual(self.read, [name(1)])

  def test_a_drive_without_anything_or_with_an_error_is_not_read_over_and_over(self):
    self.recorded(1)
    self.recorded(2)
    self.recorded(3, logs=0)
    self.results = {name(1): None, name(2): {}}
    log = self.log()
    for _ in range(3):
      self.scan(log)
    self.assertEqual(self.read, [name(2), name(1)])
    self.assertEqual((log.snapshot()['pending'], log.snapshot()['drives']), (0, []))
    self.results = {}
    self.scan(self.log())
    self.assertEqual(self.read, [name(2), name(1)])

  def test_other_vehicles_are_neither_read_nor_shown(self):
    self.recorded(1)
    log = self.log()
    for self.vehicle, state in (('RAM_1500_5TH_GEN', 'other-vehicle'), (None, 'ready')):
      self.scan(log)
      self.assertEqual((self.read, log.snapshot()['state']), ([], state))

  def test_a_full_disk_loses_nothing_and_is_tried_again(self):
    self.recorded(1)
    log = self.log()
    with mock.patch.object(trip_log.os, 'fsync', side_effect=OSError('disk full')), self.assertRaises(OSError):
      self.scan(log)
    self.assertEqual(self.forgotten, [])  # what is known about the drive is still there
    self.scan(log)
    self.assertIn(name(1), TripStore(log.store.path).records)

  def test_the_worker_looks_rarely_and_stops(self):
    self.recorded(1)
    with mock.patch.object(trip_log, 'LOOK_INTERVAL_S', .01):
      log = self.log()
      log.start()
      for _ in range(500):
        if log.store.records:
          break
        threading.Event().wait(.01)
      threading.Event().wait(.1)
      self.assertIn(name(1), log.store.records)
      # While there is nothing to do no process waits in memory. The last one goes with Galaxy.
      self.assertGreater(self.closed, 0)
      with mock.patch.object(log, 'turn', return_value=.01):
        threading.Event().wait(.1)
        self.closed = 0
        log.close()
    self.assertEqual((log.worker.is_alive(), self.closed), (False, 1))
    self.assertGreaterEqual(trip_log.LOOK_INTERVAL_S, 5)

  def test_a_mistake_costs_one_look_and_nothing_else(self):
    log, enough, looks = self.log(), threading.Event(), iter((ZeroDivisionError, MemoryError, OSError))

    def turn():
      if (trouble := next(looks, None)) is not None:
        raise trouble
      enough.set()
      return .01
    with mock.patch.object(trip_log, 'LOOK_INTERVAL_S', .01), mock.patch.object(log, 'turn', turn):
      log.start()
      self.assertTrue(enough.wait(5))
      log.close()
    # Each time the reader was held: its last order may have been "parked", and the truck may have driven off since.
    self.assertEqual(self.asked, [('stop', None, ())] * 3)

  def test_a_reader_that_cannot_be_held_is_closed(self):
    log = self.log()
    with mock.patch.object(self, 'turn', side_effect=OSError):
      log._hold()
    self.assertEqual(self.closed, 1)

  def test_the_switch_is_off_until_somebody_turns_it_on(self):
    self.live, self.allowed = name(5), False
    log = self.log()
    log.turn()
    self.assertEqual((self.switch, self.asked[-1][0]), (False, 'stop'))
    (self.folder / READ_WHILE_DRIVING).touch()
    log.turn()
    self.assertEqual((self.switch, self.asked[-1][:2]), (True, ('slowly', name(5))))

  def test_a_drive_that_has_ended_is_looked_for_at_once(self):
    (self.folder / READ_WHILE_DRIVING).touch()
    self.live, self.allowed = name(5), False
    log = self.log()
    for _ in range(3):
      log.turn()
    looked, self.live, self.allowed = self.history.snapshot.call_count, None, True
    self.recorded(5)
    for _ in range(3):
      log.turn()
    self.assertEqual((self.history.snapshot.call_count, self.read), (looked + 1, [name(5)]))

  def test_the_drive_of_another_vehicle_is_not_followed(self):
    (self.folder / READ_WHILE_DRIVING).touch()
    self.live, self.allowed, self.vehicle = name(5), False, 'RAM_1500_5TH_GEN'
    log = self.log()
    for _ in range(3):
      log.turn()
    self.assertEqual({live for _, live, _ in self.asked}, {None})

  def test_the_drive_being_driven_is_kept_in_park_and_completed_later(self):
    (self.folder / READ_WHILE_DRIVING).touch()
    self.recorded(4)
    self.recorded(5, logs=2)
    self.live, self.allowed, self.begun = name(5), False, {name(5)}
    log = self.log()
    self.assertIsNone(log.newest())
    log.turn()
    self.assertEqual((self.asked[-1], self.read), (('slowly', name(5), (name(4),)), [name(4)]))  # not the one being driven
    versions = []
    for kind, miles in (('soon', 3.0), ('park', 3.1)):
      summary = trip(name(5), startTime=WALL, miles=miles, seconds=300.0, parked=kind == 'park', report=report())
      self.answers.append({'kind': kind, 'route': name(5), 'files': 1, 'summary': summary})
      log.turn()
      newest, shown = log.newest(), log.report('UTC', name(5))
      self.assertEqual((newest['drive'], newest['miles'], shown['drive']['parked'], shown['drive']['miles']), (name(5), miles, kind == 'park', miles))
      self.assertEqual(name(5) in TripStore(log.store.path).records, kind == 'park')  # before that only the phone asks for it
      versions.append(newest['made'])
    self.assertLess(*versions)
    made = log.newest()['made']
    log.live = name(6)
    self.assertIsNone(log.newest())  # another drive has begun
    log.live = name(5)
    with mock.patch.dict(log.now, report=None):
      self.assertIsNone(log.newest())  # nothing to show
    with mock.patch.dict(log.now, startTime=None):
      self.assertIsNone(log.newest())  # the comma doesn't know the time yet, so its page couldn't be asked for
    self.answers.append({'kind': 'soon', 'route': name(5), 'files': 1, 'summary': None})
    log.turn()
    self.assertEqual((log.newest()['made'], self.forgotten), (made, [name(4)]))
    # The next start: one more log is there.
    self.live, self.allowed = None, True
    self.results[name(5)] = trip(name(5), startTime=WALL, miles=3.4, seconds=320.0)
    again = self.log()
    self.scan(again)
    self.assertEqual((self.read, again.store.records[name(5)]['miles'], again.newest()), ([name(4), name(5)], 3.4, None))

  def test_a_drive_that_was_begun_is_finished_even_if_its_last_log_still_looks_busy(self):
    self.recorded(1, logs=3)
    log = self.log()
    log.store.append(trip(name(1), segments=3, seconds=170.0))
    self.scan(log)
    self.assertEqual(self.read, [])
    self.begun = {name(1)}
    self.scan(log)
    self.assertEqual((self.read, self.begun), ([name(1)], set()))

  def test_the_last_drives_of_the_truck_page(self):
    log, numbers = self.log(), {'distanceMeters': 16093.44, 'durationSeconds': 1500.0, 'steeringPercent': 19.6, 'cruisePercent': None, 'takeovers': 2}
    for number in range(1, 9):
      log.store.append(trip(name(number), startTime=WALL + number, counterStart=number, counterEnd=number, statistics=None if number == 8 else numbers))
    drives = log.last_drives([name(6)])['drives']
    self.assertEqual([drive['routeId'] for drive in drives], [name(number) for number in (7, 5, 4, 3, 2)])
    self.assertEqual(drives[0], {'routeId': name(7), 'startTime': WALL + 7} | numbers)
    for damaged in (7, {}, numbers | {'distanceMeters': None}, numbers | {'durationSeconds': 'long'}):
      self.assertIsNone(parse_record(json.dumps(trip(name(1), statistics=damaged)).encode())['statistics'])

  def test_unreadable_storage_never_stops_galaxy(self):
    (self.folder / 'trip-log.jsonl').mkdir()
    self.assertEqual(self.log().snapshot()['drives'], [])

  def test_a_damaged_line_with_a_huge_number_costs_only_that_value(self):
    path = self.folder / 'trip-log.jsonl'
    path.write_bytes(json.dumps(trip(name(1), startTime=WALL)).replace('"takeovers": ', '"takeovers": 1' + '0' * 400).encode() + b'\n')
    self.assertIsNone(TripStore(path).records[name(1)]['takeovers'])

  def test_a_new_drive_shows_at_once_and_a_bad_timezone_is_refused(self):
    log = self.log()
    self.assertEqual(log.snapshot('America/Boise')['drives'], [])
    self.recorded(1)
    self.results[name(1)] = trip(name(1), startTime=WALL - 3600)
    self.scan(log)
    self.assertEqual(len(log.snapshot('America/Boise')['drives']), 1)
    for timezone in ('', 'Nowhere/Land', '../../etc/passwd', 7, 'x' * 200):
      with self.assertRaises(ValueError):
        log.snapshot(timezone)


class HTTPTest(unittest.TestCase):
  def test_galaxy_starts_without_a_trip_log_that_fails(self):
    with tempfile.TemporaryDirectory() as folder:
      started = []
      statistics = types.SimpleNamespace(start=lambda: started.append('statistics'))
      trips = types.SimpleNamespace(start=mock.Mock(side_effect=ZeroDivisionError))
      server = make_server(port=0, owner=GalaxyAccessOwner(Path(folder)), trips=trips, drive_stats=statistics)
      try:
        server.start_drive_history()
      finally:
        server.server_close()
      self.assertEqual((started, trips.start.call_count), (['statistics'], 1))

  def test_signed_in_phones_get_the_log_and_nobody_else(self):
    with tempfile.TemporaryDirectory() as folder:
      history = types.SimpleNamespace(root=Path(folder), snapshot=lambda: {'routes': []})
      log = TripLog(lambda: FINGERPRINT, lambda: False, store=Path(folder) / 'trip-log.jsonl', history=history, clock=lambda: WALL)
      statistics = types.SimpleNamespace(snapshot=lambda: {'recentDrives': [{'routeId': name(3), 'ignored': True}, {'routeId': name(1), 'ignored': False}]})
      numbers = {'distanceMeters': 100.0, 'durationSeconds': 60.0, 'steeringPercent': 50.0, 'cruisePercent': None, 'takeovers': 1}
      log.store.append(trip(name(3), startTime=WALL - 9000, statistics=numbers))
      log.store.append(trip(name(1), startTime=WALL, report=report(), statistics=numbers))
      server = make_server(port=0, owner=GalaxyAccessOwner(Path(folder)), trips=log, drive_stats=statistics)
      thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
      thread.start()
      cookie = None
      def request(path, method='GET', **headers):
        nonlocal cookie
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=5)
        try:
          connection.request(method, path, headers=headers | ({'Cookie': cookie} if cookie else {}))
          response = connection.getresponse()
          if response.getheader('Set-Cookie'):
            cookie = response.getheader('Set-Cookie').split(';', 1)[0]
          return response.status, json.loads(response.read() or b'null')
        finally:
          connection.close()
      try:
        for path in ('/api/truck/trips', '/api/truck/trips/report', '/api/truck/drives'):
          self.assertEqual(request(path, Forwarded='for=203.0.113.8')[0], 503)
        self.assertEqual(request('/api/auth/session')[0], 200)
        status, body = request('/api/truck/trips?timezone=' + quote('America/Boise'))
        self.assertEqual((status, body['schemaVersion'], len(body['drives'])), (200, 1, 2))
        self.assertEqual(request('/api/truck/trips')[0], 200)
        for query in ('timezone=Nowhere', 'other=1', 'timezone=UTC&timezone=UTC'):
          self.assertEqual(request('/api/truck/trips?' + query)[0], 400, query)
        self.assertNotEqual(request('/api/truck/trips', 'POST')[0], 200)
        status, body = request('/api/truck/trips/report?timezone=' + quote('America/Boise'))
        self.assertEqual((status, body['schemaVersion'], body['state'], body['drive']['id'], body['report']['hands']), (200, 1, 'ready', name(1), 1))
        self.assertEqual(request(f'/api/truck/trips/report?drive={name(1)}&timezone=UTC')[1]['drive']['id'], name(1))
        for query, status in (('timezone=Nowhere', 400), ('other=1', 400), ('drive=a&drive=b', 400),
                              ('drive=' + name(2), 404), ('drive=../../etc/passwd', 404), ('drive=', 404)):
          self.assertEqual(request('/api/truck/trips/report?' + query)[0], status, query)
        self.assertEqual(request('/api/truck/trips?drive=' + name(1))[0], 400)
        self.assertNotEqual(request('/api/truck/trips/report', 'POST')[0], 200)
        status, body = request('/api/truck/drives')
        self.assertEqual((status, body['schemaVersion'], [drive['routeId'] for drive in body['drives']]), (200, 1, [name(1)]))  # without the ignored one
        self.assertNotEqual(request('/api/truck/drives', 'POST')[0], 200)
        with mock.patch.object(statistics, 'snapshot', side_effect=OSError):
          self.assertEqual(request('/api/truck/drives')[0], 503)
        with mock.patch.object(log, 'report', side_effect=OSError):
          self.assertEqual(request('/api/truck/trips/report')[0], 503)
        with mock.patch.object(log, 'snapshot', side_effect=OSError):
          self.assertEqual(request('/api/truck/trips')[0], 503)
      finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
      self.assertTrue(log.closed.is_set())


if __name__ == '__main__':
  unittest.main()
