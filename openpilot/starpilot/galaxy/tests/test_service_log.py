"""The service log: what was done when and at how many miles, the truck's own oil resets, and that nothing is there twice or lost."""

import base64
from datetime import UTC, date, datetime, timedelta
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import tempfile
import threading
import types
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

from openpilot.common.swaglog import cloudlog
from openpilot.starpilot.galaxy import service_log as module
from openpilot.starpilot.galaxy.access import GalaxyAccessOwner
from openpilot.starpilot.galaxy.remote import RemotePairing
from openpilot.starpilot.galaxy.server import make_remote_server, make_server
from openpilot.starpilot.galaxy.service_log import (JOBS, MAX_ENTRIES, ServiceLog, oil_resets, valid_cost, valid_day, valid_interval, valid_miles, valid_name,
                                                      valid_note, valid_time)
from openpilot.starpilot.galaxy.tests.test_trip_log import name
from openpilot.starpilot.galaxy.tests.test_truck_pages import FIRST, day, line, ready
from openpilot.starpilot.galaxy.trip_log import TripLog
from openpilot.starpilot.galaxy.trip_summary import COUNTER_ZERO
from openpilot.starpilot.galaxy.truck_live import FINGERPRINT
from openpilot.starpilot.galaxy.truck_pages import TruckPages

SECRET = 'Zanzibar Kebab 9'  # words that can't be anywhere by chance
OIL, TIRES = {'job': 'oil', 'name': 'Engine oil and filter'}, {'job': 'tires', 'name': 'Tires rotated'}


def on(number):
  return (FIRST + timedelta(days=number)).isoformat()


def odometer(number, miles=0.0):
  """What the truck shows so many miles into drive number: ten miles a day."""
  return (number * 100 + COUNTER_ZERO) / 10 + miles


def counted(number, reset=-300, life=None, hours=None, **own):
  """A drive with the truck's oil count, which started over at the start of drive reset. 150 miles are one percent, 30 miles are an hour."""
  miles = odometer(number, 10) - odometer(reset)
  return line(number, changes={'oilMiles': round(miles), 'oilLife': round(100 - miles / 150) if life is None else life,
                               'oilHours': round(miles / 30) if hours is None else hours}, **own)


def shown(log, entry):
  """What a form on the phone starts from: the entry as it is now."""
  record = log.store.records.get(f'entry {entry}')
  return record and {'name': None if record['job'] else record['name']} | {key: record[key] for key in ('day', 'odometer', 'note', 'cost')}


class WordsTest(unittest.TestCase):
  def test_names_and_notes(self):
    for given, kept in (('Brake pads', 'Brake pads'), ('  Brake \n pads\t', 'Brake pads'), ('Bäckerei', 'Bäckerei'),
                        ('🔧', '🔧'), ('a\u202eb\x00', 'ab'), ('x' * 40, 'x' * 40)):
      self.assertEqual((valid_name(given), valid_note(given)), (kept, kept))
    self.assertEqual((valid_note(''), valid_note(' \n '), valid_note('\u0301'), valid_note('y' * 160)), ('', '', '\u0301', 'y' * 160))
    for wrong in ('', '  ', '\u202e', '\u0301', 'x' * 41, 'x' * 9999, None, 7, ['x']):
      with self.assertRaisesRegex(ValueError, 'Use 1 to 40 characters', msg=repr(wrong)):
        valid_name(wrong)
    for wrong in ('y' * 161, None, 7, ['x']):
      with self.assertRaisesRegex(ValueError, 'Use up to 160 characters', msg=repr(wrong)):
        valid_note(wrong)

  def test_days(self):
    self.assertEqual((valid_day('2026-12-31'), valid_day('2018-01-01'), valid_day('2026-12-31', date(2026, 12, 31))),
                     ('2026-12-31', '2018-01-01', '2026-12-31'))
    for wrong in ('1970-01-01', '2017-12-31', '2100-01-01', '2026-02-30', '20261231', '2026-W01-1',
                  '2026-12-31T00:00', '', None, 20261231, ['2026-12-31']):
      with self.assertRaisesRegex(ValueError, "can't be right", msg=repr(wrong)):
        valid_day(wrong)
    with self.assertRaisesRegex(ValueError, "hasn't come"):
      valid_day('2027-01-01', date(2026, 12, 31))

  def test_the_moment_of_a_tap(self):
    """Any time zone, and no time of another day: the phone would be as wrong as the comma can be."""
    noon = datetime(2026, 12, 31, 12, tzinfo=UTC).timestamp()
    for hours in (-26, -12, 0, 12, 24):
      self.assertEqual(valid_time(noon + hours * 3600, '2026-12-31'), noon + hours * 3600)
    for wrong in (noon - 26.1 * 3600, noon + 24.1 * 3600, 0, -1, None, True, '5', float('nan'), 1e300, [noon]):
      with self.assertRaisesRegex(ValueError, "can't be right", msg=repr(wrong)):
        valid_time(wrong, '2026-12-31')

  def test_miles_and_costs(self):
    self.assertEqual((valid_miles(None, 5), valid_miles(0), valid_miles(149338.44, 149338.4), valid_miles(149339, 149338.4)), (None, 0, 149338.4, 149339))
    self.assertEqual((valid_cost(None), valid_cost(0), valid_cost(128.499), valid_cost(100_000)), (None, 0, 128.5, 100_000))
    for wrong in (-1, 1_000_001, float('nan'), float('inf'), True, '5', [5]):
      with self.assertRaises(ValueError, msg=repr(wrong)):
        valid_miles(wrong)
      with self.assertRaises(ValueError, msg=repr(wrong)):
        valid_cost(wrong)
    with self.assertRaisesRegex(ValueError, 'only has 149,338 miles'):
      valid_miles(149_340, 149338.4)

  def test_intervals(self):
    for miles, months in ((5000, None), (None, 12), (100, 1), (300_000, 240), (None, None)):
      self.assertEqual(valid_interval(miles, months), {'miles': miles, 'months': months})
    for wrong in (0, 99, 300_001, -5000, 5000.0, 5000.5, True, '5000', [5000], float('nan'), float('inf')):
      with self.assertRaisesRegex(ValueError, '^Use 100 to 300,000 miles$', msg=repr(wrong)):
        valid_interval(wrong, 12)
    for wrong in (0, 241, -1, 6.0, True, '6', [6]):
      with self.assertRaisesRegex(ValueError, '^Use 1 to 240 months$', msg=repr(wrong)):
        valid_interval(5000, wrong)


class StoreTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.path = Path(folder.name) / 'service-log.jsonl'
    self.own = ServiceLog(self.path)

  def lines(self):
    return self.path.read_bytes().splitlines() if self.path.exists() else []

  def edit(self, entry, *values, before=None):
    return self.own.edit(entry, *values, shown(self.own, entry) if before is None else before)

  def test_a_still_copy_for_a_long_look(self):
    self.own.done(OIL, on(0), 149338.4, day(0))
    still = self.own.still()
    self.own.done(OIL, on(3), 149500.0, day(3))
    self.own.remove(1)
    self.assertEqual([[entry['day'] for entry in log.entries()] for log in (still, self.own)], [[on(0)], [on(3)]])

  def test_done_today_is_there_once(self):
    first = self.own.done(OIL, on(0), 149338.4, day(0))
    kept = self.path.read_bytes()
    self.assertEqual([self.own.done(OIL, on(0), miles, day(0) + 9) for miles in (149338.4, 149340.0, None)], [first] * 3)
    self.assertEqual(self.path.read_bytes(), kept)
    self.assertEqual([self.own.done(TIRES, on(0), None, day(0)), self.own.done(OIL, on(1), None, day(1))], [2, 3])
    own = self.own.work(None, 'Brake pads')
    self.assertEqual([self.own.done(own, on(0), 5.0, 0), self.own.done(self.own.work(None, 'BRAKE  pads'), on(0), 5.0, 0)], [4, 4])
    self.assertEqual([record['time'] for record in self.own.entries()], [None, day(0), day(1), None])  # with the miles nobody needs the time
    self.assertEqual(ServiceLog(self.path).entries(), self.own.entries())

  def test_earlier_work_sent_twice(self):
    add = lambda **changes: self.own.add(**{'work': OIL, 'day': on(-50), 'odometer': 120000, 'note': 'Shop', 'cost': 99.5} | changes)  # noqa: E731
    self.assertEqual((add(), add(), len(self.lines())), (1, 1, 1))
    for other in ({'note': 'Self'}, {'cost': None}, {'odometer': None}):
      with self.assertRaisesRegex(ValueError, 'already there for that day'):
        add(**other)
    self.assertEqual((add(day=on(-49)), add(work=TIRES), len(self.lines())), (2, 3, 3))

  def test_the_names_of_jobs(self):
    self.assertEqual(self.own.work('oil', None), OIL)
    self.assertEqual(self.own.work(None, ' engine OIL and filter '), OIL)  # typed in, it is the same work
    self.assertEqual(self.own.work(None, 'Oil'), {'job': None, 'name': 'Oil'})
    for job, words in (('oil', 'x'), ('oil', 'Engine oil and filter'), ('nothing', None), (7, None), (['oil'], None), (None, None), (None, '')):
      with self.assertRaises(ValueError, msg=(job, words)):
        self.own.work(job, words)

  def test_changing_removing_and_bringing_back(self):
    entry = self.own.done(OIL, on(0), None, day(0))
    self.edit(entry, None, on(0), None, 'Filter, too', 40.0)
    kept = self.own.entries()[0]
    self.assertEqual((kept['note'], kept['cost'], kept['time'], kept['name']), ('Filter, too', 40.0, day(0), 'Engine oil and filter'))
    self.edit(entry, None, on(0), None, 'Filter, too', 40.0)
    self.assertEqual(len(self.lines()), 2)  # nothing new, nothing written
    self.edit(entry, None, on(-3), None, '', None)
    self.assertEqual(self.own.entries()[0]['time'], None)  # the tap says nothing about another day
    self.edit(entry, None, on(0), 149000, '', None)
    self.own.remove(entry)
    count = len(self.lines())
    self.assertEqual((self.own.remove(entry), self.own.entries(), len(self.lines())), (entry, [], count))
    with self.assertRaisesRegex(ValueError, 'was removed'):
      self.edit(entry, None, on(0), None, '', None)
    self.assertEqual((self.own.restore(entry), self.own.restore(entry), len(self.lines()), self.own.entries()[0]['odometer']),
                     (entry, entry, count + 1, 149000))
    self.own.remove(entry)
    again = self.own.done(OIL, on(0), None, day(0))
    self.assertEqual(again, entry + 1)  # a number is never used again
    with self.assertRaisesRegex(ValueError, 'already there'):
      self.own.restore(entry)
    other = self.own.done(OIL, on(5), None, day(5))
    with self.assertRaisesRegex(ValueError, 'already there'):
      self.edit(other, None, on(0), None, '', None)
    for wrong in (0, -1, 99, True, '1', None, 1.0, [1]):
      for change in (self.own.remove, self.own.restore, lambda entry: self.edit(entry, None, on(0), None, '', None)):
        with self.assertRaisesRegex(ValueError, "isn't in the service log", msg=wrong):
          change(wrong)

  def test_two_phones_with_the_same_entry_open(self):
    entry = self.own.done(self.own.work(None, 'Brake pads'), on(0), 5.0, 0)
    first = shown(self.own, entry)
    self.edit(entry, 'Brake pads', on(0), 5.0, 'EBC part 1234', None, before=first)
    kept = self.path.read_bytes()
    for content in (('Brake pads', on(0), 5.0, '', 190), ('Rear pads', on(0), 5.0, '', None), ('Brake pads', on(1), 5.0, '', None),
                    ('Brake pads', on(0), None, 'x', None)):
      with self.assertRaisesRegex(ValueError, '^This entry has changed since you opened it$', msg=content):
        self.edit(entry, *content, before=first)
    self.assertEqual(self.path.read_bytes(), kept)
    # The same once more, because the answer to the first one was lost: it is there, so it is all right.
    self.assertEqual(self.edit(entry, 'Brake pads', on(0), 5.0, 'EBC part 1234', None, before=first), entry)
    self.assertEqual(self.path.read_bytes(), kept)
    # With the newer entry on the page it goes through.
    self.edit(entry, 'Brake pads', on(0), 5.0, 'EBC part 1234', 190)
    self.assertEqual([(record['note'], record['cost']) for record in self.own.entries()], [('EBC part 1234', 190)])
    # Each of the five counts, and nothing strange gets by.
    now = shown(self.own, entry)
    for before in (None, 7, [], {}, 'x', *(now | {key: 'x'} for key in now), *({one: now[one] for one in now if one != key} for key in now),
                   now | {'extra': 1}, now | {'odometer': float('nan')}):
      with self.assertRaisesRegex(ValueError, 'has changed', msg=before):
        self.own.edit(entry, 'Brake pads', on(0), 5.0, 'new', 190, before)

  def test_a_name_of_ones_own_can_be_corrected(self):
    entry = self.own.done(self.own.work(None, 'Brak pads'), on(0), 5.0, 0)
    self.edit(entry, 'Brake pads', on(0), 5.0, '', None)
    self.assertEqual([(record['job'], record['name']) for record in self.own.entries()], [(None, 'Brake pads')])
    self.edit(entry, 'coolant', on(0), 5.0, '', None)
    self.assertEqual([(record['job'], record['name']) for record in self.own.entries()], [('coolant', 'Coolant')])
    with self.assertRaises(ValueError):
      self.edit(entry, 'Something', on(0), 5.0, '', None)

  def test_an_interval_of_ones_own(self):
    own = lambda job=OIL: tuple(self.own.interval(job).values())  # noqa: E731
    every = lambda miles, months, job=OIL: self.own.set_interval(job, valid_interval(miles, months))  # noqa: E731
    cabin = self.own.work('cabin-filter', None)
    self.assertEqual((own(), own(self.own.work('fuel-filters', None)), own(TIRES), own(cabin)), ((5000, None), (10_000, None), (None, None), (None, None)))
    every(5000, None)
    every(None, None, TIRES)
    self.assertEqual(self.lines(), [])  # it is so already
    for miles, months, count in ((7500, 6, 1), (7500, 6, 1), (None, 6, 2), (None, None, 3), (None, None, 3), (5000, None, 4)):
      every(miles, months)
      self.assertEqual((own(), len(self.lines()), ServiceLog(self.path).interval(OIL)), ((miles, months), count, {'miles': miles, 'months': months}))
    every(None, None)
    self.assertEqual(ServiceLog(self.path).interval(OIL), {'miles': None, 'months': None})  # removed stays removed
    self.assertEqual((self.own.entries(), self.own.done(OIL, on(0), None, 0), own(TIRES)), ([], 1, (None, None)))  # an interval isn't an entry

  def test_an_interval_for_work_of_ones_own(self):
    pads, own = self.own.work(None, 'Brak pads'), lambda name: tuple(self.own.interval(self.own.work(None, name)).values())
    with self.assertRaisesRegex(ValueError, "isn't in the service log"):
      self.own.set_interval(pads, valid_interval(30_000, None))
    first, second = self.own.done(pads, on(0), 5.0, 0), self.own.done(pads, on(1), 5.0, 0)
    self.own.set_interval(self.own.work(None, 'BRAK pads'), valid_interval(30_000, None))
    self.assertEqual((own('Brak pads'), own('Batteries')), ((30_000, None), (None, None)))
    # With a new name it goes along with the last of them.
    self.edit(first, 'Brake pads', on(0), 5.0, '', None)
    self.assertEqual((own('Brak pads'), own('Brake pads')), ((30_000, None), (None, None)))
    self.edit(second, 'Brake pads', on(1), 5.0, '', None)
    self.assertEqual((own('Brak pads'), own('Brake pads')), ((None, None), (30_000, None)))
    self.edit(second, 'Brake pads', on(1), 5.0, 'Rear', None)
    self.edit(second, 'brake PADS', on(1), 5.0, 'Rear', None)
    self.assertEqual(own('Brake pads'), (30_000, None))
    # But not over the one the other work has.
    third = self.own.done(self.own.work(None, 'Pads'), on(2), 5.0, 0)
    self.own.set_interval(self.own.work(None, 'Pads'), valid_interval(None, 24))
    self.edit(third, 'Brake pads', on(2), 5.0, '', None)
    self.assertEqual((own('Brake pads'), ServiceLog(self.path).entries()), ((30_000, None), self.own.entries()))
    fourth = self.own.done(self.own.work(None, 'Oil'), on(3), 5.0, 0)
    self.own.set_interval(self.own.work(None, 'Oil'), valid_interval(9000, None))
    self.edit(fourth, 'Engine oil and filter', on(3), 5.0, '', None)
    self.assertEqual(self.own.interval(OIL), {'miles': 5000, 'months': None})
    # Removed and brought back, it still has it.
    fifth = self.own.done(self.own.work(None, 'Batteries'), on(4), 5.0, 0)
    self.own.set_interval(self.own.work(None, 'Batteries'), valid_interval(None, 48))
    self.own.remove(fifth)
    with self.assertRaisesRegex(ValueError, "isn't in the service log"):
      self.own.set_interval(self.own.work(None, 'Batteries'), valid_interval(None, 60))
    self.own.restore(fifth)
    self.assertEqual(own('Batteries'), (None, 48))

  def test_a_version_without_intervals_or_the_cabin_filter(self):
    """It leaves lines out whose kind isn't an entry, and writes a job it doesn't know as work with that name. Here that is the job again."""
    self.own.set_interval(OIL, valid_interval(7500, None))
    entry = self.own.done(self.own.work('cabin-filter', None), on(0), 5.0, 0)
    lines = [json.loads(line) for line in self.lines()]
    self.assertEqual([(line['kind'], line['key'], line['name'], line['version']) for line in lines],
                     [('interval', 'interval oil', 'Engine oil and filter', 1), ('entry', 'entry 1', 'Cabin air filter', 1)])
    with self.path.open('ab') as stream:
      stream.write(json.dumps(lines[1] | {'job': None, 'note': 'Charcoal'}).encode() + b'\n')
    again = ServiceLog(self.path)
    self.assertEqual([(record['entry'], record['job'], record['note']) for record in again.entries()], [(entry, 'cabin-filter', 'Charcoal')])
    self.assertEqual(again.interval(OIL), {'miles': 7500, 'months': None})

  def test_damaged_intervals(self):
    good = {'key': 'x', 'kind': 'interval', 'job': 'oil', 'name': 'x', 'miles': 7500, 'months': None}
    wrong = [good | change for change in ({'miles': 0}, {'miles': '5'}, {'miles': 1e4}, {'months': 999}, {'months': [1]}, {'job': None, 'name': ''},
                                          {'job': ['oil'], 'name': 7}, {'kind': 'interval 2'}, {'kind': None}, {'job': 'warp-coils', 'name': 'Warp coils'})]
    self.path.write_bytes(b'\n'.join(json.dumps(item).encode() for item in (good, *wrong)))
    found = ServiceLog(self.path)
    self.assertEqual((found.interval(OIL), found.entries()), ({'miles': 7500, 'months': None}, []))
    self.assertEqual(sorted(found.store.records), ['interval oil', 'interval own warp coils'])
    self.assertEqual(found.done(OIL, on(0), None, 0), 1)

  def test_there_is_an_end_to_them(self):
    for number in range(MAX_ENTRIES):
      record = {'key': f'entry {number + 1}', 'kind': 'entry', 'entry': number + 1, **OIL, 'day': (date(2018, 1, 1) + timedelta(days=number)).isoformat(),
                'odometer': None, 'time': None, 'note': '', 'cost': None, 'gone': False}
      self.own.store.records[record['key']] = record
    for more in (lambda: self.own.done(OIL, on(0), None, 0), lambda: self.own.add(OIL, on(0), None, '', None)):
      with self.assertRaisesRegex(ValueError, f'room for {MAX_ENTRIES}'):
        more()
    self.own.remove(1)
    self.own.done(OIL, on(0), None, 0)
    with self.assertRaisesRegex(ValueError, f'room for {MAX_ENTRIES}'):
      self.own.restore(1)

  def test_the_power_can_go_at_any_byte(self):
    self.own.done(OIL, on(0), 149338.4, 0)
    whole = self.path.read_bytes()
    self.own.add(TIRES, on(0), None, 'Crossed', 20.0)
    after = self.path.read_bytes()
    for cut in random.Random(3).sample(range(len(whole), len(after) - 1), 40):
      self.path.write_bytes(after[:cut])
      found = ServiceLog(self.path)
      self.assertEqual(len(found.entries()), 1, cut)
      self.assertEqual((found.done(TIRES, on(0), 5.0, 0), len(ServiceLog(self.path).entries())), (2, 2))

  def test_damaged_lines_and_ones_of_a_later_version(self):
    good = {'key': 'entry 1', 'kind': 'entry', 'entry': 1, 'job': 'oil', 'name': 'x', 'day': on(0),
            'odometer': 5.0, 'time': None, 'note': '', 'cost': None, 'gone': False}
    later = good | {'entry': 2, 'job': 'warp-coils', 'name': 'Warp coils', 'version': 9, 'photo': 'x'}
    wrong = [good | {'entry': 3} | change for change in ({'entry': 'a'}, {'entry': True}, {'kind': 'job'}, {'day': '2026-13-01'}, {'day': None}, {'cost': -1},
                                                         {'cost': 'x'}, {'odometer': 1e9}, {'note': 7}, {'note': 'x' * 999}, {'job': None, 'name': ''},
                                                         {'job': ['oil'], 'name': None})]
    self.path.write_bytes(b'\n'.join([b'', b'{', b'[]', b'\xff\x00', b'{"kind":"entry"}', *(json.dumps(item).encode() for item in (*wrong, good, later))]))
    entries = ServiceLog(self.path).entries()
    self.assertEqual([(entry['entry'], entry['job'], entry['name']) for entry in entries], [(1, 'oil', 'Engine oil and filter'), (2, None, 'Warp coils')])

  def test_a_folder_that_cannot_be_read_or_written(self):
    with mock.patch.object(Path, 'open', side_effect=PermissionError):
      self.assertEqual(ServiceLog(self.path).entries(), [])
    blocked = self.path.parent / 'file'
    blocked.write_text('')
    own = ServiceLog(blocked / 'service-log.jsonl')
    with self.assertRaises(OSError):
      own.done(OIL, on(0), None, 0)
    self.assertEqual(own.entries(), [])  # nothing on the page that isn't in the file


class OilTest(unittest.TestCase):
  def resets(self, *drives):
    return [(round(reset['at']), reset['from'] and reset['from'].isoformat(), reset['until'].isoformat()) for reset in oil_resets(ready(*drives))]

  def test_the_one_before_the_first_drive_and_one_that_is_seen(self):
    first = round(odometer(-300)), None, on(0)
    self.assertEqual(self.resets(*[counted(number) for number in range(30)]), [first])
    drives = [*[counted(number) for number in range(30)], *[counted(number, reset=30) for number in range(30, 60)]]
    self.assertEqual(self.resets(*drives), [first, (round(odometer(30)), on(29), on(30))])
    self.assertEqual(self.resets(*drives[:31]), [first, (round(odometer(30)), on(29), on(30))])  # with the first drive after it
    self.assertEqual(self.resets(*drives[:20], *drives[40:]), [first, (round(odometer(30)), on(19), on(40))])  # between drives nobody recorded

  def test_rounding_is_no_reset(self):
    shuffled = random.Random(1)
    drives = [counted(number) for number in range(200)]
    for drive in drives:
      drive['truck']['oilMiles'] += shuffled.choice((-1, 0, 1))
    self.assertEqual(len(self.resets(*drives)), 1)
    # In the driveway right after a reset: the whole kilometers go up and down by one.
    around = [counted(5, reset=5, startTime=day(5, 8 + number), counterStart=600, counterEnd=600, routeId=name(5 + number)) for number in range(6)]
    for drive, miles in zip(around, (1, 0, 1, 0, 1, 0), strict=True):
      drive['truck']['oilMiles'] = miles
    self.assertEqual(len(self.resets(*[counted(number) for number in range(5)], *around)), 2)

  def test_another_instrument_cluster(self):
    """It shows 12 miles, and the engine still counts its oil: that is no reset at minus 3,000 miles."""
    other = [counted(number) | {'counterStart': number * 100 - 2000 - COUNTER_ZERO, 'counterEnd': number * 100 - 1900 - COUNTER_ZERO}
             for number in range(20, 24)]
    self.assertEqual(self.resets(*[counted(number) for number in range(20)], *other), [(round(odometer(-300)), None, on(0))])

  def test_all_three_have_to_start_over(self):
    before = [counted(number) for number in range(10)]
    for wrong in ({'life': 0}, {'life': 40}, {'hours': 101 + 5}):  # zeros from a message that isn't filled in yet, or only one of them
      self.assertEqual(len(self.resets(*before, counted(10, reset=10, **wrong))), 1, wrong)
    self.assertEqual(len(self.resets(*before, counted(10, reset=10))), 2)
    self.assertEqual(len(self.resets(*before, counted(10, reset=5, life=100, hours=0))), 1)  # before a drive that still had the old count

  def test_a_wrong_reading_is_taken_back(self):
    before, after = [counted(number) for number in range(10)], [counted(number) for number in range(11, 20)]
    self.assertEqual(len(self.resets(*before, counted(10, reset=10))), 2)
    self.assertEqual(self.resets(*before, counted(10, reset=10), *after), self.resets(*before))
    self.assertEqual(self.resets(counted(0, reset=0), *before[1:]), [(round(odometer(-300)), None, on(1))])

  def test_drives_that_do_not_know(self):
    none = [line(5, truck=None), line(6, changes={'oilMiles': None}), line(7, changes={'oilLife': None}),
            counted(8) | {'counterStart': None, 'counterEnd': None},
            line(9, changes={'oilMiles': 200_000})]
    self.assertEqual(self.resets(*none), [])
    self.assertEqual(self.resets(*[counted(number) for number in range(5)], *none), [(round(odometer(-300)), None, on(0))])


class PagesTest(unittest.TestCase):
  def setUp(self):
    folder = tempfile.TemporaryDirectory()
    self.addCleanup(folder.cleanup)
    self.folder, self.now = Path(folder.name), day(40, 12)
    history = types.SimpleNamespace(root=self.folder, snapshot=lambda: {'routes': []})
    self.log = TripLog(lambda: FINGERPRINT, lambda: True, store=self.folder / 'trip-log.jsonl', history=history, clock=lambda: self.now)

  def pages(self):
    return TruckPages(self.log, self.folder / 'fuel-prices.jsonl', clock=lambda: self.now)

  def add(self, *items):
    for item in items:
      self.log._keep(item['routeId'], 1, {key: value for key, value in item.items() if key not in ('routeId', 'version', 'segments')})

  def seen(self, pages):
    return pages.page('service', 'America/Boise')['service']

  def tap(self, job='tires', number=40, hour=12):
    """The phone's own day and time."""
    return {'action': 'done', 'job': job, 'name': None, 'day': on(number), 'time': day(number, hour)}

  def done(self, pages, job='tires', number=40, miles=None):
    return pages.service(self.tap(job, number), miles)['entry']

  def send(self, pages, miles=None, /, **changes):
    payload = {'action': 'add', 'job': 'tires', 'name': None, 'day': on(0), 'odometer': None, 'note': '', 'cost': None, 'today': on(40)} | changes
    if payload['action'] == 'edit':
      payload = {'before': shown(pages.services, payload.get('entry'))} | payload
    return pages.service({key: value for key, value in payload.items() if value is not Ellipsis}, miles)

  def test_without_any_drive(self):
    pages = self.pages()
    seen = self.seen(pages)
    self.assertEqual((seen['odometer'], seen['asOf'], seen['entries'], seen['oil'], [job['id'] for job in seen['jobs']]),
                     (None, None, [], None, [job for job, _, _ in JOBS]))
    self.done(pages, miles=149338.4)
    self.done(pages, 'oil')
    self.assertEqual([(item['job'], item['odometer'], item['about']) for item in self.seen(pages)['entries']],
                     [('tires', 149338.4, False), ('oil', None, False)])

  def test_every_change_is_on_the_page_at_once(self):
    self.add(*[counted(number) for number in range(5)])
    pages = self.pages()
    items = lambda: [(item['id'], item['job'], item['day'], item['note'], item['cost']) for item in self.seen(pages)['entries'] if item['id']]  # noqa: E731
    self.assertEqual(items(), [])
    self.assertEqual(pages.service(self.tap(), 149338.4), {'saved': True, 'entry': 1})
    self.assertEqual(items(), [(1, 'tires', on(40), '', None)])
    self.send(pages, action='edit', job=..., entry=1, day=on(40), note='Crossed', cost=20)
    self.assertEqual(items(), [(1, 'tires', on(40), 'Crossed', 20)])
    self.send(pages, job=None, name='Brake pads', day=on(-90), odometer=130000)
    self.assertEqual(items(), [(1, 'tires', on(40), 'Crossed', 20), (2, 'own 2', on(-90), '', None)])
    self.assertEqual(self.seen(pages)['jobs'][-1], {'id': 'own 2', 'name': 'Brake pads', 'manual': None, 'interval': None})
    pages.service({'action': 'remove', 'entry': 1})
    self.assertEqual(items(), [(2, 'own 2', on(-90), '', None)])
    pages.service({'action': 'restore', 'entry': 1})
    self.assertEqual(len(items()), 2)
    self.assertEqual(self.seen(self.pages()), self.seen(pages))  # after a restart

  def test_intervals_on_the_page(self):
    self.add(*[counted(number) for number in range(5)])
    pages = self.pages()
    own = lambda: {job['id']: job['interval'] for job in self.seen(pages)['jobs'] if job['interval']}  # noqa: E731
    every = lambda job, miles, months, words=None: pages.service({'action': 'interval', 'job': job, 'name': words, 'miles': miles, 'months': months})  # noqa: E731
    order = [job['id'] for job in self.seen(pages)['jobs']]
    self.assertEqual((own(), len(order)), ({'oil': {'miles': 5000, 'months': None}, 'fuel-filters': {'miles': 10_000, 'months': None}}, 11))
    self.assertEqual(every('oil', 7500, 6), {'saved': True, 'entry': None})
    every('oil', 7500, 6)
    every('fuel-filters', None, None)
    every('tires', 100, None)  # long past
    self.assertEqual(own(), {'oil': {'miles': 7500, 'months': 6}, 'tires': {'miles': 100, 'months': None}})
    self.assertEqual([job['id'] for job in self.seen(pages)['jobs']], order)
    self.send(pages, job=None, name='Brake pads', day=on(-90), odometer=130000)
    every(None, 30_000, None, 'brake PADS')
    self.assertEqual(own()['own 1'], {'miles': 30_000, 'months': None})
    self.assertEqual(len((self.folder / 'service-log.jsonl').read_bytes().splitlines()), 5)
    self.assertEqual(self.seen(self.pages()), self.seen(pages))  # after a restart
    kept = (self.folder / 'service-log.jsonl').read_bytes()
    good = {'action': 'interval', 'job': 'oil', 'name': None, 'miles': 5000, 'months': None}
    for change in ({'miles': 5}, {'miles': '5000'}, {'months': 0}, {'job': 'x'}, {'job': None}, {'name': 'x'}, {'job': None, 'name': 'Nothing yet'},
                   {'entry': 1}, {'months': ...}):
      with self.assertRaises(ValueError, msg=change):
        pages.service({key: value for key, value in (good | change).items() if value is not ...})
    self.assertEqual((self.folder / 'service-log.jsonl').read_bytes(), kept)

  def test_the_other_pages_stay_as_they_are(self):
    self.add(*[counted(number) for number in range(20)])
    pages = self.pages()
    before = {name: pages.page(name, 'America/Boise') for name in ('health', 'towing', 'fuel', 'trailers')}
    self.done(pages)
    self.assertEqual({name: pages.page(name, 'America/Boise') for name in before}, before)
    self.assertEqual(sorted(path.name for path in self.folder.glob('*.jsonl')), ['service-log.jsonl', 'trip-log.jsonl'])

  def test_work_of_ones_own_keeps_its_place(self):
    pages = self.pages()
    for words, number in (('Brake pads', 0), ('Batteries', 1), ('brake PADS', 2)):
      self.send(pages, job=None, name=words, day=on(number))
    names = lambda: [(job['id'], job['name']) for job in self.seen(pages)['jobs'] if job['id'].startswith('own')]  # noqa: E731
    self.assertEqual(names(), [('own 1', 'brake PADS'), ('own 2', 'Batteries')])
    pages.service({'action': 'remove', 'entry': 1})
    self.assertEqual(sorted(names()), [('own 1', 'brake PADS'), ('own 2', 'Batteries')])
    pages.service({'action': 'remove', 'entry': 3})
    self.assertEqual(names(), [('own 2', 'Batteries')])

  def test_miles_from_the_drives(self):
    self.add(*[counted(number) for number in range(10)], *[counted(number) for number in range(12, 20)])
    pages = self.pages()
    for number, expected in ((5, odometer(6)), (0, odometer(1)), (11, odometer(10)), (30, odometer(20)), (-1, None)):
      self.send(pages, day=on(number))
      item = next(item for item in self.seen(pages)['entries'] if item['day'] == on(number) and item['id'])
      self.assertEqual((item['odometer'], item['about']), (expected, expected is not None), number)
    self.send(pages, job='axles', day=on(5), odometer=149000)
    self.assertEqual([(item['odometer'], item['about']) for item in self.seen(pages)['entries'] if item['job'] == 'axles'], [(149000, False)])

  def test_a_tap_before_the_last_drive_was_read(self):
    """The truck is off and the drive before isn't in the trip log yet. When it is, the miles come by themselves, and later drives change nothing."""
    self.add(*[counted(number) for number in range(40)])
    pages = self.pages()
    self.done(pages)
    miles = lambda: next(item for item in self.seen(pages)['entries'] if item['id'])['odometer']  # noqa: E731
    self.assertEqual(miles(), odometer(40))
    self.add(counted(40))  # this morning
    self.assertEqual(miles(), odometer(41))
    self.add(counted(41, startTime=day(40, 18)))  # this evening
    self.assertEqual(miles(), odometer(41))

  def test_a_clock_that_is_wrong(self):
    self.add(*[counted(number) for number in range(40)])
    pages = self.pages()
    self.now = day(-300)
    self.done(pages)
    item = next(item for item in self.seen(pages)['entries'] if item['id'])
    self.assertEqual((item['day'], item['odometer']), (on(40), odometer(40)))  # the phone's day, and not before the last drive
    with self.assertRaisesRegex(ValueError, "can't be right"):
      pages.service(self.tap('oil') | {'day': '1970-01-01', 'time': 5})

  def test_a_clock_that_is_ahead(self):
    """The truck is off, and the comma believes it is 400 days later. The miles of the tap don't grow with the drives after it, also not on the same day."""
    self.add(*[counted(number) for number in range(40)])
    pages = self.pages()
    self.now = day(41 + 400)
    self.done(pages)
    miles = lambda: next(item for item in self.seen(pages)['entries'] if item['id'])['odometer']  # noqa: E731
    self.assertEqual(miles(), odometer(40))
    self.add(counted(40, startTime=day(40, 18)))
    self.assertEqual(miles(), odometer(40))
    self.add(*[counted(number) for number in range(41, 90)])
    self.assertEqual(miles(), odometer(40))

  def test_two_phones_change_an_entry(self):
    pages = self.pages()
    self.done(pages)
    first = shown(pages.services, 1)
    self.send(pages, action='edit', job=..., entry=1, day=on(40), note='Crossed')
    for before in (first, None, ...):
      with self.assertRaises(ValueError):
        self.send(pages, action='edit', job=..., entry=1, day=on(40), cost=20, before=before)
    item = next(item for item in self.seen(pages)['entries'] if item['id'] == 1)
    self.assertEqual((item['note'], item['cost'], item['name']), ('Crossed', None, None))

  def test_the_page_says_what_a_form_starts_from(self):
    """Own work with its own spelling, the miles as they were saved: what the page shows goes back as it came."""
    self.add(*[counted(number) for number in range(5)])
    pages = self.pages()
    for words, number, miles in (('Brake pads', 0, 130000.4), ('brake PADS', 1, None), (None, 2, 5)):
      self.send(pages, job=None if words else 'coolant', name=words, day=on(number), odometer=miles, cost=5.25, note='n')
    for item in self.seen(pages)['entries']:
      if item['id']:
        before = {key: item[key] for key in ('name', 'day', 'odometer', 'note', 'cost')} | ({'odometer': None} if item['about'] else {})
        self.send(pages, action='edit', job=..., entry=item['id'], **before | {'note': 'new', 'before': before})
    self.assertEqual([(record['name'], record['note']) for record in pages.services.entries()],
                     [('Brake pads', 'new'), ('brake PADS', 'new'), ('Coolant', 'new')])

  def test_the_trucks_oil_reset_shows_up_by_itself(self):
    self.add(*[counted(number) for number in range(30)], *[counted(number, reset=30) for number in range(30, 40)])
    pages = self.pages()
    items = lambda: [(item['id'], item['day'], item['from'], item['odometer'] and round(item['odometer']), item['reset'])  # noqa: E731
                     for item in self.seen(pages)['entries'] if item['job'] == 'oil']
    first, seen = (None, on(0), None, round(odometer(-300)), True), (None, on(30), on(29), round(odometer(30)), True)
    self.assertEqual(items(), [seen, first])
    self.assertEqual(self.seen(pages)['oil'], {'miles': 100, 'hours': 3, 'life': 99})
    self.done(pages, 'tires', 30)
    self.assertEqual(items(), [seen, first])
    # The same work was also written down: with its miles, or on one of the days between the two drives.
    for change in ({'day': on(25), 'odometer': odometer(30, -90)}, {'day': on(30)}, {'day': on(29)}):
      entry = self.send(pages, job='oil', **change)['entry']
      self.assertEqual([item[:1] + item[4:] for item in items()], [(entry, True), (None, True)], change)
      self.assertEqual(items()[1], first)
      pages.service({'action': 'remove', 'entry': entry})
    for change in ({'day': on(30), 'odometer': odometer(30, -110)}, {'day': on(28)}, {'day': on(31)}):
      entry = self.send(pages, job='oil', **change)['entry']
      self.assertEqual(sorted(item[4] for item in items()), [False, True, True], change)
      pages.service({'action': 'remove', 'entry': entry})

  def test_wrong_changes_change_nothing(self):
    self.add(counted(1))
    pages = self.pages()
    self.done(pages)
    before = (self.folder / 'service-log.jsonl').read_bytes()
    for wrong in (None, [], 'done', {}, {'action': 'done'}, {'action': 'done', 'job': 'oil', 'name': None},
                  self.tap('oil') | {'action': ['done']}, self.tap('oil') | {'odometer': 5}, self.tap('x'), self.tap('oil') | {'time': None},
                  self.tap('oil') | {'time': day(43)}, {'action': 'done', 'job': 'oil', 'name': None, 'day': on(0)},
                  {'action': 'load', 'entry': 1}, {'action': 'remove'}, {'action': 'remove', 'entry': 7}, {'action': 'restore', 'entry': '1'}):
      with self.assertRaises(ValueError, msg=wrong):
        pages.service(wrong)
    for change in ({'today': ...}, {'day': on(41)}, {'day': 'x'}, {'today': 'x'}, {'odometer': -1}, {'odometer': '5'}, {'cost': -1}, {'cost': '5'},
                   {'note': None}, {'note': 'x' * 161}, {'job': 'x'}, {'job': None}, {'job': None, 'name': ''}, {'extra': 1}, {'action': 'edit'},
                   {'action': 'edit', 'entry': 7, 'job': ...}, {'action': 'edit', 'entry': 1, 'job': ..., 'day': on(41)},
                   {'action': 'edit', 'entry': 1, 'job': ..., 'before': ...}):
      with self.assertRaises(ValueError, msg=change):
        self.send(pages, **change)
    with self.assertRaisesRegex(ValueError, 'only has'):
      self.send(pages, 149338.4, odometer=149400)
    self.assertEqual((self.folder / 'service-log.jsonl').read_bytes(), before)

  def test_two_phones_at_once(self):
    pages, wrong = self.pages(), []
    def phone():
      try:
        for number in range(25):
          self.done(pages, 'oil', number)
          pages.page('service', 'America/Boise')
      except Exception as error:
        wrong.append(error)
    threads = [threading.Thread(target=phone) for _ in range(4)]
    for thread in threads:
      thread.start()
    for thread in threads:
      thread.join()
    lines = [json.loads(item) for item in (self.folder / 'service-log.jsonl').read_bytes().splitlines()]
    self.assertEqual((wrong, [item['entry'] for item in lines], len({item['day'] for item in lines})), ([], list(range(1, 26)), 25))

  def test_an_interval_from_two_phones_at_once(self):
    pages = self.pages()
    every = lambda: pages.service({'action': 'interval', 'job': 'oil', 'name': None, 'miles': 7500, 'months': None})  # noqa: E731
    threads = [threading.Thread(target=every) for _ in range(8)]
    for thread in threads:
      thread.start()
    for thread in threads:
      thread.join()
    self.assertEqual(len((self.folder / 'service-log.jsonl').read_bytes().splitlines()), 1)

  def test_words_are_nowhere_but_on_the_page(self):
    """Not in what is logged or printed, not in an error."""
    pages, logged, printed, errors = self.pages(), [], io.StringIO(), []
    def attempt(**changes):
      try:
        self.send(pages, 149338.4, **changes)
      except (ValueError, OSError) as error:
        errors.append(repr(error) + str(error.__context__))
    collect = lambda *args, **kwargs: logged.append(repr((args, kwargs)))  # noqa: E731
    with redirect_stdout(printed), redirect_stderr(printed), mock.patch.multiple(cloudlog, event=collect, _log=collect):
      attempt(job=None, name=SECRET, note=SECRET)
      for wrong in ({'job': None, 'name': SECRET}, {'job': None, 'name': SECRET * 9}, {'note': SECRET * 20}, {'job': SECRET}, {'day': SECRET},
                    {'extra': SECRET}, {'action': SECRET}, {'odometer': SECRET}, {'cost': SECRET}, {'action': 'edit', 'job': ..., 'entry': SECRET}):
        attempt(**wrong)
      attempt(action='edit', job=..., entry=1, name=SECRET, day=on(0), before={'note': SECRET})
      every = dict.fromkeys(('day', 'odometer', 'note', 'cost', 'today'), ...) | {'action': 'interval', 'job': 'oil', 'miles': 5000, 'months': None}
      for wrong in ({'job': None, 'name': SECRET + 'x'}, {'job': SECRET}, {'miles': SECRET}, {'months': SECRET}):
        attempt(**every | wrong)
      with mock.patch.object(module.ServiceStore, 'append', side_effect=OSError(28, 'No space left on device')):
        attempt(note=SECRET)
    self.assertEqual(len(errors), 16)
    for text in (*errors, *logged, printed.getvalue()):
      self.assertNotIn('Zanzibar', text)
    self.assertIn('Zanzibar', json.dumps(self.seen(pages)))

  def test_the_page_script_takes_what_this_sends(self):
    node = shutil.which(os.environ.get('STARPILOT_NODE') or 'node')
    self.assertIsNotNone(node, 'Node.js is required')
    pages, answers = self.pages(), []
    ask = lambda: answers.append(pages.page('service', 'America/Boise'))  # noqa: E731
    ask()
    self.send(pages, job=None, name='🔧' * 40, note='🔧' * 160, cost=1e5, odometer=1e6)
    ask()
    self.add(line(0, truck=None), counted(1) | {'counterStart': None, 'counterEnd': None})
    ask()
    self.add(*[counted(number) for number in range(2, 30)], *[counted(number, reset=30, hours=0) for number in range(30, 33)])
    self.done(pages)
    ask()
    for number in range(480):
      self.send(pages, job='oil', day=on(-500 + number))
    pages.service({'action': 'interval', 'job': None, 'name': '🔧' * 40, 'miles': None, 'months': 240})
    ask()
    script = """
import { readFileSync } from 'node:fs'
import { asText, validService } from './web/js/service-log.js'
for (const answer of JSON.parse(readFileSync(0, 'utf8'))) {
  if (!validService(answer)) { console.log(JSON.stringify(answer)); process.exit(1) }
  if (asText(answer.service, null, '2026-12-31').split('\\n').length !== answer.service.entries.length + 4) process.exit(2)
}"""
    result = subprocess.run([node, '--input-type=module', '-e', script], cwd=Path(module.__file__).parent, input=json.dumps(answers, allow_nan=False),
                            capture_output=True, text=True, timeout=30, check=False)
    self.assertEqual(result.returncode, 0, result.stdout[:1500] + result.stderr[:1500])
    self.assertEqual([len(answer['service']['entries']) for answer in answers], [0, 1, 1, 4, 484])


class ManualTest(unittest.TestCase):
  def test_the_intervals_of_the_owners_manual(self):
    """Pages 283 to 287 of Ram's 2020 manual, looked at once more by hand before a number here is changed."""
    numbers = {job: [int(word.strip(',').replace(',', '')) for word in manual.split() if word.strip(',').replace(',', '').isdigit()] for job, _, manual in JOBS}
    self.assertEqual(numbers, {'oil': [15000, 12, 500], 'fuel-filters': [15000, 12], 'crankcase-filter': [75000, 60], 'transmission': [120000, 96, 60000, 48],
                               'axles': [20000], 'transfer-case': [60000, 48, 30000, 24], 'power-steering': [97500, 78], 'coolant': [150000, 120],
                               'air-filter': [15000, 12, 30000, 24],
                               'cabin-filter': [22500, 18], 'tires': [7500, 6]})


class HTTPTest(unittest.TestCase):
  def test_who_may_change_something_and_when(self):
    with tempfile.TemporaryDirectory() as folder:
      off, truck = [False], {'state': 'current', 'values': {'gear': 'P', 'odometerMiles': 149338.4}}
      asked = []
      def snapshot():
        asked.append(1)
        return truck
      history = types.SimpleNamespace(root=Path(folder), snapshot=lambda: {'routes': []})
      log = TripLog(lambda: FINGERPRINT, lambda: off[0], store=Path(folder) / 'trip-log.jsonl', history=history, clock=lambda: day(3))
      pages = TruckPages(log, Path(folder) / 'fuel-prices.jsonl', clock=lambda: day(3))
      server = make_server(port=0, owner=GalaxyAccessOwner(Path(folder)), trips=log, truck=types.SimpleNamespace(snapshot=snapshot, close=lambda: None),
                           drive_stats=types.SimpleNamespace(snapshot=lambda: {'recentDrives': []}), truck_pages=pages)
      threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
      state = {'cookie': None}

      def request(path, method='GET', body=None, **headers):
        connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=8)
        try:
          own = {'Cookie': state['cookie']} if state['cookie'] else {}
          if body is not None:
            own |= {'Content-Type': 'application/json', 'Origin': f'http://127.0.0.1:{server.server_port}'}
          connection.request(method, path, body=None if body is None else json.dumps(body), headers=headers | own)
          response = connection.getresponse()
          if response.getheader('Set-Cookie'):
            state['cookie'] = response.getheader('Set-Cookie').split(';', 1)[0]
          return response.status, json.loads(response.read() or b'null')
        finally:
          connection.close()
      address, done = '/api/truck/service', lambda number=0: {'action': 'done', 'job': 'oil', 'name': None, 'day': on(number), 'time': day(number)}
      try:
        self.assertEqual(request(address, Forwarded='for=203.0.113.8')[0], 503)
        self.assertIn(request(address, 'POST', done(), Forwarded='for=203.0.113.8')[0], (401, 403, 503))
        self.assertIn(request(address, 'POST', done())[0], (401, 403, 503))  # not signed in
        self.assertEqual((pages.services.entries(), asked), ([], []))
        self.assertEqual(request('/api/auth/session')[0], 200)
        self.assertIn(request(address, 'POST', done(), Forwarded='for=203.0.113.8')[0], (401, 403, 503))  # signed in, but through the gateway
        self.assertEqual(pages.services.entries(), [])
        for number, (engine_off, values, expected) in enumerate(((False, {'gear': 'D'}, 409), (False, {'gear': 'R'}, 409), (False, {'gear': None}, 409),
                                                                 (False, None, 409), (True, {'gear': 'D'}, 409),
                                                                 (False, {'gear': 'P', 'odometerMiles': 149338.4}, 200), (True, None, 200))):
          off[0], truck['values'] = engine_off, values
          count = len(pages.services.entries())
          status, body = request(address, 'POST', done(number))
          self.assertEqual((status, len(pages.services.entries())), (expected, count + (expected == 200)), values)
          if expected == 409:
            self.assertEqual(body, {'error': 'The service log can be changed while the truck is parked'})
        self.assertEqual([record['odometer'] for record in pages.services.entries()], [149338.4, None])
        for wrong in ({}, {'action': SECRET}, {'action': 'remove', 'entry': 9}, done() | {'job': None, 'name': SECRET * 9}):
          status, body = request(address, 'POST', wrong)
          self.assertEqual((status, 'Zanzibar' in json.dumps(body)), (400, False))
        every = {'action': 'interval', 'job': 'oil', 'name': None, 'miles': 7500, 'months': None}
        with mock.patch.object(module.ServiceStore, 'append', side_effect=OSError(28, 'No space left on device')):
          self.assertEqual(request(address, 'POST', done(20)), (503, {'error': 'It could not be saved'}))
          self.assertEqual(request(address, 'POST', every), (503, {'error': 'It could not be saved'}))
        off[0], truck['values'] = False, {'gear': 'D'}
        self.assertEqual((request(address, 'POST', every)[0], pages.services.interval(OIL)['miles']), (409, 5000))
        truck['values'] = {'gear': 'P'}
        self.assertIn(request(address, 'POST', every, Forwarded='for=203.0.113.8')[0], (401, 403, 503))
        self.assertEqual(pages.services.interval(OIL)['miles'], 5000)
        self.assertEqual((request(address, 'POST', every), pages.services.interval(OIL)['miles']), ((200, {'saved': True, 'entry': None}), 7500))
        status, body = request(address + '?timezone=UTC')
        self.assertEqual((status, len(body['service']['entries'])), (200, 2))
        for query in ('timezone=Nowhere', 'entry=1'):
          self.assertEqual(request(address + '?' + query)[0], 400)
      finally:
        server.shutdown()
        server.server_close()

  def test_signed_in_through_the_gateway(self):
    """A real login at the gateway, not only a header: it can read, and changes nothing."""
    with tempfile.TemporaryDirectory() as folder:
      root = Path(folder)
      access, pairing = GalaxyAccessOwner(root / 'access'), RemotePairing(root / 'pairing')
      history = types.SimpleNamespace(root=root, snapshot=lambda: {'routes': []})
      pages = TruckPages(TripLog(lambda: FINGERPRINT, lambda: True, store=root / 'trip-log.jsonl', history=history, clock=lambda: day(3)),
                         root / 'fuel-prices.jsonl', clock=lambda: day(3))
      truck = types.SimpleNamespace(snapshot=lambda: {'state': 'current', 'values': {'gear': 'P', 'odometerMiles': 149338.4}}, close=lambda: None)
      local = make_server(port=0, owner=access, remote_pairing=pairing, trips=pages.trips, truck_pages=pages, truck=truck,
                          drive_stats=types.SimpleNamespace(close=lambda: None))
      servers = [local, make_remote_server(local, port=0)]
      for server in servers:
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': .01}, daemon=True).start()
      try:
        self.assertTrue(access.configure('password123', lambda: True))
        slug = pairing.pair(hashlib.sha256(b'password123').hexdigest())
        login = base64.urlsafe_b64encode(json.dumps({slug: pairing.read()['session']}).encode()).decode().rstrip('=')

        def ask(server, path, payload=None, cookie=None):
          remote = server is not local
          here = f'127.0.0.1:{server.server_port}'
          headers = {'Host': f'{slug}.devices.local' if remote else here, 'Cookie': 'galaxy_session=' + (login if remote else cookie)}
          if payload is not None:
            headers |= {'Content-Type': 'application/json', 'Origin': 'https://galaxy.firestar.link' if remote else f'http://{here}'}
          connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=8)
          try:
            connection.request('GET' if payload is None else 'POST', path, body=None if payload is None else json.dumps(payload), headers=headers)
            response = connection.getresponse()
            return response.status, json.loads(response.read()), response.getheader('Set-Cookie', '')
          finally:
            connection.close()
        cookie = ask(local, '/api/auth/session', cookie='')[2].split(';', 1)[0].removeprefix('galaxy_session=')
        done = {'action': 'done', 'job': 'oil', 'name': None, 'day': on(0), 'time': day(0)}
        self.assertEqual(ask(local, '/api/truck/service', done, cookie)[0], 200)
        kept = (root / 'service-log.jsonl').read_bytes()
        content = {'day': on(1), 'odometer': 5, 'note': '', 'cost': None, 'today': on(3)}
        for prefix in ('', f'/{slug}'):
          status, body, _ = ask(servers[1], prefix + '/api/truck/service')
          self.assertEqual((status, len(body['service']['entries'])), (200, 1))
          for change in (done | {'job': 'tires'}, {'action': 'add', 'job': 'tires', 'name': None} | content,
                         {'action': 'remove', 'entry': 1}, {'action': 'restore', 'entry': 1},
                         {'action': 'edit', 'entry': 1, 'name': None, 'before': shown(pages.services, 1)} | content,
                         {'action': 'interval', 'job': 'oil', 'name': None, 'miles': 7500, 'months': None}, {}):
            self.assertEqual(ask(servers[1], prefix + '/api/truck/service', change)[:2],
                             (403, {'error': 'The service log can only be changed with a direct connection to the comma', 'code': 'local_only'}), change)
        self.assertEqual((root / 'service-log.jsonl').read_bytes(), kept)
        self.assertEqual(ask(local, '/api/truck/service', {'action': 'remove', 'entry': 1}, cookie)[0], 200)
      finally:
        for server in reversed(servers):
          server.shutdown()
          server.server_close()


if __name__ == '__main__':
  unittest.main()
