import { displayLocale } from "./localization.js"
import { SnapshotFeed } from "./snapshot-feed.js"
import { MarkButton, markable } from "./mark.js"
import { GxState } from "./state.js"

// Live values of the Ram 2500 HD and its last drives. Quiet, and nothing is ever sent to the truck: no alerts, no sounds.
// Everything here is read only except the Mark button, which writes a note on the comma.
export const POLL_MS = 1000
export const OLD_MS = 2000  // since the last reply: the values are marked as old
export const HOLD_MS = 4000  // and here they go
const STATES = ["current", "waiting", "off", "other-vehicle", "unavailable"]
const NUMBERS = ["speedMph", "engineRpm", "torqueLbFt", "horsepower", "boostPsi", "coolantF", "intakeF", "outsideF", "batteryVolts",
  "fuelGallons", "rangeMiles", "economyMpg", "cruiseSetMph"]
const DOORS = { driver: "Driver door", passenger: "Passenger door", rearLeft: "Rear left door", rearRight: "Rear right door" }
const optional = (value, valid) => value === null || valid(value)
const finite = value => typeof value === "number" && Number.isFinite(value)
const flag = value => typeof value === "boolean"

export function validateTruck(data) {
  const values = data?.values
  if (data?.schemaVersion !== 1 || !STATES.includes(data.state) || (data.state === "current") !== (values !== null && typeof values === "object")) {
    throw new Error("Invalid truck values")
  }
  if (values && !(NUMBERS.every(key => optional(values[key], finite)) && ["towHaul", "exhaustBrake", "locked"].every(key => optional(values[key], flag)) &&
      optional(values.gear, value => /^(P|R|N|D[1-6]?)$/.test(value)) && optional(values.cruise, value => ["active", "ready", "off"].includes(value)) &&
      optional(values.tiresPsi, list => Array.isArray(list) && list.length === 4 && list.every(finite)) &&
      optional(values.doorsOpen, list => Array.isArray(list) && list.every(door => Object.hasOwn(DOORS, door))))) throw new Error("Invalid truck values")
  return data
}

export class TruckFeed {
  constructor({ publish, unauthorized = () => {}, fetcher = (...args) => fetch(...args), now = () => performance.now(),
    later = (fn, ms) => setTimeout(fn, ms), cancel = id => clearTimeout(id) }) {
    Object.assign(this, { publish, unauthorized, fetcher, now, later, cancel })
    this.active = false
    this.generation = 0
    this.timer = this.deadline = this.request = this.aging = null
    this.receivedAt = -Infinity
  }
  start() { this.stop(); this.active = true; this.receivedAt = -Infinity; this.publish({ state: "waiting", values: null, old: false }); return this.load() }
  stop() {
    this.active = false
    this.generation++
    this.cancel(this.timer)
    this.cancel(this.deadline)
    this.cancel(this.aging)
    this.request?.abort()
    this.timer = this.deadline = this.request = this.aging = null
  }
  // Goes by the clock alone, so it also works while a request hangs.
  received(live) {
    this.receivedAt = this.now()
    this.cancel(this.aging)
    this.aging = null
    this.publish({ ...live, old: false })
    if (live.state !== "current") return
    this.aging = this.later(() => {
      this.publish({ ...live, old: true })
      this.aging = this.later(() => { this.aging = null; this.publish({ state: "unavailable", values: null, old: false }) }, HOLD_MS - OLD_MS)
    }, OLD_MS)
  }
  async load() {
    if (!this.active || this.request) return
    const generation = ++this.generation, request = this.request = new AbortController(), started = this.now()
    const finish = () => {
      this.cancel(this.deadline)
      this.deadline = this.request = null
      this.timer = this.later(() => { this.timer = null; this.load() }, Math.max(100, POLL_MS - (this.now() - started)))
    }
    // One lost reply changes nothing yet: received() marks the values and takes them away in time.
    const missed = () => { if (this.now() - this.receivedAt >= HOLD_MS) this.publish({ state: "unavailable", values: null, old: false }) }
    this.deadline = this.later(() => {
      if (generation !== this.generation) return
      this.generation++
      request.abort()
      missed()
      finish()
    }, 3000)
    try {
      const response = await this.fetcher("./api/truck/live", { signal: request.signal, cache: "no-store", credentials: "same-origin" })
      if (generation !== this.generation) return
      const body = response.ok ? await response.json() : response.status === 503 ? await response.json().catch(() => null) : null
      if (generation !== this.generation) return
      if (response.status === 401 || response.status === 503 && ["access_unavailable", "setup_required"].includes(body?.code)) {
        this.stop()
        this.unauthorized()
        return
      }
      if (!response.ok) throw new Error("Truck values are unavailable")
      const data = validateTruck(body)
      this.received({ state: data.state, values: data.values })
    } catch {
      if (generation !== this.generation) return
      missed()
    }
    finish()
  }
}

const whole = value => value.toLocaleString("en-US", { maximumFractionDigits: 0 })
const shown = (value, format = whole) => value === null || value === undefined ? "—" : format(value)
const oneDigit = value => value.toFixed(1)

// The four tires in the order in which the truck sends them. Not proven: it is the usual order, and one tire that got air fits it.
// The proof is one look at the truck's own tire page next to these four values. If its order differs, put the names in that order.
// Then set TIRES_PROVEN to true: the Dashboard puts them at the wheels and the trip log names them. Until then no page says which
// wheel is which.
export const TIRES_PROVEN = false
export const TIRE_PLACES = ["Front left", "Front right", "Rear left", "Rear right"]
export const tireName = (tire, proven = TIRES_PROVEN) => proven ? TIRE_PLACES[tire] : `Tire ${tire + 1}`

export function truckTiles(values) {
  const tires = values.tiresPsi, low = tires && Math.min(...tires), high = tires && Math.max(...tires)
  const braking = values.torqueLbFt < 0
  return [
    { id: "coolant", icon: "bi-thermometer-half", label: "Coolant", value: shown(values.coolantF), unit: "°F" },
    { id: "power", icon: "bi-speedometer", label: "Power", value: shown(values.horsepower), unit: "hp",
      note: values.torqueLbFt === null ? "" : `${braking ? "Engine braking, " : ""}${whole(Math.abs(values.torqueLbFt))} lb-ft` },
    { id: "boost", icon: "bi-wind", label: "Boost", value: shown(values.boostPsi), unit: "psi",
      note: values.intakeF === null ? "" : `Intake air ${values.intakeF} °F` },
    { id: "tires", icon: "bi-circle", label: "Tires", value: !tires ? "—" : low === high ? `${low}` : `${low}–${high}`, unit: "psi",
      note: !tires ? "" : low === high ? "All four" : "Lowest and highest" },
    { id: "outside", icon: "bi-cloud", label: "Outside", value: shown(values.outsideF), unit: "°F" },
    { id: "battery", icon: "bi-battery-charging", label: "Battery", value: shown(values.batteryVolts, oneDigit), unit: "V" },
  ]
}

export function truckModes(values) {
  const onOff = value => value === null ? "—" : value ? "On" : "Off"
  return [
    { id: "tow", label: "Tow/haul", value: onOff(values.towHaul), on: values.towHaul === true },
    { id: "exhaust", label: "Exhaust brake", value: onOff(values.exhaustBrake), on: values.exhaustBrake === true },
    { id: "cruise", label: "Cruise", on: values.cruise === "active",
      value: values.cruise === null ? "—" : values.cruise !== "active" ? values.cruise === "ready" ? "Ready" : "Off" :
        values.cruiseSetMph === null ? "On" : `${values.cruiseSetMph} mph` },
  ]
}

export function doorSummary(values) {
  const open = values?.doorsOpen ?? null, locked = values?.locked ?? null
  return { icon: locked === null ? "bi-door-closed" : locked ? "bi-lock" : "bi-unlock",
    doors: open === null ? "—" : !open.length ? "All doors closed" : `${open.map(door => DOORS[door]).join(", ")} open`,
    lock: locked === null ? "—" : locked ? "Locked" : "Unlocked" }
}

const amount = value => value === null || Number.isFinite(value)
export class LastDrivesFeed extends SnapshotFeed {
  static interval = 60000
  static endpoint = "./api/truck/drives"
  static subject = "the last drives"
  static unavailable = "The last drives are unavailable."
  static invalid = "The last drives are unavailable."
  static valid = data => data?.schemaVersion === 1 && Array.isArray(data.drives) && data.drives.length <= 20 && data.drives.every(drive => typeof drive?.routeId === "string" &&
    ["startTime", "distanceMeters", "durationSeconds"].every(key => Number.isFinite(drive[key])) && ["steeringPercent", "cruisePercent", "takeovers"].every(key => amount(drive[key])))
}

export function driveRows(last) {
  const percent = value => value === null || value === undefined ? null : Math.round(value)
  const date = seconds => seconds === null ? "Date unknown" : new Intl.DateTimeFormat(displayLocale(),
    { weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }).format(new Date(seconds * 1000))
  return (last?.drives ?? []).map(drive => ({
    id: drive.routeId, date: date(drive.startTime), miles: shown(drive.distanceMeters, meters => oneDigit(meters / 1609.344)),
    minutes: shown(drive.durationSeconds, seconds => whole(seconds / 60)),
    steering: percent(drive.steeringPercent), cruise: percent(drive.cruisePercent), takeovers: drive.takeovers ?? null,
  }))
}

const MESSAGES = {
  waiting: ["Reading the truck", "This takes a second or two."],
  off: ["The truck is off", "Values show here as soon as the key is on."],
  "other-vehicle": ["Not available for this vehicle", "This page reads the Ram 2500 HD with the Cummins engine."],
  unavailable: ["No connection to the truck", "This page keeps trying by itself."],
}

// The page itself, without any connection, so the recorded preview shows exactly the same thing.
export const TruckView = {
  name: "TruckView",
  props: { state: { type: String, required: true }, values: { type: Object, default: null }, old: { type: Boolean, default: false }, drives: { type: Array, default: () => [] } },
  computed: {
    tiles() { return truckTiles(this.values) },
    modes() { return truckModes(this.values) },
    body() { return doorSummary(this.values) },
    message() { return MESSAGES[this.state] ?? MESSAGES.unavailable },
  },
  methods: { shown },
  template: `
    <div class="gx-truck" :class="{ 'is-old': old }">
      <p v-if="old" class="gx-truck__old" role="status"><span>Old values, no reply from the comma</span></p>
      <section v-if="state !== 'current' || !values" class="gx-card gx-truck__message"><strong>{{ message[0] }}</strong><p>{{ message[1] }}</p></section>
      <template v-else>
        <section class="gx-card gx-truck__drive" aria-label="Driving">
          <div class="gx-truck__gear"><strong>{{ shown(values.gear, value => value) }}</strong><span>Gear</span></div>
          <div class="gx-truck__speed"><div><strong>{{ shown(values.speedMph) }}</strong> mph</div><div><strong>{{ shown(values.engineRpm) }}</strong> rpm</div></div>
          <dl class="gx-truck__modes"><div v-for="mode in modes" :key="mode.id" :class="{ 'is-on': mode.on }"><dt>{{ mode.label }}</dt><dd>{{ mode.value }}</dd></div></dl>
        </section>
        <section class="gx-card gx-truck__fuel" aria-label="Fuel">
          <div><span class="gx-truck__label"><i class="bi bi-fuel-pump" aria-hidden="true"></i> Fuel</span><p class="gx-truck__value"><strong>{{ shown(values.fuelGallons) }}</strong> gal</p></div>
          <div><span class="gx-truck__label">Truck's range</span><p class="gx-truck__value"><strong>{{ shown(values.rangeMiles) }}</strong> mi</p></div>
          <div><span class="gx-truck__label">Average</span><p class="gx-truck__value"><strong>{{ shown(values.economyMpg, value => value.toFixed(1)) }}</strong> mpg</p></div>
        </section>
        <div class="gx-truck__tiles">
          <section v-for="tile in tiles" :key="tile.id" class="gx-card gx-truck__tile"><span class="gx-truck__label"><i class="bi" :class="tile.icon" aria-hidden="true"></i> {{ tile.label }}</span>
            <p class="gx-truck__value"><strong>{{ tile.value }}</strong> {{ tile.unit }}</p><small v-if="tile.note">{{ tile.note }}</small></section>
        </div>
        <section class="gx-card gx-truck__doors" aria-label="Doors"><span class="gx-truck__label"><i class="bi" :class="body.icon" aria-hidden="true"></i> Doors</span>
          <p><strong>{{ body.lock }}</strong> {{ body.doors }}</p></section>
      </template>
      <section class="gx-card gx-truck__drives" aria-label="Last drives">
        <h3>Last drives</h3>
        <p v-if="!drives.length" class="gx-note">No drives read yet.</p>
        <article v-for="drive in drives" :key="drive.id">
          <header><span>{{ drive.date }}</span><span><strong>{{ drive.miles }}</strong> mi in {{ drive.minutes }} min</span></header>
          <div v-for="share in [['Steering on', drive.steering], ['Cruise on', drive.cruise]]" :key="share[0]" class="gx-truck__share"><span>{{ share[0] }}</span>
            <span class="gx-truck__bar" aria-hidden="true"><i v-if="share[1] !== null" :style="{ width: share[1] + '%' }"></i></span><strong>{{ share[1] === null ? '—' : share[1] + '%' }}</strong></div>
          <p v-if="drive.cruise">Cruise went off <strong>{{ drive.takeovers === null ? '—' : drive.takeovers }}</strong> {{ drive.takeovers === 1 ? 'time' : 'times' }} while driving</p>
        </article>
      </section>
    </div>`,
}

export const TruckPage = {
  name: "TruckPage",
  components: { GxState, MarkButton, TruckView },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true }, go: { type: Function, required: true } },
  data: () => ({ live: { state: "waiting", values: null, old: false }, last: null, marking: false }),
  created() {
    this.more = [["/truck/health", "bi-heart-pulse", "Truck health"], ["/truck/towing", "bi-truck", "Towing log"], ["/truck/fuel", "bi-fuel-pump", "Fuel"], ["/truck/longtrips", "bi-signpost-split", "Long trips"], ["/truck/parked", "bi-p-circle", "Parked"], ["/truck/service", "bi-wrench", "Service log"], ["/truck/checklist", "bi-card-checklist", "Checklist"], ["/truck/coldstarts", "bi-thermometer-snow", "Cold starts"], ["/truck/year", "bi-calendar3", "Your year"], ["/truck/hills", "bi-graph-up", "Hills"], ["/truck/engine", "bi-activity", "Engine"], ["/truck/routes", "bi-repeat", "Usual routes"], ["/truck/trends", "bi-clock-history", "Trends"]]
    this.feed = new TruckFeed({ publish: live => { this.live = live; this.marking = markable(live.state, this.marking) }, unauthorized: this.unauthorized })
    this.history = new LastDrivesFeed({ publish: update => { this.last = update.data ?? this.last }, unauthorized: this.unauthorized })
  },
  mounted() {
    if (this.mode !== "local") return
    this.visibility = () => {
      if (document.hidden) { this.feed.stop(); this.history.stop() }
      else { this.feed.start(); this.history.start() }
    }
    document.addEventListener("visibilitychange", this.visibility)
    this.visibility()
  },
  beforeUnmount() {
    if (this.visibility) document.removeEventListener("visibilitychange", this.visibility)
    this.feed.stop()
    this.history.stop()
  },
  computed: {
    drives() { return driveRows(this.last) },
  },
  template: `
    <div class="gx-view">
      <header class="gx-settings__header gx-page-header gx-truck__header"><div><h2>Truck</h2></div><div class="gx-actions"><button type="button" class="gx-btn gx-btn--tonal" @click="go('/truck/dashboard')"><i class="bi bi-speedometer2" aria-hidden="true"></i> Dashboard</button><button type="button" class="gx-btn gx-btn--tonal" @click="go('/truck/drive')"><i class="bi bi-signpost-split" aria-hidden="true"></i> Last drive</button><button type="button" class="gx-btn gx-btn--tonal" @click="go('/truck/trips')"><i class="bi bi-journal-text" aria-hidden="true"></i> Trip log</button></div></header>
      <nav class="gx-truck__more" aria-label="More about the truck"><button v-for="item in more" :key="item[0]" type="button" class="gx-btn gx-btn--tonal" @click="go(item[0])"><i class="bi" :class="item[1]" aria-hidden="true"></i> {{ item[2] }}</button></nav>
      <GxState v-if="mode !== 'local'">Truck values are available on your device.</GxState>
      <TruckView v-else :state="live.state" :values="live.values" :old="live.old" :drives="drives" />
      <MarkButton v-if="mode === 'local' && marking" />
    </div>`,
}
