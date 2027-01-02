import { SnapshotFeed } from "./snapshot-feed.js"
import { GxState } from "./state.js"
import { TripFacts, headline, missed, shortDay, trip, tripName } from "./trips.js"
import { TruckFeed } from "./truck.js"
import { MarkClip, moving } from "./clip.js"

// The report of one drive: how much openpilot drove, where the driver stepped in, how calm it was. Quiet: it is there when somebody looks.
// Nothing on this page grades the driver, and what the recording doesn't say is said to be unknown.

// Whether the word "calm" matches what the driver feels. Nobody has confirmed it yet, and until then the page says so.
export const CALM_CONFIRMED = false
// How much the driver's own hands sway from drive to drive, against their own average: the grey band. trip_log says "more" and "calmer" only outside of it.
export const BAND = [.72, 1.29]
const LOW = .6, HIGH = 2

const COUNTS = ["hands", "gas", "brake", "itself", "attention", "unknown"], CALM = ["more", "same", "calmer", "short", "none"]
const KINDS = ["swing", "cut", "limit", "along", "unknown", "sway", "steadied", "weak", "gas", "braked", "end"]
const CHOICES = { who: ["openpilot", "cruise"], ahead: ["cut in", "car", "none"], what: ["steering", "cruise", "both"], how: ["attention", "itself", "brake", "button", "unknown"] }
const finite = value => typeof value === "number" && Number.isFinite(value), count = value => Number.isSafeInteger(value) && value >= 0
const list = (value, most, valid) => Array.isArray(value) && value.length <= most && value.every(valid)
const calm = value => value === null || value && CALM.includes(value.word) && finite(value.minutes) && (value.ratio === null || finite(value.ratio) && value.ratio > 0)
const place = item => item && [item.t, item.until, item.mph, item.n].every(count) && KINDS.includes(item.kind) && (item.seconds === undefined || count(item.seconds)) &&
  Object.entries(CHOICES).every(([key, words]) => item[key] === undefined || words.includes(item[key]))
const report = value => value === null || value && COUNTS.every(key => count(value[key])) && count(value.step) && value.step > 0 &&
  ["steering", "slow", "openpilot", "cruise"].every(key => finite(value.miles?.[key])) && value.why && Object.values(value.why).every(count) &&
  list(value.strip, 5000, run => list(run, 3, count) && run.length === 3 && run[0] < 4 && run[1] < 4 && run[2] > 0) && value.strip.length > 0 &&
  list(value.speed, 5000, count) && value.speed.length > 0 && list(value.places, 500, place)
const earlier = item => item && typeof item.id === "string" && /^\d{4}-\d{2}-\d{2}$/.test(item.day) && (item.time === null || /^\d\d:\d\d$/.test(item.time)) &&
  finite(item.miles) && (item.steeringMiles === null || finite(item.steeringMiles)) && calm(item.calm) && typeof item.newSoftware === "boolean"

const KINDS_OF_SLOWING = ["pads", "air", "engine", "exhaust"]
const slowed = value => value === undefined || value === null || finite(value.needed) && typeof value.tow === "boolean" &&
  (value.percent === null || KINDS_OF_SLOWING.every(key => count(value.percent?.[key])) && KINDS_OF_SLOWING.reduce((sum, key) => sum + value.percent[key], 0) === 100) &&
  (value.usual === null || list(value.usual, 2, count) && value.usual.length === 2)
export const validReport = data => data?.schemaVersion === 1 && ["ready", "reading", "other-vehicle"].includes(data.state) && count(data.pending) &&
  typeof data.newest === "boolean" && slowed(data.slowed) && report(data.report) && calm(data.calm) && list(data.before, 20, finite) && list(data.trend, 50, earlier) &&
  list(data.marks, 500, mark => count(mark?.t) && typeof mark.id === "string" && typeof mark.word === "string") &&
  (data.drive === null ? data.report === null : Boolean(trip(data.drive)) && data.trend.length > 0 && (data.report === null) === (data.calm === null))

export const reportFeed = drive => class extends SnapshotFeed {
  static interval = 60000
  static subject = "the report"
  static unavailable = "The report is unavailable."
  static invalid = "The report is unavailable."
  static valid = validReport
  static get endpoint() {
    return "./api/truck/trips/report?timezone=" + encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC") + (drive ? "&drive=" + encodeURIComponent(drive) : "")
  }
}

const miles = value => value.toFixed(1)
export const clock = seconds => `${Math.floor(seconds / 60)}:${String(Math.floor(seconds % 60)).padStart(2, "0")}`
export const times = number => number === 1 ? "once" : number === 2 ? "twice" : `${number} times`
const some = value => value >= .05  // what rounds to 0.0 miles isn't shown

export function shares({ miles: total }, { miles: part }) {
  const rest = (...parts) => Math.max(0, total - parts.reduce((sum, value) => sum + value, 0))
  return [
    { id: "steering", name: "Steering, miles", parts: [["openpilot", part.steering, "openpilot"], ["you", rest(part.steering, part.slow), "you"], ["slow", part.slow, "you, under 36 mph"]] },
    { id: "pedals", name: "Gas and brake, miles", parts: [["openpilot", part.openpilot, "openpilot"], ["cruise", part.cruise, "truck's cruise"], ["you", rest(part.openpilot, part.cruise), "you"]] },
  ].map(share => ({ ...share, parts: share.parts.filter(item => some(item[1])).map(([key, value, name]) => ({ key, value, name, text: miles(value) })) }))
}

// What took speed away: of all of it, in percent.
export const SLOWING = [["pads", "Brake pads"], ["air", "Air and rolling"], ["engine", "Engine, no fuel"], ["exhaust", "Exhaust brake"]]
export const slowing = ({ percent }) => SLOWING.map(([key, name]) => ({ key, name, value: percent[key], text: percent[key] ? percent[key] + "%" : "under 1%" }))
export const slowNote = ({ tow, usual }) => "Whenever the engine wasn't pushing. The pads' share can be off by about 3 points." +
  (usual ? ` Eight of ten ${tow ? "drives without tow/haul" : "drives"}: ${usual[0]} to ${usual[1]}% pads.` : "") +
  (tow ? " A trailer's own brakes and wind aren't seen." : "")

// The driver's hands, gas and brake. The steering that ends below 36 mph is none of them: there the truck takes no steering from anybody but the driver.
export const stepped = item => item.hands + item.gas + item.brake
export const used = item => some(item.miles.steering + item.miles.openpilot + item.miles.cruise)
export function title(item) {
  const number = stepped(item)
  if (!used(item) && !item.itself) return "openpilot and the cruise stayed off"
  return number ? `You stepped in ${times(number)}` : item.itself ? `${some(item.miles.steering) ? "It" : "The cruise"} went off by itself ${times(item.itself)}` : "You never stepped in"
}
export function reasons({ why, attention, unknown }) {
  const unclear = (why.along ?? 0) + (why.unknown ?? 0)
  const hands = [why.swing && `${why.swing} to steady a swing`, why.cut && `${why.cut} in a cut curve`, why.limit && `${why.limit} in a curve where it ran out of strength`,
    unclear && `${unclear} with no reason in the log`].filter(Boolean).join(", ")
  return [hands && `Hands on the wheel: ${hands}.`, attention && `The attention alarm switched it off ${times(attention)}.`,
    unknown && `It went off ${times(unknown)}, the log doesn't say why.`].filter(Boolean).join(" ")
}

export const calmTitle = ({ word }) => ({ more: "Swayed more than your own hands", same: "As calm as your own hands", calmer: "Calmer than your own hands",
  short: "Calm or not: too short to judge" })[word]
export function calmNote({ word, minutes, ratio }, before) {
  if (word === "short") return minutes < 2 ? `Only ${minutes} minutes on straight road without your hands. It takes 2.` : `${minutes} minutes on straight road without your hands. Not enough for an answer yet.`
  const range = before.length < 3 ? "" : ratio > 1.1 * Math.max(...before) ? `Busier than your last ${before.length} drives.` :
    ratio < Math.min(...before) / 1.1 ? `Calmer than your last ${before.length} drives.` : `Within the range of your last ${before.length} drives.`
  return `${minutes} minutes on straight road without your hands. ${range}`.trim()
}
export const swayAt = ratio => 100 * Math.min(1, Math.max(0, Math.log(ratio / LOW) / Math.log(HIGH / LOW)))

const owner = who => who === "openpilot" ? "openpilot" : "The truck's cruise"
export function placeText(item) {
  const { kind, seconds = 0, who, slowed, ahead, what, how, n } = item, thing = { steering: "steering", cruise: "the cruise", both: "steering and cruise" }[what]
  if (kind === "gas") return (slowed ? `${owner(who)} slowed down, you pressed the gas` : "You pressed the gas") + (seconds >= 20 ? ` for ${seconds} seconds` : "")
  if (kind === "braked") return `${owner(who)} braked hard ${{ "cut in": "for a car that cut in", car: "for the car ahead", none: "with no car seen ahead" }[ahead]}`
  if (kind === "end") return { button: `You switched ${thing} off`, brake: `You braked, ${thing} went off`, attention: `The attention alarm switched ${thing} off`,
    itself: `${thing[0].toUpperCase()}${thing.slice(1)} went off by ${what === "both" ? "themselves" : "itself"}`,
    unknown: `${thing[0].toUpperCase()}${thing.slice(1)} went off, the log doesn't say why` }[how]
  return { swing: "The wheel swung, you steadied it", cut: "Cut the curve, you steered back out", limit: "Steering ran out of strength in a curve, you helped",
    along: "You steered along" + (n === 1 && seconds ? ` for ${seconds} seconds` : ""), unknown: "You steered for a moment", sway: "Swayed", steadied: "Swayed, you steadied it",
    weak: "Steering ran out of strength in a curve", mark: item.word ? `You marked this moment: ${item.word}` : "You marked this moment" }[kind]
}
export const tone = ({ kind, how }) => ({ sway: "sway", steadied: "sway", braked: "braked", weak: "weak", mark: "mark" })[kind] ??
  (kind === "end" && !["button", "brake"].includes(how) ? "off" : "you")
export const SHAPES = { sway: "M1 8c2-6 4-6 7 0s5 6 7 0", you: "M8 3.2a4.8 4.8 0 1 0 0 9.6 4.8 4.8 0 0 0 0-9.6z", off: "M3.5 3.5l9 9m0-9l-9 9", braked: "M2.5 4.5h11L8 13z",
  weak: "M3 13V8a5 5 0 0 1 10 0v5", mark: "M4 15V2h9l-2.5 3.5L13 9H4" }

// The recorded places and the marks of this drive, in the order they happened.
export const places = data => [...(data.report?.places ?? []), ...data.marks.map(mark => ({ kind: "mark", id: mark.id, t: mark.t, until: mark.t, mph: null, n: 1, word: mark.word }))]
  .sort((a, b) => a.t - b.t).map((item, index) => ({ ...item, index, tone: tone(item), text: placeText(item), clock: clock(item.t),
    more: item.n === 1 ? "" : item.until - item.t > 45 ? `, ${item.n} times until ${clock(item.until)}` : `, ${item.n} times` }))

const LANES = { steering: ["you", "slow", "openpilot", "missing"], pedals: ["you", "cruise", "openpilot", "missing"] }
const SAYS = { steering: { you: "you steer", slow: "you steer, under 36 mph", openpilot: "openpilot steers" }, pedals: { you: "your foot", cruise: "truck's cruise", openpilot: "openpilot on the pedals" } }
export const WIDTH = 340
// The drive as a picture: x runs from 0 to WIDTH.
export function line({ strip, speed, step }, items) {
  const cells = strip.reduce((sum, run) => sum + run[2], 0), seconds = cells * step, x = at => at / seconds * WIDTH
  const lanes = Object.entries(LANES).map(([id, names], lane) => {
    const runs = []
    let at = 0
    for (const run of strip) {
      const key = names[run[lane]]
      if (runs.at(-1)?.key === key) runs.at(-1).length += run[2]
      else runs.push({ key, at, length: run[2] })
      at += run[2]
    }
    return { id, name: lane ? "Gas and brake" : "Steering", y: lane ? 108 : 68, runs: runs.filter(run => run.key !== "missing").map(run => ({ ...run, x: x(run.at * step),
      width: Math.max(x(run.length * step) - (run.length > cells / 140 ? 1 : 0), .8), round: run.length > cells / 60 ? 3 : 0 })) }
  })
  let last = -99, row = 0
  const spots = items.map(item => {
    const at = x(Math.min(item.t, seconds))
    row = at - last < 15 ? (row + 1) % 3 : 0
    last = at
    return { index: item.index, tone: item.tone, at, row }
  })
  const most = Math.max(...speed), top = Math.max(80, most), every = [120, 300, 600, 900, 1800, 3600, 7200].find(size => seconds / size <= 6) ?? 14400
  return { seconds, lanes, spots, above: 30 - 15 * Math.max(0, ...spots.map(spot => spot.row)), most,
    path: speed.map((value, index) => `${index ? "L" : "M"}${x(Math.min(index * 10 * step, seconds)).toFixed(1)} ${(184 - value / top * 38).toFixed(1)}`).join(""),
    ticks: Array.from({ length: Math.ceil(seconds / every) }, (_, index) => ({ x: x(index * every), text: index ? `${index * every / 60}` : "0 min" })) }
}
// What was going on at this second, or the place next to it.
export function moment({ strip, speed, step }, items, at, reach) {
  const near = items.reduce((best, item) => Math.abs(item.t - at) < Math.abs((best?.t ?? Infinity) - at) ? item : best, null)
  if (near && Math.abs(near.t - at) <= reach) return { t: near.t, text: near.text + near.more + (near.mph === null ? "" : `, ${near.mph} mph`) }
  let cells = 0
  const run = strip.find(item => (cells += item[2]) * step > at) ?? strip.at(-1), mph = speed[Math.min(speed.length - 1, Math.floor(at / (10 * step)))]
  return { t: at, text: run[0] === 3 ? "not recorded" : `${SAYS.steering[LANES.steering[run[0]]]}, ${SAYS.pedals[LANES.pedals[run[1]]]}, ${mph} mph` }
}

export const LEGEND = [["openpilot", "openpilot"], ["cruise", "truck's cruise"], ["you", "you"], ["slow", "under 36 mph"]]

const Glyph = { props: { tone: { type: String, required: true } }, created() { this.shapes = SHAPES },
  template: `<svg class="gx-report__glyph" :class="'is-' + tone" viewBox="0 0 16 16" aria-hidden="true"><path :d="shapes[tone]" /></svg>` }

const DriveLine = {
  props: { report: { type: Object, required: true }, items: { type: Array, required: true } },
  data: () => ({ at: null }),
  computed: {
    line() { return line(this.report, this.items) },
    legend() { const seen = new Set(this.line.lanes.flatMap(lane => lane.runs.map(run => run.key))); return LEGEND.filter(item => seen.has(item[0])) },
    now() { return this.at === null ? null : moment(this.report, this.items, this.at, this.line.seconds * 9 / WIDTH) },
  },
  created() { this.shapes = SHAPES; this.width = WIDTH },
  methods: {
    clock,
    touch(event) {
      const box = this.$refs.picture.getBoundingClientRect()
      this.at = Math.min(this.line.seconds - 1, Math.max(0, (event.clientX - box.left) / box.width * this.line.seconds))
    },
  },
  template: `
    <section class="gx-card gx-report__line" aria-label="The drive from start to end">
      <h3>From start to end</h3>
      <div class="gx-report__picture" @pointermove="touch" @pointerdown="touch">
        <svg ref="picture" :viewBox="'0 ' + line.above + ' ' + width + ' ' + (202 - line.above)" role="img" aria-label="Who drove, from start to end. The list below names every place.">
          <defs><pattern id="gx-report-slow" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="6" height="6" class="is-well" /><rect width="3" height="6" class="is-line" /></pattern></defs>
          <g v-for="spot in line.spots" :key="spot.index" :class="'is-' + spot.tone" :transform="'translate(' + (spot.at - 6.5) + ' ' + (34 - spot.row * 15) + ') scale(.81)'"><path :d="shapes[spot.tone]" /></g>
          <g v-for="lane in line.lanes" :key="lane.id"><text x="0" :y="lane.y - 4">{{ lane.name }}</text>
            <rect v-for="run in lane.runs" :key="run.at" :class="'is-' + run.key" :x="run.x" :y="lane.y" :width="run.width" height="20" :rx="run.round" /></g>
          <text x="0" y="142">Speed, up to {{ line.most }} mph</text>
          <line class="is-ground" x1="0" :x2="width" y1="184" y2="184" /><path class="is-speed" :d="line.path" />
          <text v-for="(tick, index) in line.ticks" :key="index" :x="tick.x" y="199" :text-anchor="index ? 'middle' : 'start'">{{ tick.text }}</text>
          <line v-if="now" class="is-cross" :x1="now.t / line.seconds * width" :x2="now.t / line.seconds * width" :y1="line.above" y2="184" />
        </svg>
      </div>
      <p class="gx-report__read" aria-live="polite"><template v-if="now"><strong>{{ clock(now.t) }}</strong> {{ now.text }}</template><small v-else>Touch the drive to see what happened there.</small></p>
      <p class="gx-report__key is-tight"><span v-for="item in legend" :key="item[0]"><i :class="'is-' + item[0]"></i>{{ item[1] }}</span></p>
    </section>`,
}

const CalmBar = {
  props: { ratio: { type: Number, required: true }, before: { type: Array, required: true } },
  created() { this.band = BAND.map(swayAt) },
  methods: { swayAt },
  template: `
    <div class="gx-report__sway" aria-hidden="true"><div :style="{ left: band[0] + '%', right: 100 - band[1] + '%' }"></div>
      <i v-for="(value, index) in before" :key="index" :style="{ left: swayAt(value) + '%' }"></i><i class="is-now" :style="{ left: swayAt(ratio) + '%' }"></i>
      <span>calmer</span><span :style="{ left: (band[0] + band[1]) / 2 + '%' }">your hands</span><span>busier</span></div>`,
}

const LastDrives = {
  props: { trend: { type: Array, required: true }, linked: { type: Boolean, default: true } },
  emits: ["drive"],
  data() { return { chosen: this.trend.length - 1 } },
  computed: {
    picked() { return this.trend[Math.min(this.chosen, this.trend.length - 1)] },
    columns() {
      const most = Math.max(...this.trend.map(item => item.miles), 1)
      return this.trend.map((item, index) => ({ index, id: item.id, total: item.miles / most * 78, steered: some(item.steeringMiles ?? 0) ? item.steeringMiles / most * 78 : 0,
        dot: item.calm?.ratio ? 200 - swayAt(item.calm.ratio) * .78 : null, short: item.calm?.word === "short", isNew: item.newSoftware, name: `${tripName(item).day} ${tripName(item).time}`.trim() }))
    },
    hands() { return { top: 200 - swayAt(BAND[1]) * .78 + "px", height: (swayAt(BAND[1]) - swayAt(BAND[0])) * .78 + "px" } },
    // A day is named at its first drive, if there is room: about six pixels a letter, 32 a column.
    days() {
      let end = -1
      return this.trend.map((item, index) => {
        const name = shortDay(item), fits = (!index || this.trend[index - 1].day !== item.day) && index * 32 > end
        if (fits) end = index * 32 + name.length * 6 + 4
        return fits ? name : ""
      })
    },
    software() { const days = [...new Set(this.trend.filter(item => item.newSoftware).map(shortDay))]; return days.length ? ` Dashed line: new software, ${days.join(", ")}.` : "" },
    text() {
      const { miles: total, steeringMiles, calm: value } = this.picked
      const steered = steeringMiles === null ? `No report for these ${miles(total)} miles.` : some(steeringMiles) ? `openpilot steered ${miles(steeringMiles)} of ${miles(total)} miles.` : `openpilot didn't steer on ${miles(total)} miles.`
      return `${steered} ${{ more: "Swayed more than your hands.", same: "As calm as your hands.", calmer: "Calmer than your hands.", short: "Too short to judge how calm." }[value?.word] ?? ""}`.trim()
    },
  },
  methods: { tripName },
  template: `
    <section class="gx-card gx-report__last" aria-label="Last drives">
      <h3>Last drives</h3>
      <p class="gx-report__key"><span><i class="is-openpilot"></i>miles openpilot steered</span><span><i class="is-band"></i>all miles</span></p>
      <div class="gx-report__columns"><div :style="hands"></div><small>Sway, higher is busier</small>
        <button v-for="item in columns" :key="item.id" type="button" :aria-label="item.name" :aria-pressed="item.index === chosen" @click="chosen = item.index"><b v-if="item.isNew"></b>
          <i class="is-band" :style="{ top: 84 - item.total + 'px', height: item.total + 'px' }"></i><i v-if="item.steered" class="is-openpilot" :style="{ top: 84 - item.steered + 'px', height: item.steered + 'px' }"></i>
          <i v-if="item.dot !== null" class="is-dot" :style="{ top: item.dot + 'px' }"></i><i v-else-if="item.short" class="is-short"></i></button></div>
      <div class="gx-report__days" aria-hidden="true"><span v-for="(day, index) in days" :key="index">{{ day }}</span></div>
      <small>Gray band: your own hands. Short line: too short to judge.{{ software }}</small>
      <p class="gx-report__read" aria-live="polite"><strong>{{ tripName(picked).day }}{{ tripName(picked).time && ', ' + tripName(picked).time }}:</strong> {{ text }}</p>
      <button v-if="linked && chosen !== trend.length - 1" type="button" class="gx-btn gx-btn--tonal" @click="$emit('drive', picked.id)">Open this drive</button>
    </section>`,
}

// The page itself, so a recorded preview shows exactly the same thing. Only a mark that is watched asks for something: its video.
export const ReportView = {
  name: "ReportView",
  components: { CalmBar, DriveLine, Glyph, LastDrives, MarkClip, TripFacts },
  // linked: other drives and the marks' videos can be opened from here
  props: { data: { type: Object, required: true }, linked: { type: Boolean, default: true }, moving: { type: Boolean, default: false }, unauthorized: { type: Function, default: () => {} } },
  emits: ["drive", "open"],
  data: () => ({ all: false, watched: null }),
  computed: {
    report() { return this.data.report },
    drive() { return this.data.drive },
    steered() { return some(this.report.miles.steering) },
    shares() { return shares(this.drive, this.report) },
    title() { return title(this.report) },
    used() { return used(this.report) || this.report.itself > 0 },
    tiles() { return [["wheel", this.report.hands], ["gas", this.report.gas], ["brake", this.report.brake], ["off by itself", this.report.itself]] },
    reasons() { return reasons(this.report) },
    calm() { return this.data.calm && this.data.calm.word !== "none" ? this.data.calm : null },
    calmTitle() { return calmTitle(this.calm) },
    calmNote() { return calmNote(this.calm, this.data.before) + (this.calm.ratio && this.data.before.length ? " Small dots: those drives." : "") + (CALM_CONFIRMED ? "" : " A first try, not confirmed yet.") },
    places() { return places(this.data) },
    listed() { return this.all ? this.places : this.places.slice(0, 8) },
    missed() { return missed(this.drive) },
    slowed() { return this.data.slowed?.percent ? slowing(this.data.slowed) : null },
    slowNote() { return slowNote(this.data.slowed) },
    headline() { return headline(this.drive).slice(1) },
    // Who drove is told above, in miles. The trip log's own count of takeovers is another one: the cruise ending while moving.
    truck() { return this.report ? { ...this.drive, steeringPercent: null, cruisePercent: null } : this.drive },
  },
  methods: { miles, watch(id) { this.watched = this.watched === id ? null : id; this.$emit("open", this.watched !== null) } },
  template: `
    <div class="gx-report">
      <p v-if="!report" class="gx-card">No report for this drive. Reports are made from the comma's recordings, and it deletes the oldest ones.</p>
      <template v-else>
        <section class="gx-card" aria-label="Who drove">
          <p v-if="steered" class="gx-report__hero"><strong>{{ miles(report.miles.steering) }}</strong> of {{ miles(drive.miles) }} miles steered by openpilot</p>
          <h3 v-else>openpilot didn't steer on these {{ miles(drive.miles) }} miles</h3>
          <small v-if="drive.parked === false">The last moments before Park are missing.</small>
          <div v-for="share in shares" :key="share.id" class="gx-report__share"><small>{{ share.name }}</small>
            <div class="gx-report__bar" aria-hidden="true"><i v-for="part in share.parts" :key="part.key" :class="'is-' + part.key" :style="{ flexGrow: part.value }"></i></div>
            <p class="gx-report__key"><span v-for="part in share.parts" :key="part.key"><i :class="'is-' + part.key"></i>{{ part.name }} <strong>{{ part.text }}</strong></span></p></div>
        </section>
        <section class="gx-card" aria-label="Where you stepped in">
          <h3>{{ title }}</h3>
          <dl v-if="used" class="gx-report__tiles"><div v-for="tile in tiles" :key="tile[0]" :class="{ 'is-none': !tile[1] }"><dt>{{ tile[0] }}</dt><dd>{{ tile[1] }}</dd></div></dl>
          <small v-if="reasons">{{ reasons }}</small>
        </section>
        <section v-if="calm" class="gx-card" aria-label="How calm it was"><h3>{{ calmTitle }}</h3><CalmBar v-if="calm.ratio" :ratio="calm.ratio" :before="data.before" /><small>{{ calmNote }}</small></section>
        <DriveLine :report="report" :items="places" />
      </template>
      <section v-if="places.length" class="gx-card gx-report__places" aria-label="Places"><h3>Where</h3><small>Minutes from the start of the drive.</small>
        <ol><li v-for="item in listed" :key="item.index" :class="{ 'is-mark': item.kind === 'mark' }"><time>{{ item.clock }}</time><Glyph :tone="item.tone" /><span>{{ item.text }}<small v-if="item.more">{{ item.more }}</small></span>
          <button v-if="linked && item.id" type="button" class="gx-btn gx-btn--tonal" :aria-expanded="watched === item.id" @click="watch(item.id)">{{ watched === item.id ? 'Close' : 'Watch' }}</button>
          <small v-else>{{ item.mph === null ? '' : item.mph + ' mph' }}</small>
          <MarkClip v-if="linked && item.id && watched === item.id" :mark="item.id" :moving="moving" :unauthorized="unauthorized" /></li></ol>
        <button v-if="places.length > listed.length" type="button" class="gx-btn gx-btn--tonal" @click="all = true">Show {{ places.length - listed.length }} more</button></section>
      <LastDrives v-if="data.trend.length > 1" :trend="data.trend" :linked="linked" @drive="$emit('drive', $event)" />
      <section v-if="data.slowed" class="gx-card gx-report__slowed" aria-label="What slowed the truck"><h3>What slowed the truck</h3>
        <small v-if="!slowed">Too short to say: it takes {{ data.slowed.needed }} miles.</small>
        <template v-else><p class="gx-report__hero"><strong>{{ slowed[0].value }}%</strong> the brake pads</p>
          <div class="gx-report__bar" aria-hidden="true"><i v-for="part in slowed.filter(part => part.value)" :key="part.key" :class="'is-' + part.key" :style="{ flexGrow: part.value }"></i></div>
          <dl><div v-for="part in slowed" :key="part.key"><dt><i :class="'is-' + part.key"></i>{{ part.name }}</dt><dd>{{ part.text }}</dd></div></dl><small>{{ slowNote }}</small></template></section>
      <section class="gx-card" aria-label="The truck"><h3>The truck</h3><p class="gx-report__key"><span v-for="item in headline" :key="item.id"><strong>{{ item.value }}</strong> {{ item.unit }}</span></p>
        <TripFacts :item="truck" /><small v-if="missed">{{ missed }}</small></section>
      <details v-if="report" class="gx-card gx-report__about"><summary>How this is counted</summary>
        <p>Miles, speeds, buttons and pedals come from the truck. openpilot counts for gas and brake only while the truck got openpilot's numbers instead of its own.</p>
        <p>Your hands count when they turn the wheel while openpilot steers. Lane changes don't count, and neither does slowing down below 36 mph: there the truck lets nobody but you steer. The reason is an estimate from how the wheel moved just before.</p>
        <p>Calm is an estimate: how much the truck swayed left and right on straight road with your hands off, against your own driving at the same speed. Wind and rough road count too. It says more or calmer only outside of what your own hands do from drive to drive. Curves aren't part of it.</p></details>
    </div>`,
}

export const reportName = drive => drive ? `${tripName(drive).day}${tripName(drive).time && ", " + tripName(drive).time}` : "Last drive"
export const reportLength = drive => drive ? `${miles(drive.miles)} mi, ${headline(drive)[1].value}` : ""

export const ReportPage = {
  name: "ReportPage",
  components: { GxState, ReportView },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true }, go: { type: Function, required: true }, drive: { type: String, default: "" } },
  data: () => ({ feed: { status: "loading", data: null, error: "" }, truck: { state: "waiting", values: null } }),
  created() {
    this.source = new (reportFeed(this.drive))({ publish: update => { this.feed = update.data || !this.feed.data ? update : { ...this.feed, error: update.error } }, unauthorized: this.unauthorized })
    this.live = new TruckFeed({ publish: update => { this.truck = update }, unauthorized: this.unauthorized })  // only while a mark is watched: does the truck still stand?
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
    moving() { return moving(this.truck) },
    name() { return reportName(this.feed.data?.drive) },
    length() { return reportLength(this.feed.data?.drive) },
    // Only on the newest drive: an even newer one may still be waiting.
    pending() { const { newest, state, pending } = this.feed.data ?? {}; return newest && state === "reading" && pending ? `Reading ${pending} ${pending === 1 ? "drive" : "drives"}…` : "" },
  },
  methods: {
    open(id) { this.go("/truck/drive/" + id) },
    watched(open) { if (open !== this.live.active) open ? this.live.start() : this.live.stop() },
  },
  template: `
    <div class="gx-view">
      <header class="gx-settings__header gx-report__head"><h2>{{ name }}</h2><p>{{ length }}</p></header>
      <p v-if="pending" class="gx-report__pending">{{ pending }}</p>
      <GxState v-if="mode !== 'local'">Reports are available on your device.</GxState>
      <GxState v-else-if="!feed.data" :loading="feed.status === 'loading'">{{ feed.error || 'Loading the report…' }}</GxState>
      <GxState v-else-if="feed.data.state === 'other-vehicle'" title="Not available for this vehicle">This page reads the Ram 2500 HD with the Cummins engine.</GxState>
      <GxState v-else-if="!feed.data.drive" title="No drives yet">The first one shows up here once it has been read.</GxState>
      <ReportView v-else :data="feed.data" :moving="moving" :unauthorized="unauthorized" @drive="open" @open="watched" />
    </div>`,
}
