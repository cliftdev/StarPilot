"""Ram HD, display only: the sign takes mapd's more willing answer. Other cars, control mode and every other reader never notice it."""
import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from opendbc.car import structs
from opendbc.car.chrysler.values import CAR
from opendbc.car.hyundai.values import CAR as HYUNDAI
from openpilot.cereal import CEREAL_PATH, custom, opendbc_import_path
from openpilot.starpilot.maps import shadow_lifecycle as shadow
from openpilot.starpilot.schema_cache import put_cache
from openpilot.starpilot.speed_limits import display_map as dm
from openpilot.starpilot.speed_limits.map_source import copy_frame
from openpilot.starpilot.speed_limits.tests.test_maps_runtime import packet
from openpilot.starpilot.ui.tests.test_old_limit import HIS, MPH, S, Truck

# Two roads fit, as mapd reports it to everybody.
UNSURE = {'roadStatus': 'unknown', 'speedLimit': 0., 'wayId': 0, 'waySelectionType': 'fail', 'tileLoaded': False}


def willing(mph):
  return UNSURE | ({'displayLimitStatus': mph} if isinstance(mph, str) else {'displayLimitStatus': 'limit', 'displayLimit': mph * MPH})


def test_the_sign_has_a_number_while_the_road_stays_unknown(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(1, **UNSURE) == (None, False)
  assert truck.drive(60, **willing(40)) == (40, False)
  assert truck.runtime.map_source.way_id == 0 and truck.runtime.map_source.upcoming is None
  assert truck.drive(1, **willing(45)) == (45, False)
  assert truck.drive(9, **willing('unknown')) == (45, False), 'a gap on the same road'
  assert truck.drive(3, **willing('unknown')) == (45, True)


def test_a_road_without_a_limit_ends_the_number_at_once(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(5, **willing(70)) == (70, False)
  assert truck.drive(.3, **willing('noLimit')) == (None, False)
  assert truck.drive(5, **willing('unknown')) == (None, False), 'and it stays away'
  assert truck.drive(.3, **willing(35)) == (35, False)


OTHER = willing('unknown') | {'displayOtherRoad': True}


def test_the_number_dims_when_it_is_not_around_any_more(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(3, **willing(45)) == (45, False)
  assert truck.drive(1.9, **OTHER) == (45, False) and truck.drive(.2, **OTHER) == (45, True)
  assert truck.drive(5, **willing('unknown')) == (45, True), 'it does not get bright again'
  assert truck.drive(.1, **willing(30)) == (30, False), 'before the next answer'
  for _ in range(3):
    assert truck.drive(1.9, **OTHER) == (30, False) and truck.drive(.1, **willing('unknown')) == (30, False), 'two seconds without a break'
  assert truck.drive(1, **willing(30)) == (30, False)


def test_after_a_turn_it_goes_after_four_seconds_and_a_gap_on_the_same_road_holds_for_ten(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(3, **willing(35)) == (35, False)
  assert truck.drive(3, curvature=.03, **willing('unknown')) == (35, False) and truck.drive(.9, **willing('unknown')) == (35, False)
  assert truck.drive(.2, **willing('unknown')) == (None, False) and truck.drive(5, **willing('unknown')) == (None, False)
  assert truck.drive(3, **willing(35)) == (35, False), 'the turn was before this answer'
  assert truck.drive(9.9, curvature=.004, **willing('unknown')) == (35, False), 'a bend of 31 degrees'
  assert truck.drive(3, **willing(35)) == (35, False) and truck.drive(6, curvature=.02, **willing('unknown')) == (None, False)
  assert truck.drive(3, **willing(35)) == (35, False)
  assert truck.drive(5, mph=0, curvature=.1, **willing('unknown')) == (35, False), 'the wheel turned while standing is no turn'


def old_side(folder, code, data=b''):
  """Another process with today's message definition, less the new field: an older mapd or an older Python side."""
  text = Path(CEREAL_PATH, 'custom.capnp').read_text()
  old, count = re.subn(r'\n  displayOtherRoad @40 .*', '', text)
  assert count == 1
  shutil.copytree(CEREAL_PATH, folder / 'cereal', ignore=lambda _, names: [name for name in names if not name.endswith('.capnp') and name != 'include'])
  schema = folder / 'cereal' / 'custom.capnp'
  schema.write_text(old)
  start = f"import sys, capnp; capnp.remove_import_hook(); MapdOut = capnp.load({str(schema)!r}, imports=[{opendbc_import_path!r}]).MapdOut; "
  return subprocess.run([sys.executable, '-c', start + code], input=data, capture_output=True, check=True, timeout=60).stdout


def test_a_new_mapd_with_an_old_python_side(tmp_path):
  """For a moment during an update, or on the way back. As a new value of displayLimitStatus it would raise there."""
  message = custom.MapdOut.new_message(displayLimitStatus='unknown', displayOtherRoad=True, speedLimit=12.5, wayId=7)
  known = {key: value for key, value in message.to_dict().items() if key != 'displayOtherRoad'}
  seen = old_side(tmp_path, "r = MapdOut.from_bytes_packed(sys.stdin.buffer.read()); print(repr((str(r.displayLimitStatus), r.to_dict())))",
                  message.to_bytes_packed())
  assert ast.literal_eval(seen.decode()) == ('unknown', known)


def test_an_old_mapd_with_a_new_python_side(tmp_path):
  data = old_side(tmp_path, "sys.stdout.buffer.write(MapdOut.new_message(displayLimitStatus='unknown', speedLimit=12.5).to_bytes_packed())")
  read = custom.MapdOut.from_bytes_packed(data)
  assert (str(read.displayLimitStatus), read.speedLimit, read.displayOtherRoad) == ('unknown', 12.5, False)
  truck = Truck(tmp_path / 'truck')
  assert truck.drive(3, **willing(45)) == (45, False)
  assert truck.drive(9.9, **willing('unknown')) == (45, False), 'the hold is as long as it was'


def test_mapd_without_the_flag_or_the_matching_never_ends_the_hold(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(3, 40) == (40, False) and truck.drive(9, **UNSURE | {'displayOtherRoad': True}) == (40, False)


def test_mapd_loses_the_willing_answer_during_a_drive(tmp_path):
  """Its display matching failed: from then on it runs as without the flag (display_limit.go)."""
  truck = Truck(tmp_path)
  assert truck.drive(3, 40, **willing(40) | {'displayLimitStatus': 'unknown', 'displayOtherRoad': True}) == (None, False)
  assert truck.drive(3, 40) == (40, False) and truck.drive(9, **UNSURE) == (40, False) and truck.drive(3, **UNSURE) == (40, True)


@pytest.mark.parametrize('mps', [160 / 3.6, 85 * MPH, 200 / 3.6])
def test_the_highest_limits_there_are_count(tmp_path, mps):
  assert Truck(tmp_path / 'a').drive(2, **UNSURE | {'displayLimitStatus': 'limit', 'displayLimit': mps}) == (round(mps / MPH), False)
  assert Truck(tmp_path / 'b').drive(2, speedLimit=mps) == (round(mps / MPH), False)


@pytest.mark.parametrize('mph', [126, 351, 900, 2525])
def test_what_cannot_be_a_limit_is_no_answer(tmp_path, mph):
  truck = Truck(tmp_path)
  assert truck.drive(2, **willing(mph)) == (None, False) and truck.drive(2, mph) == (None, False), 'with and without the flag'
  assert truck.drive(2, **willing(40)) == (40, False) and truck.drive(5, **willing(mph)) == (40, False), 'a gap like any other'


def test_the_willing_answer_alone_decides(tmp_path):
  """Turning into a driveway mapd still matches the street: that made up all wrong numbers it gave on this truck's drives."""
  truck = Truck(tmp_path)
  assert truck.drive(3, speedLimit=30 * MPH, displayLimitStatus='unknown') == (None, False)
  assert truck.drive(3, speedLimit=30 * MPH, displayLimitStatus='limit', displayLimit=30 * MPH) == (30, False)


def test_without_the_flag_the_strict_answer_counts(tmp_path):
  truck = Truck(tmp_path)
  assert truck.drive(1, 40) == (40, False) and truck.drive(12) == (40, True)


@pytest.mark.parametrize('bad', [{'gpsSource': 'none'}, {'sampleVersion': 1}, {'displayLimit': float('nan')}, {'displayLimit': 0.},
                                 {'displayLimit': -5.}, {'producerSession': 0}])
def test_a_bad_message_shows_nothing(tmp_path, bad):
  assert Truck(tmp_path).drive(2, **willing(40) | bad) == (None, False)


def frame(boot, **changes):
  road = packet(gpsMonoTime=boot - S // 10, computedMonoTime=boot, **changes).mapdOut
  return road, copy_frame(road, event_valid=False, event_boot_ns=boot)


def step(source, road, copied, boot, received=True, alive=True):
  return source.step(dm.ms.UNKNOWN, road, copied, strict_no_limit=False, received=received, now_boot_ns=boot, transport_alive=alive,
                     drive_session='drive', car_fingerprint='car')


def test_an_old_or_repeated_message_is_no_answer():
  source, boot = dm.DisplayMap(), 9 * S
  road, copied = frame(boot, **willing(40))
  assert step(source, road, copied, boot).candidate.speed_mps == pytest.approx(40 * MPH)
  assert step(source, road, None, boot + S // 5, received=False).candidate is not None
  assert step(source, road, None, boot + S // 2, received=False).kind.name == 'STALE'
  older, copied = frame(boot - S, **willing(70))
  assert step(source, older, copied, boot + S).candidate is None, 'a message from before cannot come back'
  road, copied = frame(boot + 2 * S, **willing(40))
  assert step(source, road, copied, boot + 2 * S, alive=False).candidate is None


@pytest.mark.parametrize('broken', ['display_map', 'old_limit'])
def test_an_error_in_the_sign_never_stops_the_planner(tmp_path, broken):
  truck = Truck(tmp_path)
  assert truck.drive(2, **willing(40)) == (40, False)
  getattr(truck.runtime, broken).step = lambda *_, **__: 1 / 0
  assert truck.drive(1, 35, displayLimitStatus='limit', displayLimit=70 * MPH) == (35, False), 'the strict answer goes on'
  assert truck.runtime.sign_failed and truck.drive(9)[0] == 35 and truck.drive(3) == (None, False), 'and leaves no old number'
  truck.runtime.reset()
  assert truck.drive(1, 45) == (45, False) and truck.runtime.sign_failed and truck.drive(12) == (None, False)


# Nothing but this truck's sign may see it. The same drive, with and without the willing answer in the messages.
def outputs(folder, car, saved, extra):
  truck = Truck(folder, car, HIS | saved)
  for road in ({}, UNSURE, {'roadStatus': 'matchedNoLimit', 'speedLimit': 0.}, {'speedLimit': 20 * MPH}, UNSURE):
    truck.drive(4, **{'speedLimit': 40 * MPH} | road | extra)
  return truck, [(o.message.to_bytes(), o.result, o.command) for o in truck.outputs]


@pytest.mark.parametrize(('car', 'saved'), [
  (CAR.RAM_1500_5TH_GEN, {}), (CAR.RAM_1500_5TH_GEN, {'SpeedLimitController': True}), (CAR.JEEP_GRAND_CHEROKEE_2019, {}),
  (HYUNDAI.HYUNDAI_IONIQ_5, {}), (HYUNDAI.HYUNDAI_IONIQ_5, {'SpeedLimitController': True})])
def test_other_cars_get_todays_answer(tmp_path, car, saved):
  truck, before = outputs(tmp_path / 'a', car, saved, {})
  if car == HYUNDAI.HYUNDAI_IONIQ_5 and saved:
    assert truck.runtime.settings.enabled and any(o.message.slcState.hasPending or o.message.slcState.hasAccepted for o in truck.outputs), 'here it matters'
  _, after = outputs(tmp_path / 'b', car, saved, {'displayLimitStatus': 'limit', 'displayLimit': 70 * MPH, 'displayOtherRoad': True})
  assert before == after


def test_speed_control_on_this_truck_would_get_todays_answer(tmp_path):
  """The truck can't be controlled today. If it ever can, a controlling session must not use a guess."""
  results = []
  for name, extra in (('a', {}), ('b', {'displayLimitStatus': 'limit', 'displayLimit': 70 * MPH})):
    truck = Truck(tmp_path / name)
    truck.runtime.settings = dm.replace(truck.runtime.settings, enabled=True)
    truck.drive(4, 40, **extra)
    truck.drive(4, **UNSURE | extra)
    results.append([(o.message.to_bytes(), o.result, o.command) for o in truck.outputs])
  assert results[0] == results[1]


@pytest.mark.parametrize('saved', [{}, {'SpeedLimitController': True}])
def test_the_truck_only_ever_shows_it(tmp_path, saved):
  truck = Truck(tmp_path, saved=HIS | saved)
  assert truck.drive(5, **willing(40)) == (40, False) and truck.drive(5, **willing(70)) == (70, False)
  for output in truck.outputs:
    wire = output.message.slcState
    assert output.result.ceiling is None and output.command is None and not (wire.hasCeiling or wire.hasPending or wire.hasAccepted)


def test_mapd_starts_before_the_truck_is_recognized(tmp_path):
  """In the truck's logs mapd runs 0.6 s into a drive and carParams come after 5 to 7 s. It keeps the arguments it was started with."""
  empty = structs.car.CarParams.new_message()
  for name, saved, flagged in (('hd', CAR.RAM_HD_5TH_GEN, True), ('1500', CAR.RAM_1500_5TH_GEN, False), ('nothing', None, False), ('damaged', b'x', False)):
    truck = Truck(tmp_path / name)
    if isinstance(saved, bytes):
      truck.ui.params.put('CarParamsPersistent', saved, block=True)
    elif saved is not None:
      put_cache(truck.ui.params, 'CarParamsPersistent', Truck(tmp_path / f'{name} seen', saved).cp, block=True)
    process = shadow.MapdShadowProcess()
    assert process.should_run(True, truck.ui.params, empty)
    assert ('--display-limit' in process.cmdline) is flagged, name


def test_mapd_gets_the_flag_only_for_this_truck_and_only_to_show(tmp_path, monkeypatch):
  flag, plain = [*shadow.SHADOW_COMMAND, '--display-limit'], list(shadow.SHADOW_COMMAND)

  def command(car, saved=HIS, **process_state):
    truck = Truck(tmp_path / f'{car}{len(list(tmp_path.iterdir()))}', car, saved)
    process = shadow.MapdShadowProcess()
    for name, value in process_state.items():
      setattr(process, name, value)
    assert process.should_run(True, truck.ui.params, truck.cp) and not process.should_run(False, truck.ui.params, truck.cp)
    return process.cmdline

  assert command(CAR.RAM_HD_5TH_GEN) == command(CAR.RAM_HD_5TH_GEN, HIS | {'SpeedLimitController': True}) == flag
  for car in (CAR.RAM_1500_5TH_GEN, CAR.JEEP_GRAND_CHEROKEE_2019, HYUNDAI.HYUNDAI_IONIQ_5):
    assert command(car) == command(car, HIS | {'SpeedLimitController': True}) == plain
  assert command(CAR.RAM_HD_5TH_GEN, proc=object()) == plain, 'a running mapd keeps the arguments it was started with'
  monkeypatch.setattr(dm, 'vehicle', lambda *_: NS(carFingerprint=CAR.RAM_HD_5TH_GEN, openpilotLongitudinalControl=True))
  assert command(CAR.RAM_HD_5TH_GEN) == plain, 'no guesses for speed control'
  monkeypatch.setattr(dm, 'vehicle', lambda *_: 1 / 0)
  assert command(CAR.RAM_HD_5TH_GEN) == plain, 'an error here must not stop the manager'


def test_the_start_of_a_drive_loads_nothing_heavy():
  """The manager asks in the loop that also starts the cameras and the driving model."""
  code = """import sys
from opendbc.car import structs
from openpilot.common.params import Params
from openpilot.starpilot.speed_limits import display_map as dm
assert dm.wanted(Params(), structs.car.CarParams.new_message(carFingerprint=dm.old_limit.CAR))
print('openpilot.starpilot.feature_runtime' in sys.modules)"""
  assert subprocess.run([sys.executable, '-c', code], capture_output=True, text=True, check=True).stdout.strip() == 'False'
