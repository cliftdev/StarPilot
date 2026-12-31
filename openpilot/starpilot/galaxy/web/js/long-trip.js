import { duration, scale, tripName } from "./trips.js"
import { days, fits, known, money, number, onDay, page } from "./truck-pages.js"

// Long trips: several drives as one, found by the comma without a tap. Only for looking.
// Everything is placed by miles from the start. The comma knows no places, so none are named.
const maybe = shape => ({ maybe: shape })
const amounts = { gallons: "number?", mpg: "number?", cost: "number?" }
const ROW = { id: "text", first: "day", last: "day", miles: "number", legs: "number", towMiles: "number?", ...amounts }
const hot = maybe({ value: "number", mile: "number?", from: "number", to: "number" })
const STOP = { mile: "number", seconds: "number?", time: "time?", filled: "number?", running: "flag" }
const DETAIL = { ...ROW, start: "time?", end: "time?", missingMiles: "number", movingSeconds: "number", standingSeconds: "number?", idleSeconds: "number?", filled: "number",
  tow: maybe({ miles: "number", mpg: "number?", without: "number?" }), hottest: { coolant: hot, oil: hot, transmission: hot },
  road: { lowFeet: "number?", highFeet: "number?", up: maybe(["number"]), down: maybe(["number"]), climb: maybe(["number"]), descent: maybe(["number"]) },
  driver: maybe({ miles: "number", steering: "number", openpilot: "number", cruise: "number" }), marks: [{ drive: "text", mile: "number?", time: "time?" }],
  rows: [{ day: "day", time: "time?", mile: "number", miles: "number", seconds: "number", idleSeconds: "number?", towMiles: "number", trailer: "text?", ...amounts,
    coolant: "number?", oil: "number?", transmission: "number?", stops: [STOP], stop: maybe(STOP) }],
  line: [["number?"]] }
const PAGE = maybe({ needed: { miles: "number", stretch: "number" }, trips: [ROW], days: [ROW], shown: maybe(DETAIL) })
export function validLongTrips(data) {
  const body = data?.longtrips, shown = body?.shown
  return data?.schemaVersion === 1 && fits(data, { state: "text", pending: "number", since: "day?", until: "day?", longtrips: PAGE }) && (data.since === null) === (body === null) &&
    (!shown || shown.rows.length > 0 && shown.line.every(point => point.length === 6 && known(point[0])) &&
      ["up", "down"].every(key => !shown.road[key] || shown.road[key].length === 2) && ["climb", "descent"].every(key => !shown.road[key] || shown.road[key].length === 3))
}

// ---- Words
const clock = (day, time) => time ? tripName({ day, time }).time : ""
export const spell = seconds => !known(seconds) ? "" : seconds < 5400 ? `${Math.max(1, Math.round(seconds / 60))} min` : duration(seconds)
export const heat = item => !item ? "" : known(item.mile) ? `at mile ${number(item.mile)}` : `mile ${number(item.from)} to ${number(item.to)}`
export const slope = item => item ? `${number(Math.abs(item.at(-2)))}%` : "—"
export const hundreds = feet => number(Math.round(feet / 100) * 100)
export const when = trip => days(trip.first, trip.last)
// Stops in the order of the road, numbered as on the chart: those between two legs and those with the engine on.
export function stops(trip) {
  let count = 0
  return trip.rows.map(row => ({ ...row, stops: row.stops.map(stop => ({ ...stop, number: ++count })), stop: row.stop && { ...row.stop, number: ++count } }))
}

// ---- One value along the whole trip
export const LINES = [
  { id: "height", name: "Height", unit: "ft", column: 1, step: 100, least: 500, area: true },
  { id: "speed", name: "Speed", unit: "mph", column: 2, step: 20, least: 40 },
  { id: "coolant", name: "Coolant", unit: "°F", column: 3, step: 20, least: 40 },
  { id: "transmission", name: "Transmission", unit: "°F", column: 4, step: 20, least: 40 },
]
const nice = most => [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500].find(step => most / step <= 6) ?? 1000
const BOTTOM = 170
export const RoadLine = {
  props: { trip: { type: Object, required: true }, line: { type: Object, required: true }, stops: { type: Array, required: true }, points: { type: Array, default: () => [] } },
  computed: {
    end() { return Math.max(this.trip.miles, this.trip.line.at(-1)?.[0] ?? 0, .1) },
    range() {
      const { column, step, least } = this.line, values = [...this.trip.line.map(point => point[column]), ...this.points.map(point => point.value)].filter(known)
      if (values.length < 2) return null
      const low = Math.min(...values), high = Math.max(...values), more = Math.max(0, least - (high - low)) / 2  // a flat road stays flat
      return scale([low - more, high + more], step)
    },
    path() {
      let gap = true
      return this.trip.line.map(point => { const y = point[this.line.column], start = gap; gap = !known(y); return gap ? "" : `${start ? "M" : "L"}${this.x(point[0]).toFixed(1)} ${this.y(y).toFixed(1)}` }).join("")
    },
    area() {
      const known_ = this.trip.line.filter(point => known(point[this.line.column]))
      return this.line.area && known_.length ? `${this.path.replace(/(?!^)M/g, "L")}L${this.x(known_.at(-1)[0]).toFixed(1)} ${BOTTOM}L${this.x(known_[0][0]).toFixed(1)} ${BOTTOM}Z` : ""
    },
    miles() { const step = nice(this.end); return Array.from({ length: Math.floor(this.end / step) + 1 }, (_, index) => index * step) },
    // Tow/haul is a bar along the bottom.
    towed() {
      const out = []
      this.trip.line.forEach((point, index) => { if (!point[5]) return
        const from = index ? this.trip.line[index - 1][0] : 0, last = out.at(-1)
        if (last && last.to >= from) last.to = point[0]; else out.push({ from, to: point[0] }) })
      return out
    },
    // Two stops next to each other: the second number would cover the first.
    pins() { let last = -99; return this.stops.map(stop => { const x = this.x(Math.min(stop.mile, this.end)), clear = x - last >= 17; if (clear) last = x; return { ...stop, x, clear } }) },
    // Each name by its dot, a climb's first on its left: clear of the other dots and names and the numbers of the stops, and off the line where that's possible.
    names() {
      const dots = this.points.map(point => ({ ...point, x: this.x(point.mile), y: this.y(point.value) })), taken = dots.map(dot => [dot.x - 6, dot.x + 6, dot.y - 6, dot.y + 6])
      const road = this.trip.line.filter(point => known(point[this.line.column])).map(point => [this.x(point[0]), this.y(point[this.line.column])])
      const meets = (box, other) => box[0] < other[1] && box[1] > other[0] && box[2] < other[3] && box[3] > other[2]
      const crossed = box => road.some(([x, y], index) => { const [before, height] = road[Math.max(0, index - 1)]; return meets(box, [Math.min(before, x), Math.max(before, x) + .1, Math.min(height, y), Math.max(height, y) + .1]) })
      return dots.map((dot, index) => {
        const width = dot.name.length * 7, sides = dot.left ? ["end", "start", "middle"] : ["start", "end", "middle"]
        const places = [-4, 14, 26, 38, 50, -20, -34, -48, 70, 90].flatMap(down => sides.map(side => [side, down])).filter(([side, down]) => side !== "middle" || down > 20 || down < -10)
        const free = places.map(([side, down]) => {
          const text = side === "end" ? dot.x - 9 : side === "start" ? dot.x + 9 : dot.x, from = side === "end" ? text - width : side === "start" ? text : text - width / 2
          return { ...dot, text, line: dot.y + down, side, box: [from, from + width, dot.y + down - 11, dot.y + down + 3] }
        }).filter(({ box }) => box[0] >= 40 && box[1] <= 354 && box[2] >= 18 && box[3] <= BOTTOM - 4 && !taken.some((other, at) => at !== index && meets(box, other)))
        const best = free.find(({ box }) => !crossed(box)) ?? free[0] ?? { ...dot, text: null }
        if (best.box) taken.push(best.box)
        return best
      })
    },
  },
  methods: { number, x(mile) { return 40 + mile / this.end * 308 }, y(value) { return 24 + (this.range.high - value) / (this.range.high - this.range.low) * (BOTTOM - 30) } },
  template: `<svg v-if="range" class="gx-facts__chart gx-long__chart" viewBox="0 0 356 190" role="img" :aria-label="line.name + ' along the trip, ' + number(range.low) + ' to ' + number(range.high) + ' ' + line.unit">
    <g v-for="tick in range.ticks" :key="tick"><line x1="40" x2="348" :y1="y(tick)" :y2="y(tick)" class="is-grid" /><text x="34" :y="y(tick) + 4" text-anchor="end">{{ number(tick) }}</text></g>
    <line v-for="pin in pins" :key="'line ' + pin.number" :x1="pin.x" :x2="pin.x" y1="16" y2="170" class="is-stop" />
    <path v-if="area" :d="area" class="is-area" /><path :d="path" class="is-line" />
    <rect v-for="part in towed" :key="part.from" :x="x(part.from)" :width="Math.max(1, x(part.to) - x(part.from))" y="167" height="4" rx="2" class="is-tow" />
    <g v-for="pin in pins" :key="pin.number"><template v-if="pin.clear"><circle :cx="pin.x" cy="9" r="8.5" class="is-pin" /><text :x="pin.x" y="13" text-anchor="middle" class="is-pin">{{ pin.number }}</text></template></g>
    <circle v-for="point in names" :key="'dot ' + point.name" :cx="point.x" :cy="point.y" r="4.5" class="is-top" />
    <template v-for="point in names" :key="point.name"><text v-if="point.text !== null" :x="point.text" :y="point.line" :text-anchor="point.side" class="is-top">{{ point.name }}</text></template>
    <text v-for="mile in miles" :key="'mile ' + mile" :x="x(mile)" y="186" text-anchor="middle">{{ mile }}</text></svg>`,
}

const near = (line, column, mile) => line.reduce((best, point) => known(point[column]) && (!best || Math.abs(point[0] - mile) < Math.abs(best[0] - mile)) ? point : best, null)?.[column]

export const LongTripView = {
  name: "LongTripView",
  components: { RoadLine },
  props: { data: { type: Object, required: true } },
  emits: ["go", "drive"],
  data: () => ({ chosen: "height" }),
  computed: {
    page() { return this.data.longtrips },
    trip() { return this.page.shown },
    rows() { return stops(this.trip) },
    pins() { return this.rows.flatMap(row => [...row.stops, ...(row.stop ? [row.stop] : [])]) },
    lines() { return LINES.filter(line => this.trip.line.filter(point => known(point[line.column])).length > 1) },
    line() { return this.lines.find(line => line.id === this.chosen) ?? this.lines[0] },
    points() {
      const { road, line, hottest } = this.trip, own = hottest[this.line.id]
      if (this.line.id === "height") return ["up", "down"].flatMap(key => road[key] && Math.abs(road[key][0]) >= 3 ? [{ name: `${slope([...road[key]])} ${key}`, mile: road[key][1] + .25, value: near(line, 1, road[key][1] + .25), left: key === "up" }] : [])
      return own && known(own.mile) ? [{ name: `${own.value}°`, mile: own.mile, value: own.value }] : []
    },
    isTrip() { return this.page.trips.some(item => item.id === this.trip.id) },
    heats() { return [["Coolant", this.trip.hottest.coolant], ["Engine oil", this.trip.hottest.oil], ["Transmission", this.trip.hottest.transmission]] },
    lists() { return [["Long trips", this.page.trips], [this.page.trips.length ? "Other long days" : "Longest days", this.page.days]].filter(item => item[1].length) },
  },
  methods: { known, number, money, onDay, duration, clock, spell, heat, slope, hundreds, when,
    mark(mark) { return [known(mark.mile) ? `mile ${number(mark.mile)}` : "", clock(this.trip.first, mark.time)].filter(Boolean).join(", ") } },
  template: `
    <div class="gx-facts gx-trips gx-long">
      <section v-if="!page.trips.length" class="gx-card"><h3>No long trip yet</h3><small>A trip or a day of {{ page.needed.miles }} miles or more shows up here by itself, with its stops, nights and the way back. Until then, your longest days.</small></section>
      <template v-if="trip">
      <section class="gx-card"><header class="gx-facts__head"><h3>{{ when(trip) }}</h3><span>{{ clock(trip.first, trip.start) }}{{ trip.end ? ' to ' + clock(trip.last, trip.end) : '' }}</span></header>
        <p class="gx-facts__hero"><strong>{{ number(trip.miles) }}</strong> mi</p>
        <div class="gx-long__stats"><p><strong>{{ duration(trip.movingSeconds) }}</strong><small>driving</small></p><p><strong>{{ known(trip.standingSeconds) ? duration(trip.standingSeconds) : '—' }}</strong><small>standing</small></p><p><strong>{{ number(trip.mpg, 1) }}</strong><small>mpg</small></p>
          <p><strong>{{ number(trip.gallons, 1) }}</strong><small>gallons</small></p><p><strong>{{ money(trip.cost) }}</strong><small>{{ known(trip.cost) ? 'fuel' : 'no price yet' }}</small></p><p><strong>{{ pins.length }}</strong><small>{{ pins.length === 1 ? 'stop' : 'stops' }}</small></p></div>
        <small v-if="trip.tow">{{ number(trip.tow.miles) }} mi with tow/haul at {{ number(trip.tow.mpg, 1) }} mpg{{ known(trip.tow.without) ? ', the rest at ' + number(trip.tow.without, 1) : '' }}.</small>
        <small v-if="trip.missingMiles >= 1">{{ number(trip.missingMiles) }} mi were driven without a recording.</small></section>
      <section v-if="line" class="gx-card"><div class="gx-tabs gx-long__tabs" role="group" aria-label="What the chart shows"><button v-for="item in lines" :key="item.id" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="item.id === line.id ? 'true' : 'false'" @click="chosen = item.id">{{ item.name }}</button></div>
        <RoadLine :trip="trip" :line="line" :stops="pins" :points="points" />
        <p class="gx-facts__key"><span>{{ line.unit }} by miles from the start</span><span v-if="trip.tow"><i class="is-on"></i>tow/haul</span></p></section>
      <section class="gx-card"><h3>The way</h3>
        <ol class="gx-long__way"><template v-for="(row, index) in rows" :key="index">
          <li class="is-leg"><p><strong>{{ number(row.miles, 1) }} mi</strong><span>{{ spell(row.seconds) }}</span><span v-if="known(row.mpg)">{{ number(row.mpg, 1) }} mpg</span><span v-if="known(row.cost)">{{ money(row.cost) }}</span></p>
            <small v-if="row.towMiles >= .1">{{ row.trailer ?? 'Tow/haul' }}{{ row.towMiles < row.miles - .5 ? ' for ' + number(row.towMiles, 1) + ' mi' : '' }}</small>
            <p v-for="stop in row.stops" :key="stop.number" class="is-inside"><b>{{ stop.number }}</b><span>{{ known(stop.seconds) ? spell(stop.seconds) + ' in Park' : 'Stop' }} at mile {{ number(stop.mile) }}{{ stop.filled ? ', filled up ' + number(stop.filled) + ' gal' : '' }}</span></p></li>
          <li v-if="row.stop" class="is-stop"><b>{{ row.stop.number }}</b><p><strong>{{ spell(row.stop.seconds) }}</strong><span>{{ row.stop.time ? 'from ' + clock(row.day, row.stop.time) : '' }}</span></p><small v-if="row.stop.filled">Filled up {{ number(row.stop.filled) }} gal</small></li>
        </template></ol></section>
      <section class="gx-card"><h3>Hottest</h3><div class="gx-long__list"><p v-for="item in heats" :key="item[0]"><span>{{ item[0] }}</span><strong>{{ item[1] ? item[1].value + ' °F' : '—' }}</strong><small>{{ heat(item[1]) }}</small></p></div></section>
      <section v-if="trip.road.up || trip.road.down || known(trip.road.highFeet)" class="gx-card"><h3>The road</h3><div class="gx-long__list">
        <p v-if="trip.road.up"><span>Steepest up</span><strong>{{ slope(trip.road.up) }}</strong><small>at mile {{ number(trip.road.up[1]) }}</small></p>
        <p v-if="trip.road.climb"><span>Longest climb</span><strong>{{ number(trip.road.climb[0], 1) }} mi</strong><small>{{ slope(trip.road.climb) }} from mile {{ number(trip.road.climb[2]) }}</small></p>
        <p v-if="trip.road.down"><span>Steepest down</span><strong>{{ slope(trip.road.down) }}</strong><small>at mile {{ number(trip.road.down[1]) }}</small></p>
        <p v-if="trip.road.descent"><span>Longest downhill</span><strong>{{ number(trip.road.descent[0], 1) }} mi</strong><small>{{ slope(trip.road.descent) }} from mile {{ number(trip.road.descent[2]) }}</small></p>
        <p v-if="known(trip.road.highFeet)"><span>Height</span><strong>{{ hundreds(trip.road.highFeet) }} ft</strong><small>lowest {{ hundreds(trip.road.lowFeet) }} ft</small></p></div><small v-if="trip.road.up || trip.road.down">Grades over half a mile, within about 1%.</small></section>
      <section v-if="trip.driver" class="gx-card"><h3>Who drove</h3><div class="gx-long__list"><p><span>openpilot steered</span><strong>{{ trip.driver.steering }}%</strong><small>of the miles</small></p>
        <p v-if="trip.driver.openpilot"><span>openpilot's pedals</span><strong>{{ trip.driver.openpilot }}%</strong><small></small></p><p v-if="trip.driver.cruise"><span>Truck's cruise</span><strong>{{ trip.driver.cruise }}%</strong><small></small></p></div></section>
      <section v-if="trip.marks.length" class="gx-card"><h3>{{ trip.marks.length === 1 ? 'Your mark' : 'Your marks' }}</h3><div class="gx-long__more"><button v-for="(item, index) in trip.marks" :key="index" type="button" class="gx-btn gx-btn--tonal" @click="$emit('drive', item.drive)">{{ mark(item) || 'Mark' }}</button></div></section>
      </template>
      <section v-for="list in lists" :key="list[0]" class="gx-card gx-facts__drives"><h3>{{ list[0] }}</h3><button v-for="item in list[1]" :key="item.id" type="button" :aria-current="item.id === trip?.id ? 'true' : null" @click="$emit('go', '/truck/longtrips/' + item.id)"><span><strong>{{ when(item) }}</strong><small>{{ item.legs }} {{ item.legs === 1 ? 'drive' : 'drives' }}{{ item.towMiles >= 1 ? ', tow/haul' : '' }}</small></span><span>{{ number(item.miles) }} mi<small>{{ known(item.mpg) ? number(item.mpg, 1) + ' mpg' : '' }}</small></span><strong>{{ known(item.cost) ? money(item.cost) : '' }}</strong></button></section>
    </div>`,
}

export const LongTripPage = page({ name: "longtrips", title: "Long trips", view: LongTripView, check: validLongTrips, props: { trip: { type: String, default: "" } },
  more: props => props.trip ? { trip: props.trip } : {} })
