"""The report of one drive, on made-up drives with known answers."""

from array import array
from bisect import bisect_right
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

import numpy as np

from openpilot.starpilot.galaxy import drive_report
from openpilot.starpilot.galaxy.drive_report import (BUTTONS, CELLS, HZ, KINDS, LANE_BUTTON, MAX_PLACES, MAX_WINDOWS, MPH, OWN_S, DriveReport, calm, enough,
                                                     parse_report, reference)
from openpilot.starpilot.galaxy.tests.test_trip_log import ROUTE, drive, event, summarize, write_segment
from openpilot.starpilot.galaxy.trip_reader import read_drive
from openpilot.starpilot.galaxy.trip_summary import RETAIN, TripSummary

START = 1000.0
MILES = {'steering': 1.0, 'slow': 0.0, 'openpilot': 0.0, 'cruise': 1.0}


def _fill(series, times, *columns):
  rows = np.column_stack([np.broadcast_to(np.asarray(column, float), times.shape) for column in columns])
  series.times = array('d', times.tobytes())
  series.rows = array(series.rows.typecode, rows.astype(np.dtype(series.rows.typecode)).tobytes())


def between(*spans):
  """True in these seconds of the drive."""
  return lambda t: np.any([(t >= start) & (t < end) for start, end in spans], axis=0)


def made(seconds=60, *, mph=70, angle=0, torque=0, pressed=0, blinker=0, brake=0, gas=0, cruise=1, steering=1, strength=0,
         yaw=0, left=-1.8, right=1.8, lane_change=0, lead=np.nan,
         openpilot=0, hole=None, reasons=(), buttons=(), cancels=()):
  """A drive of so many seconds. Every value is a number or a function of the seconds since the start; yaw is to the right."""
  report = DriveReport()
  t = np.arange(round(seconds * HZ)) / HZ
  kept = t if hole is None else t[(t < hole[0]) | (t >= hole[1])]
  value = lambda item, at=kept: np.broadcast_to(np.asarray(item(at) if callable(item) else item, float), at.shape)  # noqa: E731
  at, model = START + kept, kept[::5]
  _fill(report.car, at, value(mph) / MPH, value(angle), value(torque))
  _fill(report.flags, at, sum(value(item).astype(int) << bit for bit, item in enumerate((pressed, blinker, brake, gas, cruise))))
  _fill(report.sent, at, value(strength), value(steering))
  _fill(report.gyro, at, -value(yaw), 0, 0)
  _fill(report.accelerometer, at[::5], 9.81, 0, 0)
  _fill(report.lanes, START + model, value(left, model), value(right, model), .9, .9, .1, .1, value(lane_change, model))
  _fill(report.lead, START + model, value(lead, model))
  _fill(report.pedals, at[::10], value(openpilot)[::10])
  report.reasons = [(START, frozenset(), False)] + [(START + at, frozenset(names), locked) for at, names, locked in reasons]
  report.buttons = [(START + at + shift, not shift) for at in buttons for shift in (0, .2)]
  report.cancels = [(START + at + shift, not shift) for at in cancels for shift in (0, .2)]
  return report


def curve(aside):
  """A curve that never ends, so many m/s^2 to the right. First the truck stands for five seconds: that is where the gyro's own error is learned."""
  return {'mph': lambda t: np.where(t < 5, 0, 70), 'yaw': lambda t: np.where(t < 5, 0, aside / (70 / MPH))}


def result(*args, **kwargs):
  return made(*args, **kwargs).result(round(START * 1e9), MILES)


def kinds(report):
  return [place['kind'] for place in report['places']]


def ends(report):
  return [(place['what'], place['how']) for place in report['places'] if place['kind'] == 'end']


def wave(amplitude, hertz, mph=70):
  """Yaw that sways the truck by so many m/s^2."""
  return lambda t: amplitude * np.sin(2 * np.pi * hertz * t) / (mph / MPH)


class EndTest(unittest.TestCase):
  """How the steering and the cruise went off."""

  def falling(self, t):
    return 70 - np.clip(t - 20, 0, 40)  # 70 mph, then a mile an hour slower every second down to 30

  def slow(self, **changes):
    return result(80, **({'mph': self.falling, 'steering': lambda t: self.falling(t) > 35.8} | changes))

  def test_below_36_mph_is_neither_a_fault_nor_a_takeover(self):
    fault = ({'steerTempUnavailable'}, {'steerTempUnavailableSilent', 'belowSteerSpeed'})
    for reasons in ((), *(((54.0, names, False), (55.0, (), False)) for names in fault)):
      report = self.slow(reasons=reasons)
      self.assertEqual((report['itself'], report['brake'], report['attention'], report['unknown'], report['hands'], report['places']),
                       (0, 0, 0, 0, 0, []), reasons)
      self.assertEqual([run[0] for run in report['strip']], [2, 1])
      self.assertTrue(all(run[1] == 1 for run in report['strip']))  # the cruise goes on

  def test_around_36_mph_it_may_come_and_go(self):
    mph = lambda t: 35.8 + np.sin(t / 2)  # noqa: E731
    report = result(120, mph=mph, steering=lambda t: mph(t) > 35.8,
                    reasons=[(at / 2, {'steerTempUnavailable'} if at % 2 else (), False) for at in range(1, 240)])
    self.assertEqual((report['itself'], report['unknown'], report['places']), (0, 0, []))
    self.assertLessEqual({run[0] for run in report['strip']}, {1, 2})

  def test_other_faults_at_low_speed_count(self):
    self.assertEqual(self.slow(reasons=[(54.1, {'steerUnavailable'}, False)])['itself'], 1)
    self.assertEqual(self.slow(reasons=[(54.1, {'canError'}, False)])['itself'], 1)

  def test_the_brake_after_a_slow_end_still_counts_once(self):
    for braked in (54.6, 58, 70):
      report = self.slow(cruise=lambda t, braked=braked: t < braked, brake=lambda t, braked=braked: t > braked - .1)
      self.assertEqual((report['brake'], report['itself'], report['unknown'], len(ends(report))), (1, 0, 0, 1), braked)

  def test_a_fault_at_speed_is_it_going_off_by_itself(self):
    report = result(60, steering=lambda t: t < 30, reasons=[(30.0, {'steerTempUnavailable'}, False)])
    self.assertEqual((report['itself'], ends(report), report['places'][0]['t'], report['places'][0]['mph']), (1, [('steering', 'itself')], 30, 70))

  def test_who_ended_it(self):
    off = {'steering': lambda t: t < 30, 'cruise': lambda t: t < 30.1}
    alarm = [(29.9, {'driverDistracted3'}, True)]
    for changes, how in (({}, 'unknown'), ({'brake': between((29.8, 32))}, 'brake'), ({'buttons': [29.6]}, 'button'), ({'reasons': alarm}, 'attention'),
                         ({'reasons': [(29.9, {'canError'}, False)], 'brake': between((29.8, 32))}, 'itself'),
                         ({'reasons': alarm, 'brake': between((29.8, 32))}, 'attention'),
                         ({'buttons': [20]}, 'unknown'), ({'brake': between((25, 27))}, 'unknown'),
                         ({'reasons': [(20, {'canError'}, False), (21, (), False)]}, 'unknown')):
      report = result(60, **off, **changes)
      self.assertEqual(ends(report), [('both', how)], changes)
      self.assertEqual({key: report[key] for key in ('brake', 'itself', 'attention', 'unknown')},
                       {key: int(key == how) for key in ('brake', 'itself', 'attention', 'unknown')})

  def test_openpilot_switching_the_cruise_off_is_not_the_driver(self):
    alone = {'steering': 0, 'cruise': lambda t: t < 30, 'cancels': [29.95]}
    self.assertEqual(ends(result(60, **alone)), [('cruise', 'itself')])
    self.assertEqual(ends(result(60, **alone, reasons=[(20, (), True)])), [('cruise', 'attention')])  # locked out by the attention alarm
    self.assertEqual(ends(result(60, **alone, buttons=[29.9])), [('cruise', 'button')])
    self.assertEqual(ends(result(60, **alone, brake=between((29.9, 32)))), [('cruise', 'brake')])  # openpilot asks for it then too

  def test_both_within_a_moment_are_one_ending_and_so_is_one_foot(self):
    for cruise_off in (29.2, 30, 31.4):
      self.assertEqual(ends(result(60, steering=lambda t: t < 30, cruise=lambda t, off=cruise_off: t < off, brake=between((29, 32)))),
                       [('both', 'brake')], cruise_off)
    self.assertEqual(ends(result(60, steering=lambda t: t < 32, cruise=lambda t: t < 30, brake=between((29.8, 34)))), [('cruise', 'brake')])
    self.assertEqual(ends(result(60, steering=lambda t: t < 36, cruise=lambda t: t < 30, brake=between((29.8, 31), (35.8, 37)))),
                     [('cruise', 'brake'), ('steering', 'brake')])

  def test_a_hole_or_the_end_of_the_recording_is_no_ending(self):
    report = result(60, hole=(30, 40))
    self.assertEqual((report['places'], [run[2] for run in report['strip'] if run[0] == 3]), ([], [10]))
    self.assertEqual(result(60, steering=lambda t: t < 59.8, cruise=lambda t: t < 59.8)['places'], [])

  def test_a_flicker_is_not_an_ending(self):
    self.assertEqual(result(60, steering=lambda t: ~between((30, 30.3))(t), cruise=lambda t: ~between((40, 40.04))(t))['places'], [])


class HandsTest(unittest.TestCase):
  """When the driver turned the wheel, and why."""

  def push(self, *spans, force=200, **changes):
    return result(120, torque=lambda t: force * between(*spans)(t), pressed=between(*spans), **changes)

  def test_a_push_counts_once_and_a_short_or_weak_one_never(self):
    self.assertEqual(self.push((60, 61))['why'], {'unknown': 1})
    self.assertEqual(self.push((60, 60.1))['hands'], 0)
    self.assertEqual(self.push((60, 61), force=100)['hands'], 0)
    self.assertEqual(self.push((60, 61), (62, 63), (64, 65))['hands'], 1)
    self.assertEqual(self.push((60, 61), (70, 71))['hands'], 2)

  def test_only_while_openpilot_steers_and_not_at_switching_it(self):
    self.assertEqual(self.push((60, 61), steering=0)['hands'], 0)
    self.assertEqual(self.push((60, 61), steering=lambda t: t > 58)['hands'], 0)
    self.assertEqual(self.push((60, 61), steering=lambda t: t < 62)['hands'], 0)
    self.assertEqual(self.push((60, 61), steering=lambda t: t > 50)['hands'], 1)

  def test_lane_changes_do_not_count(self):
    for changes in ({'blinker': between((58, 59))}, {'lane_change': between((59, 63))}):
      report = self.push((60, 61), **changes)
      self.assertEqual((report['hands'], report['places']), (0, []), changes)

  def test_a_swing_before_the_push(self):
    swing = lambda t: 10 * np.sin(np.pi * (t - 57)) * between((57, 60))(t)  # noqa: E731
    self.assertEqual(self.push((60, 61), angle=swing)['why'], {'swing': 1})
    self.assertEqual(self.push((60, 61), angle=lambda t: swing(t) / 4)['why'], {'unknown': 1})
    # His own hands turned the wheel, too lightly to count as a push.
    light = result(120, angle=lambda t: 10 * np.sin(np.pi * (t - 57.3)) * between((57.3, 58.8))(t),
                   torque=lambda t: 100 * between((57.3, 59))(t) + 200 * between((60, 61))(t))
    self.assertEqual(light['why'], {'unknown': 1})

  def test_a_cut_curve_is_steered_back_out(self):
    right, left = {'left': -2.2, 'right': 1.4}, {'left': -1.4, 'right': 2.2}  # where the truck is in its lane
    self.assertEqual(self.push((60, 61), **curve(1.2), **right)['why'], {'cut': 1})
    self.assertEqual(self.push((60, 61), force=-200, **curve(1.2), **right)['why'], {'unknown': 1})  # further in
    self.assertEqual(self.push((60, 61), **curve(1.2), **left)['why'], {'unknown': 1})
    for nearly_straight in (0, .35):
      self.assertEqual(self.push((60, 61), **curve(nearly_straight), **right)['why'], {'unknown': 1})
    self.assertEqual(self.push((60, 61), force=-200, **curve(-1.2), **left)['why'], {'cut': 1})

  def test_out_of_strength_only_in_a_curve(self):
    weak = {'strength': between((58, 62))}
    self.assertEqual(self.push((60, 61), **curve(1.2), **weak)['why'], {'limit': 1})
    self.assertEqual(self.push((60, 61), **weak)['why'], {'unknown': 1})
    nearly = {'strength': lambda t: .9 * between((58, 62))(t)}
    self.assertEqual(self.push((60, 61), **curve(1.2), **nearly)['why'], {'unknown': 1})
    self.assertEqual(kinds(result(120, strength=between((58, 62)))), ['weak'])
    self.assertEqual(result(120, strength=between((58, 60)))['places'], [])

  def test_steering_along(self):
    report = self.push(*((60 + 2 * number, 61.5 + 2 * number) for number in range(6)))
    self.assertEqual((report['why'], report['places'][0]['seconds']), ({'along': 1}, 12))
    self.assertEqual(self.push((60, 66))['why'], {'unknown': 1})  # one long push is not steering along


class CruiseTest(unittest.TestCase):
  """The gas over the cruise, and the cruise braking hard."""

  def test_gas_counts_only_over_a_running_cruise(self):
    report = result(60, gas=between((30, 31)))
    self.assertEqual((report['gas'], report['places'][0] | {'mph': 70}),
                     (1, {'t': 30, 'until': 30, 'mph': 70, 'n': 1, 'kind': 'gas', 'who': 'cruise', 'slowed': False, 'seconds': 1}))
    self.assertEqual(result(60, gas=between((30, 31)), openpilot=1)['places'][0]['who'], 'openpilot')
    for changes in ({'cruise': 0}, {'cruise': lambda t: t > 29.8}, {'gas': between((30, 30.1))}):
      self.assertEqual(result(60, **({'gas': between((30, 31))} | changes))['gas'], 0, list(changes))
    self.assertEqual(result(60, gas=between((30, 31), (32, 33), (40, 41)))['gas'], 2)

  def test_the_cruise_slowed_down_before(self):
    self.assertTrue(result(60, mph=lambda t: 70 - np.clip(t - 24, 0, 6), gas=between((30, 31)))['places'][0]['slowed'])

  def test_hard_braking_names_the_car(self):
    braking = {'mph': lambda t: 70 - 4 * np.clip(t - 30, 0, 5)}
    for lead, ahead in ((40, 'car'), (np.nan, 'none'), (lambda t: np.where(t < 29, 60, 40), 'cut in'), (lambda t: np.where(t < 29, np.nan, 40), 'cut in'),
                        (lambda t: np.where(t < 29, np.nan, 90), 'none')):
      self.assertEqual([(place['kind'], place['ahead'], place['n']) for place in result(60, **braking, lead=lead)['places']], [('braked', ahead, 1)], ahead)
    self.assertEqual(result(60, **braking, cruise=0)['places'], [])
    self.assertEqual(result(60, **braking, gas=between((29, 36)), cruise=lambda t: t > 29)['places'], [])


class SwayTest(unittest.TestCase):
  """How much it swayed on straight road."""

  @staticmethod
  def level(rows):
    return (sum(length * power for length, power, _ in rows) / sum(length for length, *_ in rows) / 1e7) ** .5

  def test_a_known_sway_is_measured_and_other_frequencies_are_not(self):
    self.assertAlmostEqual(self.level(result(300, yaw=wave(.1, .4))['windows']['openpilot']), .1 / 2 ** .5, delta=.004)
    for hertz in (.02, 2):
      self.assertLess(self.level(result(300, yaw=wave(.1, hertz))['windows']['openpilot']), .008, hertz)

  def test_a_turned_comma_and_a_gyro_that_is_off_change_nothing(self):
    lean = np.radians(-25)  # far from how it usually sits
    report = made(300, yaw=wave(.1, .4), mph=lambda t: np.where(t < 10, 0, 70))
    raw = np.frombuffer(report.gyro.rows, 'f').reshape(-1, 3).astype(float)
    turned = np.column_stack((raw[:, 0] * np.cos(lean) + .02, raw[:, 1] - .03, raw[:, 0] * np.sin(lean) + .05))
    _fill(report.gyro, np.frombuffer(report.gyro.times), *turned.T)
    _fill(report.accelerometer, np.frombuffer(report.accelerometer.times), 9.81 * np.cos(lean), 0, 9.81 * np.sin(lean))
    self.assertAlmostEqual(self.level(report.result(round(START * 1e9), MILES)['windows']['openpilot']), .1 / 2 ** .5, delta=.004)

  def test_whose_hands_and_what_is_left_out(self):
    for steering, rows in ((0, (False, True)), (1, (True, False))):
      windows = result(120, steering=steering)['windows']
      self.assertEqual((bool(windows['openpilot']), bool(windows['you'])), rows)
    seconds = lambda **changes: sum(row[0] for row in result(120, **changes)['windows']['openpilot']) / HZ  # noqa: E731
    self.assertEqual(seconds(), 120)
    for changes in ({'pressed': between((60, 61))}, {'brake': between((60, 61))}, {'blinker': between((60, 61))},
                     {'lane_change': between((60, 61))}, {'hole': (60, 61)}):
      self.assertTrue(100 < seconds(**changes) < 119, changes)
    self.assertEqual((seconds(mph=35), seconds(**curve(.5))), (0, 0))  # too slow, and a long curve
    self.assertEqual({row[2] for row in result(120, mph=55)['windows']['openpilot']} | {row[2] + 2 for row in result(120)['windows']['openpilot']}, {0, 3})

  def test_a_place_that_swayed(self):
    swaying = lambda t: wave(.4, .4)(t) * between((100, 112))(t)  # noqa: E731
    report = result(200, yaw=swaying)
    self.assertEqual(kinds(report), ['sway'])
    self.assertTrue(98 < report['places'][0]['t'] < 114)
    self.assertEqual(result(200, yaw=swaying, steering=0)['places'], [])
    ended = result(200, yaw=swaying, angle=lambda t: 10 * np.sin(np.pi * (t - 109)) * between((109, 112))(t),
                   torque=lambda t: 200 * between((112, 113))(t), pressed=between((112, 113)))
    self.assertEqual((kinds(ended), ended['why']), (['steadied'], {'swing': 1}))


class DriveTest(unittest.TestCase):
  """The whole drive: put together from pieces, bounded, and read from real messages."""

  busy = {'torque': lambda t: 200 * (t % 97 < 1), 'pressed': lambda t: t % 97 < 1, 'gas': lambda t: t % 211 > 209,
          'yaw': lambda t: wave(.05, .4)(t) * (1 + 8 * np.exp(-(((t % 300 - 150) / 6) ** 2))),
          'cruise': lambda t: t % 407 > 5, 'steering': lambda t: t % 407 > 7, 'openpilot': lambda t: t % 900 > 450, 'strength': lambda t: t % 151 < 4}

  def test_it_does_not_matter_how_much_is_worked_out_at_once(self):
    with mock.patch.object(drive_report, 'PART_S', 10**6):
      whole = result(2000, **self.busy)
    self.assertGreater(len(whole['places']), 30)
    for part in (60, 340, 420):  # 340 cuts at the end of a push at 680, 420 at the start of the gas
      with mock.patch.object(drive_report, 'PART_S', part):
        pieces = result(2000, **self.busy)
      for key in whole.keys() - {'windows', 'places'}:
        self.assertEqual(pieces[key], whole[key], (part, key))
      kept, all_of_them = ([(place['kind'], place['n']) for place in report['places']] for report in (pieces, whole))
      self.assertEqual(kept, all_of_them, part)
      self.assertAlmostEqual(SwayTest.level(pieces['windows']['openpilot']), SwayTest.level(whole['windows']['openpilot']), delta=.0005)

  SERIES = ('car', 'flags', 'sent', 'gyro', 'accelerometer', 'lanes', 'lead', 'pedals')

  def grow(self, whole, growing, until):
    """What of the whole drive has come in until then."""
    for name in self.SERIES:
      source, target = getattr(whole, name), getattr(growing, name)
      while source.times and source.times[0] <= START + until:
        count = bisect_right(source.times, START + until)
        target.times.extend(source.times[:count])
        target.rows.extend(source.rows[:count * source.width])
        del source.times[:count], source.rows[:count * source.width]

  def test_a_report_that_grows_with_the_drive_is_the_same_at_every_moment(self):
    whole, growing, first = made(900, **self.busy), DriveReport(), round(START * 1e9)
    most = 0
    for until in range(7, 900, 7):
      self.grow(whole, growing, until)
      growing.settle(first)
      most = max(most, len(growing.car.times))
      if until in (63, 245, 490, 700):
        before = growing.found.copy()
        self.assertEqual(growing.result(first, MILES), result(until + .01, **self.busy), until)
        self.assertEqual((growing.found.events, growing.found.states), (before.events, before.states))  # asking changes nothing
        self.assertEqual(growing.found.minutes, before.minutes)
    self.grow(whole, growing, 900)
    self.assertEqual(growing.result(first, MILES), result(900, **self.busy))
    self.assertLess(most, (drive_report.BEFORE_S + drive_report.AFTER_S + 2 * drive_report.PART_S + 15) * HZ)  # and what is settled is forgotten

  def test_the_longest_drive_stays_a_small_report(self):
    report = result(3 * 3600, **self.busy)
    self.assertLessEqual(sum(run[2] for run in report['strip']), CELLS)
    self.assertLessEqual(len(report['places']), MAX_PLACES)
    self.assertTrue(all(len(rows) <= MAX_WINDOWS for rows in report['windows'].values()))
    self.assertLess(len(json.dumps(report, separators=(',', ':'))), 30_000)
    self.assertEqual(sum(run[2] for run in report['strip']) * report['step'], 3 * 3600)
    self.assertEqual(parse_report(json.dumps(report)), report)

  def test_a_minute_takes_little_memory(self):
    a_minute = sum(len(series.times) * series.times.itemsize + len(series.rows) * series.rows.itemsize for
                   series in vars(made(60)).values() if hasattr(series, 'times'))
    self.assertLess(a_minute, 500_000)

  def test_too_little_is_no_report(self):
    self.assertIsNone(result(5))
    self.assertIsNone(DriveReport().result(0, MILES))
    empty = made(60)
    empty.lanes, empty.lead, empty.accelerometer = (type(empty.lanes)(width) for width in (7, 1, 3))
    self.assertEqual(empty.result(round(START * 1e9), MILES)['places'], [])  # without the camera only the reasons that need it are missing
    level = made(300, yaw=wave(.1, .4))
    level.accelerometer = type(level.accelerometer)(3)  # then the comma counts as mounted the usual way
    self.assertAlmostEqual(SwayTest.level(level.result(round(START * 1e9), MILES)['windows']['openpilot']), .1 / 2 ** .5, delta=.004)

  def test_the_same_twice_is_one_line(self):
    report = result(200, gas=between((30, 31), (60, 61), (90, 91), (170, 171)))
    self.assertEqual([(place['t'], place['until'], place['n']) for place in report['places']], [(30, 90, 3), (170, 170, 1)])

  @staticmethod
  def messages(seconds):
    """The other messages of a drive, at the times of test_trip_log's drive()."""
    first = event('initData', 100)
    first.initData.gitCommit = '0123456789abcdef'
    yield first
    for index in range(round(seconds * HZ)):
      at = 100 + index / HZ
      car = event('carState', at)
      car.carState.vEgo, car.carState.steeringTorque = 60 / MPH, 200 if 20.5 <= at - 100 < 21.5 else 0
      car.carState.cruiseState.enabled, car.carState.gasPressed = True, 30 <= at - 100 < 31
      yield car
      output = event('carOutput', at + .002)
      output.carOutput.actuatorsOutput.torque = .1
      yield output
      for sensor, field, values in (('gyroscope', 'gyroUncalibrated', [0., 0., 0.]), ('accelerometer', 'acceleration', [9.8, 0., .8])):
        item = event(sensor, at + .003)
        getattr(item, sensor).timestamp = item.logMonoTime
        getattr(item, sensor).init(field).v = values
        yield item
      if index % 5 == 0:
        model = event('modelV2', at + .004)
        for line, y in zip(model.modelV2.init('laneLines', 4), (-5., -1.8, 1.8, 5.), strict=True):
          line.y = [y]
        model.modelV2.laneLineProbs, model.modelV2.laneLineStds = [.9] * 4, [.1] * 4
        yield model
        yield event('radarState', at + .004)
      if index == 40 * HZ:
        events = event('onroadEvents', at, 1)
        events.onroadEvents[0].name, events.onroadEvents[0].softDisable = 'steerTempUnavailable', True
        yield events

  def everything(self, seconds=60):
    return sorted((*drive([(40, {'steering': True}), (seconds - 40, {})]), *self.messages(seconds)), key=lambda item: item.logMonoTime)

  def test_a_drive_of_real_messages(self):
    with tempfile.TemporaryDirectory() as folder:
      write_segment(Path(folder), 0, self.everything())
      summary = read_drive(Path(folder), ROUTE)
    report = summary['report']
    self.assertEqual((report['hands'], report['gas'], report['itself'], report['software']), (1, 1, 1, '0123456789'))
    self.assertEqual([(place['kind'], place['t']) for place in report['places']], [('unknown', 20), ('gas', 30), ('end', 40)])
    self.assertAlmostEqual(report['miles']['steering'], 40 / 60, delta=.02)
    self.assertAlmostEqual(report['miles']['cruise'], summary['miles'], delta=.05)
    self.assertEqual((report['miles']['slow'], report['miles']['openpilot'], set(report['speed'])), (0, 0, {60}))
    self.assertEqual(parse_report(json.dumps(report)), report)

  def test_a_mistake_costs_the_report_and_never_the_numbers(self):
    trips = []
    for broken in (None, 'add', 'result', 'who', 'settle', '_part', '_seconds'):
      trip = TripSummary()
      with mock.patch.object(DriveReport, broken or 'nothing', side_effect=ZeroDivisionError, create=broken is None):
        for item in self.everything():
          trip.add(item.as_reader())
        trips.append(trip.result())
      self.assertEqual(trips[-1]['report'] is None, broken is not None, broken)
      self.assertEqual({key: value for key, value in trips[-1].items() if key != 'report'}, {key: value for key, value in trips[0].items() if key != 'report'})

  def test_without_the_other_messages_there_is_no_report(self):
    self.assertIsNone(summarize([(60, {})])['report'])

  def test_no_position_is_read_or_kept(self):
    # Of the comma's GPS the reader takes the height and nothing else, see test_long_trips.PlaceTest. The report doesn't get even that.
    self.assertEqual([kind for kind in RETAIN if any(word in kind.lower() for word in ('gps', 'location', 'pose', 'map', 'nav'))], ['gpsLocationExternal'])
    self.assertNotIn('gpsLocationExternal', KINDS)
    self.assertLess(KINDS, RETAIN)
    self.assertFalse([word for word in ('latitude', 'longitude', 'gps', 'road') if word in json.dumps(result(1500, **self.busy))])


class ButtonTest(unittest.TestCase):
  def test_one_of_five_accelerometer_values_is_enough_to_know_where_down_is(self):
    report, item = DriveReport(), event('accelerometer', 1)
    item.accelerometer.timestamp, item.accelerometer.init('acceleration').v = item.logMonoTime, [9.8, 0., .8]
    for _ in range(100):
      report.add('accelerometer', item.logMonoTime, item.as_reader())
    self.assertEqual((len(report.accelerometer.times), [round(value, 1) for value in report.accelerometer.rows[:3]]), (20, [9.8, 0, .8]))

  def test_only_cancel_the_cruise_and_the_lane_button_end_something(self):
    report = DriveReport()
    for at, address, data in ((1, BUTTONS, b'\x00\x00'), (2, BUTTONS, b'\x01\x00'), (3, BUTTONS, b'\x00\x00'), (4, BUTTONS, b'\x3e\x01'),
                              (5, BUTTONS, b'\x80\x00'), (6, LANE_BUTTON, b'\0' * 7 + b'\x02'),
                              (7, BUTTONS, b'\x00\x00'), (8, LANE_BUTTON, b'\0' * 7 + b'\xfd')):
      report.button(at * 10**9, address, data)
    self.assertEqual(report.buttons, [(2, True), (3, False), (5, True), (8, False)])


class ParseTest(unittest.TestCase):
  """A damaged report is no report, and never an error."""

  def test_everything_that_is_not_as_it_should_be(self):
    good = result(300, gas=between((30, 31)), steering=lambda t: t < 200)
    self.assertEqual(parse_report(json.dumps(good)), good)
    self.assertNotIn('position', parse_report(json.dumps(good | {'position': [1, 2]})))
    place = good['places'][0]
    wrong = [{'hands': -1}, {'hands': 1.5}, {'hands': True}, {'gas': None}, {'step': 0}, {'miles': {}},
             {'miles': good['miles'] | {'slow': float('nan')}}, {'miles': good['miles'] | {'slow': '1'}},
             {'miles': None}, {'why': {'wind': 1}}, {'why': {'swing': -1}}, {'why': []},
             {'strip': []}, {'strip': [[4, 0, 1]]}, {'strip': [[0, 0]]}, {'strip': [[0, 0, 0]]}, {'strip': 7},
             {'strip': [[0, 0, 1]] * 5000}, {'speed': []}, {'speed': [None]}, {'speed': [300]}, {'windows': {}},
             {'windows': {'openpilot': [], 'you': [[0, 1, 1]]}},
             {'windows': {'openpilot': [], 'you': [[100, 1, 2]]}}, {'windows': {'openpilot': [], 'you': [[100, 1]]}},
             {'windows': {'openpilot': [], 'you': [[100, 1, 1]] * 1000}},
             {'software': 7}, {'software': 'x' * 100}, {'places': None},
             {'places': [place] * 1000}] + [
             {'places': [place | change]} for change in ({'t': -1}, {'t': '1'}, {'mph': None}, {'kind': 'crash'}, {'who': 'somebody'}, {'seconds': -1},
             {'n': 1.5})]
    for change in wrong:
      self.assertIsNone(parse_report(json.dumps(good | change)), change)
    for key in good:
      self.assertIsNone(parse_report(json.dumps({name: value for name, value in good.items() if name != key})), key)
    for text in (None, '', '[]', '7', 'null', '{', '[' * 100_000):
      self.assertIsNone(parse_report(text))


class CalmTest(unittest.TestCase):
  """The word: against the driver's own hands at the same speed, and only when there is enough of both."""

  @staticmethod
  def rows(seconds, level=1.0, fast=1, spread=.3, seed=1):
    random = np.random.default_rng(seed)
    return [[1000, int(4e4 * level * level * factor), fast] for factor in random.uniform(1 - spread, 1 + spread, round(seconds / 10))]

  def word(self, windows, own=None):
    return calm(windows, reference([own if own is not None else self.rows(900) + self.rows(900, fast=0)]))

  def test_the_words(self):
    for level, word in ((1.6, 'more'), (1.35, 'more'), (1.25, 'same'), (1.0, 'same'), (.75, 'same'), (.65, 'calmer'), (.3, 'calmer')):
      answer = self.word(self.rows(600, level, seed=2))
      self.assertEqual((answer['word'], answer['minutes']), (word, 10.0), level)
      self.assertAlmostEqual(answer['ratio'], level, delta=.06)

  def test_too_little_road_is_too_short(self):
    self.assertEqual(self.word([]), {'word': 'none', 'minutes': 0, 'ratio': None})
    self.assertEqual(self.word(self.rows(110, 3)), {'word': 'short', 'minutes': 1.8, 'ratio': None})
    self.assertEqual(self.word(self.rows(120, 3))['word'], 'more')
    self.assertEqual(self.word(self.rows(600, 3), self.rows(230))['word'], 'short')
    self.assertEqual(self.word(self.rows(600, 3), self.rows(240))['word'], 'more')
    self.assertEqual(self.word(self.rows(600, 3), self.rows(900, fast=0))['word'], 'short')  # his hands only below 60 mph
    self.assertEqual(self.word(self.rows(600), [[1000, 0, 1]] * 60)['word'], 'short')

  def test_one_gust_is_not_an_answer(self):
    windows = self.rows(120)
    windows[3][1] *= 60
    self.assertEqual(self.word(windows)['word'], 'short')

  def test_each_speed_has_its_own_measure(self):
    own = self.rows(900, 1) + self.rows(900, .4, fast=0)
    both = self.word(self.rows(300, 1) + self.rows(300, .4, fast=0), own)
    self.assertEqual(both['word'], 'same')
    self.assertAlmostEqual(both['ratio'], 1, delta=.05)
    self.assertEqual(self.word(self.rows(300, 1, fast=0), own)['word'], 'more')

  def test_the_newest_of_the_drivers_own_come_first_and_the_answer_never_changes(self):
    old, new = self.rows(900, 3) + self.rows(900, 3, fast=0), self.rows(OWN_S, 1) + self.rows(OWN_S, 1, fast=0)
    self.assertEqual(reference([new, old]), reference([new]))
    self.assertTrue(enough(reference([new])))
    self.assertFalse(enough(reference([new[:-1]])))
    windows = self.rows(600, 1.35)
    first = calm(windows, reference([new, old]))
    first['word'] = 'spoiled by a caller'
    self.assertEqual(calm(windows, reference([new, old]))['word'], 'more')
    drive_report._calm.cache_clear()
    self.assertEqual(calm(windows, reference([new, old]))['word'], 'more')


if __name__ == '__main__':
  unittest.main()
