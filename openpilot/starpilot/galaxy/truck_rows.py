"""Rows for the full-screen Dashboard on the phone: ten a second, of the values that move.

Read only, like truck_live, whose one worker and one place in the `can` queue this uses. While the Dashboard is open
that worker reads ten times a second instead of once, and keeps the last few seconds for every phone together. The four
message queues below are opened with the first Dashboard and then kept, for the reason truck_live gives for its own.
"""

import time

from openpilot.starpilot.galaxy.truck_live import (BOOST, CAMERA_BUS, CRUISE, CRUISE_SPEED, ENGINE, GEAR, KM_PER_MILE, KPA_PER_PSI, SENT_BUS,
                                                   SPEED, TRANSMISSION, TRUCK_BUS, decode, _within, _word)


ROW_INTERVAL_S = .1
ROWS_KEPT = 40  # what a phone can have missed and still gets: four seconds, then its values are gone anyway
FRESH_S = .5  # everything here comes at least ten times a second
ACCELERATOR, STEERING = 0x22f, 0x276
FAST_SOURCES = {(TRUCK_BUS, address): 8 for address in (ENGINE, SPEED, TRANSMISSION, GEAR, BOOST)}
FAST_SOURCES |= {(CAMERA_BUS, CRUISE): 8, (CAMERA_BUS, CRUISE_SPEED): 8}
FAST_SOURCES |= {(TRUCK_BUS, ACCELERATOR): 1, (SENT_BUS, CRUISE): 8, (SENT_BUS, STEERING): 3}
CRUISE_SOURCES = {(bus, CRUISE): 8 for bus in (CAMERA_BUS, SENT_BUS)}
CRUISE_BYTES = CRUISE.to_bytes(4, 'little')
SERVICES = ('carState', 'carControl', 'radarState', 'drivingModelData')

BRAKE_PEDAL_MAX = 2000  # the hardest press recorded so far
GAS_MAX_NM, BRAKE_MAX = 850, 3.5  # the most openpilot may ask for here
TORQUE_LIMIT = 361  # and the steering box faults above this
LANE_LINE_MIN_PROB = .5
MPH_PER_MPS, FEET_PER_M, INCHES_PER_M = 2.2369363, 3.2808399, 39.370079
ROW_KEYS = ('speedMph', 'gear', 'engineRpm', 'torqueLbFt', 'horsepower', 'boostPsi', 'cruise', 'cruiseSetMph', 'youBrake', 'youGas', 'autoBrake', 'autoGas',
            'autoPedals', 'steers', 'asked', 'given', 'left', 'right', 'laneLeftIn', 'laneRightIn', 'aheadFt', 'aheadMph', 'gapS', 'closingMph')


def request(frame):
  """(gas in Nm or None, brake in m/s2 or None) of one cruise message."""
  return (((frame[0] & 0x1f) << 8 | frame[1]) * .25 - 500 if frame[0] & 0x80 else None,
          ((frame[2] & 0x0f) << 8 | frame[3]) * .004885 - 16 if frame[4] & 0x70 else None)


def _percent(value, most):
  return min(100, max(0, round(value / most * 100)))


def project(frames, messages, pedals):
  """One row. frames: fresh ones, {(bus, address): bytes}. messages: fresh ones by name. pedals: Pedals.who for a state of the cruise.

  What isn't known is None, never zero.
  """
  row = dict.fromkeys(ROW_KEYS)
  values = decode(frames)
  row |= {key: values[key] for key in ('gear', 'engineRpm', 'torqueLbFt', 'horsepower', 'cruise', 'cruiseSetMph')}
  if (boost := frames.get((TRUCK_BUS, BOOST))) and boost[6] < 0xfe:
    row['boostPsi'] = round(boost[6] / KPA_PER_PSI, 1)
  if speed := frames.get((TRUCK_BUS, SPEED)):
    row['speedMph'] = _within(_word(speed, 4) * .0078125 / KM_PER_MILE, 0, 130, 1)
    row['youBrake'] = _percent((speed[2] & 0x0f) << 8 | speed[3], BRAKE_PEDAL_MAX)
  if accelerator := frames.get((TRUCK_BUS, ACCELERATOR)):
    row['youGas'] = _percent(accelerator[0], 250)

  if values['cruise'] == 'active' and (sent := frames.get((SENT_BUS, CRUISE))):
    gas, brake = request(sent)
    row['autoPedals'] = pedals('active')
    row['autoGas'], row['autoBrake'] = _percent(gas or 0, GAS_MAX_NM), _percent(-(brake or 0), BRAKE_MAX)

  control, car, radar, model = (messages.get(name) for name in ('carControl', 'carState', 'radarState', 'drivingModelData'))
  if control is not None:
    row['steers'] = bool(control.latActive)
    if row['steers']:
      row['asked'] = round(control.actuators.torque * TORQUE_LIMIT)
      if steering := frames.get((SENT_BUS, STEERING)):
        row['given'] = ((steering[1] & 0x07) << 8 | steering[2]) - 1024
  if car is not None:
    row['left'], row['right'] = bool(car.leftBlinker), bool(car.rightBlinker)
  if model is not None:
    lines = model.laneLineMeta
    if min(lines.leftProb, lines.rightProb) >= LANE_LINE_MIN_PROB:
      row['laneLeftIn'], row['laneRightIn'] = round(-lines.leftY * INCHES_PER_M), round(lines.rightY * INCHES_PER_M)
  if radar is not None and radar.leadOne.present:
    lead = radar.leadOne
    row['aheadFt'], row['aheadMph'] = round(lead.dRel * FEET_PER_M), round(max(0, lead.vLead) * MPH_PER_MPS, 1)
    row['closingMph'] = round(-lead.vRel * MPH_PER_MPS, 1)
    if row['speedMph'] is not None and row['speedMph'] >= 10:
      row['gapS'] = round(lead.dRel / (row['speedMph'] / MPH_PER_MPS), 1)
  return row


class Messages:
  """The newest message of each service, by when it arrived here. Only the newest one is ever unpacked."""

  def __init__(self, clock=time.monotonic):
    from openpilot.cereal import messaging

    self.messaging, self.clock = messaging, clock
    self.sockets = {name: messaging.sub_sock(name, conflate=True) for name in SERVICES}
    self.latest = {}

  def forget(self):
    """What waited in the queues since the last Dashboard is old, whenever it is read."""
    for socket in self.sockets.values():
      socket.receive(non_blocking=True)
    self.latest = {}

  def sample(self):
    now = self.clock()
    for name, socket in self.sockets.items():
      if (raw := socket.receive(non_blocking=True)) is not None:
        event = self.messaging.log_from_bytes(raw)
        # carControl says that something is wrong elsewhere with this; whether openpilot steers is right all the same.
        self.latest[name] = now, getattr(event, name) if event.valid or name == 'carControl' else None
    return {name: message for name, (arrived, message) in self.latest.items() if message is not None and now - arrived <= FRESH_S}
