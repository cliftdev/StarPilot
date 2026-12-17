#pragma once

#include "selfdrive/pandad/aol_protocol.h"

inline bool chrysler_aol_param(uint16_t param) {
  // 2 = Ram HD; its panda enables AOL for 2 only on the HD platform.
  return (param == 0U) || (param == 1U) || (param == 2U) || (param == 4U) || (param == 8U) || (param == 34U);
}

inline constexpr AolSafetyProfile CHRYSLER_AOL_PROFILE{9U, chrysler_aol_param, true};
