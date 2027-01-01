import { scale, tripName } from "./trips.js"
import { known, number, onDay, page, valid } from "./truck-pages.js"

// Engine: what a gauge in the OBD port asks the engine, worked out after each drive and compared with earlier drives of this truck. Only for looking.
// Nothing is asked by the comma. A change is only a line of text here: no color, no other order, no sound.
const maybe = shape => ({ maybe: shape })
const MOMENT = Object.fromEntries(["rpm", "mph", "boost", "turbo", "vanes", "exhaust", "asked", "rail", "exhaustF", "timing", "airFuel"].map(key => [key, "number?"]))
const SYSTEM = { id: "text", value: "number?", day: "day?", drive: "text?", usual: maybe(["number"]), drives: "number", verdict: "text?", change: "number?" }
const point = item => Array.isArray(item) && item.length === 3 && /^\d{4}-\d\d-\d\d$/.test(item[0]) && Number.isFinite(item[1]) && typeof item[2] === "boolean"
export const validEngine = valid("engine", {
  plugged: "flag", drives: "number", since: "day?", seconds: "number", systems: [SYSTEM], cleanings: ["day"], cycles: [{ day: "day?", psi: "number", drives: "number" }], locked: "number?",
  last: maybe({ id: "text", day: "day", time: "time?", step: "number?", pull: maybe({ ...MOMENT, horsepower: "number?", cleaning: "flag" }), cruise: maybe(MOMENT),
    peaks: { boost: "number?", turbo: "number?", exhaust: "number?", rail: "number?", exhaustF: "number?" } }),
  pulls: [{ id: "text", day: "day", time: "time?", horsepower: "number", boost: "number?", turbo: "number?", rpm: "number?", airFuel: "number?" }],
  best: [{ id: "text", value: "number", day: "day" }], limits: { last: "number", before: "number", outside: "number" },
}, ({ engine }) => (engine.last === null) === (engine.drives === 0) && engine.systems.every(system => NAMES[system.id] && Array.isArray(system.points) && system.points.length <= 1000 && system.points.every(point) &&
  (system.usual === null || system.usual.length === 2)))

// ---- Words. more and less: what to say of the last ten drives when they aren't like those before.
export const NAMES = {
  turbo: { name: "Turbo speed", unit: "rpm", times: 1000, digits: 0, step: .5, more: "faster", less: "slower",
    what: "How fast the turbo spins for 20 psi of boost, as if the air always had 77 °F. A worn or dirty wheel would have to spin faster for that." },
  compressor: { name: "Compressor", unit: "%", digits: 0, step: 2, more: "better", less: "worse",
    what: "How much of the turbo's work ends up as pressure, at a steady boost over 8 psi. The rest only makes the air hotter." },
  vanes: { name: "Turbo vanes", unit: "% closed", digits: 0, step: 1, more: "further closed", less: "further open",
    what: "How far the vanes close for 4 to 8 psi at 1,500 to 1,750 rpm. They would close further if exhaust got lost before the turbo." },
  air: { name: "Fresh air", unit: "%", digits: 0, step: 2, more: "more", less: "less",
    what: "Fresh air in the cylinders, at 4 to 8 psi. The rest is exhaust gas the engine takes back in. It is measured before the turbo, so air that leaks out behind it would show up as more." },
  cooler: { name: "Charge cooler", unit: "%", digits: 0, step: 2, more: "better", less: "worse",
    what: "How much of the heat from the turbo it takes out, at 60 to 80 mph. Dirt between its fins would make it less." },
  exhaust: { name: "Exhaust pressure", unit: "× boost", digits: 2, step: .05, more: "higher", less: "lower",
    what: outside => `The pressure before the turbo against the boost it makes, at 4 to 8 psi. It follows the weather, so it is shown as if it were ${outside} °F outside.` },
  filter: { name: "Exhaust filter", unit: "psi", digits: 2, step: .05, more: "higher when empty", less: "lower when empty",
    what: "What it takes to push 20 lb of air a minute through the filter. It climbs until the truck cleans the filter and falls back then. Only drives with an empty filter are compared: what stays in it for good would show up there." },
  fluid: { name: "DEF pump", unit: "psi", digits: 1, step: .5, more: "higher", less: "lower", what: "The pressure of the exhaust fluid once the pump runs." },
  rail: { name: "Injection", unit: "psi under", digits: 0, step: 50, more: "further under", less: "closer",
    what: "How far the fuel rail stays under the pressure the engine asks for, when that is steady and over 15,000 psi. A clogged fuel filter or a tired pump would make it more." },
  line: { name: "Transmission", unit: "psi", digits: 0, step: 1, more: "higher", less: "lower", what: "The oil pressure that holds its clutches, while the engine pulls with 400 lb-ft or more." },
}
// Thousands of rpm are written out, in whole hundreds.
export const rpm = value => number(known(value) ? Math.round(value * 10) * 100 : null)
export const shown = (system, value = system.value) => NAMES[system.id].times ? rpm(value) : number(value, NAMES[system.id].digits)
export const usual = system => system.usual ? system.usual.map(value => shown(system, value)).filter((value, index, all) => value !== all[index - 1]).join(" to ") : ""
// What stands under the name: what was usual before, and a change of the last ten drives in words.
export function told(system, limits) {
  const { verdict, drives } = system, { more, less } = NAMES[system.id]
  if (!known(system.value)) return "nothing to compare yet"
  if (!system.usual) return `not enough yet, ${number(drives)} ${drives === 1 ? "drive" : "drives"}`
  return `${system.id === "filter" ? "empty:" : "usually"} ${usual(system)}${verdict === "more" || verdict === "less" ? `, lately ${verdict === "more" ? more : less}` : ""}`
}
export function title(systems) {
  const judged = systems.filter(system => known(system.verdict)), changed = judged.filter(system => system.verdict !== "same")
  if (!judged.length) return "Too early to compare"
  return changed.length ? `Changed: ${changed.map(system => NAMES[system.id].name.toLowerCase()).join(", ").replace("def ", "DEF ")}` : judged.length === systems.length ? "Runs as always" : "What can be compared runs as always"
}
export const written = (value, digits) => digits === "thousand" ? rpm(value) : number(value, digits)
export const MOMENTS = [["boost", "Boost", "psi", 1], ["turbo", "Turbo", "rpm", "thousand"], ["vanes", "Vanes closed", "%", 0], ["exhaust", "Exhaust before the turbo", "psi", 1], ["asked", "Injection asked for", "psi", 0],
  ["rail", "Injection measured", "psi", 0], ["airFuel", "Air to fuel", ": 1", 0], ["exhaustF", "Exhaust behind the turbo", "°F", 0], ["timing", "Injection timing", "°", 1], ["rpm", "Engine", "rpm", 0], ["mph", "Speed", "mph", 0]]
const BEST = { boost: ["Most boost", "psi", 1], turbo: ["Fastest turbo", "rpm", "thousand"], exhaust: ["Exhaust before the turbo", "psi", 1], rail: ["Highest injection pressure", "psi", 0], exhaustF: ["Exhaust behind the turbo", "°F", 0] }

// ---- One dot for each drive, by its day: days without a drive, or without the gauge, stay empty. Gray: a drive that isn't compared (a filter that fills up).
const DAY = 86400000, at = day => Date.parse(day + "T00:00:00Z") / DAY
const LEFT = 40, RIGHT = 346, TOP = 12, BOTTOM = 150
const across = points => { const days = points.map(item => at(item[0])), low = Math.min(...days); return { low, high: Math.max(...days, low + 7) } }
export const DriveDots = {
  props: { system: { type: Object, required: true }, cleanings: { type: Array, default: () => [] }, chosen: { type: Number, default: null } },
  emits: ["choose"],
  computed: {
    points() { return this.system.points },
    step() { return NAMES[this.system.id].step },
    thousand() { return known(NAMES[this.system.id].times) },
    // In whole steps: a scale in hundredths would show 0.15000000000000002.
    range() { return scale([...this.points.map(item => item[1]), ...this.system.usual ?? []].map(value => value / this.step), 1) },
    days() { return across(this.points) },
    dots() { return this.points.map(([day, value, own], index) => ({ index, x: this.x(at(day)), y: this.y(value / this.step), own, chosen: index === this.chosen })).sort((a, b) => a.chosen - b.chosen || a.own - b.own) },
    band() { const { usual } = this.system; return usual && { y: this.y(usual[1] / this.step), height: Math.max(2, this.y(usual[0] / this.step) - this.y(usual[1] / this.step)) } },
    lines() { return this.system.id === "filter" ? this.cleanings.map(at).filter(day => day >= this.days.low && day <= this.days.high).map(day => this.x(day)) : [] },
    ticks() { const { low, high } = this.days; return [0, 1, 2, 3].map(index => Math.round(low + (high - low) * index / 3)) },
    digits() { const shownStep = this.range.ticks[1] * this.step - this.range.ticks[0] * this.step; return [0, 1, 2].find(digits => Math.abs(shownStep - Number(shownStep.toFixed(digits))) < 1e-6) ?? 2 },
  },
  methods: { number,
    x(day) { const { low, high } = this.days; return LEFT + 6 + (day - low) / (high - low) * (RIGHT - LEFT - 12) },
    y(value) { const { low, high } = this.range; return TOP + (high - value) / (high - low) * (BOTTOM - TOP) },
    name: tick => onDay(new Date(tick * DAY).toISOString().slice(0, 10)),
    tap(event) {
      const box = event.currentTarget.getBoundingClientRect(), x = (event.clientX - box.left) * 356 / box.width, y = (event.clientY - box.top) * 172 / box.height
      const nearest = this.dots.reduce((best, dot) => { const far = Math.hypot(dot.x - x, dot.y - y); return far < best.far ? { far, index: dot.index } : best }, { far: 40, index: null })
      if (nearest.index !== null) this.$emit("choose", nearest.index)
    } },
  template: `<svg v-if="range" class="gx-facts__chart gx-long__chart" viewBox="0 0 356 172" role="img" :aria-label="points.length + ' drives by day'" @click="tap">
    <rect v-if="band" x="40" width="306" :y="band.y" :height="band.height" class="is-usual-band" />
    <g v-for="tick in range.ticks" :key="tick"><line x1="40" x2="346" :y1="y(tick)" :y2="y(tick)" class="is-grid" /><text x="34" :y="y(tick) + 4" text-anchor="end">{{ number(tick * step, digits) }}{{ thousand ? 'k' : '' }}</text></g>
    <line v-for="line in lines" :key="'cleaned ' + line" :x1="line" :x2="line" y1="12" y2="150" class="is-stop" />
    <circle v-for="dot in dots" :key="dot.index" :cx="dot.x" :cy="dot.y" :r="dot.chosen ? 6.5 : 4.5" :class="dot.chosen ? 'is-top' : dot.own ? 'is-usual' : 'is-high'" />
    <text v-for="(tick, index) in ticks" :key="'day ' + index" :x="x(tick)" y="168" :text-anchor="index === 0 ? 'start' : index === 3 ? 'end' : 'middle'">{{ name(tick) }}</text></svg>`,
}

// The same dots, small, beside the value of a line.
export const Spark = {
  props: { system: { type: Object, required: true } },
  computed: {
    dots() {
      const { points, usual } = this.system, values = [...points.map(item => item[1]), ...usual ?? []], low = Math.min(...values), high = Math.max(...values), days = across(points)
      const y = value => high === low ? 15 : 4 + (high - value) / (high - low) * 22
      return { dots: points.map(([day, value, own], index) => ({ x: 4 + (at(day) - days.low) / (days.high - days.low) * 76, y: y(value), last: index === points.length - 1, own })),
        band: usual && { y: y(usual[1]), height: Math.max(2, y(usual[0]) - y(usual[1])) } }
    },
  },
  template: `<svg v-if="system.points.length > 1" viewBox="0 0 84 30" aria-hidden="true"><rect v-if="dots.band" x="0" width="84" :y="dots.band.y" :height="dots.band.height" class="is-usual-band" />
    <circle v-for="(dot, index) in dots.dots" :key="index" :cx="dot.x" :cy="dot.y" :r="dot.last ? 3.2 : 1.5" :class="dot.last ? 'is-last' : dot.own ? 'is-dot' : 'is-other'" /></svg><span v-else></span>`,
}

export const EngineView = {
  name: "EngineView",
  components: { DriveDots, Spark },
  props: { data: { type: Object, required: true } },
  emits: ["drive"],
  data: () => ({ open: null, chosen: null }),
  created() { this.moments = MOMENTS; this.names = NAMES },
  computed: {
    page() { return this.data.engine },
    last() { return this.page.last },
    heading() { return title(this.page.systems) },
    pull() { return this.last.pull },
    // Only what one of the two columns knows
    rows() { const { pull, cruise } = this.last; return this.moments.filter(([key]) => known(pull?.[key]) || known(cruise?.[key])) },
    best() { return this.page.best.map(({ id, value, day }) => { const [name, unit, digits] = BEST[id]; return [name, `${written(value, digits)} ${unit}`, onDay(day)] }) },
  },
  methods: { known, number, onDay, rpm, shown, told, tripName, usual, written,
    turn(system) { this.open = this.open === system.id ? null : system.id; this.chosen = null },
    what(system) { const { what } = this.names[system.id]; return typeof what === "function" ? what(this.page.limits.outside) : what },
    point(system) { return system.points[this.chosen ?? system.points.length - 1] },
    // The dot that was tapped, and how the last ten drives lie to those before
    about(system) {
      const { verdict, change, points, id } = system, { limits, cycles, locked } = this.page, [day, value, own] = this.point(system), { unit, more, less } = this.names[id], parts = [`${onDay(day)}: ${shown(system, value)} ${unit}${own ? "" : ", filling up"}.`]
      if (verdict === "same") parts.push(`The last ${limits.last} ${id === "filter" ? "drives with it empty" : "drives"} are as before.`)
      else if (known(verdict)) parts.push(`The middle of the last ${limits.last} is ${id === "turbo" ? rpm(Math.abs(change)) : number(Math.abs(change), this.names[id].digits)} ${unit.replace(" under", "").replace(" closed", "")} ${verdict === "more" ? more : less} than before.`)
      else if (points.length) parts.push(`It takes ${limits.last + limits.before} drives to compare.`)
      if (id === "filter" && cycles.length > 1) parts.push(`Empty, after each cleaning: ${cycles.map(cycle => number(cycle.psi, 2)).join(", ")} psi.`)
      if (id === "line" && known(locked)) parts.push(`Over 50 mph the converter was locked ${number(locked)}% of the time.`)
      return parts.join(" ")
    } },
  template: `
    <div class="gx-facts gx-trips gx-long gx-engine">
      <section v-if="!last" class="gx-card"><h3>Nothing from the gauge yet</h3><small>The gauge in the OBD port asks the engine for these values, and the comma only listens. The first drive with it plugged in shows up here by itself.</small></section>
      <template v-else>
      <section v-if="!page.plugged" class="gx-card"><h3>Gauge not plugged in</h3><small>The newest drives have no values from it. Here is what there is up to {{ onDay(last.day) }}.</small></section>
      <section class="gx-card gx-engine__systems"><header class="gx-facts__head"><h3>{{ heading }}</h3><span>{{ tripName(last).day }}</span></header>
        <template v-for="system in page.systems" :key="system.id"><button type="button" :aria-expanded="open === system.id ? 'true' : 'false'" @click="turn(system)">
            <span><strong>{{ names[system.id].name }}</strong><small>{{ told(system, page.limits) }}</small></span><Spark :system="system" />
            <span class="is-value"><strong>{{ shown(system) }}</strong><small>{{ known(system.value) ? names[system.id].unit : '' }}{{ known(system.value) && system.day !== last.day ? ', ' + onDay(system.day) : '' }}</small></span></button>
          <div v-if="open === system.id" class="gx-engine__more"><small>{{ what(system) }}</small>
            <template v-if="system.points.length"><DriveDots :system="system" :cleanings="page.cleanings" :chosen="chosen ?? system.points.length - 1" @choose="index => chosen = index" /><small role="status">{{ about(system) }}</small>
              <small v-if="system.id === 'filter' && page.cleanings.length">Dashed: cleaned. Gray: filling up.</small></template></div></template>
        <small>Each dot is a drive, the band is what was usual before the newest one. Tap a line for more.</small></section>
      <section class="gx-card gx-facts__table gx-engine__pull"><header class="gx-facts__head"><h3>Hardest pull</h3><span>{{ tripName(last).day }}{{ last.time ? ', ' + tripName(last).time : '' }}</span></header>
        <p v-if="pull && known(pull.horsepower)" class="gx-facts__hero"><strong>{{ number(pull.horsepower) }}</strong> hp</p>
        <small v-if="!pull">No hard pull on this drive.</small>
        <table v-if="rows.length"><thead><tr><th></th><th v-if="pull">hardest<br>2 seconds</th><th v-if="last.cruise">steady at<br>65 to 75 mph</th></tr></thead>
          <tbody><tr v-for="[key, name, unit, digits] in rows" :key="key"><th>{{ name }}<small>{{ unit === ': 1' ? '' : unit }}</small></th><td v-if="pull">{{ written(pull[key], digits) }}{{ unit === ': 1' && known(pull[key]) ? ' : 1' : '' }}</td><td v-if="last.cruise">{{ written(last.cruise[key], digits) }}{{ unit === ': 1' && known(last.cruise[key]) ? ' : 1' : '' }}</td></tr></tbody></table>
        <small>The two seconds with the most fuel.<template v-if="pull?.cleaning"> The filter was being cleaned, then the vanes stay further open.</template> Air to fuel is the measured air over the truck's own fuel count.</small>
        <div class="gx-long__more"><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('drive', last.id)">Report of this drive</button></div></section>
      <section v-if="page.pulls.length > 1" class="gx-card gx-facts__drives"><h3>Hardest pulls so far</h3><button v-for="item in page.pulls" :key="item.id" type="button" @click="$emit('drive', item.id)"><span><strong>{{ tripName(item).day }}</strong><small>{{ tripName(item).time }}</small></span>
          <span>{{ number(item.boost, 1) }} psi<small>{{ rpm(item.turbo) }} rpm</small></span><strong>{{ number(item.horsepower) }}<em>hp</em></strong></button></section>
      <section v-if="best.length" class="gx-card"><h3>Highest so far</h3><div class="gx-long__list"><p v-for="item in best" :key="item[0]"><span>{{ item[0] }}</span><strong>{{ item[1] }}</strong><small>{{ item[2] }}</small></p></div></section>
      <section class="gx-card"><h3>Where this comes from</h3><small>The gauge in the OBD port asks the engine for about 30 values twice a second. The comma only listens and never asks. {{ number(page.drives) }} {{ page.drives === 1 ? 'drive' : 'drives' }} since {{ onDay(page.since) }}, {{ number(page.seconds / 3600, page.seconds < 36000 ? 1 : 0) }} hours. Only moments that are alike are compared, and never while the filter cleans itself. A change is the last {{ page.limits.last }} drives against this truck's own drives before, not against numbers from elsewhere.</small></section>
      </template>
    </div>`,
}

export const EnginePage = page({ name: "engine", title: "Engine", view: EngineView, check: validEngine })
