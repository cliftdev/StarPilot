import { scale, tripName } from "./trips.js"
import { known, number, onDay, page, valid } from "./truck-pages.js"

// Cold starts: how the engine was before a drive and what it took to get warm. Only for looking: no advice, and a change is only a line of text.
// The comma wakes up with the key, so it never sees the start itself.
const maybe = shape => ({ maybe: shape })
const ROW = { id: "text", day: "day", time: "time?", engineF: "number", roadF: "number?", parkedMinutes: "number?", seconds: "number?", miles: "number?", gallons: "number?", volts: "number?", same: "number?",
  oilF: "number?", oilSeconds: "number?", transmissionSeconds: "number?", driven: "number?", notWarm: ["text"] }
export const validColdStarts = valid("coldstarts", {
  limits: { cold: "number", warm: "number", oil: "number", transmission: "number", stand: "number", engine: "number", road: "number" }, count: "number", last: maybe(ROW), starts: [ROW],
  weeks: [{ week: "day", starts: "number", coldest: "number", seconds: "number?", volts: "number?" }],
  usual: { seconds: "number?", gallons: "number?", same: "number?", oilSeconds: "number?", transmissionSeconds: "number?" },
  line: maybe([["number"]]), change: "number?", verdict: "text?", coldest: maybe(ROW), longest: maybe(ROW), lowest: maybe(ROW), measured: "number",
}, ({ coldstarts }) => (coldstarts.last === null) === (coldstarts.starts.length === 0) && (coldstarts.line ?? []).every(point => point.length === 2))

// ---- Words
export const parked = (minutes, most) => !known(minutes) ? "—" : minutes >= most ? `${Math.floor(most / 60)} h +` : minutes < 90 ? `${number(minutes)} min` : `${number(minutes / 60, minutes < 570 ? 1 : 0)} h`
export const minutes = seconds => known(seconds) ? number(seconds / 60, 1) : "—"
// A drive that ended before it was warm says so. What nobody saw is a dash.
export const until = (row, key, part) => known(row[key]) ? `${minutes(row[key])} min` : row.notWarm.includes(part) && known(row.driven) ? "not yet" : "—"
export const early = row => {
  const parts = { engine: "the engine", oil: "the oil", transmission: "the transmission" }, cold = Object.keys(parts).filter(part => row.notWarm.includes(part)).map(part => parts[part])
  return cold.length && known(row.driven) ? `This drive was over after ${number(Math.floor(row.driven / 60))} min, before ${[cold.slice(0, -1).join(", "), cold.at(-1)].filter(Boolean).join(" and ")} ${cold.length > 1 ? "were" : "was"} warm. ` : ""
}
export const title = ({ verdict }) => ({ same: "Warms up as always", more: "Takes more fuel to get warm than before", less: "Takes less fuel to get warm than before" })[verdict] ?? "Too early to compare"
export function compared({ change, usual, verdict }) {
  if (!known(verdict)) return ""
  const percent = Math.abs(change) / usual.same * 100, share = `${Math.max(1, Math.round(percent))}%`
  return verdict === "same" ? ` The last ten starts are within ${Math.max(1, Math.ceil(percent - 1e-9))}% of those before.` : ` The last ten starts took ${share} ${verdict} than those before.`
}

// ---- One dot for each start: by its day, or by how cold the engine was
export const VALUES = [
  { id: "fuel", name: "Fuel", unit: "gal", step: .05, digits: 2, of: (row, by) => by === "day" ? row.same : row.gallons },
  ...[["engine", "Engine", "seconds"], ["oil", "Oil", "oilSeconds"], ["transmission", "Trans", "transmissionSeconds"]].map(([id, name, key]) =>
    ({ id, name, key, unit: "min", step: 5, digits: 0, of: row => known(row[key]) ? row[key] / 60 : null })),
  { id: "battery", name: "Battery", unit: "V", step: .5, digits: 1, of: row => row.volts },
]
const DAY = 86400000, at = day => Date.parse(day + "T00:00:00Z") / DAY
const LEFT = 40, RIGHT = 346, TOP = 12, BOTTOM = 150
export const StartDots = {
  props: { rows: { type: Array, required: true }, value: { type: Object, required: true }, by: { type: String, required: true }, line: { type: Array, default: null }, chosen: { type: String, default: null } },
  emits: ["choose"],
  computed: {
    seen() { return this.rows.map(row => ({ row, value: this.value.of(row, this.by) })).filter(item => known(item.value)) },
    // In whole steps: a scale in hundredths of a gallon would show 0.15000000000000002.
    range() { return scale(this.seen.map(item => item.value / this.value.step), 1) },
    across() {
      if (this.by === "engine") return scale(this.seen.map(item => item.row.engineF), 10)
      const days = this.seen.map(item => at(item.row.day)), low = Math.min(...days), high = Math.max(...days, low + 7)
      return { low, high, ticks: Array.from({ length: 4 }, (_, index) => Math.round(low + (high - low) * index / 3)) }
    },
    dots() { return this.seen.map(({ row, value }) => ({ id: row.id, x: this.x(this.by === "engine" ? row.engineF : at(row.day)), y: this.y(value / this.value.step), chosen: row.id === this.chosen })).sort((a, b) => a.chosen - b.chosen) },
    path() {
      if (!this.line || !this.range) return ""
      const { low, high } = this.range, [first, last] = this.line.map(([engine, value]) => [this.x(engine), this.y(Math.min(high, Math.max(low, value / this.value.step)))])
      return `M${first[0].toFixed(1)} ${first[1].toFixed(1)}L${last[0].toFixed(1)} ${last[1].toFixed(1)}`
    },
  },
  methods: { number,
    x(value) { const { low, high } = this.across; return LEFT + 6 + (value - low) / (high - low) * (RIGHT - LEFT - 12) },
    y(value) { const { low, high } = this.range; return TOP + (high - value) / (high - low) * (BOTTOM - TOP) },
    name(tick) { return this.by === "engine" ? `${tick}°` : onDay(new Date(tick * DAY).toISOString().slice(0, 10)) },
    // The dot next to the finger: they are smaller than it.
    tap(event) {
      const box = event.currentTarget.getBoundingClientRect(), x = (event.clientX - box.left) * 356 / box.width, y = (event.clientY - box.top) * 172 / box.height
      const nearest = this.dots.reduce((best, dot) => { const far = Math.hypot(dot.x - x, dot.y - y); return far < best.far ? { far, id: dot.id } : best }, { far: 40, id: null })
      if (nearest.id) this.$emit("choose", nearest.id)
    } },
  template: `<svg v-if="range" class="gx-facts__chart gx-long__chart" viewBox="0 0 356 172" role="img" :aria-label="value.name + ' of ' + dots.length + ' cold starts by ' + (by === 'engine' ? 'the temperature of the engine' : 'day')" @click="tap">
    <g v-for="tick in range.ticks" :key="tick"><line x1="40" x2="346" :y1="y(tick)" :y2="y(tick)" class="is-grid" /><text x="34" :y="y(tick) + 4" text-anchor="end">{{ number(tick * value.step, value.digits) }}</text></g>
    <path v-if="path" :d="path" class="is-line" /><circle v-for="dot in dots" :key="dot.id" :cx="dot.x" :cy="dot.y" :r="dot.chosen ? 6.5 : 5" :class="dot.chosen ? 'is-top' : 'is-usual'" />
    <text v-for="(tick, index) in across.ticks" :key="'across ' + tick" :x="x(tick)" y="168" :text-anchor="by === 'engine' ? 'middle' : index === 0 ? 'start' : index === across.ticks.length - 1 ? 'end' : 'middle'">{{ name(tick) }}</text></svg>`,
}

export const ColdStartsView = {
  name: "ColdStartsView",
  components: { StartDots },
  props: { data: { type: Object, required: true } },
  emits: ["drive"],
  data: () => ({ shown: "fuel", by: "day", chosen: null, all: false }),
  created() { this.ways = [["day", "Weeks"], ["engine", "Temperature"]] },
  computed: {
    page() { return this.data.coldstarts },
    last() { return this.page.last },
    values() { return VALUES.filter(value => this.page.starts.some(row => known(value.of(row, this.by)))) },
    value() { return this.values.find(value => value.id === this.shown) ?? this.values[0] },
    line() { return this.value.id === "fuel" && this.by === "engine" ? this.page.line : null },
    row() { return this.page.starts.find(row => row.id === this.chosen) ?? this.last },
    listed() { return this.all ? this.page.starts : this.page.starts.slice(0, 6) },
    heading() { return { fuel: title(this.page), engine: "Minutes until the engine is warm", oil: "Minutes until the oil is warm", transmission: "Minutes until the transmission is warm", battery: "Battery before charging" }[this.value.id] },
    note() {
      const { limits, count, measured, usual } = this.page
      if (this.value.id === "battery") return `The lowest while the grid heater runs, before the truck charges. Long and cold stands make it lower. Seen in ${measured} of ${count} starts.`
      if (this.value.key) {
        const what = { engine: ["coolant", limits.warm], oil: ["engine oil", limits.oil], transmission: ["transmission", limits.transmission] }[this.value.id]
        return `Until the ${what[0]} is at ${what[1]} °F, usually ${minutes(usual[this.value.key])} minutes.${this.value.id === "engine" && this.by === "engine" ? " How cold the engine was hardly matters. Standing makes it longer." : ""}`
      }
      if (this.by === "engine") return `Fuel until the coolant is at ${limits.warm} °F. The line is the usual on a road as cold as most days. A colder road takes more.`
      return `Fuel until the coolant is at ${limits.warm} °F, with the weather taken out: as if the engine were always at ${limits.engine} °F and the road at ${limits.road}.${compared(this.page)}`
    },
    // The start whose dot was tapped
    told() {
      const { engineF, seconds, oilSeconds, transmissionSeconds, gallons, volts } = this.row, engine = `${engineF} °F`
      if (this.value.key) return [engine, known(seconds) ? `engine ${minutes(seconds)} min` : "", known(oilSeconds) ? `oil ${minutes(oilSeconds)}` : "", known(transmissionSeconds) ? `trans. ${minutes(transmissionSeconds)}` : ""].filter(Boolean).join(", ")
      return [engine, known(seconds) ? `${minutes(seconds)} min` : "", known(gallons) ? `${number(gallons, 2)} gal` : "", known(volts) ? `${number(volts, 1)} V` : ""].filter(Boolean).join(", ")
    },
    records() {
      const { coldest, longest, lowest } = this.page, on = row => onDay(row.day)
      return [["Coldest engine", coldest, row => `${row.engineF} °F`, row => on(row) + (known(row.roadF) ? `, road ${row.roadF}°` : "")], ["Slowest to get warm", longest, row => `${minutes(row.seconds)} min`, on],
        ["Lowest battery", lowest, row => `${number(row.volts, 1)} V`, row => `${on(row)}, engine ${row.engineF}°`]].filter(item => item[1]).map(([name, row, value, more]) => [name, value(row), more(row)])
    },
  },
  methods: { early, known, minutes, number, onDay, parked, tripName, until },
  template: `
    <div class="gx-facts gx-trips gx-long">
      <section v-if="!last" class="gx-card"><h3>No cold start yet</h3><small>A drive that begins with the coolant under {{ page.limits.cold }} °F shows up here by itself.</small></section>
      <template v-else>
      <section class="gx-card"><header class="gx-facts__head"><h3>Last cold start</h3><span>{{ tripName(last).day }}{{ last.time ? ', ' + tripName(last).time : '' }}</span></header>
        <p class="gx-facts__hero"><strong>{{ last.engineF }}</strong> °F engine</p>
        <div class="gx-long__stats"><p><strong>{{ until(last, 'seconds', 'engine') }}</strong><small>engine warm</small></p><p><strong>{{ number(last.miles, 1) }}{{ known(last.miles) ? ' mi' : '' }}</strong><small>driven by then</small></p><p><strong>{{ number(last.gallons, 2) }}{{ known(last.gallons) ? ' gal' : '' }}</strong><small>burned by then</small></p>
          <p><strong>{{ until(last, 'oilSeconds', 'oil') }}</strong><small>oil warm</small></p><p><strong>{{ until(last, 'transmissionSeconds', 'transmission') }}</strong><small>trans. warm</small></p><p><strong>{{ number(last.oilF) }}{{ known(last.oilF) ? ' °F' : '' }}</strong><small>oil at the start</small></p>
          <p><strong>{{ parked(last.parkedMinutes, page.limits.stand) }}</strong><small>parked before</small></p><p><strong>{{ number(last.roadF) }}{{ known(last.roadF) ? ' °F' : '' }}</strong><small>on the road</small></p><p><strong>{{ number(last.volts, 1) }}{{ known(last.volts) ? ' V' : '' }}</strong><small>battery, lowest</small></p></div>
        <small>{{ early(last) }}The comma wakes up with the key and records 20 to 40 seconds later. The engine runs by then, so cranking is never seen. Warm: coolant and oil at {{ page.limits.warm }} °F, transmission at {{ page.limits.transmission }}.</small></section>
      <section v-if="value" class="gx-card"><h3>{{ heading }}</h3>
        <div class="gx-tabs gx-long__tabs" role="group" aria-label="What the chart shows"><button v-for="item in values" :key="item.id" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="item.id === value.id ? 'true' : 'false'" @click="shown = item.id">{{ item.name }}</button></div>
        <StartDots :rows="page.starts" :value="value" :by="by" :line="line" :chosen="row.id" @choose="id => chosen = id" />
        <p class="gx-facts__line"><strong>{{ onDay(row.day) }}</strong>{{ told }}</p>
        <div class="gx-tabs gx-long__tabs" role="group" aria-label="Dots in order of"><button v-for="way in ways" :key="way[0]" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="by === way[0] ? 'true' : 'false'" @click="by = way[0]">{{ way[1] }}</button></div>
        <small>{{ note }}</small></section>
      <section class="gx-card gx-facts__table"><h3>Week by week</h3><table><thead><tr><th>Week of</th><th>starts</th><th>coldest</th><th>until warm</th><th>battery</th></tr></thead>
        <tbody><tr v-for="week in [...page.weeks].reverse()" :key="week.week"><th>{{ onDay(week.week) }}</th><td>{{ week.starts }}</td><td>{{ week.coldest }}°</td><td>{{ minutes(week.seconds) }}</td><td>{{ number(week.volts, 1) }}</td></tr></tbody></table>
        <small>The coldest engine in °F, the middle of the engine's minutes, the lowest volts.</small></section>
      <section class="gx-card"><h3>So far</h3><div class="gx-long__list"><p v-for="item in records" :key="item[0]"><span>{{ item[0] }}</span><strong>{{ item[1] }}</strong><small>{{ item[2] }}</small></p></div></section>
      <section class="gx-card gx-facts__drives"><h3>{{ page.count }} cold {{ page.count === 1 ? 'start' : 'starts' }}</h3><button v-for="start in listed" :key="start.id" type="button" @click="$emit('drive', start.id)"><span><strong>{{ tripName(start).day }}</strong><small>{{ tripName(start).time }}</small></span><span>{{ start.engineF }} °F<small>{{ known(start.parkedMinutes) ? 'after ' + parked(start.parkedMinutes, page.limits.stand) : '' }}</small></span><strong v-if="known(start.seconds)">{{ minutes(start.seconds) }}<em>min</em></strong><small v-else>{{ start.notWarm.includes('engine') && known(start.driven) ? 'not warm yet after ' + number(Math.floor(start.driven / 60)) + ' min' : '—' }}</small></button>
        <button v-if="page.starts.length > listed.length" type="button" class="gx-btn gx-btn--tonal is-more" @click="all = true">Show {{ page.starts.length }}</button>
        <small>Cold: coolant under {{ page.limits.cold }} °F.<template v-if="page.count > page.starts.length && all"> The newest {{ page.starts.length }} are listed.</template></small></section>
      </template>
    </div>`,
}

export const ColdStartsPage = page({ name: "coldstarts", title: "Cold starts", view: ColdStartsView, check: validColdStarts })
