import { GxState } from "./state.js"
import { NameField } from "./trailer-pick.js"
import { tripName } from "./trips.js"
import { known, number, onDay, page, valid } from "./truck-pages.js"

// Usual routes: the ways driven again and again, how long they took and what they burned. Only for looking, and only on the comma: it answers nobody else.
// The comma knows a way by its length and its turns. No place is in these numbers, and nothing here says one.
const maybe = shape => ({ maybe: shape })
const TRIP = { id: "text", day: "day", time: "time?", part: "text?", seconds: "number", miles: "number", mpg: "number?", tow: "flag", cleaning: "flag", stops: "number" }
const SIDE = { count: "number", seconds: "number?", secondsTrips: "number", secondsBest: "text?", secondsWorst: "text?", mpg: "number?", mpgTrips: "number", mpgBest: "text?", mpgWorst: "text?",
  parts: [{ part: "text", count: "number", seconds: "number?", mpg: "number?" }] }
const ROUTE = { id: "text", name: "text?", miles: "number", toward: "text?", days: "text?", part: "text?", always: "flag", count: "number", plain: SIDE, tow: maybe(SIDE), trips: [TRIP] }
export const validRoutes = valid("routes", { needed: "number", least: "number", drives: "number", without: "number", on: "number", twice: "number", once: "number", cards: [[ROUTE]] },
  ({ routes }) => routes.cards.every(card => [1, 2].includes(card.length) && card.every(route => route.trips.length > 0)))

// ---- Words
export const minutes = seconds => !known(seconds) ? "—" : seconds < 5970 ? number(seconds / 60, 1) : `${Math.floor(Math.round(seconds / 60) / 60)}:${String(Math.round(seconds / 60) % 60).padStart(2, "0")}`
export const unit = seconds => known(seconds) && seconds >= 5970 ? "h" : "min"
const DAYS = { weekdays: "weekday", weekends: "weekend" }
export function when({ days, part, always }) {
  const text = days && part ? `${DAYS[days]} ${part}` : days ?? part
  return text ? always ? text : `mostly ${text}` : "at any time"
}
export const distance = ({ miles, toward }) => `${number(miles, miles < 9.95 && miles % 1 ? 1 : 0)} mi ${toward ?? "round trip"}`
export const title = route => route.name ?? distance(route)
export const counted = (count, what = "trip") => `${number(count)} ${what}${count === 1 ? "" : "s"}`
// What is known of a route besides its name
export const about = route => [counted(route.count), route.name ? distance(route) : "", when(route)].filter(Boolean).join(", ")

// Every trip as a dot, from the lowest to the highest. The usual one is a line.
const LEFT = 8, RIGHT = 192
export const Spread = {
  props: { trips: { type: Array, required: true }, usual: { type: Number, required: true }, best: { type: String, default: null }, chosen: { type: String, default: null }, of: { type: Function, required: true }, label: { type: String, required: true } },
  emits: ["choose"],
  computed: {
    dots() {
      const values = this.trips.map(trip => this.of(trip)), low = Math.min(...values), high = Math.max(...values), x = value => high > low ? LEFT + (value - low) / (high - low) * (RIGHT - LEFT) : (LEFT + RIGHT) / 2
      return { usual: x(Math.min(high, Math.max(low, this.usual))), all: this.trips.map((trip, index) => ({ id: trip.id, x: x(values[index]), kind: trip.id === this.chosen ? "is-top" : trip.id === this.best ? "is-usual" : "is-high" }))
        .sort((a, b) => ["is-high", "is-usual", "is-top"].indexOf(a.kind) - ["is-high", "is-usual", "is-top"].indexOf(b.kind)) }
    },
  },
  methods: {
    // The dot next to the finger: they are smaller than it.
    tap(event) {
      const box = event.currentTarget.getBoundingClientRect(), at = (event.clientX - box.left) * 200 / box.width
      this.$emit("choose", this.dots.all.reduce((best, dot) => Math.abs(dot.x - at) < Math.abs(best.x - at) ? dot : best).id)
    },
  },
  template: `<svg class="gx-routes__spread" viewBox="0 0 200 44" role="img" :aria-label="label" @click="tap"><line x1="8" x2="192" y1="22" y2="22" class="is-grid" /><line :x1="dots.usual" :x2="dots.usual" y1="8" y2="36" class="is-middle" />
    <circle v-for="dot in dots.all" :key="dot.id" :cx="dot.x" cy="22" :r="dot.kind === 'is-top' ? 7 : 6" :class="dot.kind" /></svg>`,
}

export const RouteCard = {
  name: "RouteCard",
  components: { NameField, Spread },
  props: { route: { type: Object, required: true }, needed: { type: Number, required: true }, direct: { type: Boolean, default: false }, parked: { type: Boolean, default: false }, note: { type: String, default: "" }, naming: { type: Boolean, default: false }, back: { type: Boolean, default: false }, busy: { type: Boolean, default: false } },
  emits: ["drive", "naming", "name"],
  data: () => ({ chosen: null, all: false }),
  computed: {
    plain() { return this.route.trips.filter(trip => !trip.tow) },
    last() { return this.route.trips[0] },
    trip() { return this.route.trips.find(trip => trip.id === this.chosen) ?? this.last },
    // Time and MPG side by side, each with its best and its worst trip.
    values() {
      const { plain } = this.route, find = id => this.route.trips.find(trip => trip.id === id)
      return [["seconds", minutes, unit(plain.seconds), "usual time", "fastest", "slowest"], ["mpg", value => number(value, 1), "mpg", "usual", "best", "worst"]].map(([key, text, name, usual, best, worst]) => ({
        key, text, unit: name, usual, value: plain[key], trips: this.plain.filter(trip => known(trip[key])), ends: known(plain[key]) ? [[best, find(plain[key + "Best"])], [worst, find(plain[key + "Worst"])]].filter(end => end[1]) : [] }))
    },
    notes() {
      const { plain, tow } = this.route, worst = this.route.trips.find(trip => trip.id === plain.mpgWorst), out = []
      if (worst?.cleaning) out.push(`On ${onDay(worst.day)} the exhaust filter cleaned itself. That takes more fuel.`)
      if (plain.count && plain.count < this.needed) out.push(`${counted(plain.count)} without tow/haul. Numbers need ${this.needed}.`)
      if (tow) out.push(tow.count < this.needed ? `${counted(tow.count, "more trip").replace("1 more", "One more")} with tow/haul ${tow.count === 1 ? "isn't" : "aren't"} in these numbers.` :
        `With tow/haul usually ${minutes(tow.seconds)} ${unit(tow.seconds)}${known(tow.mpg) ? ` and ${number(tow.mpg, 1)} mpg` : ""}, ${counted(tow.count)}. They aren't in the numbers above.`)
      return out
    },
  },
  methods: { about, counted, known, minutes, number, onDay, title, tripName, unit,
    told: trip => `${minutes(trip.seconds)} ${unit(trip.seconds)}${known(trip.mpg) ? `, ${number(trip.mpg, 1)} mpg` : ""}`,
    extras: trip => [trip.tow ? "tow/haul" : "", trip.cleaning ? "filter cleaning" : "", trip.stops ? "with a short stop" : ""].filter(Boolean).join(", ") },
  template: `<div class="gx-routes__way"><header class="gx-facts__head"><h3>{{ title(route) }}</h3><button v-if="direct && !naming" type="button" class="gx-btn gx-btn--tonal" @click="$emit('naming', true)">{{ route.name ? 'Rename' : 'Name it' }}</button></header>
    <small>{{ back ? 'The way back, ' : '' }}{{ about(route) }}</small>
    <div v-if="naming" class="gx-routes__name"><template v-if="parked"><NameField :start="route.name ?? ''" label="Name of this route" @save="name => $emit('name', name)" @cancel="$emit('naming', false)" />
      <button v-if="route.name" type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="$emit('name', null)">Remove the name</button></template>
      <template v-else><small>You can type in a name when the truck is in park.</small><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('naming', false)">Cancel</button></template></div>
    <small v-if="note" role="status">{{ note }}</small>
    <div v-if="route.plain.count" class="gx-facts__pair"><div v-for="item in values" :key="item.key"><p><strong>{{ item.text(item.value) }}</strong> {{ item.unit }}<small>{{ item.usual }}</small></p>
      <template v-if="known(item.value)"><Spread :trips="item.trips" :usual="item.value" :of="trip => trip[item.key]" :best="item.ends[0]?.[1].id" :chosen="chosen" :label="item.usual + ' ' + item.text(item.value) + ' ' + item.unit + ', from ' + item.trips.length + ' trips'" @choose="id => chosen = id" />
        <button v-for="end in item.ends" :key="end[0]" type="button" class="gx-routes__end" @click="$emit('drive', end[1].id)"><span>{{ end[0] }}<small>{{ onDay(end[1].day) }}</small></span><b>{{ item.text(end[1][item.key]) }}</b></button></template>
      <small v-else>{{ item.key === 'mpg' ? 'too few trips that know their fuel' : 'too few trips' }}</small></div></div>
    <p class="gx-facts__line"><strong>{{ trip === last ? 'Last, ' : '' }}{{ onDay(trip.day) }}</strong>{{ told(trip) }}{{ extras(trip) ? ', ' + extras(trip) : '' }}</p>
    <div v-if="route.plain.parts.length" class="gx-facts__table"><table><thead><tr><th>By time of day</th><th>trips</th><th>min</th><th>mpg</th></tr></thead><tbody><tr v-for="item in route.plain.parts" :key="item.part"><th>{{ item.part }}</th><td>{{ item.count }}</td><td>{{ minutes(item.seconds) }}</td><td>{{ number(item.mpg, 1) }}</td></tr></tbody></table></div>
    <small v-for="text in notes" :key="text">{{ text }}</small>
    <div class="gx-facts__drives"><button v-for="item in all ? route.trips : []" :key="item.id" type="button" @click="$emit('drive', item.id)"><span><strong>{{ tripName(item).day }}</strong><small>{{ [tripName(item).time, extras(item)].filter(Boolean).join(', ') }}</small></span><span>{{ known(item.mpg) ? number(item.mpg, 1) + ' mpg' : '' }}</span><strong>{{ minutes(item.seconds) }}<em>{{ unit(item.seconds) }}</em></strong></button>
      <button type="button" class="gx-btn gx-btn--tonal is-more" :aria-expanded="all" @click="all = !all">{{ all ? 'Close the list' : route.count > route.trips.length ? 'The newest ' + route.trips.length + ' of ' + counted(route.count) : 'All ' + counted(route.count) }}</button></div></div>`,
}

export const RoutesView = {
  name: "RoutesView",
  components: { RouteCard },
  props: { data: { type: Object, required: true }, parked: { type: Boolean, default: false }, direct: { type: Boolean, default: false }, note: { type: String, default: "" } },
  emits: ["drive", "editing", "name"],
  // naming: the route whose name is typed in. told: the one the last answer is about. calm: until when a tap is still the second one on a form that has just closed.
  data: () => ({ naming: null, told: null, busy: false, calm: 0 }),
  computed: {
    page() { return this.data.routes },
    routes() { return this.page.cards.flat() },
    others() {
      const { on, drives, least, twice, without, needed } = this.page
      return [`${number(on)} of ${counted(drives, "drive")} of ${number(least)} miles and more were on ${this.routes.length === 1 ? "it" : "them"}.`,
        twice ? `${twice === 1 ? "One more way was" : `${twice} more ways were`} driven twice and ${twice === 1 ? "shows" : "show"} up here with trip number ${needed}.` : "",
        without ? `${counted(without, "drive")} ${without === 1 ? "is" : "are"} left out: the beginning, a piece or the direction is missing in ${without === 1 ? "its recording" : "their recordings"}.` : ""].filter(Boolean).join(" ")
    },
  },
  beforeUnmount() { this.$emit("editing", false) },
  methods: { counted, number,
    edit(route, open) {
      if (this.busy || open && Date.now() < this.calm) return
      Object.assign(this, { naming: open ? route.id : null, told: null, calm: open ? 0 : Date.now() + 500 })
      this.$emit("editing", open)
    },
    send(route, name) {
      if (this.busy) return  // a second quick tap
      Object.assign(this, { busy: true, told: route.id })
      // Whatever came of it, only the page knows whether the comma got it.
      this.$emit("name", { route: route.id, name, before: route.name }, () => { this.busy = false; if ((this.routes.find(item => item.id === route.id)?.name ?? null) === name) this.edit(route, false) })
    },
  },
  template: `
    <div class="gx-facts gx-trips gx-trailers gx-routes">
      <section v-if="!routes.length" class="gx-card"><h3>No usual route yet</h3><small>A way of {{ number(page.least) }} miles or more shows up here by itself with trip number {{ page.needed }}.<template v-if="page.drives"> So far {{ counted(page.drives, 'drive') }}{{ page.twice ? ', ' + (page.twice === 1 ? 'one way' : page.twice + ' ways') + ' driven twice' : '' }}.</template></small></section>
      <section v-for="card in page.cards" :key="card[0].id" class="gx-card"><RouteCard v-for="(route, index) in card" :key="route.id" :route="route" :back="index > 0" :needed="page.needed" :direct="direct" :parked="parked" :busy="busy" :naming="naming === route.id" :note="told === route.id ? note : ''" @drive="id => $emit('drive', id)" @naming="open => edit(route, open)" @name="name => send(route, name)" /></section>
      <section class="gx-card"><small v-if="routes.length">{{ others }}</small>
        <small>Time is out of Park, without warming up. MPG is that of the whole drive. Usual is the trip in the middle. Every number needs {{ page.needed }} trips.</small>
        <small>The comma knows a way by its length and its turns. It keeps no place, and this page opens only with a direct connection to it.</small></section>
    </div>`,
}

const base = page({ name: "routes", title: "Usual routes", view: RoutesView, check: validRoutes, props: { direct: { type: Boolean, default: false } }, bind: page => ({ parked: page.parked, note: page.saved, direct: page.direct }) })
// Everywhere else the comma says no. That is no fault, so it is asked once and the page says it in one line.
export const elsewhere = async response => response.status === 403 && (await response.clone().json().catch(() => null))?.code === "local_only"
export const RoutesPage = {
  ...base,
  name: "RoutesPage",
  components: { GxState, RoutesView },
  data() { return { ...base.data.call(this), away: false } },
  created() {
    base.created.call(this)
    const ask = this.source.fetcher
    this.source.fetcher = async (...args) => {
      const response = await ask(...args)
      this.away = await elsewhere(response)
      if (this.away) this.source.stop()
      return response
    }
  },
  methods: {
    ...base.methods,
    async name(change, done, fetcher = (...args) => fetch(...args)) {
      if (await this.post("./api/truck/routes", change, fetcher)) this.saved = ""
      await this.source.load()
      done()
    },
  },
  template: `<div v-if="away" class="gx-view"><header class="gx-settings__header gx-page-header"><div><h2>Usual routes</h2></div></header><p class="gx-routes__away">Usual routes only open with a direct connection to the comma, like on the same Wi-Fi.</p></div>
    <template v-else>${base.template.replace("<PageView ", "<RoutesView @name=\"name\" ")}</template>`,
}
