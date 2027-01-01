import { duration, scale, tripName } from "./trips.js"
import { Gears, known, number, onDay, page, short, valid } from "./truck-pages.js"

// Hills: the steepest and longest climbs and descents of all drives, and what the truck did on them. Only for looking, and never where a hill is.
// The comma works out the heights from the slope it feels, so feet are shown in tens and grades in whole percent.
const maybe = shape => ({ maybe: shape })
const DRIVE = { id: "text", day: "day", time: "time?", tow: "flag", trailer: "text?", seconds: "number", mph: "number?", gear: "number?" }
const HILL = { ...DRIVE, feet: "number", miles: "number", steepest: "number", average: "number", standing: "number?", rpm: "number?", speeds: ["number?"], gears: maybe(["number"]),
  coolantF: ["number?"], oilF: ["number?"], transmissionF: ["number?"], slowed: { foot: "number?", cruiseBrakes: "number?", exhaust: "number?", noFuel: "number?", cruise: "number?" },
  line: [["number?"]], times: "number", again: [{ ...DRIVE, transmissionF: "number?" }] }
export const validHills = valid("hills", { limits: { feet: "number", half: "number" }, count: "number", miles: "number", seen: { drives: "number", miles: "number", towMiles: "number" }, hills: [HILL] },
  ({ hills }) => hills.hills.every(hill => hill.seconds > 0 && hill.miles > 0 && ["speeds", "coolantF", "oilF", "transmissionF"].every(key => hill[key].length === 2) &&
    hill.line.length > 0 && hill.line.every(point => point.length === 4 && known(point[0]) && known(point[1]))))

// ---- Words
export const feet = value => number(Math.round(Math.abs(value) / 10) * 10)
export const key = hill => `${hill.id} ${hill.feet} ${hill.time}`
const ORDINAL = ["", "1st", "2nd", "3rd", "4th", "5th", "6th"]
export const gearOf = hill => ORDINAL[hill.gear] ?? "—"
export const gearShare = ({ gear, gears }) => known(gear) ? `${Math.round(gears[gear - 1] / gears.reduce((sum, item) => sum + item, 0) * 100)}% of it` : ""
export const from = ([start]) => known(start) ? `from ${number(start)}` : ""
export const withTow = drive => drive.tow ? drive.trailer ?? "tow/haul" : ""
// What kept the speed on the way down. Zero is an answer here: it never happened.
export function slowing({ slowed, seconds }) {
  const time = value => value === 0 ? "never" : short(value), share = value => value ? `${Math.max(1, Math.round(value / seconds * 100))}% of the time` : ""
  return [["Foot on the brake", slowed.foot], ["Cruise braked", slowed.cruiseBrakes], ["Exhaust brake", slowed.exhaust], ["Rolling without fuel", slowed.noFuel]].map(([name, value]) => [name, time(value), share(value)])
}

// ---- Three charts over the same miles: height, speed, transmission. Each has its own axis.
const LEFT = 40, RIGHT = 346
const PANELS = [{ name: "Height above the bottom", unit: "ft", top: 20, bottom: 92, area: true }, { name: "Speed", unit: "mph", top: 120, bottom: 170, step: 5, least: 20 },
  { name: "Transmission", unit: "°F", top: 198, bottom: 248, step: 5, least: 20 }]
const HEIGHTS = [50, 100, 200, 250, 500, 1000], nice = most => [.1, .2, .5, 1, 2, 5, 10, 20, 25, 50].find(step => most / step <= 6) ?? 100
export const HillLines = {
  props: { hill: { type: Object, required: true } },
  data: () => ({ touched: null }),
  watch: { hill() { this.touched = null } },
  computed: {
    end() { return this.hill.line.at(-1)[0] },
    // Height at the end of each piece of the way, the other two in its middle: they are for the whole piece.
    columns() {
      const { line, feet } = this.hill, bottom = Math.min(0, feet), middle = line.map((point, index) => (point[0] + (index ? line[index - 1][0] : 0)) / 2)
      return [[[0, -bottom], ...line.map(point => [point[0], point[1] - bottom])], ...[2, 3].map(column => line.map((point, index) => [middle[index], point[column]]))]
    },
    panels() {
      return PANELS.map((panel, index) => {
        const points = this.columns[index], values = points.map(point => point[1]).filter(known)
        if (values.length < 2) return null
        const low = Math.min(...values), high = Math.max(...values), more = Math.max(0, panel.least - (high - low)) / 2
        const range = panel.area ? scale([0, high], HEIGHTS.find(step => high / step <= 3) ?? 2000) : scale([low - more, high + more], panel.step), y = value => panel.bottom - (value - range.low) / (range.high - range.low) * (panel.bottom - panel.top)
        let gap = true
        const path = points.map(([mile, value]) => { const start = gap; gap = !known(value); return gap ? "" : `${start ? "M" : "L"}${this.x(mile).toFixed(1)} ${y(value).toFixed(1)}` }).join("")
        const all = range.ticks, ticks = all.length > 3 ? [all[0], ...(all.length % 2 ? [all[(all.length - 1) / 2]] : []), all.at(-1)] : all
        return { ...panel, ticks: ticks.map(value => ({ value, y: y(value) })), path, fill: panel.area ? `${path}L${this.x(this.end).toFixed(1)} ${panel.bottom}L${LEFT} ${panel.bottom}Z` : "", points, y }
      }).filter(Boolean)
    },
    bottom() { return this.panels.at(-1)?.bottom ?? 0 },
    miles() { const step = nice(this.end); return Array.from({ length: Math.floor(this.end / step + 1e-6) + 1 }, (_, index) => ({ mile: index * step, name: number(index * step, index && step < 1 ? 1 : 0) })) },
    // The piece of the way under the finger
    at() {
      if (this.touched === null) return null
      const index = this.touched, { line } = this.hill, [mile, , mph, degrees] = line[index], middle = this.columns[1][index][0]
      return { x: this.x(middle), text: [`After ${number(mile, 1)} mi: ${feet(this.columns[0][index + 1][1])} ft above the bottom`, known(mph) ? `${number(mph)} mph` : "", known(degrees) ? `${number(degrees)} °F` : ""].filter(Boolean).join(", "),
        dots: this.panels.map(panel => panel.area ? [this.x(middle), panel.y((panel.points[index][1] + panel.points[index + 1][1]) / 2)] : known(panel.points[index][1]) ? [this.x(middle), panel.y(panel.points[index][1])] : null).filter(Boolean) }
    },
  },
  methods: { number, x(mile) { return LEFT + mile / this.end * (RIGHT - LEFT) },
    touch(event) {
      const box = event.currentTarget.getBoundingClientRect(), mile = ((event.clientX - box.left) * 356 / box.width - LEFT) / (RIGHT - LEFT) * this.end
      const index = this.hill.line.findIndex(point => mile <= point[0])
      this.touched = index < 0 ? this.hill.line.length - 1 : index
    } },
  template: `<div><svg v-if="panels.length" class="gx-facts__chart gx-long__chart" :viewBox="'0 0 356 ' + (bottom + 22)" role="img" :aria-label="panels.map(panel => panel.name).join(', ') + ' along ' + number(end, 1) + ' miles'" @click="touch" @pointermove="touch">
    <g v-for="panel in panels" :key="panel.name"><text :x="40" :y="panel.top - 8">{{ panel.name }}, {{ panel.unit }}</text>
      <g v-for="tick in panel.ticks" :key="tick.value"><line x1="40" x2="346" :y1="tick.y" :y2="tick.y" class="is-grid" /><text x="34" :y="tick.y + 4" text-anchor="end">{{ number(tick.value) }}</text></g>
      <path v-if="panel.fill" :d="panel.fill" class="is-area" /><path :d="panel.path" class="is-line" /></g>
    <template v-if="at"><line :x1="at.x" :x2="at.x" y1="20" :y2="bottom" class="is-stop" /><circle v-for="(dot, index) in at.dots" :key="index" :cx="dot[0]" :cy="dot[1]" r="4.5" class="is-top" /></template>
    <text v-for="(tick, index) in miles" :key="tick.mile" :x="x(tick.mile)" :y="bottom + 18" text-anchor="middle">{{ tick.name }}{{ index === miles.length - 1 ? ' mi' : '' }}</text></svg>
    <small role="status">{{ at ? at.text : 'Tap the chart for the numbers of one place along the way.' }}</small></div>`,
}

export const WAYS = [["feet", "Feet"], ["miles", "Longest"], ["steepest", "Steepest"]]
export const ranked = (hills, by) => [...hills].sort((one, other) => Math.abs(other[by]) - Math.abs(one[by]) || Math.abs(other.feet) - Math.abs(one.feet))

export const HillsView = {
  name: "HillsView",
  components: { Gears, HillLines },
  props: { data: { type: Object, required: true } },
  emits: ["drive"],
  data: () => ({ up: true, by: "feet", chosen: null, all: [] }),
  created() { this.ways = WAYS },
  computed: {
    page() { return this.data.hills },
    own() { return this.page.hills.filter(hill => hill.feet > 0 === this.up) },
    // Apart: a trailer changes speed, gear and heat, so a hill with tow/haul on never stands among the others.
    lists() { return [[false, "Tow/haul off"], [true, "Tow/haul on"]].map(([tow, name]) => ({ tow, name, hills: ranked(this.own.filter(hill => hill.tow === tow), this.by) })) },
    hill() { return this.own.find(hill => key(hill) === this.chosen) ?? this.lists.find(list => list.hills.length)?.hills[0] ?? null },
    word() { return this.up ? "climb" : "descent" },
    changes() { const { gears } = this.hill, all = gears?.reduce((sum, item) => sum + item, 0); return gears && Math.max(...gears) < .95 * all },
    steep() { return this.hill.miles < this.page.limits.half ? "steepest around" : "steepest half mile" },
  },
  methods: { duration, feet, from, gearOf, gearShare, key, known, number, onDay, short, slowing, tripName, withTow,
    shown(list) { return this.all.includes(list.tow) ? list.hills : list.hills.slice(0, 10) },
    turn(up) { this.up = up; this.chosen = null },
    choose(hill) { this.chosen = key(hill); this.$refs.hill?.scrollIntoView?.({ block: "start" }) },
    none({ tow }) {
      const { limits, seen } = this.page
      return tow && seen.towMiles < 1 ? "No miles with tow/haul on yet." : `No ${this.word} of ${limits.feet} feet or more${tow ? ` in ${number(seen.towMiles)} miles with tow/haul on` : " yet"}.`
    } },
  template: `
    <div class="gx-facts gx-trips gx-long gx-hills">
      <section v-if="!page.hills.length" class="gx-card"><h3>No hill yet</h3><small>A climb or a descent of {{ page.limits.feet }} feet or more shows up here by itself.</small></section>
      <template v-else>
      <div class="gx-tabs gx-long__tabs" role="group" aria-label="Up or down"><button type="button" class="gx-btn gx-btn--tonal" :aria-pressed="up ? 'true' : 'false'" @click="turn(true)">Climbs</button><button type="button" class="gx-btn gx-btn--tonal" :aria-pressed="up ? 'false' : 'true'" @click="turn(false)">Descents</button></div>
      <section v-if="hill" ref="hill" class="gx-card"><header class="gx-facts__head"><h3>{{ up ? 'Climb' : 'Descent' }}{{ withTow(hill) ? ', ' + withTow(hill) : '' }}</h3><span>{{ tripName(hill).day }}{{ hill.time ? ', ' + tripName(hill).time : '' }}</span></header>
        <p class="gx-facts__hero"><strong>{{ feet(hill.feet) }}</strong> ft {{ up ? 'up' : 'down' }}</p>
        <div class="gx-long__stats"><p><strong>{{ number(hill.miles, 1) }} mi</strong><small>long</small></p><p><strong>{{ number(hill.average) }}%</strong><small>average</small></p><p><strong>{{ number(hill.steepest) }}%</strong><small>{{ steep }}</small></p>
          <p><strong>{{ number(hill.mph) }} mph</strong><small>{{ known(hill.speeds[0]) ? hill.speeds.map(speed => number(speed)).join(' to ') : 'average' }}</small></p><p><strong>{{ gearOf(hill) }}</strong><small>gear, {{ gearShare(hill) }}</small></p><p><strong>{{ duration(hill.seconds) }}</strong><small>{{ hill.standing >= 30 ? short(hill.standing) + ' standing' : 'on it' }}</small></p>
          <p><strong>{{ number(hill.coolantF[1]) }} °F</strong><small>coolant {{ from(hill.coolantF) }}</small></p><p><strong>{{ number(hill.oilF[1]) }} °F</strong><small>oil {{ from(hill.oilF) }}</small></p><p><strong>{{ number(hill.transmissionF[1]) }} °F</strong><small>trans. {{ from(hill.transmissionF) }}</small></p></div>
        <HillLines :hill="hill" />
        <template v-if="changes"><h4>Time in each gear, while moving</h4><Gears :gears="hill.gears" /></template>
        <template v-if="!up"><h4>What held the speed</h4><div class="gx-long__list"><p v-for="item in slowing(hill)" :key="item[0]"><span>{{ item[0] }}</span><strong>{{ item[1] }}</strong><small>{{ item[2] }}</small></p></div></template>
        <template v-if="hill.again.length"><h4>{{ hill.times }} {{ word }}s of about the same size</h4><div class="gx-facts__table"><table><thead><tr><th></th><th>mph</th><th>gear</th><th>time</th><th>trans. °F</th></tr></thead>
          <tbody><tr v-for="drive in [{ ...hill, transmissionF: hill.transmissionF[1] }, ...hill.again]" :key="key(drive)"><th>{{ onDay(drive.day) }}<small v-if="withTow(drive)">{{ withTow(drive) }}</small></th><td>{{ number(drive.mph) }}</td><td>{{ gearOf(drive) }}</td><td>{{ short(drive.seconds) }}</td><td>{{ number(drive.transmissionF) }}</td></tr></tbody></table></div></template>
        <div class="gx-long__more"><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('drive', hill.id)">Report of this drive</button></div></section>
      <section v-for="list in lists" :key="list.name" class="gx-card gx-facts__table"><h3>{{ up ? 'Climbs' : 'Descents' }}, {{ list.name.toLowerCase() }}</h3>
        <small v-if="!list.hills.length">{{ none(list) }}</small>
        <template v-else><div v-if="list.hills.length > 1" class="gx-tabs gx-long__tabs" role="group" aria-label="In order of"><button v-for="way in ways" :key="way[0]" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="by === way[0] ? 'true' : 'false'" @click="by = way[0]">{{ way[1] }}</button></div>
        <table><thead><tr><th></th><th>ft</th><th>mi</th><th>steepest</th><th>mph</th><th>trans.<br>°F</th></tr></thead>
          <tbody><tr v-for="item in shown(list)" :key="key(item)" class="is-drive" @click="choose(item)"><th><button type="button" :aria-pressed="item === hill ? 'true' : 'false'" @click.stop="choose(item)"><component :is="item === hill ? 'strong' : 'span'">{{ onDay(item.day) }}</component><small v-if="item.times > 1">{{ item.times }}×</small></button></th>
            <td><component :is="by === 'feet' ? 'strong' : 'span'">{{ feet(item.feet) }}</component></td><td><component :is="by === 'miles' ? 'strong' : 'span'">{{ number(item.miles, 1) }}</component></td><td><component :is="by === 'steepest' ? 'strong' : 'span'">{{ number(item.steepest) }}%</component></td><td>{{ number(item.mph) }}</td><td>{{ number(item.transmissionF[1]) }}</td></tr></tbody></table>
        <button v-if="list.hills.length > shown(list).length" type="button" class="gx-btn gx-btn--tonal" @click="all = [...all, list.tow]">Show {{ list.hills.length }}</button>
        <small>Tap one to see it above. mph: the average while moving.{{ shown(list).some(item => item.times > 1) ? ' With ×: so many of about the same size, here the newest.' : '' }}</small></template></section>
      <section class="gx-card"><h3>How sure this is</h3><small>A hill counts when both the slope the comma feels and GPS make it {{ page.limits.feet }} feet or more. Without GPS near both ends it isn't listed. Checked on 81 rises and drops from 50 feet on, against the GPS of other drives on the same road: nine out of ten were within 22 feet, and within 1% on the steepest half mile. The worst was 75 feet off. {{ number(page.seen.miles) }} of {{ number(page.miles) }} miles could be looked at. Hills of about the same size and shape share one line. They can be on different roads. The truck doesn't say whether a trailer is on, only tow/haul.</small></section>
      </template>
    </div>`,
}

export const HillsPage = page({ name: "hills", title: "Hills", view: HillsView, check: validHills })
