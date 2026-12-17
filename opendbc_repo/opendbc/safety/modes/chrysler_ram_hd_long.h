#pragma once

// RamPilot gas/brake for the Ram 2500 HD (safety param RAM_HD | 32, DEBUG firmware only).
//
// The truck's camera keeps running its own adaptive cruise and sends DAS_3 (0x1F4) on bus 2: on/off, availability,
// faults, standstill and collision-brake bits, its counter. While openpilot may control the pedals, the host stages
// an engine-torque or brake request (a DAS_3 on bus 0), and as each camera frame is forwarded the panda writes only
// the request fields into it, keeps everything else from the camera, and recomputes the checksum. The truck sees one
// continuous 50 Hz stream with the camera's counters. If the host stops staging, if openpilot may not control, or if
// the camera is in any state we never replace (collision braking, standstill, faults, unknown bits, a brake request
// beyond -3.5 m/s^2), the camera's frame goes through unchanged.

#if defined(ALLOW_DEBUG) && !defined(STM32F4)

#define CHRYSLER_RAM_HD_LONG_PARAM 32U
#define CHRYSLER_RAM_HD_LONG_STALE_US 50000U  // a staged request is good for 2.5 camera frames

// request limits (raw DAS_3 units)
#define CHRYSLER_RAM_HD_TORQUE_RAW_MIN 1400U   // -150 Nm (0.25 Nm/bit, -500 offset); the camera uses -87 Nm
#define CHRYSLER_RAM_HD_TORQUE_RAW_MAX 5400U   // 850 Nm; the camera uses up to 822 Nm
#define CHRYSLER_RAM_HD_DECEL_RAW_MIN 2559U    // -3.5 m/s^2 (0.004885 m/s^2/bit, -16 offset)
#define CHRYSLER_RAM_HD_DECEL_RAW_ZERO 3275U   // 0 m/s^2
#define CHRYSLER_RAM_HD_DECEL_RAW_NONE 4093U   // 3.994 m/s^2: no brake request

// request fields the host may change: torque flag + torque (bytes 0-1), DISABLE_FUEL_SHUTOFF + decel (bytes 2-3),
// ACC_DECEL_REQ (byte 4)
static const uint8_t chrysler_ram_hd_long_mask[8] = {0x9FU, 0xFFU, 0x8FU, 0xFFU, 0x70U, 0x00U, 0x00U, 0x00U};

static bool chrysler_ram_hd_long = false;
static bool chrysler_ram_hd_long_pending = false;
static uint32_t chrysler_ram_hd_long_pending_ts = 0U;
static uint8_t chrysler_ram_hd_long_request[8];

static unsigned int chrysler_ram_hd_torque_raw(const uint8_t *d) { return (((unsigned int)d[0] & 0x1FU) << 8) | d[1]; }
static unsigned int chrysler_ram_hd_decel_raw(const uint8_t *d) { return (((unsigned int)d[2] & 0xFU) << 8) | d[3]; }
static unsigned int chrysler_ram_hd_decel_req(const uint8_t *d) { return ((unsigned int)d[4] >> 4) & 0x7U; }

static void chrysler_ram_hd_long_init(uint16_t param) {
  chrysler_ram_hd_long = (chrysler_platform == CHRYSLER_RAM_HD) && ((param & CHRYSLER_RAM_HD_LONG_PARAM) != 0U);
  chrysler_ram_hd_long_pending = false;
  chrysler_ram_hd_long_pending_ts = 0U;
  for (int i = 0; i < 8; i++) { chrysler_ram_hd_long_request[i] = 0U; }
}

// The request itself: exactly one of torque (flag, no brake), brake (no flag, decel in [-3.5, 0]) or coast (neither).
static bool chrysler_ram_hd_request_valid(const uint8_t *d) {
  const bool torque_flag = (d[0] & 0x80U) != 0U;
  const unsigned int torque = chrysler_ram_hd_torque_raw(d);
  const unsigned int decel = chrysler_ram_hd_decel_raw(d);
  const unsigned int decel_req = chrysler_ram_hd_decel_req(d);
  bool valid = (torque >= CHRYSLER_RAM_HD_TORQUE_RAW_MIN) && (torque <= CHRYSLER_RAM_HD_TORQUE_RAW_MAX);
  if (decel_req == 1U) {
    valid = valid && !torque_flag && (decel >= CHRYSLER_RAM_HD_DECEL_RAW_MIN) && (decel <= CHRYSLER_RAM_HD_DECEL_RAW_ZERO);
  } else {
    valid = valid && (decel_req == 0U) && (decel == CHRYSLER_RAM_HD_DECEL_RAW_NONE);
  }
  return valid;
}

// The camera's frame must be in a state we know and may replace.
static bool chrysler_ram_hd_camera_replaceable(const CANPacket_t *msg) {
  const uint8_t *d = msg->data;
  const unsigned int decel_req = chrysler_ram_hd_decel_req(d);
  const bool known_bits_only = ((d[2] & 0x40U) == 0U) && ((d[4] & 0x80U) == 0U) && ((d[5] & 0x3FU) == 0U) &&
                               ((d[6] & 0x0CU) == 0U);
  const bool acc_on = ((d[2] & 0x30U) == 0x30U) && ((d[5] & 0xC0U) == 0U);  // available, active, not faulted
  const bool no_stop_go = (d[0] & 0x60U) == 0U;                            // ACC_STANDSTILL, ACC_GO
  const bool no_collision_prep = (d[6] & 0x01U) == 0U;                     // COLLISION_BRK_PREP
  const bool stock_brake_ok = (decel_req == 0U) ||
                              ((decel_req == 1U) && (chrysler_ram_hd_decel_raw(d) >= CHRYSLER_RAM_HD_DECEL_RAW_MIN));
  return (GET_LEN(msg) == 8U) && (chrysler_get_checksum(msg) == chrysler_compute_checksum(msg)) && known_bits_only &&
         acc_on && no_stop_go && no_collision_prep && stock_brake_ok;
}

// The stock cruise owns longitudinal state (also under AOL, which grants the host only the lateral axis on this
// truck), so permission is: stock ACC engaged since its last rising edge without a brake press (controls_allowed,
// pcm_cruise_check), openpilot engaged (heartbeat), and no gas press.
static bool chrysler_ram_hd_long_allowed(void) {
  return chrysler_ram_hd_long && controls_allowed && heartbeat_engaged && !gas_pressed_prev && !brake_pressed &&
         !relay_malfunction && !safety_rx_checks_invalid;
}

static bool chrysler_ram_hd_uses_slot(const CANPacket_t *msg) {
  return chrysler_ram_hd_long && (msg->addr == CHRYSLER_RAM_HD_DAS_3);
}

// Host -> panda: keep the newest valid request; anything else clears it (the camera's frames then pass unchanged).
static bool chrysler_ram_hd_stage_tx(const CANPacket_t *msg) {
  bool staged = false;
  if (chrysler_ram_hd_uses_slot(msg)) {
    staged = (msg->bus == 0U) && (GET_LEN(msg) == 8U) && chrysler_ram_hd_long_allowed() &&
             (chrysler_get_checksum(msg) == chrysler_compute_checksum(msg)) && chrysler_ram_hd_request_valid(msg->data);
    chrysler_ram_hd_long_pending = staged;
    if (staged) {
      for (int i = 0; i < 8; i++) { chrysler_ram_hd_long_request[i] = msg->data[i]; }
      chrysler_ram_hd_long_pending_ts = microsecond_timer_get();
    }
  }
  return staged;
}

// Camera -> truck: forward the camera's frame, with the staged request written in when everything allows it.
static bool chrysler_ram_hd_das_3_output(const CANPacket_t *msg, CANPacket_t *output, bool *replaced) {
  if (chrysler_ram_hd_uses_slot(msg) && (msg->bus == 2U)) {
    const uint32_t now = microsecond_timer_get();
    const bool fresh = chrysler_ram_hd_long_pending &&
                       (safety_get_ts_elapsed(now, chrysler_ram_hd_long_pending_ts) <= CHRYSLER_RAM_HD_LONG_STALE_US);
    if (!fresh) {
      chrysler_ram_hd_long_pending = false;
    }
    if (fresh && chrysler_ram_hd_long_allowed() && chrysler_ram_hd_camera_replaceable(msg)) {
      CANPacket_t candidate = *msg;
      for (int i = 0; i < 7; i++) {
        candidate.data[i] = (uint8_t)((msg->data[i] & (uint8_t)~chrysler_ram_hd_long_mask[i]) |
                                      (chrysler_ram_hd_long_request[i] & chrysler_ram_hd_long_mask[i]));
      }
      if (chrysler_ram_hd_request_valid(candidate.data)) {
        candidate.data[7] = (uint8_t)chrysler_compute_checksum(&candidate);
        *output = candidate;
        *replaced = true;
      }
    }
  }
  return false;  // never block the camera's frame: unchanged unless replaced above
}

#endif
