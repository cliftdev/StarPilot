"""Ram HD, display only: the limit sign takes the map's more willing answer (mapd --display-limit, mapd_repo/display_limit.go).

mapd names a road only while no other one is near, because its answer may drive a speed control. On this truck's drives another road was
near for 60% of the driving. The willing answer is less strict (its rules are in display_limit.go). It is a number for a sign and names
no road, so nothing else may have it: the road's name, the preview of the next limit and every car whose speed
can follow the map go on with the strict answer (map_source.py, map_observation.py), which mapd and Python work out as before.
"""
import hashlib
import json
from dataclasses import replace

from openpilot.starpilot.speed_limits import acceptance as acc
from openpilot.starpilot.speed_limits import map_source as ms
from openpilot.starpilot.speed_limits import old_limit
from openpilot.starpilot.speed_limits.map_observation import repair_legacy_map_speed

NOT_COMPUTED = 'notComputed'  # mapd runs without the flag, or its display matching failed
MOST_MPS = 56.0  # 125 mph, as displayMostMps in display_limit.go: above it is a typing error on the map
OTHER_ROAD_NS = 2_000_000_000


def vehicle(params, CP):
  """The manager starts mapd half a second into a drive, five seconds before the vehicle is recognized. Until then the last known one counts.

  A wrong guess does no harm: the flag only fills two extra fields, and on another car nobody reads them (old_limit.applies).
  """
  if getattr(CP, 'carFingerprint', None):
    return CP
  from opendbc.car.structs import car
  from openpilot.cereal import messaging
  from openpilot.starpilot.schema_cache import get_cache
  saved = get_cache(params, 'CarParamsPersistent')
  return None if saved is None else messaging.log_from_bytes(saved, car.CarParams)


def wanted(params, CP) -> bool:
  """For the manager, asked before every start of mapd: may it work out the willing answer? Never fails.

  Nothing heavy may be loaded here: the loop that asks also starts the cameras and the driving model. So this looks at the same thing as
  slc_runtime_settings, which never controls the speed of a car whose pedals openpilot doesn't have, without its imports (0.3 s here,
  more than a second on the comma).
  """
  try:
    CP = vehicle(params, CP)
    return CP is not None and old_limit.applies(CP, not CP.openpilotLongitudinalControl)
  except Exception:
    return False


def willing_frame(road, frame: ms.MapFrame) -> tuple[ms.MapFrame, bool]:
  """The message as if the willing answer were its match, for MapTracker's checks of order and age; and whether there is one."""
  status = str(road.displayLimitStatus)
  known = {'limit': 'matchedLimit', 'noLimit': 'matchedNoLimit'}.get(status)
  speed = float(road.displayLimit) if known == 'matchedLimit' else 0.0
  if known is None or not speed <= MOST_MPS:
    lost = frame.status if frame.status in ms.LOSSES else 'noMatch'
    return replace(frame, event_valid=False, status=lost, speed_mps=0.0, tile_loaded=False, way_id=0), status != NOT_COMPUTED
  # way_id 1 stands for "some road": which one isn't known, and it leaves this file nowhere.
  return replace(frame, event_valid=True, status=known, speed_mps=speed, tile_loaded=True, way_id=1, way_selection='current'), True


class DisplayMap:
  def __init__(self):
    self.reset()

  def reset(self) -> None:
    self.tracker = ms.MapTracker()
    self.no_limit = False  # the road is known and the map has no limit for it
    self.willing = False  # mapd works it out; without it the strict answer goes on
    self._other_ns: int | None = None  # since when mapd says that the last limit isn't around any more

  def other_road(self, now_boot_ns: int) -> bool:
    """The last number isn't this road's. After 2 seconds: on this truck's drives it never came back then."""
    return self._other_ns is not None and now_boot_ns - self._other_ns >= OTHER_ROAD_NS

  def step(self, strict: acc.Observation, road, frame: ms.MapFrame | None, *, strict_no_limit: bool, received: bool, now_boot_ns: int,
           transport_alive: bool, drive_session: str, car_fingerprint: str) -> acc.Observation:
    """The sign's answer. road is the message that frame was copied from; strict is what everything else gets."""
    if received and frame is not None:
      frame, self.willing = willing_frame(road, frame)
      other = self.willing and road.displayOtherRoad  # an older mapd never says so: then the hold is as long as it was
      self._other_ns = None if not other else now_boot_ns if self._other_ns is None else self._other_ns
    evidence = self.tracker.step(frame, received=received, now_boot_ns=now_boot_ns, transport_alive=transport_alive)
    if not self.willing:
      self.no_limit = strict_no_limit
      return strict if strict.candidate is None or strict.candidate.speed_mps <= MOST_MPS else ms.UNKNOWN
    self.no_limit = evidence.kind == 'matched_no_limit_unqualified'
    if evidence.kind != 'matched_limit_unqualified':
      return evidence.observation
    speed = repair_legacy_map_speed(evidence.speed_mps)
    identity = hashlib.sha256(json.dumps((drive_session, car_fingerprint, 'display', speed), separators=(',', ':')).encode()).hexdigest()
    return acc.Observation(acc.ObservationKind.VALID, acc.Candidate('map',
      acc.ObservationIdentity(acc.IdentityKind.GEOGRAPHIC, value=identity), speed))
