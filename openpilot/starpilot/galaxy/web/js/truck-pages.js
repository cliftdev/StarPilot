import { displayLocale } from "./localization.js"
import { SnapshotFeed } from "./snapshot-feed.js"
import { GxState } from "./state.js"
import { TOW_ENGINE, TowEngine } from "./tow-engine.js"
import { TowWeight, WEIGHT, sound } from "./tow-weight.js"
import { TrailerPick } from "./trailer-pick.js"
import { duration, scale, shortDay, tripName } from "./trips.js"
import { TruckFeed, tireName } from "./truck.js"

// Truck health, Towing log and Fuel: what the drives say about the truck, for looking at in Park. Quiet: no alerts, no reminders, no badges.
// Something unusual is only a line of text on its page. What isn't known shows a dash, never a zero.
// Only three things can be changed, and only while parked and directly connected: the price of a gallon, what the pump showed at a fill-up, and which trailer was on.
const finite = value => typeof value === "number" && Number.isFinite(value)
export const known = value => value !== null && value !== undefined

// ---- What the comma may answer. "?" also allows null, a list has one kind of item.
const DAY = /^\d{4}-\d{2}-\d{2}$/, TIME = /^([01]\d|2[0-3]):[0-5]\d$/
const SIMPLE = { number: finite, text: value => typeof value === "string" && value.length < 200, flag: value => typeof value === "boolean",
  day: value => DAY.test(value), time: value => TIME.test(value) }
export function fits(value, shape) {
  if (typeof shape === "string") return shape.endsWith("?") ? value === null || SIMPLE[shape.slice(0, -1)](value) : SIMPLE[shape](value)
  if (Array.isArray(shape)) return Array.isArray(value) && value.length <= 1000 && value.every(item => fits(item, shape[0]))
  if (shape.maybe) return value === null || fits(value, shape.maybe)
  return value !== null && typeof value === "object" && Object.entries(shape).every(([key, inner]) => Object.hasOwn(value, key) && fits(value[key], inner))
}
const maybe = shape => ({ maybe: shape })
const temperature = { usual: "number?", drives: "number", change: "number?", highest: "number?", highestDay: "day?", highestTow: "flag", weeks: [{ usual: "number?", highest: "number?" }] }
const peak = maybe({ value: "number", day: "day" })
const HEALTH = {
  weeks: ["day"], tireWeeks: ["day"], coolant: { ...temperature, hotter: "number" }, oilTemperature: temperature, transmission: temperature,
  tires: { needed: "number", rows: [{ psi: "number?", last: "day?", state: "text", starts: "number", before: "number?", drop: "number?", since: "day?", changed: "day?", added: "flag?", points: [["number"]] }] },
  oil: maybe({ life: "number", miles: "number", hours: "number?", changed: "day?", left: "number?", pressure: "text?", pressureChange: "number?" }),
  battery: { charging: "number?", verdict: "text?", start: "number?", lowest: "number?", lowestDay: "day?", starts: "number", weeks: [{ charging: "number?", start: "number?" }] },
  fluid: maybe({ percent: "number", filled: "day?", used: "number?", usedMiles: "number?", weeks: ["number?"] }),
  filter: maybe({ step: "number", every: "number?", ago: "number?", cleanings: [{ first: "day", last: "day", seconds: "number", miles: "number", drives: "number", open: "flag" }] }),
  peaks: { horsepowerMax: peak, torqueMaxLbFt: peak, boostMaxPsi: peak, rpmMax: peak },
  all: { drives: "number", miles: "number", seconds: "number", odometer: "number?", idlePercent: "number?", cruisePercent: "number?", gears: maybe(["number"]) },
}
const TOWED = Object.fromEntries(["mpg", "cost", "averageMph", "seconds", "gallons", "idleSeconds", "brakingSeconds", "hardSeconds", "coolantF", "outsideF", "coolantMaxF", "oilMaxF",
  "transmissionMaxF", "boostMaxPsi", "torqueMaxLbFt", "horsepowerMax", "speedMaxMph"].map(key => [key, "number?"]))
const TOWING = { count: "number", miles: "number", mpg: "number?", without: "number?", seconds: "number?", gallons: "number?", cost: "number?", brakingSeconds: "number?",
  coolantMaxF: "number?", oilMaxF: "number?", transmissionMaxF: "number?", boostMaxPsi: "number?", horsepowerMax: "number?", torqueMaxLbFt: "number?",
  now: "number?", engine: TOW_ENGINE, weight: maybe({ ...WEIGHT.maybe, day: "day", behind: "number?" }), trailers: [{ id: "number", name: "text", count: "number", miles: "number", mpg: "number?", last: "day?" }],
  drives: [{ id: "text", trailer: "number?", day: "day", time: "time?", miles: "number", driveMiles: "number", gears: maybe(["number"]), ...TOWED }] }
const DRIVE = { id: "text", day: "day", time: "time?", miles: "number", mpg: "number?", gallons: "number?", cost: "number?", tow: "flag" }
const PERIOD = { start: "day", end: "day", miles: "number", gallons: "number?", mpg: "number?", cost: "number?", towMiles: "number" }
const SHARE = { miles: "number", mpg: "number?" }
const LEFT = maybe({ with: "text", name: "text?", own: "flag", miles: "number", low: "number", high: "number", quarter: "number?", mpg: "number", milesSeen: "number", drives: "number" })
const FUEL = {
  range: maybe({ gallons: "number", day: "day", now: LEFT, other: LEFT, unknown: maybe({ with: "text", name: "text?" }), lowest: "number" }),
  price: maybe({ now: "number", since: "day", first: "day" }), miles: "number", gallons: "number?", mpg: "number?", cost: "number?", off: SHARE, on: SHARE,
  weeks: [PERIOD], months: [PERIOD], tanks: [{ day: "day", drive: "text", added: "number", pump: "number?", counted: "number?", compared: "text?", miles: "number?", gallons: "number?", mpg: "number?", cost: "number?", current: "flag" }],
  pump: maybe({ count: "number", ratio: "number", mpg: "number?" }),
  speeds: [{ from: "number", to: "number", off: SHARE, on: SHARE }], outside: [{ from: "number?", to: "number?", miles: "number", mpg: "number?" }],
  lengths: [{ from: "number", to: "number?", drives: "number", mpg: "number?" }],
  warmUp: maybe({ starts: "number", gallons: "number", each: "number", cost: "number?", seconds: "number", miles: "number", mpg: "number?", warmMpg: "number?" }),
  idle: maybe({ seconds: "number", gallons: "number?", percent: "number?", cost: "number?" }), best: maybe(DRIVE), worst: maybe(DRIVE), drives: [DRIVE], count: "number",
}
const FOUR = data => data.health.tires.rows.length === 4 && data.health.tires.rows.every(row => row.points.every(point => point.length === 2))
export const valid = (name, shape, more = () => true) => data => data?.schemaVersion === 1 && ["ready", "reading", "other-vehicle"].includes(data.state) &&
  fits(data, { pending: "number", since: "day?", until: "day?", [name]: maybe(shape) }) && (data[name] === null || known(data.since) && more(data))
export const validHealth = valid("health", HEALTH, FOUR), validTowing = valid("towing", TOWING, data => sound(data.towing.weight)), validFuel = valid("fuel", FUEL, data => data.fuel.weeks.length > 0 && data.fuel.months.length > 0)

// A drive is added once, in Park. So there is little to ask for: a look when the page opens, and every five minutes.
const zone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"
// more: what else the comma is asked, for example which trip.
export const pageFeed = (name, check, more = {}) => class extends SnapshotFeed {
  static interval = 300000
  static subject = "this page"
  static unavailable = "This page is unavailable."
  static invalid = "This page is unavailable."
  static valid = check
  static get endpoint() { return `./api/truck/${name}?${new URLSearchParams({ timezone: zone(), ...more })}` }
  static again = 5000  // after a lost answer it doesn't wait for the next look
  // A tap can come while the numbers after the tap before are still on their way. They show the choice before, so it asks once more.
  async load() {
    if (this.request !== null) { this.missed = true; return }
    do { this.missed = false; await super.load() } while (this.missed && this.active)
    this.cancelTimer(this.retry)
    this.retry = this.active && this.status === "unavailable" ? this.later(() => this.load(), this.constructor.again) : null
  }
  stop() { this.cancelTimer(this.retry); super.stop() }
}

// ---- Writing numbers
export const number = (value, digits = 0) => known(value) ? value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits }) : "—"
export const money = value => !known(value) ? "—" : value < 99.995 ? "$" + value.toFixed(2) : "$" + number(value)
// What a pump shows: up to three decimals. undefined: can't be right, or nothing there.
export const parseGallons = text => { const value = text.trim().replace(",", "."); return /^\d{1,2}(\.\d{0,3})?$/.test(value) && Number(value) >= 1 && Number(value) <= 60 ? Number(value) : undefined }
export const cents = (cost, miles) => known(cost) && miles > 0 ? number(cost / miles * 100) : "—"
export const short = seconds => !known(seconds) ? "—" : seconds < 100 ? `${seconds} s` : seconds < 6000 ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}` : duration(seconds)
export const onDay = day => known(day) ? shortDay({ day }) : ""
export const days = (first, last) => first === last ? onDay(first) : `${onDay(first)} to ${onDay(last)}`
export const percent = value => `${Math.max(0, Math.min(100, value))}%`
export const degrees = value => known(value) ? number(value) : "—"

// ---- Charts
// Two dots a week with a band between them: the usual value and the highest, or charging and the lowest at a start.
export const WeekDots = {
  props: { weeks: { type: Array, required: true }, items: { type: Array, required: true }, step: { type: Number, default: 10 }, label: { type: String, required: true } },
  computed: {
    range() { return scale(this.items.flatMap(item => [item.main, item.other]), this.step) },
    dots() {
      const width = 316 / this.weeks.length
      return this.items.map((item, index) => ({ index, x: 34 + width * (index + .5), main: known(item.main) ? this.y(item.main) : null, other: known(item.other) ? this.y(item.other) : null,
        name: this.weeks.length > 5 && (this.weeks.length - 1 - index) % 3 ? "" : onDay(this.weeks[index]) }))
    },
  },
  methods: { known, y(value) { return 8 + (this.range.high - value) / (this.range.high - this.range.low) * 106 } },
  template: `<svg v-if="range" class="gx-facts__chart" viewBox="0 0 356 142" role="img" :aria-label="label"><g v-for="tick in range.ticks" :key="tick"><line x1="34" x2="350" :y1="y(tick)" :y2="y(tick)" class="is-grid" /><text x="26" :y="y(tick) + 4" text-anchor="end">{{ tick }}</text></g>
    <g v-for="dot in dots" :key="dot.index"><line v-if="known(dot.main) && known(dot.other)" :x1="dot.x" :x2="dot.x" :y1="dot.main" :y2="dot.other" class="is-span" /><circle v-if="known(dot.other)" :cx="dot.x" :cy="dot.other" r="4.5" class="is-high" /><circle v-if="known(dot.main)" :cx="dot.x" :cy="dot.main" r="6" class="is-usual" />
      <text v-if="dot.name" :x="dot.x" y="139" text-anchor="middle">{{ dot.name }}</text></g></svg>`,
}

export const Gears = {
  props: { gears: { type: Array, required: true } },
  computed: { shares() { const all = this.gears.reduce((sum, item) => sum + item, 0); return this.gears.map((item, index) => ({ gear: index + 1, share: all ? item * 100 / all : 0 })) } },
  methods: { percent },
  template: `<div class="gx-facts__gears" role="group" aria-label="Time in each gear"><p v-for="item in shares" :key="item.gear"><span>{{ item.gear }}</span><i><b :style="{ height: percent(item.share) }"></b></i><small>{{ Math.round(item.share) }}%</small></p></div>`,
}

// ---- Truck health
// What the comma found for a tire: low (much less than a few starts ago), leak (goes on falling), lowered (fell and holds still, until the air is back), early, steady, unknown.
const tireNames = numbers => numbers.length === 4 ? "All four tires" : `Tire${numbers.length > 1 ? "s" : ""} ${numbers[0] + 1}${numbers.slice(1).map((number, index) => (index === numbers.length - 2 ? " and " : ", ") + (number + 1)).join("")}`
export const tirePsi = row => row.state === "unknown" ? "—" : number(row.psi)
export function tireTitle({ rows }) {
  const having = state => rows.flatMap((row, index) => row.state === state ? [index] : []), one = (list, single, more) => `${tireNames(list)} ${list.length === 1 ? single : more}`
  const low = having("low"), leak = having("leak"), lowered = having("lowered"), unknown = having("unknown")
  if (low.length === 1) return `${tireNames(low)}: ${rows[low[0]].psi} psi now, ${rows[low[0]].before} before`
  if (low.length) return one(low, "", "are lower than before")
  if (leak.length) return one(leak, "is losing air", leak.length === 4 ? "are losing air slowly" : "are losing air")
  if (unknown.length === 4) return "Tire pressure unknown"
  if (lowered.length) return `${one(lowered, "is", "are")} lower ${new Set(lowered.map(index => rows[index].since)).size === 1 ? "since " + onDay(rows[lowered[0]].since) : "than before"}`
  if (unknown.length) return `${one(unknown, "is", "are")} unknown`
  return rows.some(row => row.state === "steady") ? "No slow leak seen" : "Too early to see a leak"
}
// Two short lines next to the curve, 80 px wide on a small phone.
export function tireNote(row, needed) {
  const change = row.changed && row.added ? `air ${onDay(row.changed)}` : "", lost = -row.drop
  return { unknown: ["unknown", row.last ? `last ${onDay(row.last)}` : ""], low: [`${number(row.before - row.psi)} psi lower`, `${number(row.before)} before`],
    leak: [`down ${number(lost, lost < 9.95 ? 1 : 0)} psi`, `since ${onDay(row.since)}`], lowered: [`${number(lost)} psi lower`, `since ${onDay(row.since)}`],
    early: row.added ? ["air added", onDay(row.changed)] : [`${row.starts} of ${needed}`, "cold starts"] }[row.state] ?? ["steady", change]
}
export const warmTitle = ({ usual, drives, change, hotter }) => !known(usual) ? "No warm drive yet" : !known(change) ? "Too early to compare" :
  change >= hotter ? `Runs ${Math.round(change)} °F hotter than before` : change <= -hotter ? `Runs ${Math.round(-change)} °F cooler than before` : "Engine as warm as always"
export const batteryTitle = battery => ({ lower: "Charges lower than before", same: "Charging as always" })[battery.verdict] ?? "Battery"
export const pressureLine = oil => !oil.pressure ? "Oil pressure: too early to compare." : oil.pressure === "same" ? `Oil pressure as always with a warm engine, within ${Math.max(1, Math.ceil(oil.pressureChange * 100))}%.` :
  `Oil pressure ${Math.round(oil.pressureChange * 100)}% ${oil.pressure} than before with a warm engine.`

const TireLine = {
  props: { row: { type: Object, required: true }, weeks: { type: Array, required: true }, low: { type: Number, required: true }, high: { type: Number, required: true }, changed: { type: Number, default: null } },
  computed: {
    x() { return day => 24 + day / (this.weeks.length * 7) * 130 },
    y() { return psi => 42 - (psi - this.low) / (this.high - this.low) * 40 },
    dots() { return this.row.points.map(point => [this.x(point[0]), this.y(point[1])]) },
    // The middle of five neighbors, so one start in the sun doesn't look like a change. A new line begins when the tire got air or lost it in one step.
    lines() {
      const { points } = this.row, last = this.row.added ? this.changed : this.changed - 1
      const parts = known(this.changed) ? [points.filter(point => point[0] <= last), points.filter(point => point[0] > last)] : [points]
      const middle = (list, index) => { const near = list.slice(Math.max(0, index - 2), index + 3).map(point => point[1]).sort((a, b) => a - b); return near[near.length >> 1] }
      return parts.filter(list => list.length).map(list => list.map((point, index) => [this.x(point[0]), this.y(middle(list, index))]))
    },
    end() { return this.row.state === "low" ? this.dots.at(-1) : this.lines.at(-1)?.at(-1) },
    middle() { return Math.round((this.low + this.high) / 10) * 5 },
  },
  methods: { known, path: line => line.map((point, index) => `${index ? "L" : "M"}${point[0].toFixed(1)} ${point[1].toFixed(1)}`).join("") },
  template: `<svg viewBox="0 0 162 44" aria-hidden="true"><line x1="20" x2="156" :y1="y(middle)" :y2="y(middle)" class="is-grid" /><text x="0" :y="y(middle) + 4">{{ middle }}</text>
    <circle v-for="(dot, index) in dots" :key="index" :cx="dot[0]" :cy="dot[1]" r="1.6" class="is-start" /><template v-for="(line, index) in lines" :key="index"><path v-if="line.length > 1" :d="path(line)" /></template>
    <path v-if="row.added && changed >= 0" class="is-air" :d="'M' + (x(changed) - 3) + ' 43l3 -5l3 5'" /><circle v-if="end && row.state !== 'unknown'" :cx="end[0]" :cy="end[1]" r="4.5" class="is-now" /></svg>`,
}

export const HealthView = {
  name: "HealthView",
  components: { TireLine, WeekDots, Gears },
  props: { data: { type: Object, required: true } },
  data: () => ({ heat: "coolant" }),
  created() { this.heats = [["coolant", "Coolant"], ["oilTemperature", "Engine oil"], ["transmission", "Transmission"]] },
  computed: {
    page() { return this.data.health },
    psi() { return this.page.tires.rows.flatMap(row => row.points.map(point => point[1])) },
    low() { return Math.floor(Math.min(60, ...this.psi) - 1) },
    high() { return Math.ceil(Math.max(60, ...this.psi) + 1) },
    months() {
      const first = Date.parse(this.page.tireWeeks[0] + "T00:00:00Z"), all = this.page.tireWeeks.length * 7, out = []
      for (let day = 0; day < all; day++) {
        const at = new Date(first + day * 86400000)
        if (at.getUTCDate() === 1 && day < all - 7) out.push({ x: 24 + day / all * 130, name: new Intl.DateTimeFormat(displayLocale(), { month: "short", timeZone: "UTC" }).format(at) })
      }
      return out
    },
    temperature() { return this.page[this.heat] },
    heatDots() { return this.temperature.weeks.map(week => ({ main: week.usual, other: week.highest })) },
    voltDots() { return this.page.battery.weeks.map(week => ({ main: week.charging, other: week.start })) },
    peaks() {
      const { horsepowerMax, torqueMaxLbFt, boostMaxPsi, rpmMax } = this.page.peaks
      return [["Power", horsepowerMax, "hp"], ["Torque", torqueMaxLbFt, "lb-ft"], ["Boost", boostMaxPsi, "psi"], ["Engine speed", rpmMax, "rpm"]].filter(item => item[1])
    },
    cleaning() { return this.page.filter?.cleanings[0] ?? null },
  },
  methods: { known, number, degrees, duration, onDay, days, percent, tireName, tirePsi, tireTitle, tireNote, warmTitle, batteryTitle, pressureLine, cleaningLine,
    changed(row) { return row.changed ? (Date.parse(row.changed + "T00:00:00Z") - Date.parse(this.page.tireWeeks[0] + "T00:00:00Z")) / 86400000 : null } },
  template: `
    <div class="gx-facts gx-trips">
      <section class="gx-card"><h3>{{ tireTitle(page.tires) }}</h3>
        <div class="gx-facts__tires"><div v-for="(row, index) in page.tires.rows" :key="index"><span>{{ tireName(index) }}</span><p><strong>{{ tirePsi(row) }}</strong> psi</p><TireLine :row="row" :weeks="page.tireWeeks" :low="low" :high="high" :changed="changed(row)" />
          <small><b>{{ tireNote(row, page.tires.needed)[0] }}</b>{{ tireNote(row, page.tires.needed)[1] }}</small></div>
          <div v-if="months.length" class="is-axis"><svg viewBox="0 0 162 14" aria-hidden="true"><text v-for="month in months" :key="month.x" :x="month.x" y="11">{{ month.name }}</text></svg></div></div>
        <small>Cold, before a drive, as if it were always 60 °F. Which wheel is which isn't known yet.</small></section>

      <section class="gx-card"><h3>{{ heat === 'coolant' ? warmTitle(page.coolant) : heat === 'transmission' ? 'Transmission temperature' : 'Engine oil temperature' }}</h3>
        <div class="gx-tabs" role="group" aria-label="Temperature of"><button v-for="item in heats" :key="item[0]" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="heat === item[0]" @click="heat = item[0]">{{ item[1] }}</button></div>
        <div class="gx-facts__pair"><p><strong>{{ degrees(temperature.usual) }}</strong> °F<small>usual while driving</small></p><p><strong>{{ degrees(temperature.highest) }}</strong> °F<small>highest{{ temperature.highestDay ? ', ' + onDay(temperature.highestDay) : '' }}{{ temperature.highestTow ? ', tow/haul' : '' }}</small></p></div>
        <WeekDots :weeks="page.weeks" :items="heatDots" label="Usual and highest temperature by week" />
        <p class="gx-facts__key"><span><i class="is-usual"></i>usual</span><span><i class="is-high"></i>highest</span><span>by week</span></p></section>

      <section v-if="page.oil" class="gx-card"><h3>Engine oil: {{ page.oil.life }}% life left</h3><div class="gx-facts__bar"><i :style="{ width: percent(page.oil.life) }"></i></div>
        <div class="gx-facts__pair"><p><strong>{{ number(page.oil.miles) }}</strong> mi<small>since the reset{{ page.oil.changed ? ', ' + onDay(page.oil.changed) : '' }}</small></p><p>{{ known(page.oil.hours) ? 'about ' : '' }}<strong>{{ number(page.oil.hours) }}</strong> h<small>engine hours since then</small></p></div>
        <small><template v-if="known(page.oil.left)">About {{ number(page.oil.left) }} miles left. </template>{{ pressureLine(page.oil) }}</small></section>

      <section class="gx-card"><h3>{{ batteryTitle(page.battery) }}</h3>
        <div class="gx-facts__pair"><p><strong>{{ number(page.battery.charging, 1) }}</strong> V<small>usual while charging</small></p><p v-if="known(page.battery.start)"><strong>{{ number(page.battery.start, 1) }}</strong> V<small>before charging begins</small></p></div>
        <WeekDots :weeks="page.weeks" :items="voltDots" :step="1" label="Battery by week: charging, and before charging begins" />
        <p class="gx-facts__key"><span><i class="is-usual"></i>charging</span><span v-if="known(page.battery.start)"><i class="is-high"></i>before charging begins</span></p>
        <small v-if="known(page.battery.start)">Before charging begins: the lowest in the first seconds with the engine running, after ten hours of standing.<template v-if="page.battery.lowestDay"> Lowest so far {{ number(page.battery.lowest, 1) }} V, {{ onDay(page.battery.lowestDay) }}.</template></small></section>

      <section v-if="page.fluid || page.filter" class="gx-card"><h3>DEF and exhaust filter</h3>
        <div class="gx-facts__pair"><p><strong>{{ page.fluid ? page.fluid.percent : '—' }}</strong> %<small>DEF{{ page.fluid?.filled ? ', filled ' + onDay(page.fluid.filled) : '' }}</small></p>
          <p><strong>{{ page.filter ? page.filter.step : '—' }}</strong><small>filter load, it cleans itself at 4</small></p></div>
        <div v-if="page.fluid" class="gx-facts__bar"><i :style="{ width: percent(page.fluid.percent) }"></i></div>
        <small v-if="known(page.fluid?.used)">DEF: {{ page.fluid.used }}% used in the last {{ number(page.fluid.usedMiles) }} miles.</small>
        <template v-if="cleaning"><h4>Cleanings of the filter</h4>
          <div class="gx-facts__table is-cleanings"><table><thead><tr><th></th><th>min</th><th>mi</th><th>drives</th></tr></thead>
            <tbody><tr v-for="item in page.filter.cleanings" :key="item.first"><th scope="row">{{ days(item.first, item.last) }}{{ item.open ? ' so far' : '' }}</th><td><strong>{{ number(Math.max(1, item.seconds / 60)) }}</strong></td><td>{{ item.miles }}</td><td>{{ item.drives }}</td></tr></tbody></table></div></template>
        <small v-if="page.filter">{{ cleaningLine(page.filter) }}</small></section>

      <section v-if="peaks.length" class="gx-card"><h3>Highest so far</h3>
        <dl class="gx-trips__facts"><div v-for="item in peaks" :key="item[0]"><dt>{{ item[0] }}</dt><dd><strong>{{ number(item[1].value) }}</strong> {{ item[2] }}<small>{{ onDay(item[1].day) }}</small></dd></div></dl></section>

      <section class="gx-card"><h3>{{ number(page.all.miles) }} miles in {{ page.all.drives }} {{ page.all.drives === 1 ? 'drive' : 'drives' }}</h3>
        <dl class="gx-trips__facts"><div><dt>On the odometer</dt><dd><strong>{{ number(page.all.odometer) }}</strong> mi</dd></div><div><dt>Time</dt><dd><strong>{{ duration(page.all.seconds) }}</strong></dd></div>
          <div><dt>Idling</dt><dd><strong>{{ page.all.idlePercent ?? '—' }}%</strong> of the time</dd></div><div><dt>Cruise on</dt><dd><strong>{{ page.all.cruisePercent ?? '—' }}%</strong> of the time</dd></div></dl>
        <template v-if="page.all.gears"><h4>Time in each gear, while moving</h4><Gears :gears="page.all.gears" /></template></section>
    </div>`,
}

// What the drives show about the filter's cleaning. Never advice.
export function cleaningLine({ cleanings, ago, every }) {
  if (!cleanings.length) return "No cleaning of the filter seen yet."
  return [cleanings[0].open ? "The last one isn't finished." : known(ago) ? `The last one ended ${number(ago)} miles ago.` : "", "In Park it pauses, and it goes on by itself while driving.",
    known(every) ? `It starts about every ${number(Math.round(every / 10) * 10)} miles.` : ""].filter(Boolean).join(" ")
}

// ---- Towing log
export function towFacts(drive) {
  return [
    ["Time", drive.seconds === null ? "—" : duration(drive.seconds), "", drive.idleSeconds >= 60 ? `${duration(drive.idleSeconds)} of it standing` : ""],
    ["Speed", number(drive.averageMph), "mph", known(drive.speedMaxMph) ? `highest ${number(drive.speedMaxMph)}` : ""],
    ["Most power", number(drive.horsepowerMax), "hp", known(drive.torqueMaxLbFt) ? `${number(drive.torqueMaxLbFt)} lb-ft` : ""],
    ["Over 200 hp", short(drive.hardSeconds), drive.hardSeconds >= 100 && drive.hardSeconds < 6000 ? "min" : "", ""],
    ["Fuel", number(drive.gallons, 2), "gal", known(drive.cost) ? `${money(drive.cost)}, ${cents(drive.cost, drive.miles)} ¢ a mile` : ""],
    ["Outside", degrees(drive.outsideF), "°F", ""],
    ["Coolant", degrees(drive.coolantF), "°F", known(drive.coolantMaxF) ? `highest ${drive.coolantMaxF}` : ""],
    ["Engine oil", degrees(drive.oilMaxF), "°F", "highest"],
    ["Transmission", degrees(drive.transmissionMaxF), "°F", "highest"],
    ["Exhaust brake", short(drive.brakingSeconds), drive.brakingSeconds >= 100 && drive.brakingSeconds < 6000 ? "min" : "", "really slowing"],
  ].map(([label, value, unit, note]) => ({ label, value, unit, note: value === "—" ? "" : note }))
}

export const TowingView = {
  name: "TowingView",
  components: { GxState, Gears, TowEngine, TowWeight, TrailerPick },
  // direct: only then something can be changed. Through Galaxy's remote access the names are only text.
  props: { data: { type: Object, required: true }, direct: { type: Boolean, default: false }, note: { type: String, default: "" } },
  emits: ["drive", "trailer", "go"],
  data: () => ({ open: null, picking: null, at: null }),
  computed: {
    page() { return this.data.towing },
    used() { return this.page.trailers.filter(item => item.count) },
    lastTow() { const { day, behind } = this.page.weight; return `${onDay(day)}, ${behind === null ? "no trailer was chosen for it" : this.called(behind)}` },
    days() {
      const out = []
      for (const drive of this.page.drives) {
        if (out.at(-1)?.day !== drive.day) out.push({ day: drive.day, name: tripName(drive).day, drives: [] })
        out.at(-1).drives.push(drive)
      }
      return out.map(day => ({ ...day, trailer: day.drives.every(drive => drive.trailer === day.drives[0].trailer) ? day.drives[0].trailer : undefined }))
    },
  },
  methods: { known, number, money, cents, short, duration, degrees, onDay, tripName, towFacts, toggle(drive) { this.open = this.open === drive.id ? null : drive.id },
    called(trailer) { return trailer === undefined ? "several" : this.page.trailers.find(item => item.id === trailer)?.name ?? "+ Trailer" },
    // One tap on a trailer. A new one is saved first and then put where it was asked for.
    // A refusal is said where the tap was: at the day, or with null at the top.
    pick(trailer, drives = null, at = null) { this.picking = null; this.at = at; this.$emit("trailer", drives ? { action: "drives", trailer, drives } : { action: "now", trailer }) },
    add(name, drives = null, at = null) { this.picking = null; this.at = at; this.$emit("trailer", { action: "add", name }, drives ? { action: "drives", drives } : { action: "now" }) },
    ids: day => day.drives.map(drive => drive.id) },
  template: `
    <div class="gx-facts gx-trips gx-trailers">
      <section class="gx-card gx-trailers__now"><header class="gx-facts__head"><h3>Behind the truck now</h3><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('go', '/truck/checklist')">Checklist</button></header><template v-if="!direct"><p class="gx-facts__line"><strong>{{ page.now === null ? 'None' : called(page.now) }}</strong></p><small>Trailers can only be changed with a direct connection to the comma, like on the same Wi-Fi.</small></template>
        <template v-else><TrailerPick :trailers="page.trailers" :value="page.now" label="Trailer behind the truck now" @pick="id => pick(id)" @add="name => add(name)" />
        <small role="status">{{ at === null && note || 'Stays until you change it. It counts for drives with tow/haul on.' }}</small></template>
      </section>
      <section v-if="page.weight" class="gx-card"><TowWeight :weight="page.weight" title="Weight of the last tow" :whose="lastTow" /></section>
      <section v-if="page.trailers.length" class="gx-card gx-trailers__cards"><header class="gx-facts__head"><h3>Your trailers</h3><button v-if="used.length > 1" type="button" class="gx-btn gx-btn--tonal" @click="$emit('go', '/truck/trailers')">Side by side</button></header>
        <button v-for="item in page.trailers" :key="item.id" type="button" @click="$emit('go', '/truck/trailer/' + item.id)"><span><strong>{{ item.name }}</strong><small>{{ item.count ? item.count + (item.count === 1 ? ' drive' : ' drives') + ', last ' + onDay(item.last) : 'no drives yet' }}</small></span><template v-if="item.count"><span><b>{{ number(item.miles) }}</b> mi</span><span><b>{{ number(item.mpg, 1) }}</b> mpg</span></template><em aria-hidden="true">›</em></button></section>
      <GxState v-if="!page.count" title="No towing yet">Every drive with tow/haul on for a mile or more shows up here.</GxState>
      <section v-if="page.count" class="gx-card"><p class="gx-facts__hero"><strong>{{ number(page.miles) }}</strong> miles with tow/haul on</p>
        <div class="gx-facts__stats"><p><strong>{{ number(page.mpg, 1) }}</strong><small>mpg<br>{{ number(page.without, 1) }} without</small></p><p><strong>{{ degrees(page.coolantMaxF) }}</strong><small>°F highest<br>coolant</small></p><p><strong>{{ number(page.boostMaxPsi) }}</strong><small>psi most<br>boost</small></p><p><strong>{{ short(page.brakingSeconds) }}</strong><small>exhaust<br>brake</small></p></div>
        <div class="gx-facts__stats"><p><strong>{{ number(page.gallons, 1) }}</strong><small>gallons<br>{{ known(page.cost) ? money(page.cost) : 'no price yet' }}</small></p><p><strong>{{ degrees(page.oilMaxF) }}</strong><small>°F highest<br>engine oil</small></p><p><strong>{{ degrees(page.transmissionMaxF) }}</strong><small>°F highest<br>transm.</small></p><p><strong>{{ number(page.horsepowerMax) }}</strong><small>hp most<br>{{ number(page.torqueMaxLbFt) }} lb-ft</small></p></div></section>
      <TowEngine :engine="page.engine" />
      <section v-if="page.count" class="gx-card gx-facts__table"><table><thead><tr><th></th><th>mi</th><th>mpg</th><th>coolant<br>°F</th><th>boost<br>psi</th><th>exhaust<br>brake</th></tr></thead>
        <tbody v-for="day in days" :key="day.day"><tr class="is-day"><th colspan="6"><div class="gx-trailers__day"><span>{{ day.name }}</span><b v-if="!direct && day.trailer !== null">{{ called(day.trailer) }}</b><button v-if="direct" type="button" :class="{ 'is-empty': day.trailer === null }" :aria-expanded="picking === day.day" :aria-label="'Trailer of ' + day.name + ': ' + (day.trailer === null ? 'none' : called(day.trailer))" @click="picking = picking === day.day ? null : day.day">{{ called(day.trailer) }}</button></div>
            <div v-if="direct && picking === day.day" class="gx-trailers__pick"><small v-if="day.drives.length > 1">For all {{ day.drives.length }} drives of this day. Tap a single drive to change only that one.</small><TrailerPick :trailers="page.trailers" :value="day.trailer" :label="'Trailer of ' + day.name" @pick="id => pick(id, ids(day), day.day)" @add="name => add(name, ids(day), day.day)" /></div>
            <small v-if="at === day.day && note.startsWith('Not saved')" class="gx-trailers__note" role="status">{{ note }}</small></th></tr>
          <template v-for="drive in day.drives" :key="drive.id"><tr class="is-drive" @click="toggle(drive)"><th><button type="button" :aria-expanded="open === drive.id" @click.stop="toggle(drive)">{{ tripName(drive).time || 'no time' }}</button></th><td><strong>{{ number(drive.miles, 1) }}</strong></td><td>{{ number(drive.mpg, 1) }}</td><td>{{ degrees(drive.coolantMaxF) }}</td><td>{{ number(drive.boostMaxPsi) }}</td><td>{{ short(drive.brakingSeconds) }}</td></tr>
            <tr v-if="open === drive.id" class="is-open"><td colspan="6"><dl class="gx-trips__facts"><div v-for="fact in towFacts(drive)" :key="fact.label"><dt>{{ fact.label }}</dt><dd><strong>{{ fact.value }}</strong> {{ fact.unit }}<small v-if="fact.note">{{ fact.note }}</small></dd></div></dl>
              <template v-if="drive.gears"><h4>Time in each gear, while moving</h4><Gears :gears="drive.gears" /></template>
              <small v-if="drive.driveMiles - drive.miles >= .5">All of this is for the {{ number(drive.miles, 1) }} miles with tow/haul on. The whole drive was {{ number(drive.driveMiles, 1) }}.</small>
              <template v-if="direct && day.drives.length > 1"><h4>Trailer on this drive</h4><TrailerPick :trailers="page.trailers" :value="drive.trailer" label="Trailer on this drive" @pick="id => pick(id, [drive.id], day.day)" @add="name => add(name, [drive.id], day.day)" /></template>
              <button type="button" class="gx-btn gx-btn--tonal" @click="$emit('drive', drive.id)">Report of this drive</button></td></tr></template></tbody></table>
        <small>Tap a drive for more. Exhaust brake: how long it really slowed the truck. The truck doesn't say whether a trailer is on, only tow/haul.</small>
        <small v-if="page.count > page.drives.length">The newest {{ page.drives.length }} of {{ page.count }} drives are listed. The sums above have all of them.</small></section>
    </div>`,
}

// ---- Fuel
const band = ({ from, to }, unit) => !known(from) ? `under ${to}${unit}` : !known(to) ? `over ${from}${unit}` : `${from}–${to}${unit}`
export const FuelView = {
  name: "FuelView",
  props: { data: { type: Object, required: true }, parked: { type: Boolean, default: false }, direct: { type: Boolean, default: false }, note: { type: String, default: "" } },
  emits: ["editing", "price", "drive", "pump"],
  // filling: the fill-up that is open, by its drive. started: what the comma had when it was opened. sent: what was sent and isn't seen on the page yet.
  // told: what the note is about. calm: until when a tap is still the second one on a form that has just closed.
  data: () => ({ editing: false, price: "", unit: "weeks", chosen: null, all: false, filling: null, typedPump: "", started: null, newer: false, sent: null, busy: false, told: "price", calm: 0 }),
  computed: {
    page() { return this.data.fuel },
    periods() { return this.page[this.unit] },
    left() { const { now, other, unknown } = this.page.range; return [now ?? unknown, other].filter(known) },
    // From where the numbers are, and how sure. A trailer without miles of its own has the number of all tow/haul drives.
    sure() {
      const { gallons, day, lowest } = this.page.range, seen = this.left.filter(item => known(item.miles)), few = item => item.milesSeen < 200
      const words = [`${number(gallons, 1)} gal on the gauge, ${onDay(day)}.`]
      for (const item of seen) {
        const name = item.with === "alone" ? "Truck alone" : item.with === "tow" ? "Tow/haul" : item.name
        if (item.with === "trailer" && !item.own) words.push(`${name} goes by all tow/haul drives so far, ${few(item) ? "only " : ""}${number(item.milesSeen)} miles.`)
        else if (few(item)) words.push(`${name} is rough: only ${number(item.milesSeen)} miles so far.`)
      }
      if (seen.every(item => !known(item.quarter))) words.push(`Below ${lowest} gal nothing was ever recorded.`)
      return words.join(" ")
    },
    // Three fill-ups are right within 2 to 4%, so less than that is no difference. ratio is the pump's gallons for each one counted: at 1.11 a tenth is missing.
    pumped() {
      const { pump } = this.page, percents = pump && Math.round(Math.abs(1 / pump.ratio - 1) * 100)
      if (!pump) return ""
      return `By the pump at ${pump.count} fill-ups the engine ` + (percents <= 2 ? "counts about right." : `counts about ${percents}% too ${pump.ratio > 1 ? "little" : "much"}${known(pump.mpg) ? `: the real average is about ${number(pump.mpg, 1)} mpg` : ""}.`)
    },
    amount() { return parseGallons(this.typedPump) },
    costs() { return this.periods.some(item => known(item.cost)) },
    selected() { const index = this.periods.findIndex(item => item.start === this.chosen); return index >= 0 ? index : Math.max(0, this.periods.findLastIndex(item => item.miles > 0)) },
    period() { return this.periods[this.selected] },
    bars() {
      const key = this.costs ? "cost" : "gallons", most = Math.max(...this.periods.map(item => item[key] ?? 0), .01)
      return this.periods.map((item, index) => ({ index, start: item.start, height: (item[key] ?? 0) * 100 / most, value: this.costs ? known(item.cost) ? "$" + number(item.cost) : "" : number(item.gallons, 1),
        tick: this.periods.length > 6 && (this.periods.length - 1 - index) % 3 ? "" : this.name(item, false) }))
    },
    towed() { return this.page.speeds.some(item => known(item.on.mpg)) },
    fastest() { return Math.max(...this.page.speeds.flatMap(item => [item.off.mpg ?? 0, item.on.mpg ?? 0]), 1) },
    lengths() { return this.page.lengths.filter(item => item.drives) },
    listed() { return this.all ? this.page.drives : this.page.drives.slice(0, 6) },
    typed() { const value = Number(this.price.trim().replace(/^\$/, "").replace(",", ".")); return this.price.trim() && value >= .5 && value <= 20 ? value : null },
  },
  methods: {
    known, number, money, cents, duration, onDay, percent, tripName, band,
    name(item, long = true) {
      const date = new Date(item.start + "T00:00:00Z"), end = new Date(item.end + "T00:00:00Z"), format = options => new Intl.DateTimeFormat(displayLocale(), { ...options, timeZone: "UTC" })
      if (this.unit === "months") return format(long ? { month: "long", year: "numeric" } : { month: "short" }).format(date)
      return long ? format({ month: "short", day: "numeric" }).formatRange(date, end) : onDay(item.start)
    },
    filled({ added, counted, compared, pump }) {
      const why = { first: "The pump's gallons aren't used here: the tank before it isn't completely recorded.", off: `The pump's ${number(pump, 1)} is too far from that and isn't used.`, small: "Under 10 gallons an amount isn't used: the gauge is too coarse for it." }[compared]
      return [`The gauge rose by about ${number(added)} gal.`, known(counted) ? `The engine had counted ${number(counted, 1)} gal since the fill-up before.` : "", why].filter(Boolean).join(" ")
    },
    called(item) { return item.with === "alone" ? "truck alone" : item.with === "tow" ? "with tow/haul on" : `with ${item.name}` },
    edit(open) { if (open) this.filling = null; this.editing = open; this.price = open && this.page.price ? String(this.page.price.now) : ""; this.$emit("editing", open) },
    // ---- What the pump showed. A tap on a fill-up opens it; nothing on the page asks for it.
    fill(tank) {
      if (this.busy || Date.now() < this.calm) return
      const open = this.direct && tank !== null && this.filling !== tank.drive
      Object.assign(this, { editing: false, filling: open ? tank.drive : null, started: open ? tank.pump : null, typedPump: open && known(tank.pump) ? String(tank.pump) : "", newer: false, sent: null, told: "" })
      this.$emit("editing", open)
    },
    pump(gallons) {
      if (this.busy || this.filling === null || Date.now() < this.calm) return  // a second quick tap
      Object.assign(this, { busy: true, sent: { drive: this.filling, gallons }, told: "pump" })
      this.$emit("pump", { ...this.sent, before: this.started }, () => { this.busy = false; this.look() })
    },
    // The page itself says whether the comma has it, also after an answer that got lost. Another phone can have typed something in meanwhile.
    look() {
      const tank = this.page.tanks.find(tank => tank.drive === this.filling)
      if (this.filling === null || this.busy) return
      if (!tank || this.sent && tank.pump === this.sent.gallons) { this.fill(null); this.calm = Date.now() + 500; return }
      if (tank.pump === this.started) return
      if (this.typedPump === (known(this.started) ? String(this.started) : "")) this.typedPump = known(tank.pump) ? String(tank.pump) : ""
      else this.newer = true
      this.started = tank.pump
    },
    save() { if (this.typed !== null) { this.told = "price"; this.$emit("price", this.typed) } },
    show(unit) { this.unit = unit; this.chosen = null },
  },
  watch: { note(value) { if (value === "Saved" && this.editing) this.edit(false) }, data() { this.look() } },
  beforeUnmount() { this.$emit("editing", false) },
  template: `
    <div class="gx-facts gx-trips">
      <section class="gx-card">
        <div class="gx-facts__price"><p>Diesel<small v-if="page.price">since {{ onDay(page.price.since) }}</small></p><strong v-if="page.price && !editing">{{ '$' + number(page.price.now, page.price.now * 100 % 1 > .001 ? 3 : 2) }}</strong>
          <button v-if="direct" type="button" class="gx-btn gx-btn--tonal" @click="edit(!editing)">{{ editing ? 'Cancel' : page.price ? 'Change' : 'Type in a price' }}</button></div>
        <small v-if="!direct">The price and the pump's gallons can only be changed with a direct connection to the comma, like on the same Wi-Fi.</small>
        <form v-else-if="editing" class="gx-facts__form" @submit.prevent="save"><template v-if="parked"><label>$ a gallon <input v-model="price" class="gx-field" type="text" inputmode="decimal" maxlength="7" aria-label="Price of a gallon of diesel in dollars" placeholder="3.50"></label><button type="submit" class="gx-btn" :disabled="typed === null">Save</button></template>
          <small v-else>You can type in a price when the truck is in park.</small><small v-if="parked">It counts from today on. Older drives keep the price they had.</small></form>
        <small v-if="note && told === 'price'" role="status">{{ note }}</small>
        <div class="gx-facts__pair"><p><strong>{{ number(page.mpg, 1) }}</strong> mpg<small>{{ number(page.gallons, 1) }} gallons</small></p><p><strong>{{ cents(page.cost, page.miles) }}</strong> ¢ a mile<small>{{ known(page.cost) ? money(page.cost) + ' in all' : 'needs a price' }}</small></p></div>
        <div v-if="known(page.on.mpg) && known(page.off.mpg)" class="gx-facts__two"><div v-for="row in [['Tow/haul off', page.off, 'is-off'], ['Tow/haul on', page.on, 'is-on']]" :key="row[0]"><span>{{ row[0] }}</span><div class="gx-facts__bar"><i :class="row[2]" :style="{ width: percent(row[1].mpg / Math.max(page.off.mpg, page.on.mpg) * 100) }"></i></div><strong>{{ number(row[1].mpg, 1) }}</strong><small>{{ number(row[1].miles) }} mi</small></div></div>
        <small v-if="page.price && data.since < page.price.first">Drives before {{ onDay(page.price.first) }} are counted with the first price you typed in.</small></section>

      <section v-if="page.range" class="gx-card"><h3>Miles left</h3>
        <div class="gx-facts__pair"><p v-for="item in left" :key="item.with"><strong>{{ item.miles === undefined ? '—' : number(item.miles) }}</strong> mi<small>{{ called(item) }}</small><small>{{ item.miles === undefined ? 'too few miles with it yet' : 'usually ' + number(item.low) + ' to ' + number(item.high) }}</small></p></div>
        <p v-if="left.some(item => known(item.quarter))" class="gx-facts__line">To a quarter tank: <template v-for="(item, index) in left.filter(item => known(item.quarter))" :key="item.with"><strong>{{ number(item.quarter) }} mi{{ index === 0 && left.filter(item => known(item.quarter)).length > 1 ? ',' : '' }}</strong>{{ item === left[0] ? '' : called(item) }}</template></p>
        <small>{{ sure }}</small></section>

      <section class="gx-card"><header class="gx-facts__head"><h3>{{ costs ? 'Cost' : 'Gallons' }} by {{ unit === 'weeks' ? 'week' : 'month' }}</h3><div class="gx-tabs" role="group" aria-label="Sum up by"><button v-for="tab in [['weeks', 'Weeks'], ['months', 'Months']]" :key="tab[0]" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="unit === tab[0]" @click="show(tab[0])">{{ tab[1] }}</button></div></header>
        <div class="gx-trips__bars" role="group" :aria-label="costs ? 'Cost' : 'Gallons'"><button v-for="bar in bars" :key="bar.start" type="button" :class="{ 'is-selected': bar.index === selected }" :aria-label="name(periods[bar.index]) + ': ' + (bar.value || 'nothing')" :aria-pressed="bar.index === selected" @click="chosen = bar.start"><span><i :style="{ height: percent(bar.height) }"><b v-if="bar.index === selected">{{ bar.value }}</b></i></span></button></div>
        <div class="gx-trips__axis" aria-hidden="true"><span v-for="bar in bars" :key="bar.start">{{ bar.tick }}</span></div>
        <p class="gx-facts__line"><strong>{{ name(period) }}</strong> {{ number(period.miles) }} mi, {{ number(period.gallons, 1) }} gal, {{ number(period.mpg, 1) }} mpg{{ known(period.cost) ? ', ' + money(period.cost) : '' }}</p></section>

      <section v-if="page.tanks.length" class="gx-card gx-facts__table"><h3>From fill-up to fill-up</h3><table><thead><tr><th>filled</th><th>mi</th><th>gal</th><th>mpg</th><th v-if="known(page.cost)">cost</th></tr></thead>
        <tbody><template v-for="tank in page.tanks" :key="tank.drive"><tr :class="{ 'is-fill': direct }" @click="fill(tank)"><th><component :is="direct ? 'button' : 'span'" :type="direct ? 'button' : null" :aria-expanded="direct ? filling === tank.drive : null" @click.stop="fill(tank)">{{ onDay(tank.day) }}<small v-if="tank.current">so far</small><i v-if="direct" class="bi bi-pencil" aria-hidden="true"></i><small v-if="known(tank.pump)" class="is-pump">pump {{ number(tank.pump, 1) }}{{ tank.compared === 'counts' ? '' : ', not used' }}</small></component></th><td><strong>{{ number(tank.miles) }}</strong></td><td>{{ number(tank.gallons, 1) }}</td><td>{{ number(tank.mpg, 1) }}</td><td v-if="known(page.cost)">{{ money(tank.cost) }}</td></tr>
          <tr v-if="filling === tank.drive" class="is-open"><td :colspan="known(page.cost) ? 5 : 4"><p>{{ filled(tank) }}</p>
            <form v-if="parked" class="gx-facts__form" @submit.prevent="amount && pump(amount)"><label>Gallons at the pump <input v-model="typedPump" class="gx-field" type="text" inputmode="decimal" autocomplete="off" maxlength="7"></label>
              <div class="gx-facts__buttons"><button type="submit" class="gx-btn" :disabled="busy || !amount">Save</button><button v-if="known(started)" type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="pump(null)">Remove</button><button type="button" class="gx-btn gx-btn--tonal" @click="fill(tank)">Close</button></div></form>
            <small v-else>The pump's gallons can be typed in when the truck is in park.</small>
            <small v-if="newer" role="status">Changed in the meantime. It says {{ known(started) ? number(started, 1) + ' gal' : 'nothing' }} now.</small><small v-if="note && told === 'pump'" role="status">{{ note }}</small>
            <small>From three fill-ups on they say what the real mpg is. The miles left don't change.</small></td></tr></template></tbody></table>
        <small>Gallons are the engine's own count. {{ pumped || 'The tank gauge falls a bit faster.' }}</small></section>

      <section class="gx-card"><header class="gx-facts__head"><h3>MPG by speed</h3><p v-if="towed" class="gx-facts__key"><span><i class="is-off"></i>tow/haul off</span><span><i class="is-on"></i>on</span></p></header>
        <div class="gx-facts__speed"><div v-for="item in page.speeds" :key="item.from"><span>{{ item.from }}–{{ item.to }}</span><div><p v-for="key in towed ? ['off', 'on'] : ['off']" :key="key"><i v-if="known(item[key].mpg)" :class="'is-' + key" :style="{ width: item[key].mpg / fastest * 82 + '%' }"></i><b v-if="known(item[key].mpg)">{{ number(item[key].mpg, 1) }}</b><small v-else>too few miles</small></p></div></div></div>
        <small>Steady speed in mph, engine warm. Starts, stops and idling pull the average down.</small></section>

      <section v-if="page.outside.length > 1" class="gx-card"><h3>MPG by outside temperature</h3>
        <div class="gx-facts__speed"><div v-for="item in page.outside" :key="item.to"><span>{{ band(item, '°') }}</span><div><p><i class="is-off" :style="{ width: item.mpg / fastest * 82 + '%' }"></i><b>{{ number(item.mpg, 1) }}</b></p></div></div></div>
        <small>Steady 55 to 75 mph, engine warm, tow/haul off.</small></section>

      <section v-if="page.warmUp || lengths.length > 1" class="gx-card"><h3>Short drives and the cold engine</h3>
        <div v-if="page.warmUp" class="gx-facts__pair"><p><strong>{{ known(page.warmUp.cost) ? money(page.warmUp.cost / page.warmUp.starts) : number(page.warmUp.each, 2) }}</strong>{{ known(page.warmUp.cost) ? '' : ' gal' }}<small>extra for each warm-up</small></p><p><strong>{{ number(page.warmUp.gallons, 1) }}</strong> gal<small>extra in {{ page.warmUp.starts }} warm-ups{{ known(page.warmUp.cost) ? ', ' + money(page.warmUp.cost) : '' }}</small></p></div>
        <div class="gx-facts__speed"><div v-for="item in lengths" :key="item.from"><span>{{ band(item, '') }}</span><div><p><i v-if="known(item.mpg)" class="is-off" :style="{ width: item.mpg / fastest * 82 + '%' }"></i><b v-if="known(item.mpg)">{{ number(item.mpg, 1) }}</b><small v-else>too few drives</small></p></div></div></div>
        <small>MPG by the length of the drive in miles, tow/haul off.<template v-if="page.warmUp"> A cold engine gets {{ number(page.warmUp.mpg, 1) }} mpg, a warm one {{ number(page.warmUp.warmMpg, 1) }}. It takes about {{ duration(page.warmUp.seconds) }} to get warm.</template></small></section>

      <section v-if="page.idle" class="gx-card"><h3>Idling: {{ duration(page.idle.seconds) }}</h3><div v-if="known(page.idle.percent)" class="gx-facts__bar"><i :style="{ width: percent(Math.max(1, page.idle.percent)) }"></i></div><small>{{ known(page.idle.gallons) ? number(page.idle.gallons, 1) + ' gal' : 'Fuel unknown' }}{{ known(page.idle.cost) ? ', ' + money(page.idle.cost) : '' }}.<template v-if="known(page.idle.percent)"> That is {{ page.idle.percent }}% of all fuel.</template></small></section>

      <section v-if="page.best" class="gx-card gx-facts__drives"><h3>Best and worst drive</h3><button v-for="item in [['Best', page.best], ['Worst', page.worst]]" :key="item[0]" type="button" @click="$emit('drive', item[1].id)"><span><strong>{{ item[0] }}</strong><small>{{ tripName(item[1]).day }}</small></span><span>{{ number(item[1].miles, 1) }} mi<small>{{ item[1].tow ? 'tow/haul' : '' }}</small></span><strong>{{ number(item[1].mpg, 1) }}<em>mpg</em></strong></button>
        <small>Of all drives of five miles and more.</small></section>

      <section class="gx-card gx-facts__drives"><h3>What each drive cost</h3><button v-for="drive in listed" :key="drive.id" type="button" @click="$emit('drive', drive.id)"><span><strong>{{ tripName(drive).day }}</strong><small>{{ tripName(drive).time }}</small></span><span>{{ number(drive.miles, 1) }} mi<small>{{ known(drive.mpg) ? number(drive.mpg, 1) + ' mpg' : '' }}</small></span><strong>{{ known(drive.cost) ? money(drive.cost) : number(drive.gallons, 2) }}<em v-if="!known(drive.cost)">gal</em></strong></button>
        <button v-if="page.drives.length > listed.length" type="button" class="gx-btn gx-btn--tonal is-more" @click="all = true">Show {{ page.drives.length }}</button>
        <small v-if="all && page.count > page.drives.length">The newest {{ page.drives.length }} of {{ page.count }}.</small></section>
    </div>`,
}

// ---- The pages around them
// props: what the address says. heading: a title and a line that depend on the numbers. bind: what the view gets besides the numbers.
export const page = ({ name, title, view, check, props = {}, more = () => ({}), heading = null, bind = () => ({}) }) => ({
  name: title.replaceAll(" ", "") + "Page",
  components: { GxState, PageView: view },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true }, go: { type: Function, required: true }, ...props },
  data: () => ({ feed: { status: "loading", data: null, error: "" }, truck: { state: "waiting", values: null }, saved: "" }),
  created() {
    this.source = new (pageFeed(name, check, more(this.$props)))({ publish: update => { this.feed = update.data || !this.feed.data ? update : { ...this.feed, error: update.error } }, unauthorized: this.unauthorized })
    this.live = new TruckFeed({ publish: update => { this.truck = update }, unauthorized: this.unauthorized })  // only while a price is typed in: is the truck parked?
  },
  mounted() {
    if (this.mode !== "local") return
    this.visibility = () => { if (document.hidden) this.source.stop(); else this.source.start() }
    document.addEventListener("visibilitychange", this.visibility)
    this.visibility()
  },
  beforeUnmount() {
    if (this.visibility) document.removeEventListener("visibilitychange", this.visibility)
    this.source.stop()
    this.live.stop()
  },
  computed: {
    parked() { return this.truck.state === "off" || this.truck.values?.gear === "P" },
    top() { return this.feed.data?.[name] && heading?.(this.feed.data[name], this.$props) || [title, this.mode === "local" && this.feed.data ? this.line : ""] },
    extra() { return bind(this) },
    line() {
      const { state, pending, since } = this.feed.data
      return state === "reading" && pending ? `Reading ${pending} ${pending === 1 ? "drive" : "drives"}…` : since ? `since ${onDay(since)}` : ""
    },
  },
  methods: {
    editing(open) {
      if (open) this.saved = ""
      if (open !== this.live.active) open ? this.live.start() : this.live.stop()
    },
    async post(path, value, fetcher) {
      this.saved = "Saving…"
      try {
        const response = await fetcher(path, { method: "POST", credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(5000),
          headers: { "Content-Type": "application/json" }, body: JSON.stringify(value) })
        const body = await response.json().catch(() => null)
        this.saved = response.ok && body?.saved === true ? "Saved" : `Not saved. ${body?.error ?? ""}`.trim()
        return this.saved === "Saved" ? body : null
      } catch {
        this.saved = "Not saved. No connection"
        return null
      }
    },
    async price(value, fetcher = (...args) => fetch(...args)) {
      if (await this.post("./api/truck/fuel/price", { price: value, timezone: zone() }, fetcher)) await this.source.load()
    },
    // done: when the page has been asked again, whatever came of it. After a lost connection only the page knows whether the comma got it.
    async pump(change, done, fetcher = (...args) => fetch(...args)) {
      const made = await this.post("./api/truck/fuel/pump", change, fetcher)
      if (made) this.saved = ""
      await this.source.load()
      if (this.feed.data?.fuel?.tanks.some(tank => tank.drive === change.drive && tank.pump === change.gallons)) this.saved = ""
      done()
    },
    // then: what the new trailer is for. The page is asked again also after a refusal: another phone may have changed something.
    async change(change, then = null, fetcher = (...args) => fetch(...args)) {
      const made = await this.post("./api/truck/trailers", change, fetcher)
      if (made && then) await this.post("./api/truck/trailers", { ...then, trailer: made.trailer }, fetcher)
      if (this.saved === "Saved") this.saved = ""
      await this.source.load()
    },
  },
  template: `
    <div class="gx-view">
      <header class="gx-settings__header gx-page-header"><div><h2>{{ top[0] }}</h2><p v-if="top[1]">{{ top[1] }}</p></div></header>
      <GxState v-if="mode !== 'local'">This page is available on your device.</GxState>
      <GxState v-else-if="!feed.data" :loading="feed.status === 'loading'">{{ feed.error || 'Loading…' }}</GxState>
      <GxState v-else-if="feed.data.state === 'other-vehicle'" title="Not available for this vehicle">This page reads the Ram 2500 HD with the Cummins engine.</GxState>
      <GxState v-else-if="!feed.data.since" title="No drives yet">The first ones show up after a few minutes in Park, or when the comma has power with the truck off.</GxState>
      <PageView v-else :data="feed.data" v-bind="extra" @editing="editing" @price="price" @pump="pump" @trailer="change" @go="go" @drive="id => go('/truck/drive/' + id)" />
    </div>`,
})
export const HealthPage = page({ name: "health", title: "Truck health", view: HealthView, check: validHealth })
export const TowingPage = page({ name: "towing", title: "Towing log", view: TowingView, check: validTowing, props: { direct: { type: Boolean, default: false } }, bind: page => ({ note: page.saved, direct: page.direct }) })
export const FuelPage = page({ name: "fuel", title: "Fuel", view: FuelView, check: validFuel, props: { direct: { type: Boolean, default: false } }, bind: page => ({ parked: page.parked, note: page.saved, direct: page.direct }) })
