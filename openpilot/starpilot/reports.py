"""Does the comma send anything to StarPilot's makers by itself? In this version: no.

False switches off, everywhere at once:
- crash reports (openpilot/system/sentry.py): each took the newest qlog along, and with it the exact position of the last minute
- usage statistics (openpilot/starpilot/analytics): miles, settings, vehicle and the nearby city, sent while parked
- the error reports of StarPort and Soloist (system/starport/bugsink_transport.py)

Crash reports are still written on the comma itself (the "crash" folder next to the drives). Logs that somebody sends from
the phone page by hand go out as before, and comma connect isn't part of this.
"""
SENT_BY_ITSELF = False
