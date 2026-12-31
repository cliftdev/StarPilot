"""Truck page: decoding with made-up frames, the bounded worker, actual IPC and authenticated HTTP."""

import http.client
import json
import os
import random
from pathlib import Path
import signal
import tempfile
import threading
import time
import unittest
from unittest import mock

from openpilot.cereal import messaging
from openpilot.common.prefix import OpenpilotPrefix
from openpilot.starpilot.galaxy import truck_live
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.server import make_server
from openpilot.starpilot.galaxy.truck_live import CAMERA_BUS, FINGERPRINT, SOURCES, TRUCK_BUS, VALUE_KEYS, CanReader, Pedals, TruckLive, decode, newest_frames

NAMES = ('ENGINE', 'SPEED', 'TRANSMISSION', 'GEAR', 'BOOST', 'TEMPERATURES', 'OUTSIDE', 'BATTERY', 'FUEL', 'RANGE', 'ECONOMY', 'TIRES', 'BODY',
         'CRUISE', 'CRUISE_SPEED')


def frames(**changes):
  """Neutral made-up values: 50 mph in 5th gear, locked, all doors closed."""
  result = {
    (TRUCK_BUS, truck_live.ENGINE): bytes((0x05, 0xdc, 0x0a, 0x20, 0, 0, 0, 0)),
    (TRUCK_BUS, truck_live.SPEED): bytes((0, 0, 0, 0, 0x28, 0x3c, 0, 0)),
    (TRUCK_BUS, truck_live.TRANSMISSION): bytes((4 << 2, 0x02, 0, 0, 0, 0, 0, 0)),
    (TRUCK_BUS, truck_live.GEAR): bytes((0, 0, 0x50, 0, 0, 0, 0, 0)),
    (TRUCK_BUS, truck_live.BOOST): bytes((0, 0, 0x80, 0, 0, 0, 69, 0)),
    (TRUCK_BUS, truck_live.TEMPERATURES): bytes((60, 130, 100, 0, 0, 0, 0, 0)),
    (TRUCK_BUS, truck_live.OUTSIDE): bytes((108, 60, 0, 0)),
    (TRUCK_BUS, truck_live.BATTERY): bytes((0, 0, 0, 0, 0, 0, 141, 0)),
    (TRUCK_BUS, truck_live.FUEL): bytes((0, 100, 0)) + (2_403_370).to_bytes(4, 'big') + b'\0',
    (TRUCK_BUS, truck_live.RANGE): bytes((0xf1, 0x42, 0, 0, 0, 0, 0, 0)),
    (TRUCK_BUS, truck_live.ECONOMY): bytes((0, 150, 0, 0, 0, 0, 0, 0)),
    (TRUCK_BUS, truck_live.TIRES): bytes((0, 0, 0, 63, 61, 72, 70, 0)),
    (TRUCK_BUS, truck_live.BODY): bytes(8),
    (CAMERA_BUS, truck_live.CRUISE): bytes((0, 0, 0x30, 0, 0, 0, 0, 0)),
    (CAMERA_BUS, truck_live.CRUISE_SPEED): bytes((0, 0, 55, 0, 0, 0, 0, 0)),
  }
  for name, data in changes.items():
    key = next(key for key in result if key[1] == getattr(truck_live, name))
    if data is None:
      del result[key]
    else:
      result[key] = bytes(data)
  return result


def can_event(items, stamp, bus_shift=0):
  event = messaging.new_message('can', len(items), valid=True)
  event.logMonoTime = stamp
  for slot, ((bus, address), data) in zip(event.can, items.items(), strict=True):
    slot.src, slot.address, slot.dat = bus + bus_shift, address, data
  return event


class DecodeTest(unittest.TestCase):
  def newest(self, events, unpacked=None):
    def parse(data):
      event = messaging.log_from_bytes(data)
      if unpacked is not None:
        unpacked.append(event.logMonoTime)
      return event
    return newest_frames([event.to_bytes() for event in events], parse)

  def test_every_value_in_us_units(self):
    self.assertEqual({(TRUCK_BUS if name[:6] != 'CRUISE' else CAMERA_BUS, getattr(truck_live, name)) for name in NAMES}, set(SOURCES))
    self.assertEqual(decode(frames()), {
      'speedMph': 50, 'gear': 'D5', 'engineRpm': 1500, 'torqueLbFt': 109, 'horsepower': 31, 'boostPsi': 10, 'coolantF': 194, 'intakeF': 68,
      'outsideF': 68, 'batteryVolts': 14.1, 'fuelGallons': 13.2, 'rangeMiles': 200, 'economyMpg': 15.0, 'tiresPsi': [63, 61, 72, 70],
      'towHaul': True, 'exhaustBrake': True, 'cruise': 'active', 'cruiseSetMph': 55, 'doorsOpen': [], 'locked': True, 'odometerMiles': 149338.5})

  def test_nothing_received_is_unknown_and_never_zero(self):
    self.assertEqual(decode({}), dict.fromkeys(VALUE_KEYS))
    for name in NAMES:
      if name != 'GEAR':  # Without it the gear is still known to be D.
        self.assertIn(None, decode(frames(**{name: None})).values(), name)

  def test_no_reading_bytes_never_become_a_number(self):
    good = decode(frames())
    for name in NAMES:
      values = decode(frames(**{name: b'\xff' * 8}))
      for key, value in values.items():
        if type(value) in (int, float):
          self.assertEqual(value, good[key], f'{name} {key}')
      self.assertIn(values['tiresPsi'], (good['tiresPsi'], None))

  def test_engine_braking_and_standing_engine(self):
    braking = decode(frames(ENGINE=(0x07, 0xd0, 0x03, 0x70, 0, 0, 0, 0)))
    self.assertEqual((braking['torqueLbFt'], braking['horsepower']), (-207, 0))
    off = decode(frames(ENGINE=(0, 0, 0x07, 0xd0, 0, 0, 0, 0)))
    self.assertEqual((off['engineRpm'], off['torqueLbFt'], off['horsepower']), (0, 0, 0))

  def test_gears(self):
    for raw, expected in ((0, 'P'), (1, 'R'), (2, 'N'), (3, None), (7, None)):
      self.assertEqual(decode(frames(TRANSMISSION=(raw << 2, 0, 0, 0, 0, 0, 0, 0)))['gear'], expected)
    self.assertEqual(decode(frames(GEAR=(0, 0, 0xf0, 0, 0, 0, 0, 0)))['gear'], 'D')
    self.assertEqual(decode(frames(GEAR=None))['gear'], 'D')

  def test_exhaust_brake_tow_haul_and_cruise_states(self):
    for raw, on in ((0x00, False), (0x80, True), (0xa0, True)):
      self.assertIs(decode(frames(BOOST=(0, 0, raw, 0, 0, 0, 0, 0)))['exhaustBrake'], on)
    self.assertIs(decode(frames(TRANSMISSION=(0, 0, 0, 0, 0, 0, 0, 0)))['towHaul'], False)
    for raw, expected in ((0x00, ('off', None)), (0x10, ('ready', None)), (0x30, ('active', 55))):
      values = decode(frames(CRUISE=(0, 0, raw, 0, 0, 0, 0, 0)))
      self.assertEqual((values['cruise'], values['cruiseSetMph']), expected)

  def test_automatic_locking_at_15_mph_shows_locked(self):
    # The truck locks itself at about 15 mph in Drive, and that is when the bit clears. Opening a front door in Park sets it again.
    unlocked, locked = (0x40, 0, 0, 0, 0, 0, 0, 0), (0, 0, 0, 0, 0, 0, 0, 0)
    slow, fast = (0, 0, 0, 0, 0x08, 0, 0, 0), (0, 0, 0, 0, 0x0c, 0x80, 0, 0)
    before, after = decode(frames(SPEED=slow, BODY=unlocked)), decode(frames(SPEED=fast, BODY=locked))
    self.assertEqual((before['speedMph'], before['locked']), (10, False))
    self.assertEqual((after['speedMph'], after['locked']), (16, True))
    parked = decode(frames(TRANSMISSION=(0, 0, 0, 0, 0, 0, 0, 0), BODY=(0x40, 0, 1 << 1, 0, 0, 0, 0, 0)))
    self.assertEqual((parked['gear'], parked['doorsOpen'], parked['locked']), ('P', ['driver'], False))

  def test_doors_are_named_by_position(self):
    for bit, door in ((1, 'driver'), (2, 'passenger'), (3, 'rearLeft'), (4, 'rearRight')):
      self.assertEqual(decode(frames(BODY=(0x40, 0, 1 << bit, 0, 0, 0, 0, 0)))['doorsOpen'], [door])

  def test_values_that_contradict_themselves_are_left_out(self):
    self.assertIsNone(decode(frames(OUTSIDE=(108, 90, 0, 0)))['outsideF'])
    self.assertIsNone(decode(frames(TIRES=(0, 0, 0, 63, 0, 72, 70, 0)))['tiresPsi'])

  def test_newest_frame_wins_and_other_buses_do_not_count(self):
    old, new = frames(TRANSMISSION=(0, 0, 0, 0, 0, 0, 0, 0)), frames()
    found = self.newest([can_event(old, 1), can_event(new, 2), can_event(old, 3, bus_shift=128)])
    self.assertEqual({key: data for key, (_, data) in found.items()}, new)
    self.assertEqual({stamp for stamp, _ in found.values()}, {2})
    short = {(TRUCK_BUS, truck_live.ENGINE): b'\x01\x02'}
    self.assertEqual(self.newest([can_event(short, 4)]), {})

  def test_last_of_two_equal_frames_in_one_message_wins(self):
    event = messaging.new_message('can', 2, valid=True)
    for slot, first in zip(event.can, (1, 2), strict=True):
      slot.src, slot.address, slot.dat = TRUCK_BUS, truck_live.ENGINE, bytes((first, 0, 0, 0, 0, 0, 0, 0))
    self.assertEqual(self.newest([event])[(TRUCK_BUS, truck_live.ENGINE)][1][0], 2)

  def test_finds_what_looking_at_every_frame_finds(self):
    def every_one(messages, sources):
      found = {}
      for message in messages:
        event = messaging.log_from_bytes(message)
        found |= {(frame.src, frame.address): (event.logMonoTime, frame.dat) for frame in event.can
                  if len(frame.dat) >= sources.get((frame.src, frame.address), 99)}
      return found

    chance = random.Random(5)
    for other_layout in (False, True):
      by_bytes = 0
      for _ in range(60):
        messages = []
        for stamp in range(1, 4):
          event = messaging.new_message('can', chance.choice((0, 1, 2, 40)), valid=True)
          event.logMonoTime = stamp
          for slot in event.can:
            slot.src, slot.address = chance.choice((0, 0, 2, 128)), chance.choice((*(key[1] for key in SOURCES), 0, 1, 0x7e8))
            slot.dat = chance.choice((bytes(8), chance.randbytes(8), truck_live._mark(truck_live.TIRES, 0), chance.randbytes(3)))
            if other_layout:
              slot.deprecated.busTime = 7
          messages.append(event.to_bytes())
          frames_ = messaging.log_from_bytes(messages[-1]).can
          by_bytes += truck_live._start(messages[-1], frames_) is not None
          self.assertTrue(not other_layout or truck_live._start(messages[-1], frames_) is None)
        self.assertEqual(newest_frames(messages, messaging.log_from_bytes), every_one(messages, SOURCES))
      self.assertEqual(by_bytes > 60, not other_layout)

  def test_only_messages_with_a_missing_address_are_unpacked(self):
    items = frames()
    slow = {key: items.pop(key) for key in list(items) if key[1] in (truck_live.TIRES, truck_live.FUEL)}
    unpacked = []
    events = [can_event(items, 0), can_event(slow, 1), *(can_event(items, stamp) for stamp in range(2, 50)),
              can_event({(TRUCK_BUS, 0x7e8): bytes(8)}, 50)]
    self.assertEqual({key: data for key, (_, data) in self.newest(events, unpacked).items()}, frames())
    self.assertEqual(unpacked, [49, 1])


class PedalsTest(unittest.TestCase):
  CAMERA, OPENPILOT = (bytes((first, 0, 0x30, 0, 0, 0, 3 << 4, 7)) for first in (1, 2))

  def seen(self, *pairs):
    pedals = Pedals()
    for number, (camera, sent) in enumerate(pairs):
      pedals.compare(number * 20_000_000, camera, sent, number * 20_000_000)
    return pedals, (len(pairs) - 1) * 20_000_000

  def test_who(self):
    for sent, who in ((self.CAMERA, 'cruise'), (self.OPENPILOT, 'openpilot'), (self.CAMERA[:6] + b'\x30\x99', 'cruise')):  # another checksum says nothing
      pedals, now = self.seen((self.CAMERA, sent))
      self.assertEqual([pedals.who(now, cruise) for cruise in ('active', 'ready', 'off', None)], [who, 'you', 'you', None])
      # Nothing new for half a second: nobody knows.
      self.assertEqual((pedals.who(now + 500_000_000, 'active'), pedals.who(now + 500_000_001, 'active')), (who, None))
    self.assertIsNone(Pedals().who(0, 'active'))

  def test_a_single_odd_frame_changes_nothing_and_a_real_change_shows_in_a_quarter_of_a_second(self):
    cruise, openpilot = (self.CAMERA, self.CAMERA), (self.CAMERA, self.OPENPILOT)
    for usual, other, who, then in ((cruise, openpilot, 'cruise', 'openpilot'), (openpilot, cruise, 'openpilot', 'cruise')):
      for pairs, answer in ((25 * [usual] + [other], who), (25 * [usual] + 10 * [other], who), (25 * [usual] + 14 * [other], then)):
        pedals, now = self.seen(*pairs)
        self.assertEqual(pedals.who(now, 'active'), answer)
        self.assertLessEqual(len(pedals.pairs), 26)

  def test_frames_that_do_not_belong_together_are_not_compared(self):
    other_counter = self.OPENPILOT[:6] + bytes((4 << 4, 0))
    for camera, sent in ((self.CAMERA, other_counter), (None, self.CAMERA), (self.CAMERA, None)):
      self.assertEqual(list(self.seen((camera, sent))[0].pairs), [])
    pedals = Pedals()
    for now in (10, 11):  # the same two frames once more
      pedals.compare(now, self.CAMERA, self.OPENPILOT, 9)
    self.assertEqual(list(pedals.pairs), [(10, True)])


class FakeReader:
  def __init__(self, data):
    self.data, self.samples, self.closed = data, 0, threading.Event()

  def sample(self):
    self.samples += 1
    if isinstance(self.data, Exception):
      raise self.data
    return self.data

  def forget(self):
    pass

  def close(self):
    self.closed.set()


def wait_for(source, state, seconds=2.0):
  deadline = time.monotonic() + seconds
  while (result := source.snapshot())['state'] != state and time.monotonic() < deadline:
    time.sleep(.005)
  return result


def sleeps(test, source, seconds=2.0):
  deadline = time.monotonic() + seconds
  while source.viewer.is_set() and time.monotonic() < deadline:
    time.sleep(.005)
  test.assertFalse(source.viewer.is_set())
  test.assertTrue(source.worker.is_alive())


@mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .01)
class WorkerTest(unittest.TestCase):
  def test_states(self):
    for data, state in ((frames(), 'current'), ({}, 'off'), (OSError('no bus'), 'unavailable')):
      with self.subTest(state=state):
        source = TruckLive(lambda: FINGERPRINT, lambda data=data: FakeReader(data))
        try:
          self.assertEqual(source.snapshot(), {'schemaVersion': 1, 'state': 'waiting', 'values': None})
          seen, deadline = None, time.monotonic() + 2
          while seen != state and time.monotonic() < deadline:
            result = source.snapshot()
            seen = result['state']
          self.assertEqual(seen, state)
          self.assertEqual(result['values'] is not None, state == 'current')
        finally:
          source.close()

  def test_the_tank_goes_by_its_last_minute_and_forgets_it_with_the_truck_off(self):
    reader = FakeReader(frames())
    source = TruckLive(lambda: FINGERPRINT, lambda: reader)
    self.addCleanup(source.close)
    self.assertIsNone(source.tank())
    level = wait_for(source, 'current')['values']['fuelGallons']
    self.assertEqual(source.tank(), level)
    reader.data = {}
    wait_for(source, 'off')
    self.assertEqual((source.tank(), len(source.gauge.readings)), (None, 0))

  def test_other_or_unknown_vehicles_never_open_the_bus(self):
    def broken():
      raise RuntimeError('no parameters')
    for vehicle, state in ((lambda: 'RAM_1500_5TH_GEN', 'other-vehicle'), (lambda: None, 'other-vehicle'), (broken, 'unavailable')):
      reader = mock.Mock()
      source = TruckLive(vehicle, reader)
      self.assertEqual(source.snapshot(), {'schemaVersion': 1, 'state': state, 'values': None})
      reader.assert_not_called()
      self.assertIsNone(source.worker)

  def test_no_reader_without_a_viewer_and_the_worker_sleeps_after_the_last_one(self):
    now, made = [100.0], []

    def reader():
      made.append(FakeReader(frames()))
      return made[-1]
    source = TruckLive(lambda: FINGERPRINT, reader, lambda: now[0])
    self.assertEqual((source.worker, made), (None, []))
    workers = set()
    for _ in range(3):  # the page is opened again and again: always the same worker and reader
      self.assertEqual(wait_for(source, 'current')['state'], 'current')
      workers.add(source.worker)
      now[0] += truck_live.CLIENT_IDLE_S
      sleeps(self, source)
      samples = made[0].samples
      time.sleep(.1)
      self.assertEqual(made[0].samples, samples)
      self.assertIsNone(source.values)
      self.assertEqual((source.tank(), len(source.gauge.readings)), (None, 0))  # he may fill up before the next look
    self.assertEqual((len(made), len(workers)), (1, 1))
    self.assertFalse(made[0].closed.is_set())
    source.close()
    self.assertTrue(made[0].closed.is_set())
    self.assertFalse(source.worker.is_alive())

  def test_a_reader_that_fails_is_left_alone_without_a_viewer(self):
    for broken in (mock.Mock(side_effect=OSError('no bus')), mock.Mock(return_value=mock.Mock(sample=mock.Mock(side_effect=OSError('no bus'))))):
      now = [100.0]
      source = TruckLive(lambda: FINGERPRINT, broken, lambda now=now: now[0])
      try:
        self.assertEqual(wait_for(source, 'unavailable')['state'], 'unavailable')
        now[0] += truck_live.CLIENT_IDLE_S
        sleeps(self, source)
        calls = len(broken.mock_calls)
        time.sleep(.1)
        self.assertEqual(len(broken.mock_calls), calls)
      finally:
        source.close()
      self.assertFalse(source.worker.is_alive())

  def test_a_reader_that_fails_is_named_and_recovers(self):
    reader = FakeReader(OSError('no bus'))
    source = TruckLive(lambda: FINGERPRINT, lambda: reader)
    try:
      self.assertEqual(wait_for(source, 'unavailable')['state'], 'unavailable')
      for _ in range(20):  # it is tried again behind the message, which stays
        time.sleep(.005)
        self.assertEqual(source.snapshot()['state'], 'unavailable')
      reader.data = frames()
      self.assertEqual(wait_for(source, 'current')['state'], 'current')
    finally:
      source.close()

  def test_a_stuck_reader_never_keeps_showing_old_values(self):
    now, blocked, release = [100.0], threading.Event(), threading.Event()

    class Stuck(FakeReader):
      def sample(self):
        if self.samples:
          blocked.set()
          release.wait(5)
        return super().sample()

    source = TruckLive(lambda: FINGERPRINT, lambda: Stuck(frames()), lambda: now[0])
    try:
      self.assertEqual(wait_for(source, 'current')['state'], 'current')
      self.assertTrue(blocked.wait(2))
      now[0] += truck_live.VALUE_MAX_AGE_S + .1
      self.assertEqual(source.snapshot(), {'schemaVersion': 1, 'state': 'waiting', 'values': None})
    finally:
      release.set()
      source.close()

  def test_closed(self):
    source = TruckLive(lambda: FINGERPRINT, lambda: FakeReader(frames()))
    source.close()
    with self.assertRaises(OSError):
      source.snapshot()


class IpcTest(unittest.TestCase):
  def setUp(self):
    prefix = OpenpilotPrefix()  # an own queue: tests running at the same time must not share one
    self.addCleanup(prefix.__exit__, None, None, None)
    prefix.__enter__()

  def test_reader_drops_frames_by_their_own_age(self):
    now = [100_000_000_000]
    reader, publisher = CanReader(lambda: now[0]), messaging.PubMaster(['can'])
    publisher.send('can', can_event(frames(), now[0] - 4_000_000_000))
    self.assertEqual(reader.sample(), {})
    publisher.send('can', can_event(frames(), now[0] - 1_000_000_000))
    self.assertEqual(reader.sample(), frames())
    now[0] += 2_000_000_000
    self.assertEqual(reader.sample(), frames())
    now[0] += 1_000_000_000
    self.assertEqual(reader.sample(), {})
    reader.close()

  @mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .01)
  def test_opening_the_page_again_takes_no_new_place_in_the_queue(self):
    """64 places, never given back: when they run out, the driving processes are thrown off the bus messages too."""
    publisher, now = messaging.PubMaster(['can']), [100.0]

    def readers():
      with Path(f'/dev/shm/msgq_{os.environ["OPENPILOT_PREFIX"]}/can').open('rb') as queue:
        places = int.from_bytes(queue.read(8), 'little')
        queue.seek(8 * (3 + 2 * 64))
        return [int.from_bytes(queue.read(8), 'little') & 0xffffffff for _ in range(places)]
    source = TruckLive(lambda: FINGERPRINT, clock=lambda: now[0])
    self.assertEqual(readers(), [])
    try:
      for _ in range(5):
        deadline = time.monotonic() + 3
        while source.snapshot()['state'] != 'current' and time.monotonic() < deadline:
          publisher.send('can', can_event(frames(), truck_live.boot_ns()))
          time.sleep(.005)
        self.assertEqual(source.snapshot()['values'], decode(frames()))
        now[0] += truck_live.CLIENT_IDLE_S
        sleeps(self, source)
      # The sender signals this thread with every message: it must be a living one, and must not wake for it.
      self.assertEqual(readers(), [source.worker.native_id])
      status = Path(f'/proc/self/task/{source.worker.native_id}/status').read_text()
      blocked = next(line for line in status.splitlines() if line.startswith('SigBlk'))
      self.assertTrue(int(blocked.split()[1], 16) & 1 << signal.SIGUSR2 - 1)
    finally:
      source.close()

  def test_ipc_through_authenticated_http(self):
    with tempfile.TemporaryDirectory() as directory, mock.patch.object(truck_live, 'SAMPLE_INTERVAL_S', .02):
      owner = GalaxyAccessOwner(Path(directory) / 'access')
      owner.configure('password123', lambda: True)
      source = TruckLive(lambda: FINGERPRINT)
      server = make_server(port=0, owner=owner, truck=source)
      thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
      thread.start()
      publisher = messaging.PubMaster(['can'])

      def request(path, method='GET', body=None, headers=None):
        # The password-backed path, as from another network.
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=2)
        try:
          connection.request(method, path, body=body, headers={'Forwarded': 'for=203.0.113.8', **(headers or {})})
          response = connection.getresponse()
          return response.status, json.loads(response.read()), dict(response.getheaders())
        finally:
          connection.close()

      try:
        self.assertEqual(request('/api/truck/live')[0], 401)
        self.assertIsNone(source.worker)
        origin = f'http://127.0.0.1:{server.server_port}'
        status, _, headers = request('/api/auth/login', 'POST', json.dumps({'password': 'password123'}), {'Content-Type': 'application/json', 'Origin': origin})
        self.assertEqual(status, 200)
        cookie = {'Cookie': headers['Set-Cookie'].split(';', 1)[0]}
        deadline, result = time.monotonic() + 3, {}
        while result.get('state') != 'current' and time.monotonic() < deadline:
          publisher.send('can', can_event(frames(), truck_live.boot_ns()))
          status, result, headers = request('/api/truck/live', headers=cookie)
          self.assertEqual((status, headers['Cache-Control']), (200, 'no-store'))
          time.sleep(.02)
        self.assertEqual(result, {'schemaVersion': 1, 'state': 'current', 'values': decode(frames())})
        # The page only ever reads.
        self.assertIn(request('/api/truck/live', 'POST', '{}', {'Content-Type': 'application/json', 'Origin': origin, **cookie})[0], (404, 405))
      finally:
        server.shutdown()
        thread.join(2)
        server.server_close()
      self.assertTrue(source.closed)


if __name__ == '__main__':
  unittest.main()
