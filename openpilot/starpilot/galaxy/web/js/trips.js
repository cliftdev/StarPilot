import { displayLocale } from "./localization.js"
import { SnapshotFeed } from "./snapshot-feed.js"
import { GxState } from "./state.js"
import { TruckFeed } from "./truck.js"
import { MarkClip, moving } from "./clip.js"

// The Ram's trip log: weeks, months, single drives and marked moments, read after the fact. Quiet: no alerts, no reminders.
// Only two things can be changed, and only while parked: the word for a marked moment, and whether its clip is kept.
const STATES = ["ready", "reading", "other-vehicle"]
const VALUES = ["miles", "seconds", "gallons", "mpg", "idleSeconds", "idleGallons", "towMiles", "towSeconds", "exhaustBrakeMiles", "exhaustBrakeSeconds",
  "steeringPercent", "cruisePercent", "takeovers", "coolantMaxF", "boostMaxPsi", "horsepowerMax", "torqueMaxLbFt", "outsideMinF", "outsideMaxF"]
const DAY = /^\d{4}-\d{2}-\d{2}$/, TIME = /^([01]\d|2[0-3]):[0-5]\d$/
const SHORT_LIST = 5
const finite = value => typeof value === "number" && Number.isFinite(value)
const known = value => value !== null && value !== undefined
const amounts = item => VALUES.every(key => item[key] === null || finite(item[key])) && finite(item.unrecordedMiles)
const period = item => item && DAY.test(item.start) && DAY.test(item.end) && Number.isSafeInteger(item.drives) && amounts(item)
export const trip = item => item && typeof item.id === "string" && DAY.test(item.day) && (item.time === null || TIME.test(item.time)) && amounts(item)
const driver = value => value === null || Array.isArray(value) && value.length === 2 && typeof value[0] === "boolean" && ["you", "cruise", "openpilot"].includes(value[1])
const mark = item => item && typeof item.id === "string" && DAY.test(item.day) && (item.time === null || TIME.test(item.time)) && ["phone", "screen"].includes(item.source) &&
  [item.speedMph, item.beforeSeconds].every(value => value === null || finite(value)) && driver(item.driving) && driver(item.before) && typeof item.word === "string"

export function validTrips(data) {
  return data?.schemaVersion === 1 && STATES.includes(data.state) && Number.isSafeInteger(data.pending) && Number.isSafeInteger(data.drivesLeftOut) &&
    [data.weeks, data.months].every(list => Array.isArray(list) && list.length > 0 && list.length <= 60 && list.every(period)) &&
    (!known(data.clips) || ["kept", "megabytes", "room"].every(key => Number.isSafeInteger(data.clips[key])) && [null, "full", "disk"].includes(data.clips.why)) &&
    Array.isArray(data.drives) && data.drives.length <= 500 && data.drives.every(trip) && Array.isArray(data.marks) && data.marks.length <= 500 && data.marks.every(mark)
}

export class TripFeed extends SnapshotFeed {
  static interval = 60000
  static subject = "the trip log"
  static unavailable = "The trip log is unavailable."
  static invalid = "The trip log is unavailable."
  static valid = validTrips
  static get endpoint() { return "./api/truck/trips?timezone=" + encodeURIComponent(Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC") }
}

const number = (value, digits = 0) => value.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits })
const miles = value => number(value, value < 99.95 ? 1 : 0)
export function duration(seconds) {
  const minutes = Math.round(seconds / 60)
  return minutes < 60 ? `${minutes} min` : `${Math.floor(minutes / 60)} h ${minutes % 60} min`
}
// Days and times arrive as the comma worked them out for this phone's time zone. They are only written out here, never shifted.
const date = (day, options, time = "00:00") => new Intl.DateTimeFormat(displayLocale(), { ...options, timeZone: "UTC" }).format(new Date(`${day}T${time}:00Z`))

export function periodName(item, unit) {
  if (unit === "months") return date(item.start, { month: "long", year: "numeric" })
  return new Intl.DateTimeFormat(displayLocale(), { month: "short", day: "numeric", timeZone: "UTC" })
    .formatRange(new Date(`${item.start}T00:00:00Z`), new Date(`${item.end}T00:00:00Z`))
}
export const periodTick = (item, unit) => date(item.start, unit === "months" ? { month: "short" } : { month: "short", day: "numeric" })

export const headline = item => [
  { id: "miles", value: known(item.miles) ? miles(item.miles) : "0", unit: "mi" },
  { id: "time", value: known(item.seconds) ? duration(item.seconds) : "0 min", unit: "" },
  { id: "mpg", value: known(item.mpg) ? number(item.mpg, 1) : "—", unit: "mpg" },
  { id: "fuel", value: known(item.gallons) ? number(item.gallons, 1) : "—", unit: "gal" },
]

// Tow/haul and the exhaust brake only get a place when they were on: most drives never use them.
export function facts(item) {
  const range = item.outsideMinF === item.outsideMaxF ? `${item.outsideMinF}` : `${item.outsideMinF} to ${item.outsideMaxF}`
  const over = item.takeovers
  return [
    known(item.horsepowerMax) && { id: "power", label: "Peak power", value: number(item.horsepowerMax), unit: "hp",
      note: [known(item.torqueMaxLbFt) && `${number(item.torqueMaxLbFt)} lb-ft`, known(item.boostMaxPsi) && `${number(item.boostMaxPsi)} psi boost`].filter(Boolean).join(", ") },
    known(item.coolantMaxF) && { id: "coolant", label: "Highest coolant", value: number(item.coolantMaxF), unit: "°F" },
    known(item.outsideMinF) && { id: "outside", label: "Outside", value: range, unit: "°F" },
    known(item.idleSeconds) && { id: "idle", label: "Idling", value: duration(item.idleSeconds), unit: "",
      note: item.idleGallons >= .05 ? `${number(item.idleGallons, 1)} gal` : "" },
    item.towMiles >= .05 && { id: "tow", label: "Tow/haul", value: miles(item.towMiles), unit: "mi", note: duration(item.towSeconds) },
    item.exhaustBrakeMiles >= .05 && { id: "exhaust", label: "Exhaust brake on", value: miles(item.exhaustBrakeMiles), unit: "mi",
      note: duration(item.exhaustBrakeSeconds) },
    known(item.steeringPercent) && { id: "steering", label: "Steering on", value: `${item.steeringPercent}%`, unit: "of the time" },
    known(item.cruisePercent) && { id: "cruise", label: "Cruise on", value: `${item.cruisePercent}%`, unit: "of the time",
      note: item.cruisePercent && known(over) ? `Went off ${over} ${over === 1 ? "time" : "times"} while driving` : "" },
  ].filter(Boolean)
}

export const missed = item => item.unrecordedMiles >= 1 ? `${miles(item.unrecordedMiles)} more miles were driven without a recording.` : ""

export const shortDay = item => date(item.day, { month: "short", day: "numeric" })

export const tripName = item => ({
  day: date(item.day, { weekday: "short", month: "short", day: "numeric" }),
  time: item.time === null ? "" : date(item.day, { hour: "numeric", minute: "2-digit" }, item.time),
})

const who = ([steering, speed]) => steering
  ? { openpilot: "openpilot drove", cruise: "openpilot steered, truck's cruise on", you: "openpilot steered, you had the pedals" }[speed]
  : { openpilot: "you steered, openpilot had the pedals", cruise: "you steered, truck's cruise on", you: "you drove" }[speed]

// Who drove at that moment, and who until then: by the time of the press the driver has often taken over.
export function driving(item) {
  if (!item.driving) return ""
  const ago = item.beforeSeconds
  return who(item.driving).replace(/^you/, "You") + (item.before ? `. Until ${ago < 90 ? `${Math.round(ago)} s` : `${Math.round(ago / 60)} min`} before: ${who(item.before)}` : "")
}

// What the comma keeps of the marks. Without room it deletes nothing by itself and says so here.
export function clipsNote(clips) {
  if (!clips) return ""
  if (clips.why === "full") return `The room for clips is used up (${clips.room} MB). New marks only get one again when you delete some.`
  if (clips.why === "disk") return "The comma's storage is almost full, so new clips have to wait."
  return clips.kept ? `${clips.kept} ${clips.kept === 1 ? "clip" : "clips"} kept, ${clips.megabytes} of ${clips.room} MB.` : ""
}

export const WORDS = ["jerky", "braked late", "too close", "good"]
export const MAX_WORD = 60

// A vertical scale with whole steps around the data, never a flat line pressed against an edge.
export function scale(values, step) {
  const present = values.filter(known)
  if (!present.length) return null
  let low = Math.floor(Math.min(...present) / step) * step, high = Math.ceil(Math.max(...present) / step) * step
  if (low === high) { low -= step; high += step }
  while ((high - low) / step > 4) { step *= 2; low = Math.floor(low / step) * step; high = Math.ceil(high / step) * step }
  return { low, high, ticks: Array.from({ length: Math.round((high - low) / step) + 1 }, (_, index) => low + index * step) }
}

// One stroke per run of known values: a week without a value stays a gap.
export function linePaths(values, { low, high }) {
  const paths = [], x = index => (index + .5) * 100 / values.length, y = value => 100 - (value - low) * 100 / (high - low)
  const points = values.map((value, index) => known(value) ? { index, x: x(index), y: y(value) } : null)
  points.forEach((point, index) => {
    if (!point) return
    if (index && points[index - 1]) paths[paths.length - 1] += `L${point.x} ${point.y}`
    else paths.push(`M${point.x} ${point.y}`)
  })
  return { points: points.filter(Boolean), paths }
}

// Every chart shares the periods and the selection, and its heading names the selected value, so nothing hides behind a tap.
const TripChart = {
  props: { series: { type: Array, required: true }, step: { type: Number, required: true }, selected: { type: Number, required: true }, ticks: { type: Array, required: true } },
  emits: ["select"],
  computed: {
    range() { return scale(this.series.flatMap(line => line.values), this.step) },
    lines() { return this.series.map(line => ({ key: line.key, ...linePaths(line.values, this.range) })) },
  },
  template: `
    <div v-if="range" class="gx-trips__chart" aria-hidden="true">
      <div class="gx-trips__plot">
        <div v-for="tick in range.ticks" :key="tick" class="gx-trips__grid" :style="{ bottom: (tick - range.low) * 100 / (range.high - range.low) + '%' }"><span>{{ tick }}</span></div>
        <i class="gx-trips__cursor" :style="{ left: (selected + .5) * 100 / ticks.length + '%' }"></i>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none"><template v-for="line in lines" :key="line.key">
          <path v-for="path in line.paths" :key="path" :d="path" :class="'is-' + line.key" vector-effect="non-scaling-stroke" /></template></svg>
        <template v-for="line in lines" :key="line.key"><i v-for="point in line.points" :key="point.index" class="gx-trips__dot"
          :class="['is-' + line.key, { 'is-selected': point.index === selected }]" :style="{ left: point.x + '%', top: point.y + '%' }"></i></template>
        <div class="gx-trips__targets"><span v-for="(tick, index) in ticks" :key="index" @click="$emit('select', index)"></span></div>
      </div>
      <div class="gx-trips__axis"><span v-for="(tick, index) in ticks" :key="index">{{ tick }}</span></div>
    </div>`,
}

export const TripFacts = {
  props: { item: { type: Object, required: true } },
  computed: { facts() { return facts(this.item) } },
  template: `<dl class="gx-trips__facts"><div v-for="fact in facts" :key="fact.id"><dt>{{ fact.label }}</dt>
    <dd><strong>{{ fact.value }}</strong> {{ fact.unit }}<small v-if="fact.note">{{ fact.note }}</small></dd></div></dl>`,
}

const TripMarks = {
  components: { MarkClip },
  props: { marks: { type: Array, required: true }, clips: { type: String, default: "" }, parked: { type: Boolean, required: true }, moving: { type: Boolean, required: true }, note: { type: String, required: true },
    unauthorized: { type: Function, required: true } },
  emits: ["open", "word"],
  data: () => ({ opened: null, own: "" }),
  methods: {
    driving, tripName,
    toggle(mark, open) {
      if (open) { this.opened = mark.id; this.own = WORDS.includes(mark.word) ? "" : mark.word }
      else if (this.opened === mark.id) this.opened = null
      this.$emit("open", this.opened !== null)
    },
    save(mark, word) { this.$emit("word", { id: mark.id, word: word.trim() }) },
  },
  created() { this.words = WORDS; this.longest = MAX_WORD },
  beforeUnmount() { this.$emit("open", false) },
  template: `
    <section class="gx-card gx-trips__drives gx-trips__marks" aria-label="Marked moments">
      <h3>{{ marks.length }} marked {{ marks.length === 1 ? 'moment' : 'moments' }}</h3>
      <details v-for="mark in marks" :key="mark.id" :open="opened === mark.id" @toggle="toggle(mark, $event.target.open)"><summary><span><strong>{{ tripName(mark).day }}</strong><small>{{ tripName(mark).time }}</small></span>
        <span v-if="mark.speedMph !== null"><strong>{{ mark.speedMph }}</strong> mph</span>
        <span class="gx-trips__who"><q v-if="mark.word">{{ mark.word }}</q><small>{{ driving(mark) }}</small></span></summary>
        <div v-if="opened === mark.id" class="gx-trips__word">
          <MarkClip :mark="mark.id" :moving="moving" :unauthorized="unauthorized" />
          <template v-if="parked"><div class="gx-actions"><button v-for="word in words" :key="word" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="mark.word === word"
            @click="save(mark, mark.word === word ? '' : word)">{{ word }}</button></div>
            <form @submit.prevent="save(mark, own)"><input v-model="own" class="gx-field" type="text" :maxlength="longest" aria-label="Your own words" placeholder="Your own words"><button type="submit" class="gx-btn gx-btn--tonal">Save</button></form></template>
          <small v-else>You can add a word when the truck is in park.</small>
          <small role="status">{{ note }}</small>
          <small>{{ mark.source === 'screen' ? "Marked on the comma's screen" : 'Marked on the phone' }}{{ mark.driving ? '' : '. Speed and driver are added once the drive has been read' }}</small>
        </div></details>
      <small v-if="clips">{{ clips }}</small>
    </section>`,
}

// The page itself, so the recorded preview shows exactly the same thing. Only an opened mark asks for something: its video.
export const TripsView = {
  name: "TripsView",
  components: { TripChart, TripFacts, TripMarks },
  props: { data: { type: Object, required: true }, parked: { type: Boolean, default: false }, moving: { type: Boolean, default: false }, note: { type: String, default: "" },
    unauthorized: { type: Function, default: () => {} } },
  emits: ["open", "word", "drive"],
  data: () => ({ unit: "weeks", chosen: null, all: false }),
  computed: {
    periods() { return this.data[this.unit] },
    selected() {
      const chosen = this.periods.findIndex(item => item.start === this.chosen)
      return chosen >= 0 ? chosen : Math.max(this.periods.findLastIndex(item => item.drives), 0)
    },
    period() { return this.periods[this.selected] },
    name() { return periodName(this.period, this.unit) },
    ago() {
      const back = this.periods.length - 1 - this.selected, unit = this.unit === "weeks" ? "week" : "month"
      return back === 0 ? `This ${unit}` : back === 1 ? `Last ${unit}` : `${back} ${unit}s ago`
    },
    headline() { return headline(this.period) },
    missed() { return missed(this.period) },
    // Room for three or four dates at the narrowest width; every one of a few.
    ticks() { return this.periods.map((item, index) => this.periods.length > 6 && index % 3 ? "" : periodTick(item, this.unit)) },
    bars() {
      const most = Math.max(...this.periods.map(item => item.miles ?? 0), 1)
      return this.periods.map((item, index) => ({ index, start: item.start, height: (item.miles ?? 0) * 100 / most, value: known(item.miles) ? number(item.miles) : "0",
        name: `${periodName(item, this.unit)}: ${known(item.miles) ? miles(item.miles) : 0} miles` }))
    },
    drives() { return this.data.drives.filter(item => item.day >= this.period.start && item.day <= this.period.end) },
    marks() { return this.data.marks.filter(item => item.day >= this.period.start && item.day <= this.period.end) },
    listed() { return this.all ? this.drives : this.drives.slice(0, SHORT_LIST) },
    mpgSeries() { return [{ key: "one", values: this.periods.map(item => item.mpg) }] },
    hasMpg() { return this.periods.some(item => known(item.mpg)) },
  },
  methods: {
    clipsNote, known, number, miles, tripName,
    select(index) {
      if (index < 0 || index >= this.periods.length) return
      this.chosen = this.periods[index].start
      this.all = false
    },
    show(unit) { this.unit = unit; this.chosen = null; this.all = false },
  },
  template: `
    <div class="gx-trips">
      <div class="gx-tabs" role="group" aria-label="Sum up by"><button v-for="tab in [['weeks', 'Weeks'], ['months', 'Months']]" :key="tab[0]" type="button" class="gx-btn gx-btn--tonal"
        :aria-pressed="unit === tab[0]" @click="show(tab[0])">{{ tab[1] }}</button></div>
      <section class="gx-card gx-trips__period" :aria-label="name">
        <header><button type="button" class="gx-icon-btn" :aria-label="unit === 'weeks' ? 'Earlier week' : 'Earlier month'" :disabled="selected === 0" @click="select(selected - 1)"><i class="bi bi-chevron-left" aria-hidden="true"></i></button>
          <div aria-live="polite"><h3>{{ name }}</h3><small>{{ ago }}</small></div>
          <button type="button" class="gx-icon-btn" :aria-label="unit === 'weeks' ? 'Later week' : 'Later month'" :disabled="selected === periods.length - 1" @click="select(selected + 1)"><i class="bi bi-chevron-right" aria-hidden="true"></i></button></header>
        <div class="gx-trips__headline"><p v-for="item in headline" :key="item.id" :class="'is-' + item.id"><strong>{{ item.value }}</strong> {{ item.unit }}</p></div>
        <div class="gx-trips__bars" role="group" aria-label="Miles"><button v-for="bar in bars" :key="bar.start" type="button" :class="{ 'is-selected': bar.index === selected }"
          :aria-label="bar.name" :aria-pressed="bar.index === selected" @click="select(bar.index)"><span><i :style="{ height: bar.height + '%' }"><b v-if="bar.index === selected">{{ bar.value }}</b></i></span></button></div>
        <div class="gx-trips__axis" aria-hidden="true"><span v-for="(tick, index) in ticks" :key="index">{{ tick }}</span></div>
        <TripFacts v-if="known(period.miles)" :item="period" />
        <small v-if="missed">{{ missed }}</small>
      </section>
      <TripMarks v-if="marks.length" :key="period.start + unit" :marks="marks" :clips="clipsNote(data.clips)" :parked="parked" :moving="moving" :note="note" :unauthorized="unauthorized" @open="$emit('open', $event)" @word="$emit('word', $event)" />
      <section class="gx-card gx-trips__drives" aria-label="Drives">
        <h3>{{ drives.length }} {{ drives.length === 1 ? 'drive' : 'drives' }}</h3>
        <button v-for="drive in listed" :key="drive.id" type="button" class="gx-trips__drive" @click="$emit('drive', drive.id)"><span><strong>{{ tripName(drive).day }}</strong><small>{{ tripName(drive).time }}</small></span>
          <span><strong>{{ known(drive.miles) ? miles(drive.miles) : '—' }}</strong> mi<small>{{ known(drive.mpg) ? number(drive.mpg, 1) + ' mpg' : '' }}</small></span><i class="bi bi-chevron-right" aria-hidden="true"></i></button>
        <button v-if="drives.length > listed.length" type="button" class="gx-btn gx-btn--tonal" @click="all = true">Show all {{ drives.length }}</button>
        <small v-if="!drives.length">{{ period.drives ? 'The single drives are no longer listed, only their sums.' : 'No drives.' }}</small>
      </section>
      <section v-if="hasMpg" class="gx-card gx-trips__trend"><header><h3>Fuel economy</h3><p><strong>{{ known(period.mpg) ? number(period.mpg, 1) : '—' }}</strong> mpg</p></header>
        <TripChart :series="mpgSeries" :step="1" :selected="selected" :ticks="ticks" @select="select" />
        <small>The engine's own fuel count. It matches the dash's average within 2%. Over almost a full tank the gauge fell 9% faster, so expect a bit less at the pump.</small></section>
    </div>`,
}

export const TripsPage = {
  name: "TripsPage",
  components: { GxState, TripsView },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true }, go: { type: Function, required: true } },
  data: () => ({ feed: { status: "loading", data: null, error: "" }, truck: { state: "waiting", values: null }, saved: "" }),
  created() {
    this.source = new TripFeed({ publish: update => { this.feed = update.data || !this.feed.data ? update : { ...this.feed, error: update.error } }, unauthorized: this.unauthorized })
    this.live = new TruckFeed({ publish: update => { this.truck = update }, unauthorized: this.unauthorized })  // only while a mark is open: is the truck parked?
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
  methods: {
    opened(open) {
      this.saved = ""
      if (open !== this.live.active) open ? this.live.start() : this.live.stop()
    },
    async word(change, fetcher = (...args) => fetch(...args)) {
      this.saved = "Saving…"
      try {
        const response = await fetcher("./api/truck/marks/word", { method: "POST", credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(5000),
          headers: { "Content-Type": "application/json" }, body: JSON.stringify(change) })
        const body = await response.json().catch(() => null)
        this.saved = response.ok && body?.saved === true ? "Saved" : `Not saved. ${body?.error ?? ""}`.trim()
      } catch {
        this.saved = "Not saved. No connection"
      }
      if (this.saved === "Saved") await this.source.load()
    },
  },
  computed: {
    note() {
      const pending = this.feed.data?.state === "reading" ? this.feed.data.pending : 0
      return pending ? `Reading ${pending} ${pending === 1 ? "drive" : "drives"}…` : "Drives are added in Park, or when the truck is off and the comma has power."
    },
    parked() { return this.truck.state === "off" || this.truck.values?.gear === "P" },
    moving() { return moving(this.truck) },
    empty() { return !this.feed.data?.marks.length && !this.feed.data?.weeks.some(item => known(item.miles)) && !this.feed.data?.months.some(item => known(item.miles)) },
  },
  template: `
    <div class="gx-view">
      <header class="gx-settings__header gx-page-header"><div><h2>Trip log</h2><p v-if="mode === 'local' && feed.data">{{ note }}</p></div></header>
      <GxState v-if="mode !== 'local'">The trip log is available on your device.</GxState>
      <GxState v-else-if="!feed.data" :loading="feed.status === 'loading'">{{ feed.error || 'Loading the trip log…' }}</GxState>
      <GxState v-else-if="feed.data.state === 'other-vehicle'" title="Not available for this vehicle">This page reads the Ram 2500 HD with the Cummins engine.</GxState>
      <GxState v-else-if="empty" title="No drives yet">The first ones show up after a few minutes in Park, or when the comma has power with the truck off.</GxState>
      <TripsView v-else :data="feed.data" :parked="parked" :moving="moving" :note="saved" :unauthorized="unauthorized" @open="opened" @word="word" @drive="id => go('/truck/drive/' + id)" />
    </div>`,
}
