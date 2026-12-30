import { validReport } from "./drive-report.js"

// Changes the open Dashboard to the report of the drive when the truck is parked, and back as soon as the gear leaves Park.
// The comma can go dark a moment after Park. So the report is fetched while the truck still rolls slowly, it is complete before it is
// shown, and from then on it needs no connection. No sound, and never over something the driver has just touched.
export const MIN_MILES = 2 // moving the truck is no drive
export const SLOW_MPH = 10, FAR_MPH = 25
export const LATEST_MS = 1500 // so long after Park the newest version may still come. After that the one from just before is shown.
export const TOUCHED_MS = 5000
export const DARK_MS = 10000 // no answer for so long while the truck stood: it was switched off before the phone heard of Park
const ASK_MS = 3000

export class ParkReport {
  constructor({ publish, fetcher = (...args) => fetch(...args), now = () => performance.now(), later = (fn, ms) => setTimeout(fn, ms), cancel = id => clearTimeout(id) }) {
    Object.assign(this, { publish, fetcher, now, later, cancel })
    this.touchedAt = this.parkedAt = -Infinity
    this.made = 0
    this.leave()
  }
  leave() {
    this.parked = this.refused = this.standing = this.dark = false
    this.request?.abort()
    this.request = this.data = null
    this.show(null)
  }
  // The comma counts its reports from one again each time it starts, so the number alone could be the one from the drive before.
  known({ drive, made }) { Object.assign(this, { drive, made }) }
  knows({ drive, made }) { return drive === this.drive && made === this.made }
  show(data) {
    if (data === this.shown) return
    this.shown = data
    this.publish(data)
  }
  // Everything the Dashboard hears from the comma: whether the truck sends anything, its newest row, and which report there is.
  received({ state, rows, report }) {
    const row = rows.at(-1)
    this.cancel(this.silence)
    this.silence = this.later(() => { this.dark = true; this.look() }, DARK_MS)
    this.dark = false
    if (row?.gear && row.gear !== "P") {
      if (this.parked || this.shown) {
        this.leave()
        if (report) this.known(report) // out of date now, the next Park gets a newer one
      }
      this.standing = (row.speedMph ?? 1) < .5
      if (row.speedMph > FAR_MPH) this.data = null // from an earlier slow stretch, long out of date by the next Park
    } else if ((row?.gear === "P" || state === "off" && this.data) && !this.parked) {
      this.parked = true
      this.parkedAt = this.now()
      this.refused = this.now() - this.touchedAt < TOUCHED_MS
      this.cancel(this.waiting)
      this.waiting = this.later(() => this.look(), LATEST_MS)
    }
    if (report && report.miles >= MIN_MILES && !this.knows(report) && (this.parked || row && row.speedMph !== null && row.speedMph < SLOW_MPH)) this.load(report)
    this.look()
  }
  look() {
    if (this.refused || !this.data) return
    if (this.shown || this.parked && (this.data.drive.parked || this.now() - this.parkedAt >= LATEST_MS) ||
      this.dark && this.standing && this.now() - this.touchedAt >= DARK_MS) this.show(this.data)
  }
  async load({ drive, made }) {
    if (this.request) return
    const request = this.request = new AbortController(), deadline = this.later(() => request.abort(), ASK_MS)
    try {
      const zone = encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC")
      const response = await this.fetcher(`./api/truck/trips/report?timezone=${zone}&drive=${encodeURIComponent(drive)}`, { signal: request.signal, cache: "no-store", credentials: "same-origin" })
      const data = response.ok ? await response.json() : null
      if (request === this.request && validReport(data) && data.report) {
        this.data = data
        this.known({ drive, made })
        this.look()
      }
    } catch {} finally { // the next answer asks again
      this.cancel(deadline)
      if (request === this.request) this.request = null
    }
  }
  touch() {
    if (this.shown) return
    this.touchedAt = this.now()
    if (this.parked) this.refused = true
  }
  // Back to the Dashboard by hand. Not again for this Park.
  close() {
    this.refused = true
    this.show(null)
  }
  stop() {
    for (const timer of [this.silence, this.waiting]) this.cancel(timer)
    this.request?.abort()
    this.request = null
  }
}
