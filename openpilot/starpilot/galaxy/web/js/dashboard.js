import { KeepAwake } from "./keep-awake.js"
import { MarkButton, markable } from "./mark.js"
import { ReportView, reportLength, reportName } from "./drive-report.js"
import { ParkReport } from "./park-report.js"
import { TIRES_PROVEN, TIRE_PLACES, validateTruck } from "./truck.js"
import { EngineLive, validEngineLive } from "./engine-live.js"

// Full-screen dashboard of the Ram 2500 HD: for a phone in a holder, sideways or upright, and for a tablet.
// No sounds, no pop-ups, nothing blinks. Colour always means who or what: openpilot, the truck's cruise, the car ahead.
export const OLD_MS = 2000 // values turn gray
export const GONE_MS = 4000 // and go
export const SLEEP_MS = 120_000 // so long without the truck before the phone's screen may go off
export const HISTORY_S = 60
export const TORQUE_LIMIT = 361 // the steering box faults above this
export const STEER_FROM_MPH = 36
const RPM_END = 3500, RPM_TORQUE = 1700, RPM_POWER = 2800 // published peaks of the 370 hp Cummins
const TRUCK_WIDTH_IN = 79.5
const DOORS = { driver: "Driver door", passenger: "Passenger door", rearLeft: "Rear left door", rearRight: "Rear right door" }

const known = value => value !== null && value !== undefined
const whole = value => value.toLocaleString("en-US", { maximumFractionDigits: 0 })
const shown = (value, format = whole) => known(value) ? format(value) : "—"
const pressed = (row, pedal) => (row[pedal] ?? 0) > (pedal === "youGas" ? 1 : 0)

export function pedalsBy(row) {
  return !row || !known(row.cruise) ? null : row.cruise !== "active" ? "you" : row.autoPedals
}

// One word for who drives, and a line for who does what. part: somebody else does the rest, so the field is outlined, not filled.
export function driving(row) {
  const pedals = pedalsBy(row)
  if (!row || !pedals || !known(row.steers)) return { key: "none", word: "—", line: "" }
  const gas = pressed(row, "youGas"), foot = gas ? "You're on the gas" : null
  if (row.steers) {
    if (pedals === "openpilot" && !gas) return { key: "openpilot", word: "openpilot", line: "Steering, gas and brake" }
    return { key: "openpilot", part: true, word: "openpilot", line: `Steering only. ${foot ?? (pedals === "you" ? "You do gas and brake" : "Truck's cruise does gas and brake")}` }
  }
  if (pedals === "openpilot" && !gas) return { key: "openpilot", part: true, word: "openpilot", line: "Gas and brake only. You steer" }
  if (pedals !== "you") return { key: "cruise", part: true, word: "Truck's cruise", line: `${foot ?? "Gas and brake"}. You steer` }
  return { key: "you", part: true, word: "You", line: row.cruise === "ready" ? "Cruise is ready" : "Cruise is off" }
}

// The same in two or three words, for the phone.
export function shortDriving({ key, line }) {
  return key === "cruise" ? "You steer" : key === "openpilot" ? line.split(".")[0] : line
}

// Who drives has to hold for half a second. Between two owners the truck's own request shows up for a moment: not worth a flicker.
export function steadyDriving(rows, hold = 5) {
  let run = 0, next = null
  for (let i = rows.length - 1; i >= Math.max(0, rows.length - 40); i--) {
    const state = driving(rows[i])
    run = next && state.word === next.word && state.line === next.line ? run + 1 : 1
    next = state
    if (run >= hold) return state
  }
  return driving(rows.at(-1))
}

export function closing(row) {
  if (!known(row?.closingMph)) return "—"
  const speed = Math.round(Math.abs(row.closingMph))
  return speed < 1 ? "Same speed" : `${row.closingMph > 0 ? "Closing" : "Pulling away"} ${speed} mph`
}

// The miles left by this truck's own mpg, and in a few words the other case. Always the same quiet number, also when it is low.
// Without any drives to go by it is the truck's own range, and says so.
export const OTHERWISE = { alone: "tow/haul", trailer: "without", tow: "tow/haul off" }
export function milesLeft(range, own) {
  if (!known(range)) return ["Truck's range", shown(own), "mi", ""]
  const other = known(range.other) ? `${OTHERWISE[range.now?.with ?? range.unknown?.with]} ${whole(range.other.miles)}` : ""
  return range.now ? ["About", whole(range.now.miles), "mi left", other] : ["Too few miles yet", "", "", other]
}
const validCase = value => ["alone", "trailer", "tow"].includes(value?.with) && ["miles", "low", "high", "mpg"].every(key => Number.isFinite(value[key]))
export const validRange = range => range === null || Boolean(range) && Number.isFinite(range.gallons) && [range.now, range.other].every(value => value === null || validCase(value)) && known(range.now ?? range.other)

// The exhaust filter, rows for the page Truck: a name, its value and more words, on each side. The same gray whatever it says.
export function filterRows(filter) {
  if (!known(filter)) return [["Filter load", "—", "", "", "", ""]]
  const { load, state, minutes, least, usual, since } = filter
  if (state === "none") return [["Filter load", whole(load), "", ...known(since) ? ["cleaned", whole(since), "mi ago"] : ["", "", ""]]]
  const before = !usual.length ? "" : usual.length === 1 ? `last one ${usual[0]}` : `last two ${Math.min(...usual)} and ${Math.max(...usual)}`
  return [["Filter load", whole(load), "", state === "paused" ? "Cleaning paused" : "Cleaning", "", ""],
    [...minutes ? [least ? "At least" : "About", whole(minutes), "min so far"] : ["", "", ""], state === "paused" ? "goes on when you drive" : before, "", ""]].filter(row => row.some(Boolean))
}
export const validFilter = filter => filter === null || Boolean(filter) && Number.isSafeInteger(filter.load) && ["cleaning", "paused", "none"].includes(filter.state) &&
  [filter.minutes, filter.since].every(value => value === null || Number.isFinite(value)) && typeof filter.least === "boolean" && Array.isArray(filter.usual) && filter.usual.every(Number.isFinite)

export function lane(row) {
  if (!known(row?.laneLeftIn) || !known(row.laneRightIn)) return null
  const width = row.laneLeftIn + row.laneRightIn, offset = Math.round((row.laneLeftIn - row.laneRightIn) / 2)
  return { width, offset, text: Math.abs(offset) < 2 ? "Centered in the lane" : `${Math.abs(offset)} in ${offset > 0 ? "right" : "left"} of center` }
}

// Numbers that change ten times a second can't be read: the mean of the last half second, twice a second.
// What openpilot sees may be missing for a moment: it stays for that half second too.
const SEEN = ["aheadFt", "gapS", "closingMph", "laneLeftIn", "laneRightIn"]
const CALM = ["engineRpm", "torqueLbFt", "horsepower", "boostPsi", "aheadFt", "gapS", "closingMph", "laneLeftIn", "laneRightIn", "asked", "given"]
export function calm(rows) {
  const last = rows.at(-1)
  if (!last) return null
  const result = { ...last }
  for (const key of CALM) {
    const values = rows.map(row => row[key]).filter(known)
    if ((known(last[key]) || SEEN.includes(key)) && values.length) result[key] = values.reduce((sum, value) => sum + value, 0) / values.length
  }
  return result
}

export const PAGES = [["drive", "Drive"], ["charts", "Charts"], ["truck", "Truck"], ["engine", "Engine"]]
// Also an open foldable phone, about 690 by 830: the tablet's layout needs 1,090 px in height and cuts off its first panel there.
export const PHONE = "(orientation: portrait) and (max-width: 740px), (orientation: landscape) and (max-height: 520px), (orientation: landscape) and (max-width: 940px)"
const SWIPE_PX = 50, SWIPE_MS = 600

const CHARTS = [
  { id: "pedals", label: "Gas and brake", unit: "%", weight: 1.35, range: [-60, 100], ticks: [[100, "gas"], [0, "0"], [-60, "brake"]] },
  { id: "gear", label: "Gear", weight: .75, range: [.5, 6.5], ticks: [[6, "6"], [4, "4"], [2, "2"]] },
  { id: "rpm", label: "Engine", unit: "rpm", weight: 1, range: [500, 3000], ticks: [[3000, "3,000"], [2000, "2,000"], [1000, "1,000"]] },
  { id: "boost", label: "Boost", unit: "psi", weight: .85, range: [0, 30], ticks: [[30, "30"], [15, "15"], [0, "0"]] },
  { id: "speed", label: "Speed", unit: "mph", weight: 1.35, range: [0, 80], ticks: [[80, "80"], [40, "40"], [0, "0"]] },
]
const gearNumber = row => /^D[1-6]$/.test(row.gear ?? "") ? Number(row.gear[1]) : null

function drawCharts(canvas, history, now, cursor, current) {
  const box = canvas.getBoundingClientRect(), scale = Math.min(window.devicePixelRatio || 1, 2)
  if (box.width < 40 || box.height < 40) return
  const width = Math.round(box.width * scale), height = Math.round(box.height * scale)
  if (canvas.width !== width || canvas.height !== height) { canvas.width = width; canvas.height = height }
  const c = canvas.getContext("2d"), css = getComputedStyle(canvas), color = name => css.getPropertyValue(`--dash-${name}`).trim()
  const ink = color("ink"), muted = color("muted"), line = color("line")
  const who = { you: color("you"), cruise: color("cruise"), openpilot: color("openpilot") }, ahead = color("ahead")
  c.setTransform(scale, 0, 0, scale, 0, 0)
  c.clearRect(0, 0, box.width, box.height)
  const small = box.height < 330, font = small ? 11 : 12.5, left = small ? 44 : 50, right = box.width - 6, head = font + 7
  const x = t => right - (now - t) / HISTORY_S * (right - left)
  const text = (value, px, py, fill = muted, align = "left", weight = 400) => {
    c.font = `${weight} ${font}px ${css.fontFamily}`; c.fillStyle = fill; c.textAlign = align; c.textBaseline = "middle"; c.fillText(value, px, py)
    return c.measureText(value).width
  }
  const rows = history.filter(row => now - row.t <= HISTORY_S)
  const at = cursor === null ? current : rows.reduce((best, row) => Math.abs(x(row.t) - cursor) < Math.abs(x(best.t) - cursor) ? row : best, rows[0])

  // Who steered, who did gas and brake.
  let y = 2
  for (const [label, key] of [["Steering", row => known(row.steers) ? row.steers ? "openpilot" : "you" : null], ["Pedals", row => pressed(row, "youGas") ? "you" : pedalsBy(row)]]) {
    text(label, 0, y + 5)
    let start = 0
    for (let i = 1; i <= rows.length; i++) {
      if (i < rows.length && key(rows[i]) === key(rows[start])) continue
      const owner = key(rows[start] ?? {})
      if (owner) { c.fillStyle = who[owner]; c.globalAlpha = owner === "you" ? .45 : 1; c.fillRect(x(rows[start].t), y, Math.max(1, x((rows[i] ?? rows.at(-1)).t) - x(rows[start].t)), 9); c.globalAlpha = 1 }
      start = i
    }
    y += 14
  }
  y += 4
  const bottom = box.height - font - 6, total = CHARTS.reduce((sum, chart) => sum + chart.weight, 0), unit = (bottom - y) / total
  for (const chart of CHARTS) {
    const top = y + head, end = y + unit * chart.weight - 5, [low, high] = chart.range
    const py = value => end - (Math.min(high, Math.max(low, value)) - low) / (high - low) * (end - top)
    c.strokeStyle = line; c.lineWidth = 1
    for (const [index, [value, label]] of chart.ticks.entries()) {
      if (index % 2 && chart.id !== "pedals" && end - top < font * 2.6) continue // no room for the middle one
      c.beginPath(); c.moveTo(left, Math.round(py(value)) + .5); c.lineTo(right, Math.round(py(value)) + .5); c.stroke()
      text(label, left - 6, py(value), muted, "right")
    }
    const path = (value, stroke, { dash = [], step = false, thick = 2 } = {}) => {
      c.strokeStyle = stroke; c.lineWidth = thick; c.setLineDash(dash); c.lineJoin = "round"; c.beginPath()
      let last = null
      for (const row of rows) {
        const v = value(row)
        if (!known(v)) { last = null; continue }
        const px = x(row.t)
        if (!last || row.t - last.t > .5) c.moveTo(px, py(v)); else { if (step) c.lineTo(px, py(last.v)); c.lineTo(px, py(v)) }
        last = { t: row.t, v }
      }
      c.stroke(); c.setLineDash([])
    }
    const area = (value, owner) => {
      for (let i = 0; i + 1 < rows.length; i++) {
        const v = value(rows[i]), who_ = owner(rows[i])
        if (!v || !who_) continue
        const zero = py(0), px = x(rows[i].t)
        c.globalAlpha = who_ === "you" ? .6 : .9; c.fillStyle = who[who_]; c.fillRect(px, Math.min(zero, py(v)), Math.max(.6, x(rows[i + 1].t) - px + .4), Math.abs(py(v) - zero))
      }
      c.globalAlpha = 1
    }
    let value = "", keys = []
    if (chart.id === "pedals") {
      const auto = row => pressed(row, "youGas") || pressed(row, "youBrake") ? null : pedalsBy(row) === "you" ? null : pedalsBy(row)
      area(row => row.autoGas, auto); area(row => -(row.autoBrake ?? 0), auto); area(row => row.youGas, () => "you"); area(row => -(row.youBrake ?? 0), () => "you")
      keys = [["You", who.you], ["openpilot", who.openpilot], [box.width < 420 ? "Cruise" : "Truck's cruise", who.cruise]]
      if (at) { const mine = pressed(at, "youGas") || pressed(at, "youBrake"), gas = mine ? at.youGas : at.autoGas, brake = mine ? at.youBrake : at.autoBrake; value = brake > 0 ? `brake ${brake}%` : gas > 0 ? `gas ${gas}%` : "—" }
    } else if (chart.id === "gear") { path(gearNumber, ink, { step: true }); value = shown(at?.gear, gear => gear) }
    else if (chart.id === "rpm") { path(row => row.engineRpm, ink); value = shown(at?.engineRpm, value => whole(Math.round(value / 10) * 10)) + " rpm" }
    else if (chart.id === "boost") { path(row => row.boostPsi, ink); value = shown(at?.boostPsi) + " psi" }
    else {
      path(row => row.cruiseSetMph, muted, { dash: [5, 4], step: true, thick: 1.5 }); path(row => row.aheadMph, ahead); path(row => row.speedMph, ink)
      keys = [["Truck", ink], ["Set speed", muted, true], ["Car ahead", ahead]]
      value = shown(at?.speedMph) + " mph"
    }
    let px = left + text(chart.label, left, y + font / 2 + 1, ink, "left", 600) + (small || box.width < 420 ? 10 : 14)
    c.font = `600 ${font}px ${css.fontFamily}`
    const room = right - c.measureText(value).width - 8
    for (const [name, fill, dashed] of keys) {
      c.font = `400 ${font}px ${css.fontFamily}`
      if (px + 17 + c.measureText(name).width > room) break
      c.strokeStyle = fill; c.lineWidth = 3; c.setLineDash(dashed ? [4, 3] : []); c.beginPath(); c.moveTo(px, y + font / 2 + 1); c.lineTo(px + 12, y + font / 2 + 1); c.stroke(); c.setLineDash([])
      px += 17 + text(name, px + 17, y + font / 2 + 1) + (box.width < 420 ? 8 : 12)
    }
    text(value, right, y + font / 2 + 1, ink, "right", 600)
    y += unit * chart.weight
  }
  text("60 s ago", left, box.height - font / 2 - 1); text("30 s", x(now - 30), box.height - font / 2 - 1, muted, "center"); text(at && cursor !== null ? `${Math.max(0, Math.round(now - at.t))} s ago` : "now", right, box.height - font / 2 - 1, muted, "right")
  if (cursor !== null && at) { c.strokeStyle = ink; c.lineWidth = 1; c.beginPath(); c.moveTo(x(at.t), 0); c.lineTo(x(at.t), bottom); c.stroke() }
}

const MORE = `<p class="dash-truck__more"><span>Fuel <strong>{{ truck.fuel }}</strong> gal</span><span>Outside <strong>{{ truck.outside }}</strong> °F</span></p>
          <p class="dash-truck__more"><span>{{ left[0] }} <strong>{{ left[1] }}</strong> {{ left[2] }}</span><span>{{ left[3] }}</span></p>
          <p v-for="(item, index) in filter" :key="index" class="dash-truck__more"><span>{{ item[0] }} <strong>{{ item[1] }}</strong> {{ item[2] }}</span><span>{{ item[3] }} <strong>{{ item[4] }}</strong> {{ item[5] }}</span></p>`

export const DashboardView = {
  name: "DashboardView",
  components: { EngineLive },
  // history: rows of the last minute, oldest first, each with t in seconds. age: milliseconds since the last row arrived.
  // note: why there are no values. look: "day" or "night" instead of what the phone is set to. The Mark button comes from outside, as slot "mark".
  props: { history: { type: Array, required: true }, age: { type: Number, default: 0 }, tick: { type: Number, default: 0 }, note: { type: String, default: "No connection" },
    look: { type: String, default: "" }, closable: { type: Boolean, default: false }, tiresProven: { type: Boolean, default: TIRES_PROVEN }, engineLive: { type: Object, default: null } },
  // truck: whether its panel is in sight. Only then the comma is asked for the exhaust filter. engineSeen: the same for the gauge's values, which come as engineLive.
  emits: ["close", "truck", "engineSeen"],
  data: () => ({ cursor: null, phone: false, page: "drive", bright: false }),
  computed: {
    pages: () => PAGES,
    day() { return this.look ? this.look === "day" : this.bright },
    whoShort() { return this.gone ? this.note : this.old ? "Old values" : shortDriving(this.who) },
    // The phone has room for one bar per pedal. Its colour says whose foot it is.
    bars() { return this.pedals.map(pedal => ({ label: pedal.label, by: pedal.you > 0 ? "you" : pedal.auto, height: pedal.you > 0 ? pedal.you : pedal.machine })) },
    value() { return Object.fromEntries(this.engine.map(item => [item.id, item])) },
    gone() { return this.age >= GONE_MS },
    old() { return this.age >= OLD_MS && !this.gone },
    now() { return this.tick, this.gone ? {} : this.history.at(-1) ?? {} },
    calm() { return this.half, this.gone ? {} : calm(this.history.slice(-5)) ?? {} },
    half() { return Math.floor(this.tick / 5) },
    who() { return this.tick, this.gone || !this.history.length ? driving(null) : steadyDriving(this.history) },
    engine() {
      const v = this.calm, onOff = value => known(value) ? value ? "On" : "Off" : "—"
      return [
        { id: "boost", label: "Boost", value: shown(v.boostPsi), unit: "psi" },
        { id: "coolant", label: "Coolant", value: shown(v.coolantF), unit: "°F" },
        { id: "power", label: "Power", value: shown(v.horsepower), unit: "hp" },
        { id: "intake", label: "Intake air", value: shown(v.intakeF), unit: "°F" },
        { id: "torque", label: v.torqueLbFt < 0 ? "Engine braking" : "Torque", value: shown(known(v.torqueLbFt) ? Math.abs(v.torqueLbFt) : null), unit: "lb-ft" },
        { id: "battery", label: "Battery", value: shown(v.batteryVolts, value => value.toFixed(1)), unit: "V" },
        { id: "exhaust", label: "Exhaust brake", value: onOff(v.exhaustBrake), on: v.exhaustBrake === true },
        { id: "tow", label: "Tow/haul", value: onOff(v.towHaul), on: v.towHaul === true },
      ]
    },
    pedals() {
      const row = this.now, by = pedalsBy(row), auto = by === "cruise" && !pressed(row, "youGas") && this.who.key === "cruise" || /cruise does/.test(this.who.line) ? "cruise" : "openpilot"
      return [["Brake", "youBrake", "autoBrake"], ["Gas", "youGas", "autoGas"]].map(([label, you, machine]) => ({ label, auto, name: auto === "cruise" ? "Cruise" : "openpilot",
        you: row[you] ?? 0, machine: by === "openpilot" || by === "cruise" && !pressed(row, "youGas") ? row[machine] ?? 0 : 0 }))
    },
    rpm() { return { value: Math.min(100, (this.now.engineRpm ?? 0) / RPM_END * 100), torque: RPM_TORQUE / RPM_END * 100, power: RPM_POWER / RPM_END * 100 } },
    ahead() {
      const v = this.calm, end = 400
      return { seen: known(v.aheadFt), feet: shown(v.aheadFt), gap: shown(v.gapS, value => value.toFixed(1)), closing: closing(v), at: Math.min(100, (v.aheadFt ?? 0) / end * 100), end: `${end} ft` }
    },
    steering() {
      const v = this.now, c = this.calm, part = value => -(value ?? 0) / TORQUE_LIMIT * 50 // left is positive on the bus
      const limit = v.steers && Math.abs(v.given ?? 0) >= TORQUE_LIMIT - 1
      return { on: v.steers === true, limit, given: part(v.given), asked: part(v.asked), text: known(c.given) && v.steers ? `${whole(Math.abs(c.given))} of ${TORQUE_LIMIT}` : "—",
        note: v.steers ? limit ? "At the limit" : "" : known(v.speedMph) && v.speedMph < STEER_FROM_MPH ? `Steering starts at ${STEER_FROM_MPH} mph` : known(v.steers) ? "You steer" : "" }
    },
    more() {
      const v = this.calm, { power, torque, intake, battery } = this.value
      return [{ label: "Gear", value: shown(this.now.gear, gear => gear) }, { label: "Engine", value: shown(v.engineRpm, value => whole(Math.round(value / 10) * 10)), unit: "rpm" }, power, torque, intake, battery,
        { label: v.closingMph <= -.5 ? "Pulling away" : "Closing", value: shown(known(v.closingMph) ? Math.abs(v.closingMph) : null), unit: "mph" },
        { label: "Average", value: shown(v.economyMpg, value => value.toFixed(1)), unit: "mpg" }]
    },
    lane() {
      const found = lane(this.calm)
      return found && { ...found, left: (found.width / 2 + found.offset - TRUCK_WIDTH_IN / 2) / found.width * 100, size: TRUCK_WIDTH_IN / found.width * 100 }
    },
    truck() {
      const v = this.now, open = v.doorsOpen ?? []
      return { open: Object.fromEntries(Object.keys(DOORS).map(door => [door, open.includes(door)])), doors: !known(v.doorsOpen) ? "—" : open.length ? `${open.map(door => DOORS[door]).join(", ")} open` : "Doors closed",
        lock: known(v.locked) ? v.locked ? "Locked" : "Unlocked" : "—", wheels: TIRE_PLACES.map((name, tire) => ({ name, psi: shown(v.tiresPsi?.[tire]), x: name.endsWith("right") ? 110 : 10, y: name.startsWith("Front") ? 58 : 170 })), left: v.left === true, right: v.right === true, outside: shown(v.outsideF), fuel: shown(v.fuelGallons) }
    },
    left() { return milesLeft(this.now.milesLeft, this.now.rangeMiles) },
    filter() { return filterRows(this.now.filter) },
    truckSeen() { return !this.phone || this.page === "truck" },
  },
  watch: { tick() { this.draw() }, age() { this.draw() }, cursor() { this.draw() }, page() { this.cursor = null; this.$nextTick(this.draw) }, truckSeen(seen) { this.$emit("truck", seen) }, phone() { this.$nextTick(this.draw) }, day() { this.$nextTick(this.draw) } },
  mounted() {
    this.size = matchMedia(PHONE)
    this.light = matchMedia("(prefers-color-scheme: light)")
    this.fit = () => { this.phone = this.size.matches; this.bright = this.light.matches }
    this.size.addEventListener("change", this.fit)
    this.light.addEventListener("change", this.fit)
    this.fit()
    this.$emit("truck", this.truckSeen)
    this.observer = new ResizeObserver(() => this.draw())
    this.observer.observe(this.$refs.root)
    this.draw()
  },
  beforeUnmount() { this.$emit("truck", false); this.size.removeEventListener("change", this.fit); this.light.removeEventListener("change", this.fit); this.observer.disconnect() },
  methods: {
    shown, known,
    draw() { if (this.$refs.charts) drawCharts(this.$refs.charts, this.gone ? [] : this.history, this.history.at(-1)?.t ?? 0, this.cursor, this.gone || !this.history.length ? null : { ...this.calm, youGas: this.now.youGas, youBrake: this.now.youBrake, autoGas: this.now.autoGas, autoBrake: this.now.autoBrake, gear: this.now.gear, speedMph: this.now.speedMph }) },
    press(event) { this.start = { x: event.clientX, y: event.clientY, at: event.timeStamp, id: event.pointerId } },
    release(event) {
      const start = this.start, x = event.clientX - start?.x, y = event.clientY - start?.y
      this.start = null
      if (!start || start.id !== event.pointerId || event.timeStamp - start.at > SWIPE_MS || Math.abs(x) < SWIPE_PX || Math.abs(x) < 1.5 * Math.abs(y)) return
      const next = PAGES.findIndex(([id]) => id === this.page) + (x < 0 ? 1 : -1)
      if (PAGES[next]) this.page = PAGES[next][0]
    },
    point(event) { this.cursor = event.clientX - this.$refs.charts.getBoundingClientRect().left },
  },
  template: `
    <div v-if="phone" ref="root" class="dash dash-phone" :class="{ 'is-old': old, 'is-day': day }" @pointerdown="press" @pointerup="release" @pointercancel="start = null">
      <nav class="dp-nav" aria-label="Dashboard pages"><button v-if="closable" type="button" @click="$emit('close')">Close</button><button v-for="[id, label] in pages" :key="id" type="button" :aria-current="page === id ? 'page' : null" @click="page = id">{{ label }}</button></nav>
      <!-- Drive stays in place behind the other pages: the Mark button must be able to say "Not saved" when he comes back. -->
      <main v-show="page === 'drive'" class="dp-drive">
        <section class="dp-who" :class="['is-' + who.key, { 'is-part': who.part }]" aria-label="Driving now"><strong>{{ who.word }}</strong><p>{{ whoShort }}</p></section>
        <section class="dp-speed" aria-label="Speed">
          <div class="dp-speed__main"><strong>{{ shown(now.speedMph) }}</strong><p>Set <b>{{ shown(now.cruiseSetMph) }}</b></p></div>
          <div v-for="bar in bars" :key="bar.label" class="dp-bar" :class="'is-' + bar.label.toLowerCase()"><span><i :class="'is-' + bar.by" :style="{ height: bar.height + '%' }"></i></span><small>{{ bar.label }}</small></div>
        </section>
        <section class="dp-ahead" aria-label="Car ahead"><h2>Car ahead</h2>
          <p v-if="ahead.seen"><span><strong>{{ ahead.feet }}</strong> ft</span><span><strong>{{ ahead.gap }}</strong> s</span></p><p v-else class="is-none">{{ known(now.speedMph) ? 'None' : '—' }}</p></section>
        <section v-for="id in ['boost', 'coolant']" :key="id" class="dp-gauge" :class="'is-' + id"><h2>{{ value[id].label }}</h2><p><strong>{{ value[id].value }}</strong> {{ value[id].unit }}</p></section>
        <section class="dp-modes" aria-label="Modes"><p v-for="id in ['exhaust', 'tow']" :key="id" :class="{ 'is-on': value[id].on }"><span>{{ value[id].label }}</span><strong>{{ value[id].value }}</strong></p></section>
        <div class="dp-mark"><slot name="mark" /></div>
      </main>
      <main v-if="page === 'charts'" class="dp-charts">
        <section class="dash-panel dash-charts" aria-label="Last 60 seconds"><canvas ref="charts" role="img" aria-label="Last 60 seconds: gas and brake, gear, engine speed, boost, speed"
        @pointerdown="point" @pointermove="point" @pointerleave="cursor = null" @pointercancel="cursor = null"></canvas></section>
      </main>
      <main v-if="page === 'engine'" class="dp-engine"><EngineLive :engine="gone ? null : engineLive" :note="gone ? note : old ? 'Old values' : ''" @seen="$emit('engineSeen', $event)" /></main>
      <main v-if="page === 'truck'" class="dp-truck">
        <section class="dash-panel dash-steering" :class="{ 'is-limit': steering.limit }"><h2>Steering torque <small>{{ steering.note }}</small></h2>
        <div class="dash-torque" aria-hidden="true"><i :style="{ left: Math.min(50, 50 + steering.given) + '%', width: Math.abs(steering.given) + '%' }"></i><b v-if="steering.on" :style="{ left: 50 + steering.asked + '%' }"></b><em></em></div>
        <p class="dash-torque__text"><span>left</span><span><strong>{{ steering.text }}</strong><template v-if="steering.on"> given, <i class="dash-tick"></i>asked</template></span><span>right</span></p>
        <div class="dash-lane" :class="{ 'is-empty': !lane }" aria-hidden="true"><i v-if="lane" :style="{ left: lane.left + '%', width: lane.size + '%' }"></i></div>
        <p class="dash-lane__text">{{ lane ? lane.text : known(now.speedMph) ? 'No lane lines seen' : '—' }}</p></section>
        <section class="dash-panel dp-rest" aria-label="More values"><p v-for="item in more" :key="item.label"><span>{{ item.label }}</span><strong>{{ item.value }} <small>{{ item.unit }}</small></strong></p></section>
        <section class="dash-panel dash-truck" aria-label="The truck from above">
        <svg viewBox="0 0 120 210" aria-hidden="true">
          <path class="arrow" :class="{ 'is-on': truck.left }" d="M16 26 L4 34 L16 42 Z"/><path class="arrow" :class="{ 'is-on': truck.right }" d="M104 26 L116 34 L104 42 Z"/>
          <g class="wheels"><rect x="21" y="36" width="9" height="27" rx="3"/><rect x="90" y="36" width="9" height="27" rx="3"/><rect x="21" y="150" width="9" height="27" rx="3"/><rect x="90" y="150" width="9" height="27" rx="3"/></g>
          <path class="mirror" d="M29 66 L20 70 L21 74 L29 73 Z M91 66 L100 70 L99 74 L91 73 Z"/><path class="body" d="M34 14 Q60 2 86 14 Q91 18 91 28 L91 200 Q91 204 87 204 L33 204 Q29 204 29 200 L29 28 Q29 18 34 14 Z"/>
          <path class="glass" d="M36 62 Q60 53 84 62 L80 76 Q60 71 40 76 Z"/><path class="glass" d="M40 126 L80 126 L82 133 L38 133 Z"/><rect class="roof" x="38" y="78" width="44" height="46" rx="4"/><rect class="bed" x="36" y="140" width="48" height="59" rx="3"/>
          <g v-if="tiresProven" class="psi"><text v-for="wheel in truck.wheels" :key="wheel.name" :x="wheel.x" :y="wheel.y">{{ wheel.psi }}</text></g>
          <g class="doors" :class="{ 'is-unknown': !known(now.doorsOpen) }"><path :class="{ 'is-open': truck.open.driver }" :d="truck.open.driver ? 'M29 76 L11 90' : 'M29 76 L29 100'"/><path :class="{ 'is-open': truck.open.passenger }" :d="truck.open.passenger ? 'M91 76 L109 90' : 'M91 76 L91 100'"/>
            <path :class="{ 'is-open': truck.open.rearLeft }" :d="truck.open.rearLeft ? 'M29 103 L11 117' : 'M29 103 L29 127'"/><path :class="{ 'is-open': truck.open.rearRight }" :d="truck.open.rearRight ? 'M91 103 L109 117' : 'M91 103 L91 127'"/></g>
        </svg>
        <div class="dash-truck__text"><p><strong>{{ truck.lock }}</strong><span>{{ truck.doors }}</span></p>
          <p v-if="tiresProven" :aria-label="truck.wheels.map(wheel => wheel.name + ' ' + wheel.psi + ' psi').join(', ')"><span>Tires, at the wheels</span><span>psi</span></p>
          <p v-else><span>Tires, psi</span><span class="dash-tires"><b v-for="(wheel, index) in truck.wheels" :key="index">{{ wheel.psi }}</b></span><small>Which wheel is which isn't known yet</small></p>
          ${MORE}</div>
      </section>
      </main>
    </div>
    <div v-else ref="root" class="dash" :class="{ 'is-old': old, 'is-day': day }">
      <section class="dash-panel dash-who" :class="['is-' + who.key, { 'is-part': who.part }]">
        <div class="dash-who__now"><span>Driving now</span><strong>{{ who.word }}</strong><p>{{ gone ? note : old ? 'Old values, waiting for the comma' : who.line }}</p></div>
        <div class="dash-mark"><slot name="mark" /></div><button v-if="closable" type="button" class="dash-close" @click="$emit('close')">Close</button>
      </section>

      <section class="dash-panel dash-speed" aria-label="Speed and pedals">
        <div v-for="pedal in pedals" :key="pedal.label" class="dash-pedal" :class="'is-' + pedal.label.toLowerCase()">
          <div class="dash-pedal__bars"><span><i class="is-you" :style="{ height: pedal.you + '%' }"></i></span><span><i :class="'is-' + pedal.auto" :style="{ height: pedal.machine + '%' }"></i></span></div>
          <div class="dash-pedal__names"><span>You</span><span>{{ pedal.name }}</span></div><strong>{{ pedal.label }}</strong>
        </div>
        <div class="dash-speed__main"><p class="dash-speed__number"><strong>{{ shown(now.speedMph) }}</strong><span>mph</span></p>
          <p class="dash-speed__line"><span>Set <strong>{{ shown(now.cruiseSetMph) }}</strong></span><span>Gear <strong>{{ shown(now.gear, gear => gear) }}</strong></span></p></div>
        <div class="dash-rpm"><div class="dash-rpm__bar"><b :style="{ left: rpm.torque + '%', width: rpm.power - rpm.torque + '%' }"></b><i :style="{ width: rpm.value + '%' }"></i></div>
          <div class="dash-rpm__scale"><span>0</span><span :style="{ left: rpm.torque + '%' }"><em>most torque</em> 1,700</span><span :style="{ left: rpm.power + '%' }"><em>most power</em> 2,800</span></div>
          <p><strong>{{ shown(calm.engineRpm, value => (Math.round(value / 10) * 10).toLocaleString('en-US')) }}</strong> rpm</p></div>
      </section>

      <section class="dash-panel dash-ahead" :class="{ 'is-empty': !ahead.seen }"><h2>Car ahead <small>the car that openpilot sees</small></h2>
        <template v-if="ahead.seen"><p class="dash-ahead__feet"><strong>{{ ahead.feet }}</strong> ft</p><p class="dash-ahead__line"><span><strong>{{ ahead.gap }}</strong> s gap</span><span>{{ ahead.closing }}</span></p>
          <div class="dash-ahead__bar" aria-hidden="true"><i :style="{ width: ahead.at + '%' }"></i></div><p class="dash-note"><span>0</span><span>{{ ahead.end }}</span></p></template>
        <p v-else class="dash-ahead__none">{{ known(now.speedMph) ? 'None' : '—' }}</p></section>

      <section class="dash-panel dash-engine" aria-label="Engine"><div v-for="item in engine" :key="item.id" :class="{ 'is-on': item.on }"><span>{{ item.label }}</span><p><strong>{{ item.value }}</strong> {{ item.unit }}</p></div></section>

      <section class="dash-panel dash-charts" aria-label="Last 60 seconds"><canvas ref="charts" role="img" aria-label="Last 60 seconds: gas and brake, gear, engine speed, boost, speed"
        @pointerdown="point" @pointermove="point" @pointerleave="cursor = null" @pointercancel="cursor = null"></canvas></section>

      <section class="dash-panel dash-steering" :class="{ 'is-limit': steering.limit }"><h2>Steering torque <small>{{ steering.note }}</small></h2>
        <div class="dash-torque" aria-hidden="true"><i :style="{ left: Math.min(50, 50 + steering.given) + '%', width: Math.abs(steering.given) + '%' }"></i><b v-if="steering.on" :style="{ left: 50 + steering.asked + '%' }"></b><em></em></div>
        <p class="dash-torque__text"><span>left</span><span><strong>{{ steering.text }}</strong><template v-if="steering.on"> given, <i class="dash-tick"></i>asked</template></span><span>right</span></p>
        <div class="dash-lane" :class="{ 'is-empty': !lane }" aria-hidden="true"><i v-if="lane" :style="{ left: lane.left + '%', width: lane.size + '%' }"></i></div>
        <p class="dash-lane__text">{{ lane ? lane.text : known(now.speedMph) ? 'No lane lines seen' : '—' }}</p></section>

      <section class="dash-panel dash-truck" aria-label="The truck from above">
        <svg viewBox="0 0 120 210" aria-hidden="true">
          <path class="arrow" :class="{ 'is-on': truck.left }" d="M16 26 L4 34 L16 42 Z"/><path class="arrow" :class="{ 'is-on': truck.right }" d="M104 26 L116 34 L104 42 Z"/>
          <g class="wheels"><rect x="21" y="36" width="9" height="27" rx="3"/><rect x="90" y="36" width="9" height="27" rx="3"/><rect x="21" y="150" width="9" height="27" rx="3"/><rect x="90" y="150" width="9" height="27" rx="3"/></g>
          <path class="mirror" d="M29 66 L20 70 L21 74 L29 73 Z M91 66 L100 70 L99 74 L91 73 Z"/><path class="body" d="M34 14 Q60 2 86 14 Q91 18 91 28 L91 200 Q91 204 87 204 L33 204 Q29 204 29 200 L29 28 Q29 18 34 14 Z"/>
          <path class="glass" d="M36 62 Q60 53 84 62 L80 76 Q60 71 40 76 Z"/><path class="glass" d="M40 126 L80 126 L82 133 L38 133 Z"/><rect class="roof" x="38" y="78" width="44" height="46" rx="4"/><rect class="bed" x="36" y="140" width="48" height="59" rx="3"/>
          <g v-if="tiresProven" class="psi"><text v-for="wheel in truck.wheels" :key="wheel.name" :x="wheel.x" :y="wheel.y">{{ wheel.psi }}</text></g>
          <g class="doors" :class="{ 'is-unknown': !known(now.doorsOpen) }"><path :class="{ 'is-open': truck.open.driver }" :d="truck.open.driver ? 'M29 76 L11 90' : 'M29 76 L29 100'"/><path :class="{ 'is-open': truck.open.passenger }" :d="truck.open.passenger ? 'M91 76 L109 90' : 'M91 76 L91 100'"/>
            <path :class="{ 'is-open': truck.open.rearLeft }" :d="truck.open.rearLeft ? 'M29 103 L11 117' : 'M29 103 L29 127'"/><path :class="{ 'is-open': truck.open.rearRight }" :d="truck.open.rearRight ? 'M91 103 L109 117' : 'M91 103 L91 127'"/></g>
        </svg>
        <div class="dash-truck__text"><p><strong>{{ truck.lock }}</strong><span>{{ truck.doors }}</span></p>
          <p v-if="tiresProven" :aria-label="truck.wheels.map(wheel => wheel.name + ' ' + wheel.psi + ' psi').join(', ')"><span>Tires, at the wheels</span><span>psi</span></p>
          <p v-else><span>Tires, psi</span><span class="dash-tires"><b v-for="(wheel, index) in truck.wheels" :key="index">{{ wheel.psi }}</b></span><small>Which wheel is which isn't known yet</small></p>
          ${MORE}</div>
      </section>
    </div>`,
}

// The comma sends rows of a tenth of a second, a few at a time. They are shown at their own pace, about half a second later.
export const ASK_MS = 500, ROW_MS = 100
const BEHIND = 7 // rows waiting; more than that are shown at once
const ROW_NUMBERS = ["speedMph", "engineRpm", "torqueLbFt", "horsepower", "boostPsi", "cruiseSetMph", "youBrake", "youGas", "autoBrake", "autoGas", "asked", "given",
  "laneLeftIn", "laneRightIn", "aheadFt", "aheadMph", "gapS", "closingMph"]
const one = (value, valid) => value === null || valid(value)

export function validateDashboard(data) {
  validateTruck(data)
  let last = 0
  if (!Array.isArray(data.rows) || data.rows.length > 100 || !data.rows.every(row => {
    const next = Number.isSafeInteger(row?.ms) && row.ms > last && ROW_NUMBERS.every(key => one(row[key], Number.isFinite)) &&
      ["steers", "left", "right"].every(key => one(row[key], value => typeof value === "boolean")) && one(row.gear, value => /^(P|R|N|D[1-6]?)$/.test(value)) &&
      one(row.cruise, value => ["active", "ready", "off"].includes(value)) && one(row.autoPedals, value => ["openpilot", "cruise"].includes(value))
    last = row?.ms
    return next
  })) throw new Error("Invalid dashboard rows")
  const { report = null, range = null, filter = null, engine = null } = data
  if (report && !(typeof report.drive === "string" && Number.isSafeInteger(report.made) && Number.isFinite(report.miles))) throw new Error("Invalid report")
  return { ...data, range: validRange(range) ? range : null, filter: validFilter(filter) ? filter : null, engine: validEngineLive(engine) ? engine : null }  // the other values don't go with them
}

export class DashboardFeed {
  constructor({ publish, unauthorized = () => {}, heard = () => {}, fetcher = (...args) => fetch(...args), now = () => performance.now(),
    later = (fn, ms) => setTimeout(fn, ms), cancel = id => clearTimeout(id) }) {
    Object.assign(this, { publish, unauthorized, heard, fetcher, now, later, cancel })
    this.history = [] // the last minute, shown already. Kept while the phone is locked.
    this.active = this.truck = this.engineSeen = false
    this.generation = this.tick = 0
    this.pause()
  }
  pause() {
    this.waiting = []
    this.engine = null
    this.state = "waiting"
    this.receivedAt = -Infinity
    this.shown = ""
  }
  start() {
    this.stop()
    this.active = true
    this.pause()
    this.step()
    return this.load()
  }
  stop() {
    this.active = false
    this.generation++
    for (const timer of [this.timer, this.deadline, this.pace]) this.cancel(timer)
    this.request?.abort()
    this.timer = this.deadline = this.pace = this.request = null
  }
  // Goes by the clock alone, so values also turn old while a request hangs.
  step() {
    this.pace = this.later(() => this.step(), ROW_MS)
    let row = null
    do {
      row = this.waiting.shift() ?? row
      if (row) this.history.push(row)
    } while (this.waiting.length > BEHIND)
    if (row) {
      this.tick++
      const first = this.history.findIndex(item => row.t - item.t <= HISTORY_S)
      if (first > 0) this.history.splice(0, first)
    }
    const passed = this.now() - this.receivedAt, age = passed >= GONE_MS ? GONE_MS : passed >= OLD_MS ? OLD_MS : 0
    const shown = [this.tick, age, this.state].join()
    if (shown === this.shown) return
    this.shown = shown
    this.publish({ tick: this.tick, age, state: this.state })
  }
  received({ state, values, rows, range = null, filter = null, engine = null }) {
    this.state = state
    this.engine = engine
    if (state !== "current") this.waiting = []
    if (state === "off" || state === "other-vehicle") this.receivedAt = -Infinity
    if (!rows.length) return
    const newest = this.waiting.at(-1) ?? this.history.at(-1)
    if (newest && rows[0].ms <= newest.ms) this.history.length = this.waiting.length = 0 // the comma was started again since
    this.waiting.push(...rows.map(row => ({ ...values, milesLeft: range, filter, ...row, t: row.ms / 1000 })))
    this.receivedAt = this.now()
  }
  get newest() { return (this.waiting.at(-1) ?? this.history.at(-1))?.ms ?? 0 }
  async load() {
    if (!this.active || this.request) return
    const generation = ++this.generation, request = this.request = new AbortController(), started = this.now()
    const finish = () => {
      this.cancel(this.deadline)
      this.deadline = this.request = null
      this.timer = this.later(() => { this.timer = null; this.load() }, Math.max(ROW_MS, ASK_MS - (this.now() - started)))
    }
    this.deadline = this.later(() => {
      if (generation !== this.generation) return
      this.generation++
      request.abort()
      finish()
    }, 3000)
    const options = { signal: request.signal, cache: "no-store", credentials: "same-origin" }
    try {
      const response = await this.fetcher(`./api/truck/dashboard?after=${this.newest}${this.truck ? "&filter=1" : ""}${this.engineSeen ? "&engine=1" : ""}`, options)
      if (generation !== this.generation) return
      if (response.status === 401) {
        // The session on this comma ends every half hour. Next to it a new one needs no password, and the values can stay.
        const session = await this.fetcher("./api/auth/session", options).then(answer => answer.json())
        if (generation !== this.generation) return
        if (session?.authenticated !== true) { this.stop(); this.unauthorized(); return }
      } else if (response.ok) {
        const data = validateDashboard(await response.json())
        if (generation !== this.generation) return
        this.received(data)
        this.heard(data)
      } else {
        const body = await response.json().catch(() => null)
        if (generation !== this.generation) return
        if (["access_unavailable", "setup_required"].includes(body?.code)) { this.stop(); this.unauthorized(); return }
      }
    } catch {
      if (generation !== this.generation) return
    }
    finish()
  }
}

const NOTES = { waiting: "Reading the truck", off: "The truck is off", "other-vehicle": "Not this vehicle" }

export const DashboardPage = {
  name: "DashboardPage",
  components: { DashboardView, MarkButton, ReportView },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true }, go: { type: Function, required: true } },
  data: () => ({ live: { tick: 0, age: GONE_MS, state: "waiting" }, marking: false, report: null, slept: false }),
  created() {
    this.awake = new KeepAwake()
    this.park = new ParkReport({ publish: report => { this.report = report } })
    this.feed = new DashboardFeed({ unauthorized: this.unauthorized, heard: answer => this.park.received(answer), publish: live => { this.live = live; this.marking = markable(live.state, this.marking) } })
  },
  mounted() {
    this.bar = document.querySelector('meta[name="theme-color"]')
    this.barColor = this.bar?.content
    this.bar?.setAttribute("content", "#07070f")
    if (this.mode !== "local") return
    this.visibility = () => {
      if (document.hidden) { this.feed.stop(); this.awake.stop() }
      else { this.feed.start(); if (!this.resting) this.awake.start() }
    }
    document.addEventListener("visibilitychange", this.visibility)
    this.visibility()
  },
  beforeUnmount() {
    if (this.visibility) document.removeEventListener("visibilitychange", this.visibility)
    this.bar?.setAttribute("content", this.barColor)
    clearTimeout(this.sleeping)
    this.feed.stop()
    this.park.stop()
    this.awake.stop()
  },
  // The page stays when the comma goes dark, but it doesn't keep the phone's screen on all night: with a report on it that ends at once, otherwise
  // after two minutes, because the connection may only be gone for a moment.
  watch: {
    quiet: { immediate: true, handler(quiet) {
      clearTimeout(this.sleeping)
      this.slept = false
      if (quiet) this.sleeping = setTimeout(() => { this.slept = true }, SLEEP_MS)
    } },
    resting(resting) { if (resting) this.awake.stop(); else if (!document.hidden) this.awake.start() },
  },
  methods: { reportName, reportLength },
  computed: { quiet() { return this.live.age === GONE_MS || this.live.state === "off" }, resting() { return this.slept || this.report !== null && this.live.age === GONE_MS }, note() { return this.mode === "local" ? NOTES[this.live.state] ?? "No connection" : "Open this on your comma" } },
  template: `
    <Teleport to="body"><div class="dash-full" :class="{ 'is-report': report }" @pointerdown.capture="park.touch()">
      <main v-if="report" class="dash-report">
        <header class="gx-settings__header gx-report__head"><h2>{{ reportName(report.drive) }}</h2><p>{{ reportLength(report.drive) }}</p>
          <button type="button" class="gx-btn gx-btn--tonal" @click="park.close()"><i class="bi bi-speedometer2" aria-hidden="true"></i> Dashboard</button></header>
        <ReportView :data="report" :linked="false" />
      </main>
      <DashboardView v-else :history="feed.history" :tick="live.tick" :age="live.age" :note="note" :engine-live="feed.engine" closable @close="go('/truck')" @truck="feed.truck = $event" @engine-seen="feed.engineSeen = $event">
        <template #mark><MarkButton v-if="marking" /></template>
      </DashboardView>
    </div></Teleport>`,
}
