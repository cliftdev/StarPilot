"""Ram HD dash LKA switch default, enrolled once the vehicle is identified."""

import os

from opendbc.car.chrysler.aol_contract import lkas_button_supported

# Pause steering: cruise MAIN arms AOL steering and the dash LKA switch pauses and resumes it,
# as the truck behaved on sunnypilot (MADS with MadsMainCruiseAllowed=1).
RAM_HD_LKAS_DEFAULT = 3


def enroll_lkas_default(cp, params) -> bool:
  """Write the default only when no LKAS assignment was ever saved; never replace a saved choice."""
  if not lkas_button_supported(cp):
    return False
  if params.get('LKASButtonControl') is None and not os.path.lexists(params.get_param_path('LKASButtonControl')):
    params.put('LKASButtonControl', RAM_HD_LKAS_DEFAULT, block=True)
    return True
  return False
