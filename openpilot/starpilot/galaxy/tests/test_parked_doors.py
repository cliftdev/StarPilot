import json
from pathlib import Path
import random
import signal
import tempfile
import unittest
import unittest.mock

from openpilot.starpilot.galaxy import parked_doors
from openpilot.starpilot.galaxy.parked_doors import ALARM, KEPT, LOCK_AFTER_S, REMOTE, SWITCH, ParkedDoors, Parking, ParkingStore, key_off, parse_parking, shown
from openpilot.starpilot.galaxy.truck_live import BODY, FINGERPRINT


DRIVER, PASSENGER, TAILGATE = 0x02, 0x04, 0x40
IDLE_SWITCH = bytes.fromhex('00400300000c00ff')


def body(locked, doors=0):
  return bytes([0 if locked else 0x40, 0, doors, 0, 0, 0, 0, 0])


def remote(code=0):
  return bytes([code, 0, 0x80, 0, 0, 0])


class Truck:
  """A pretend truck: once a second the doors, twice the alarm, the rest when it happens."""

  def __init__(self, locked=False, doors=0):
    self.parking, self.at, self.locked, self.doors = Parking('boot-1'), 0.0, locked, doors
    self.asleep, self.ticks = False, 0

  def run(self, seconds, step=.5):
    until = self.at + seconds
    while self.at < until:
      self.at += step
      self.ticks += 1
      if not self.asleep:
        self.parking.hear(self.at, ALARM, bytes(4))
        if self.ticks % 2 == 0:
          self.parking.hear(self.at, SWITCH, IDLE_SWITCH)
          self.parking.hear(self.at, REMOTE, remote())
          self.parking.hear(self.at, BODY, body(self.locked, self.doors))
      self.parking.pass_time(self.at)
    return self

  def set(self, locked=None, doors=None):
    self.locked = self.locked if locked is None else locked
    self.doors = self.doors if doors is None else doors
    self.at += .01
    self.parking.hear(self.at, BODY, body(self.locked, self.doors))
    return self

  def out(self, seconds=5):
    """Opens the driver's door, gets out, closes it."""
    return self.set(doors=DRIVER).run(seconds).set(doors=0)

  def key(self, code):
    self.at += .01
    self.parking.hear(self.at, REMOTE, remote(code))
    self.parking.hear(self.at + .02, REMOTE, remote())
    return self

  @property
  def would(self):
    return [item['at'] for item in self.parking.would]

  def finish(self):
    self.parking.finish(self.at)
    return shown(parse_parking(json.dumps(self.parking.record(1.8e9)).encode()))

  def kinds(self):
    return [kind for _, kind, _ in self.parking.notes]


class RuleTests(unittest.TestCase):
  def test_forgotten(self):
    truck = Truck().run(10).out()
    closed = truck.at
    truck.run(LOCK_AFTER_S - 2)
    self.assertEqual(truck.would, [])
    self.assertAlmostEqual(truck.parking.locks_in(), 2, delta=1.1)
    truck.run(4 * 3600)
    self.assertEqual(len(truck.would), 1)  # once, not every five minutes
    self.assertAlmostEqual(truck.would[0], closed + LOCK_AFTER_S, delta=1)
    self.assertIsNone(truck.parking.locks_in())

  def test_never(self):
    for name, truck in {
      'locked with the key': Truck().run(10).out().key(0x21).set(locked=True),
      'a door stays open': Truck().run(10).set(doors=PASSENGER),
      'the tailgate stays open': Truck().run(10).out().set(doors=TAILGATE),
      'nobody got out': Truck().run(10),
      'locked all the time': Truck(locked=True).run(10).out(),
    }.items():
      with self.subTest(name):
        truck.run(3 * 3600)
        self.assertEqual(truck.would, [])

  def test_everything_that_moves_starts_the_five_minutes_again(self):
    for name, move in {
      'door': lambda truck: truck.out(), 'key': lambda truck: truck.key(0x23), 'unknown code': lambda truck: truck.key(0x99),
      'lock and unlock': lambda truck: truck.set(locked=True).run(2).set(locked=False),
      'switch': lambda truck: truck.parking.hear(truck.at, SWITCH, bytes.fromhex('00400300000d00ff')),
      'alarm': lambda truck: truck.parking.hear(truck.at, ALARM, b'\x01\0\0\0'),
    }.items():
      with self.subTest(name):
        truck = Truck().run(10).out().run(LOCK_AFTER_S - 20)
        move(truck)
        moved = truck.at
        truck.run(LOCK_AFTER_S - 5)
        self.assertEqual(truck.would, [])
        truck.run(10)
        self.assertEqual(len(truck.would), 1)
        self.assertGreaterEqual(truck.would[0], moved + LOCK_AFTER_S - .6)

  def test_working_on_the_truck(self):
    truck = Truck().run(10)
    for _ in range(20):
      truck.out(30).run(200)  # in and out every few minutes
    self.assertEqual(truck.would, [])
    truck.run(LOCK_AFTER_S)
    self.assertEqual(len(truck.would), 1)
    truck.run(60).out().run(LOCK_AFTER_S + 5)  # and somebody was still there
    self.assertEqual(len(truck.would), 2)
    first, second = truck.finish()['would']
    self.assertEqual((first['after'], second['after']), ('open', 'key'))
    self.assertAlmostEqual(first['minutes'], 4.3, delta=.2)

  def test_the_owner_comes_back_to_drive_off(self):
    """To drive off somebody always unlocks and opens a door. The page must tell the night, not that minute."""
    def back(truck):
      return truck.key(0x23).set(locked=False).run(3).out().run(20).finish()
    night = 8 * 3600
    locked = back(Truck().run(10).out().run(4).key(0x21).set(locked=True).run(night))
    self.assertEqual((locked['leftUnlocked'], locked['rest']['locked'], locked['would']), (False, True, []))
    self.assertAlmostEqual(locked['rest']['seconds'], night, delta=2)
    forgotten = back(Truck().run(10).out().run(night))
    self.assertEqual((forgotten['leftUnlocked'], forgotten['would'][0]['after']), (True, 'remote'))  # the key comes before the door
    self.assertAlmostEqual(forgotten['rest']['seconds'], night, delta=5)
    self.assertAlmostEqual(forgotten['would'][0]['minutes'], (night - LOCK_AFTER_S) / 60, delta=1)
    short = back(Truck().run(10).out().run(200))
    self.assertEqual((short['leftUnlocked'], short['rest'], short['used']), (False, None, True))
    inside = Truck().run(20 * 60).finish()  # 20 minutes in the truck with the key off
    self.assertEqual((inside['leftUnlocked'], inside['rest'], inside['used']), (False, None, False))
    door = Truck().run(10).set(doors=DRIVER).run(3600).set(doors=0).run(10).finish()
    self.assertEqual((door['leftUnlocked'], door['rest']['open']), (False, ['driver']))

  def test_the_longest_rest_counts(self):
    for minutes, locked in ((45, True), (900, False)):
      truck = Truck().run(10).out().run(minutes * 60).key(0x21).set(locked=True).run(8 * 3600).set(locked=False).out().run(400)
      self.assertEqual(truck.finish()['rest']['locked'], locked)

  def test_somebody_inside_is_never_a_good_lock(self):
    talks = Truck().run(10).out().run(240).key(0x21).set(locked=True).key(0x23).set(locked=False).out().run(12 * 60).finish()
    self.assertEqual((talks['inside'], talks['leftUnlocked'], talks['rest']['locked']), (True, False, False))
    remote = Truck().run(10).out().run(9 * 3600).finish()  # a night, then a remote start
    self.assertEqual((remote['inside'], remote['leftUnlocked']), (False, True))
    waits = Truck().run(10).out().run(3600).out().run(8 * 60).finish()  # comes back, sits in it for 8 minutes, drives off
    self.assertEqual([item['after'] for item in waits['would']], ['open', 'key'])
    self.assertAlmostEqual(waits['would'][1]['minutes'], 3, delta=.2)

  def test_a_sleeping_truck_keeps_its_doors(self):
    truck = Truck().run(10).out().run(60)
    truck.asleep = True
    truck.run(2 * 3600)
    self.assertEqual(truck.kinds(), ['open', 'close', 'asleep'])
    self.assertEqual([item['bus'] for item in truck.parking.would], ['asleep'])
    self.assertLess(truck.would[0], 400)
    truck.asleep = False
    truck.run(2 * 3600)  # it wakes up by itself: nothing moved, so it doesn't count again
    self.assertEqual((truck.kinds()[-1], len(truck.would)), ('awake', 1))

  def test_waking_up_before_the_five_minutes_starts_them_again(self):
    truck = Truck().run(10).out().run(20)
    truck.asleep = True
    truck.run(200)
    truck.asleep = False
    woke = truck.at
    truck.run(LOCK_AFTER_S - 5)
    self.assertEqual(truck.would, [])
    truck.run(10)
    self.assertGreaterEqual(truck.would[0], woke + LOCK_AFTER_S - .6)

  def test_quiet_doors_on_a_talking_bus(self):
    truck = Truck().run(10).out().run(30)
    for _ in range(2 * int(LOCK_AFTER_S)):
      truck.at += .5
      truck.parking.talk(truck.at)
      truck.parking.pass_time(truck.at)
    self.assertEqual((truck.kinds()[-1], [item['bus'] for item in truck.parking.would]), ('quiet', ['quiet']))

  def test_a_key_or_a_handle_is_somebody_there(self):
    handle = Truck().run(10).out().run(400).key(0x43).run(60).out().finish()
    self.assertEqual(handle['would'][0]['after'], 'remote')
    locked = Truck().run(10).out().run(400).key(0x21).set(locked=True).run(60).finish()
    self.assertEqual((locked['would'][0]['after'], locked['would'][0]['by']), ('lock', 'key'))

  def test_hours_count_also_when_no_door_was_opened(self):
    self.assertTrue(Truck().run(7 * 3600).finish()['leftUnlocked'])  # after a remote start, or the comma itself was started again
    self.assertTrue(Truck(locked=True).run(7 * 3600).finish()['rest']['locked'])
    self.assertIsNone(Truck().run(50 * 60).finish()['rest'])

  def test_what_the_comma_missed_is_unknown(self):
    truck = Truck().run(10).out().run(60)
    truck.parking.deaf(truck.at + 10)
    self.assertIsNone(truck.parking.locks_in())
    self.assertIsNone(truck.parking.locked)
    self.assertEqual(truck.kinds()[-1], 'gap')
    after = Truck().run(10).out().run(400)
    after.parking.deaf(after.at + 10)
    self.assertEqual(after.run(20).out().finish()['would'][0]['after'], 'gap')  # what came later doesn't tell what came first
    truck.at += 3600
    truck.run(LOCK_AFTER_S - 5)
    self.assertEqual(truck.would, [])
    truck.run(10)
    self.assertEqual(len(truck.would), 1)

  def test_who_locked(self):
    for code, by in ((0x21, 'key'), (0x81, 'app'), (0x43, 'handle'), (0x77, 'remote')):
      self.assertEqual(Truck().run(10).out().run(5).key(code).set(locked=True).parking.notes[-1][1:], ['lock', by])
    truck = Truck().run(10)
    truck.parking.hear(truck.at, SWITCH, bytes.fromhex('00400300000e00ff'))
    self.assertEqual(truck.set(locked=True).parking.notes[-1][1:], ['lock', 'switch'])
    self.assertEqual(Truck().run(10).key(0x21).run(5).set(locked=True).parking.notes[-1][1:], ['lock', 'itself'])  # long after the key

  def test_against_a_second_way_to_work_it_out(self):
    """Random hours. The rule again, from the finished list alone: unlocked, closed, a door was opened, and nothing for five minutes
    before. Only a door or a lock allows a second moment."""
    chance = random.Random(7)
    seen = 0
    for _ in range(800):
      truck, moves = Truck(locked=chance.random() < .3).run(5), []
      moves.append((1.0, True))
      opened = False
      states = [(0.0, truck.locked, 0)]
      for _ in range(chance.randrange(2, 9)):
        what = chance.choice(('open', 'close', 'lock', 'unlock', 'key'))
        before = truck.locked, truck.doors
        if what == 'key':
          truck.key(chance.choice((0x21, 0x23)))
        else:
          truck.set(locked={'lock': True, 'unlock': False}.get(what), doors={'open': chance.choice((DRIVER, PASSENGER)), 'close': 0}.get(what))
        if what == 'key' or before != (truck.locked, truck.doors):
          moves.append((truck.at, what != 'key'))
        states.append((truck.at, truck.locked, truck.doors))
        truck.run(chance.choice((3, 50, 290, 310, 900)))
      expected, done = [], False
      for index, (moved, door) in enumerate(moves):
        done = done and not door
        until = moves[index + 1][0] if index + 1 < len(moves) else truck.at
        locked, doors = next((locked, doors) for at, locked, doors in reversed(states) if at <= moved)
        opened = any(doors for at, _, doors in states if at <= moved)
        if not locked and not doors and opened and not done and until - moved > LOCK_AFTER_S + 1:
          expected.append(moved + LOCK_AFTER_S)
          done = True
      self.assertEqual(len(truck.would), len(expected), (moves, states, truck.parking.would))
      for got, wanted in zip(truck.would, expected, strict=True):
        self.assertAlmostEqual(got, wanted, delta=1.1)
      seen += len(expected)
    self.assertGreater(seen, 50)

  def test_only_a_door_or_a_lock_allows_a_second_moment(self):
    truck = Truck().run(10).out().run(400)
    for move in (lambda: truck.key(0x99), lambda: truck.parking.hear(truck.at, ALARM, b'\x01\0\0\0'),
                 lambda: truck.parking.hear(truck.at, SWITCH, bytes.fromhex('00400300000d00ff'))):
      move()
      truck.run(400)
      self.assertEqual(len(truck.would), 1)
    truck.set(locked=True).set(locked=False).run(400)
    self.assertEqual(len(truck.would), 2)

  def test_a_truck_that_wakes_up_for_days_keeps_its_doors(self):
    truck = Truck().run(10).out().run(20)
    for _ in range(300):
      truck.asleep = True
      truck.run(30)
      truck.asleep = False
      truck.run(5)
    truck.run(LOCK_AFTER_S).out().run(5)
    parking = truck.finish()
    self.assertEqual(truck.kinds()[-2:], ['open', 'close'])
    self.assertEqual([item['after'] for item in parking['would']], ['open'])
    self.assertGreater(parking['more'], 400)

  def test_a_long_list_ends(self):
    truck = Truck().run(2)
    for _ in range(400):
      truck.out(1)
    self.assertEqual(len(truck.parking.notes), parked_doors.MAX_NOTES)
    truck.run(400).out()
    self.assertEqual(truck.parking.would[0]['after'], 'open')  # known also when the list is full
    self.assertGreater(truck.parking.more, 400)
    self.assertIsNotNone(parse_parking(json.dumps(truck.parking.record(1.0)).encode()))


class Ears:
  """Stands in for the `can` queue."""

  def __init__(self, world):
    self.world, self.closed = world, False
    world.ears.append(self)

  def listen(self):
    result, self.world.queue = self.world.queue, []
    stream = self.world.now if self.world.stream else None
    return stream, max((stamp for stamp, _, _ in result), default=None), result

  def close(self):
    self.closed = True


class World:
  def __init__(self, folder, store='parked.jsonl'):
    self.now, self.off, self.vehicle, self.stream, self.queue, self.ears, self.wall = 1_000_000_000_000, False, FINGERPRINT, True, [], [], 1.8e9
    self.locked, self.doors, self.silent = False, 0, False
    self.watch = ParkedDoors(lambda: self.vehicle, lambda: self.off, Path(folder) / store, ears=lambda: Ears(self), clock_ns=lambda: self.now,
                             wall=lambda: None if self.wall is None else self.wall + self.now / 1e9, boot=lambda: 'boot')

  def say(self, address, data):
    self.queue.append((self.now, address, data))

  def run(self, seconds):
    until = self.now + int(seconds * 1e9)
    while self.now < until:
      wait = self.watch.turn()
      self.now += int(wait * 1e9)
      if not self.silent:
        self.say(BODY, body(self.locked, self.doors))
    return self

  def out(self):
    self.doors = DRIVER
    self.run(5)
    self.doors = 0
    return self.run(1)

  def lines(self):
    path = self.watch.store.path
    return [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []


class WatchTests(unittest.TestCase):
  def setUp(self):
    self.folder = self.enterContext(tempfile.TemporaryDirectory())
    self.world = World(self.folder)

  def test_a_night(self):
    world = self.world.run(10)
    self.assertEqual((world.ears, world.watch.snapshot()['state'], world.lines()), ([], 'on', []))  # no reader while driving
    world.off = True
    world.run(5).out()
    now = world.watch.snapshot()['now']
    self.assertEqual((now['locked'], now['open'], now['would']), (False, [], False))
    self.assertTrue(290 <= now['wouldLockIn'] <= 300)
    world.run(8 * 3600)
    now = world.watch.snapshot()['now']
    self.assertEqual((now['wouldLockIn'], now['would']), (None, True))
    world.off = False
    world.run(10)
    snapshot = world.watch.snapshot()
    self.assertEqual((snapshot['state'], snapshot['now'], len(snapshot['parkings'])), ('on', None, 1))
    [night] = snapshot['parkings']
    self.assertEqual((night['end'], night['leftUnlocked'], len(night['would']), night['would'][0]['after']), ('key', True, 1, 'key'))
    self.assertAlmostEqual(night['start'], 1.8e9 + 1010, delta=5)
    self.assertLess(len(world.lines()), 14)  # what moved, the moment, once an hour and the end

  def test_many_drives_take_one_reader(self):
    world = self.world
    for _ in range(KEPT + 5):
      world.off = True
      world.run(60).out().run(30)
      world.off = False
      world.run(100)
    self.assertEqual(len(world.ears), 1)
    parkings = world.watch.snapshot()['parkings']
    self.assertEqual((len(parkings), len({parking['id'] for parking in parkings})), (KEPT, KEPT))
    self.assertEqual([parking['start'] for parking in parkings], sorted((parking['start'] for parking in parkings), reverse=True))

  def test_what_piled_up_during_the_drive_is_dropped(self):
    world = self.world
    world.off = True
    world.run(20)
    world.off = False
    world.run(5)
    world.doors = DRIVER
    world.run(100)  # a door opened while driving
    world.doors, world.off = 0, True
    world.run(10)
    self.assertEqual(world.watch.parking.notes, [])

  def test_on_a_desk_nothing_is_written(self):
    world = self.world
    world.silent, world.off = True, True
    world.run(3 * 3600)
    world.off = False
    world.run(10)
    self.assertEqual((world.lines(), world.watch.snapshot()['parkings']), ([], []))

  def test_openpilots_start_is_no_parking(self):
    world = self.world
    world.off = True
    world.watch.turn()
    world.off = False
    world.watch.turn()
    self.assertIsNone(world.watch.parking)
    world.off = True
    world.run(20)  # the key off for a moment
    world.off = False
    world.run(20)
    self.assertEqual(world.lines(), [])

  def test_one_wrong_look_changes_nothing(self):
    world = self.world
    world.off = True
    world.run(10).out().run(60)
    parking = world.watch.parking
    for look in (False, None, None, None):
      world.off = look
      world.watch.turn()
    world.vehicle, world.off = None, True  # a failed look at the vehicle
    world.run(120)
    self.assertIs(world.watch.parking, parking)
    self.assertEqual(world.watch.snapshot()['state'], 'watching')

  def test_galaxy_starts_again_while_parked(self):
    world = self.world
    world.off = True
    world.run(10).out().run(120)
    again = World(self.folder)
    again.now, again.off = world.now + 20_000_000_000, True
    again.run(LOCK_AFTER_S - 10)
    now = again.watch.snapshot()
    self.assertEqual((now['now']['used'], now['now']['would'], now['parkings']), (True, False, []))
    again.run(3600)
    again.off = False
    again.run(10)
    [parking] = again.watch.snapshot()['parkings']
    self.assertEqual(([kind for _, kind, _ in parking['notes']], len(parking['would']), parking['leftUnlocked']), (['open', 'close', 'gap'], 1, True))
    self.assertAlmostEqual(parking['start'], 1.8e9 + 1000, delta=5)

  def test_a_drive_in_between_is_another_parking(self):
    world = self.world
    world.off = True
    world.run(10).out().run(120)
    again = World(self.folder)
    again.now = world.now + 20_000_000_000
    again.run(60)  # Galaxy starts with the key on
    again.off = True
    again.run(60)
    self.assertEqual(len(again.watch.snapshot()['parkings']), 1)
    self.assertFalse(again.watch.snapshot()['now']['used'])

  def test_a_finished_parking_is_not_taken_up_again(self):
    world = self.world
    world.off = True
    world.run(10).out().run(120)
    world.off = False
    world.run(20)
    again = World(self.folder)
    again.now, again.off = world.now + 20_000_000_000, True
    again.run(60)
    self.assertEqual((len(again.watch.snapshot()['parkings']), again.watch.snapshot()['now']['used']), (1, False))

  def test_after_a_start_of_the_comma_it_is_another_one(self):
    world = self.world
    world.off = True
    world.run(10).out().run(120)
    again = World(self.folder)
    again.watch.boot, again.off = lambda: 'later', True
    again.run(60)
    self.assertEqual((len(again.watch.snapshot()['parkings']), again.watch.snapshot()['now']['whole']), (1, False))

  def test_another_vehicle(self):
    for vehicle in (None, 'RAM_1500_5TH_GEN'):
      world = World(self.folder)
      world.vehicle, world.off = vehicle, True
      world.run(600)
      self.assertEqual((world.ears, world.watch.snapshot()['state']), ([], 'waiting' if vehicle is None else 'other-vehicle'))

  def test_power_lost_and_a_new_start(self):
    world = self.world
    world.off = True
    world.run(10).out().run(2 * 3600 + 60)
    again = World(self.folder)  # nothing was closed or finished
    [parking] = again.watch.snapshot()['parkings']
    self.assertEqual((parking['end'], parking['leftUnlocked'], parking['would'][0]['after']), (None, True, None))
    self.assertGreater(parking['seconds'], 3600)

  def test_pandad_stops(self):
    world = self.world
    world.off = True
    world.run(10).out()
    world.stream, world.silent = False, True
    world.run(10)
    self.assertIsNone(world.watch.snapshot()['now'])
    world.run(3600)
    self.assertEqual(world.watch.parking.would, [])

  def test_nobody_says_whether_the_key_is_off(self):
    world = self.world
    world.off = True
    world.run(10).out()
    world.off = None
    world.run(2 * 3600)  # the truck goes on talking, maybe because somebody drives it
    self.assertEqual((world.watch.parking.would, world.watch.snapshot()['now']), ([], None))
    self.assertEqual([kind for _, kind, _ in world.watch.parking.notes], ['open', 'close', 'gap'])
    world.off = True
    world.run(LOCK_AFTER_S + 10)
    self.assertEqual(len(world.watch.parking.would), 1)

  def test_no_time_of_day_yet(self):
    world = self.world
    world.wall, world.off = None, True
    world.run(10).out().run(30)
    self.assertIsNone(world.lines()[-1]['start'])
    world.wall = 1.8e9
    world.doors = DRIVER
    world.run(30)
    self.assertAlmostEqual(world.lines()[-1]['start'], 1.8e9 + 1000, delta=5)

  def test_a_full_disk_ends_nothing(self):
    world = self.world
    world.off = True
    with unittest.mock.patch.object(world.watch.store, 'append', side_effect=OSError):
      world.run(10)
      world.doors = DRIVER
      for _ in range(60):
        try:
          world.watch.turn()
        except OSError:
          pass
        world.now += 500_000_000
        world.say(BODY, body(False, DRIVER))
    world.run(20)
    self.assertEqual(world.lines()[-1]['notes'][-1][1:], ['open', 'driver'])

  def test_a_full_disk_when_the_key_comes_on_costs_one_parking(self):
    world = self.world
    world.off = True
    world.run(10).out().run(20)
    world.off = False
    with unittest.mock.patch.object(world.watch.store, 'append', side_effect=OSError) as append:
      for _ in range(20):
        try:
          world.watch.turn()
        except OSError:
          pass
      self.assertLessEqual(append.call_count, 2)
    self.assertIsNone(world.watch.parking)
    world.off = True
    world.run(60)
    self.assertFalse(world.watch.parking.used)  # not the one before

  def test_the_queue_cannot_be_opened_at_first(self):
    world = self.world
    world.off, ears = True, world.watch.ears
    world.watch.ears = unittest.mock.Mock(side_effect=OSError)
    for _ in range(5):
      try:
        world.watch.turn()
      except OSError:
        pass
    world.watch.ears = ears
    world.run(10).out()
    self.assertTrue(world.watch.snapshot()['now']['used'])

  def test_the_thread(self):
    world = self.world
    world.off = True
    with unittest.mock.patch.multiple(parked_doors, LOOK_S=.01, DRIVING_LOOK_S=.01):
      world.watch.start()
      for _ in range(200):
        world.now += 10_000_000
        world.say(BODY, body(False, 0))
        if world.watch.snapshot()['now']:
          break
        world.watch.closed.wait(.01)
      status = Path(f'/proc/self/task/{world.watch.worker.native_id}/status').read_text()
      blocked = int(next(line for line in status.splitlines() if line.startswith('SigBlk')).split()[1], 16)
      self.assertTrue(blocked >> signal.SIGUSR2 - 1 & 1)  # the sender's signal with every message doesn't wake it
      with unittest.mock.patch.object(world.watch, 'turn', side_effect=ZeroDivisionError):  # it goes on after any mistake
        world.watch.closed.wait(.1)
        self.assertEqual(world.watch.snapshot()['state'], 'unavailable')
      world.watch.closed.wait(.1)
      self.assertEqual(world.watch.snapshot()['state'], 'watching')
    self.assertTrue(world.watch.snapshot()['now'])
    world.watch.close()
    self.assertFalse(world.watch.worker.is_alive())
    self.assertTrue(world.ears[0].closed)


class EarsTests(unittest.TestCase):
  def test_every_message_in_order(self):
    from openpilot.cereal import messaging
    raw = []
    for tick in range(100):
      frames = [(0x100, bytes(8), 0), (BODY, body(False, DRIVER if tick < 50 else 0), 2)]  # a copy on another bus doesn't count
      if tick in (10, 11, 90):
        frames += [(REMOTE, remote(0x21 if tick == 10 else 0), 0), (BODY, body(tick == 11), 0)]
      if tick in (93, 94):
        del frames[0]
      message = messaging.new_message('can', 0 if tick >= 95 else len(frames))
      message.logMonoTime = 1_000 + tick
      for place, (address, data, bus) in enumerate(frames if tick < 95 else ()):
        message.can[place].address, message.can[place].dat, message.can[place].src = address, data, bus
      raw.append(message.to_bytes())
    ears = parked_doors.CanEars.__new__(parked_doors.CanEars)
    ears.messaging = unittest.mock.Mock(drain_sock_raw=lambda sock: raw, log_from_bytes=messaging.log_from_bytes)
    ears.sock = None
    newest, talked, heard = ears.listen()
    self.assertEqual((newest, talked), (1_099, 1_092))  # an empty message, or only the camera: the stream goes on, the truck is silent
    self.assertEqual([(stamp, address, data[0]) for stamp, address, data in heard],
                     [(1_010, REMOTE, 0x21), (1_010, BODY, 0x40), (1_011, REMOTE, 0), (1_011, BODY, 0), (1_090, REMOTE, 0), (1_090, BODY, 0x40)])
    raw.clear()
    self.assertEqual(ears.listen(), (None, None, []))


class StoreTests(unittest.TestCase):
  def test_damaged_lines(self):
    good = Truck().run(10).out().run(400).parking.record(1.8e9)
    self.assertEqual(parse_parking(json.dumps(good).encode()), good)
    would, rest = good['would'][0], good['rest']
    for key, wrong in (('id', 5), ('id', ''), ('version', 2), ('seconds', -1), ('seconds', float('nan')), ('start', 'x'),
                       ('start', int('9' * 400)), ('began', 1.5), ('used', 1), ('whole', None),
                       ('done', None), ('rest', {}),
                       ('rest', rest | {'open': [[]]}), ('rest', rest | {'open': ['roof']}), ('rest', rest | {'locked': 0}),
                       ('notes', [[1, 'open']]), ('notes', [[1, 'explode', '']]), ('notes', [[1, 'open', 'x' * 21]]),
                       ('notes', [[1, [], '']]), ('notes', [[1, 'gap', '']] * 401),
                       ('would', [would | {'bus': 'no'}]), ('would', [would | {'after': 'open'}]),
                       ('would', [would | {'x': 1}]), ('would', None), ('end', 'x'), ('more', 1.5)):
      self.assertIsNone(parse_parking(json.dumps(good | {key: wrong}).encode()), (key, wrong))
    for line in (b'{"id":', b'', b'null', b'[]', b'{}', b'{"version":1}'):
      self.assertIsNone(parse_parking(line))

  def test_the_file_stays_small(self):
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    store, truck = ParkingStore(folder / 'parked.jsonl'), Truck().run(2)
    for _ in range(150):
      truck.out(1)
    with unittest.mock.patch('os.fsync'):
      for number in range(300):
        store.append(truck.parking.record(1.8e9 + number) | {'id': f'boot-{number}'})
        if number % 10 == 9:
          store.trim()
        self.assertLess(store.path.stat().st_size, 1_000_000)
    again = ParkingStore(store.path)
    self.assertLess(store.path.stat().st_size, parked_doors.TRIM_BYTES)
    self.assertEqual((again.newest()[0]['id'], again.newest()), ('boot-299', store.newest()))
    numbers = [int(record['id'][5:]) for record in again.newest()]
    self.assertEqual(numbers, list(range(299, 299 - len(numbers), -1)))
    self.assertGreater(len(numbers), 20)
    self.assertEqual(sorted(path.name for path in folder.iterdir()), ['parked.jsonl'])


class KeyTests(unittest.TestCase):
  def test_only_the_ignition_counts(self):
    import types
    def messages(line=False, can=False, kind='tres', alive=True, age=.1, pandas=1):
      panda = types.SimpleNamespace(ignitionLine=line, ignitionCan=can, pandaType=kind)

      class Snapshot(dict):
        seen = valid = {'pandaStates': True}
      snapshot = Snapshot(pandaStates=[panda] * pandas)
      snapshot.alive, snapshot.logMonoTime = {'pandaStates': alive}, {'pandaStates': int(100e9 - age * 1e9)}
      return types.SimpleNamespace(snapshot=lambda: snapshot)

    def look(source):
      return key_off(source, lambda: 100_000_000_000)
    self.assertIs(look(messages()), True)
    self.assertIs(look(messages(line=True)), False)
    self.assertIs(look(messages(can=True)), False)
    for nobody in (None, types.SimpleNamespace(snapshot=lambda: None), messages(alive=False),
                   messages(age=2), messages(age=-1), messages(pandas=0), messages(kind='unknown')):
      self.assertIsNone(look(nobody))

  def test_with_the_real_snapshot(self):
    from openpilot.cereal import messaging
    from openpilot.common.prefix import OpenpilotPrefix
    from openpilot.starpilot.galaxy.evidence import EvidenceSource
    with OpenpilotPrefix():
      publisher, source = messaging.PubMaster(['pandaStates', 'deviceState']), EvidenceSource()
      source.start()
      try:
        for ignition in (False, True, False):
          for _ in range(100):
            message = messaging.new_message('pandaStates', 1)
            message.pandaStates[0].pandaType, message.pandaStates[0].ignitionLine = 'tres', ignition
            message.valid = True
            publisher.send('pandaStates', message)
            publisher.send('deviceState', messaging.new_message('deviceState', valid=True))  # the snapshot waits for one
            if key_off(source) is (not ignition):
              break
            parked_doors.time.sleep(.05)
          self.assertIs(key_off(source), not ignition)
      finally:
        source.close()


class QueueTests(unittest.TestCase):
  def test_the_real_queue_over_many_drives(self):
    """64 places in the `can` queue, never given back: a comma that is never switched off must not use them up."""
    import os
    from openpilot.cereal import messaging
    from openpilot.common.prefix import OpenpilotPrefix
    with OpenpilotPrefix(), tempfile.TemporaryDirectory() as folder:
      publisher, state = messaging.PubMaster(['can']), {'off': False, 'now': 1_000_000_000_000}
      watch = ParkedDoors(lambda: FINGERPRINT, lambda: state['off'], Path(folder) / 'parked.jsonl', clock_ns=lambda: state['now'],
                          wall=lambda: 1.8e9, boot=lambda: 'boot')

      def drive_on(seconds, doors=0):
        for _ in range(seconds * 2):
          message = messaging.new_message('can', 1)
          message.logMonoTime = state['now']
          message.can[0].address, message.can[0].dat, message.can[0].src = BODY, body(False, doors), 0
          publisher.send('can', message)
          watch.turn()
          state['now'] += 500_000_000
      for _ in range(12):
        state['off'] = True
        drive_on(5)
        drive_on(3, DRIVER)
        drive_on(4)
        self.assertEqual([kind for _, kind, _ in watch.parking.notes], ['open', 'close'])
        state['off'] = False
        drive_on(5)
      with Path(f'/dev/shm/msgq_{os.environ["OPENPILOT_PREFIX"]}/can').open('rb') as queue:
        self.assertEqual(int.from_bytes(queue.read(8), 'little'), 1)
      self.assertEqual(len(watch.snapshot()['parkings']), 12)
      watch.close()


class HTTPTest(unittest.TestCase):
  def test_galaxy_starts_without_it(self):
    import types
    from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
    from openpilot.starpilot.galaxy.server import make_server
    folder, started = Path(self.enterContext(tempfile.TemporaryDirectory())), []
    good = types.SimpleNamespace(start=lambda: started.append(1), close=lambda: None)
    broken = types.SimpleNamespace(start=unittest.mock.Mock(side_effect=ZeroDivisionError))
    server = make_server(port=0, owner=GalaxyAccessOwner(folder), trips=good, drive_stats=good, parked_doors=broken)
    try:
      server.start_drive_history()
    finally:
      server.server_close()
    self.assertEqual((started, broken.start.call_count), ([1, 1], 1))

  def test_without_the_ignition_nothing_begins(self):
    import types
    from openpilot.common.prefix import OpenpilotPrefix
    from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
    from openpilot.starpilot.galaxy.server import make_server
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    other = types.SimpleNamespace(start=lambda: None, close=lambda: None)
    with OpenpilotPrefix(), unittest.mock.patch('openpilot.starpilot.storage.galaxy_storage_root', return_value=folder):
      server = make_server(port=0, owner=GalaxyAccessOwner(folder / 'access'), parked=lambda: True, trips=other, drive_stats=other)
      try:
        server.start_drive_history()
        self.assertIsNone(server.parked_doors_source.off())
        self.assertEqual(server.parked_doors_source.store.path, folder / 'parked-doors.jsonl')
      finally:
        server.server_close()

  def test_only_for_a_signed_in_phone_and_only_to_look(self):
    import http.client
    import threading
    import types
    from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
    from openpilot.starpilot.galaxy.server import make_server
    folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
    watch = ParkedDoors(lambda: FINGERPRINT, lambda: True, folder / 'parked.jsonl')
    watch.store.append(Truck().run(10).out().run(400).parking.record(1.8e9))
    stats = types.SimpleNamespace(snapshot=lambda timezone='UTC': {}, close=lambda: None, permitted=lambda: False)
    server = make_server(port=0, owner=GalaxyAccessOwner(folder / 'access'), parked=lambda: True, drive_stats=stats, parked_doors=watch)
    thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)
    thread.start()

    def request(path, method='GET', headers=None):
      connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=10)
      connection.request(method, path, headers=headers or {})
      answer = connection.getresponse()
      raw, cookie = answer.read(), answer.getheader('Set-Cookie')
      connection.close()
      return answer.status, raw, cookie
    try:
      self.assertEqual(request('/api/truck/parked', headers={'Forwarded': 'for=203.0.113.8'})[0], 503)
      self.assertEqual(request('/api/truck/parked')[0], 401)
      cookie = request('/api/auth/session')[2]
      cookie = {'Cookie': cookie.split(';')[0]}
      status, raw, _ = request('/api/truck/parked', headers=cookie)
      answer = json.loads(raw)
      self.assertEqual((status, answer['state'], len(answer['parkings']), len(answer['parkings'][0]['would'])), (200, 'waiting', 1, 1))
      self.assertNotEqual(request('/api/truck/parked', 'POST', cookie)[0], 200)
    finally:
      server.shutdown()
      thread.join(5)
      server.server_close()
    self.assertTrue(watch.closed.is_set())


class SourceTests(unittest.TestCase):
  def test_it_has_no_way_to_send(self):
    text = Path(parked_doors.__file__).read_text()
    for word in ('sendcan', 'pub_sock', 'PubMaster', 'new_message', 'Panda(', 'put(', 'put_bool'):
      self.assertNotIn(word, text)


if __name__ == '__main__':
  unittest.main()
