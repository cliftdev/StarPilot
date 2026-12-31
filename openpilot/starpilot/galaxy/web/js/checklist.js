import { displayLocale } from "./localization.js"
import { GxState } from "./state.js"
import { NameField } from "./trailer-pick.js"
import { fits, known, page, pageFeed } from "./truck-pages.js"
import { TruckFeed } from "./truck.js"

// The trailer checklist: tapped through at the trailer, with gloves, and often where the phone just has no connection. So a tap counts here at once, is
// kept on the phone, and is sent again until the comma has it. Quiet: nothing asks for this page, and nothing anywhere says that a step wasn't tapped.
const CHECKLIST = { trailer: "number?", trailers: [{ id: "number", name: "text" }], steps: [{ id: "number", name: "text", trailer: "number?" }],
  ticks: [{ step: "number", done: "flag", time: "number" }], fresh: { maybe: { until: "number", time: "number" } } }
export const validChecklist = data => data?.schemaVersion === 1 && ["ready", "reading", "other-vehicle"].includes(data.state) && fits(data, { checklist: CHECKLIST })
export const KEPT_HOURS = 12, NAME_LENGTH = 40
const AGAIN = 3000, TRUCK_AGAIN = 5000, TRUCK_OFF_AGAIN = 30000, BOUNCE = 600

// ---- Which ticks count. Of one step the newest tap does, whichever phone it came from. All of them go when the list was started over,
// and when nobody has tapped anything for twelve hours. Then the next tap begins a new list, and older ones stay away.
export function counting({ ticks, fresh }, waiting, list, now) {
  const mine = waiting.filter(item => item.list === list), newest = {}
  for (const tick of [...ticks, ...mine.filter(item => known(item.step))]) if (!(newest[tick.step]?.time > tick.time)) newest[tick.step] = tick
  const over = [fresh, ...mine.map(item => item.fresh)].filter(known).sort((a, b) => b.time - a.time)[0] ?? null
  const taps = Object.values(newest).filter(tick => !over || tick.time > over.until).sort((a, b) => b.time - a.time)
  let last = now
  const gap = taps.findIndex(tick => { const long = last - tick.time > KEPT_HOURS * 3600; last = tick.time; return long })
  return { taps: gap < 0 ? taps : taps.slice(0, gap), until: over?.until ?? 0, latest: Math.max(0, over?.time ?? 0, ...Object.values(newest).map(tick => tick.time)) }
}

// Whether what the comma sent already has this tap, or a later one, or is about another list.
export const shows = ({ trailer, steps, ticks, fresh }, item) => (trailer ?? 0) !== item.list || (item.fresh ? fresh?.time >= item.time :
  ticks.some(tick => tick.step === item.step && tick.time >= item.time) || !steps.some(step => step.id === item.step))

// ---- Taps the comma doesn't have yet. They are numbers and times, no names. They also survive a page that is closed or loaded again.
const KEY = "truck-checklist-waiting", LIST = value => Number.isInteger(value) && value >= 0, TIME = value => Number.isFinite(value) && value >= 0
const sound = item => LIST(item?.list) && TIME(item.time) && (known(item.step) ? LIST(item.step) && typeof item.done === "boolean" : TIME(item.fresh?.until) && item.fresh.time === item.time)
export class Waiting {
  constructor(storage = globalThis.localStorage) {
    this.storage = storage
    this.items = []
    try { this.items = JSON.parse(storage?.getItem(KEY) ?? "[]").filter(sound).slice(-200) } catch {}
  }
  keep() { try { this.items.length ? this.storage.setItem(KEY, JSON.stringify(this.items)) : this.storage.removeItem(KEY) } catch {} }
  add(item) { this.items = [...this.items.filter(one => one.list !== item.list || one.step !== item.step), item]; this.keep() }
  // Only what was sent goes. A tap made in the meantime stays.
  sent(items) { this.items = this.items.filter(one => !items.includes(one)); this.keep() }
}

export const clock = (time, now) => {
  const [at, today] = [time, now].map(seconds => new Date(seconds * 1000)), hour = new Intl.DateTimeFormat(displayLocale(), { hour: "numeric", minute: "2-digit" }).format(at)
  return at.toDateString() === today.toDateString() ? hour : `${new Intl.DateTimeFormat(displayLocale(), { weekday: "short" }).format(at)} ${hour}`
}
const psi = tires => Math.min(...tires) === Math.max(...tires) ? `${tires[0]}` : `${Math.min(...tires)} to ${Math.max(...tires)}`

export const ChecklistView = {
  name: "ChecklistView",
  components: { GxState, NameField },
  // waiting: taps that aren't in data yet, unsent: how many of them the comma doesn't have. lost: it didn't answer just now. parked: false only when the truck says so. truck: what it says itself.
  props: { data: { type: Object, required: true }, waiting: { type: Array, default: () => [] }, unsent: { type: Number, default: 0 }, now: { type: Number, required: true }, direct: { type: Boolean, default: false }, lost: { type: Boolean, default: false },
    parked: { type: Boolean, default: true }, truck: { type: Object, default: null }, note: { type: String, default: "" } },
  emits: ["tap", "change", "trailer"],
  // sent: what was changed last, a note is said there. editing: the list itself is being changed, with one step open. bounced: until when a second tap on the same step is the glove. before: what "Start over" took away.
  data: () => ({ editing: false, open: null, name: "", only: null, adding: false, busy: false, sent: null, removed: null, bounced: {}, before: null }),
  computed: {
    body() { return this.data.checklist },
    list() { return this.body.trailer ?? 0 },
    usable() { return this.direct && this.parked },
    steps() { return this.body.steps.filter(step => step.trailer === null || step.trailer === this.body.trailer) },
    counted() { return counting(this.body, this.waiting, this.list, this.now) },
    done() { return Object.fromEntries(this.counted.taps.filter(tick => tick.done).map(tick => [tick.step, tick.time])) },
    rows() { return this.steps.map(step => ({ ...step, time: this.done[step.id] ?? null })) },
    ticked() { return this.rows.filter(row => known(row.time)).length },
    all() { return this.rows.length > 0 && this.ticked === this.rows.length },
    last() { return Math.max(0, ...this.rows.map(row => row.time ?? 0)) },
    trailers() { return [{ id: null, name: "None" }, ...this.body.trailers] },
    kept() {
      const count = this.unsent, taps = count === 1 ? "One tap is" : `${count} taps are`
      if (this.lost) return count ? `No connection to the comma. ${taps} kept on this phone and sent later.` : "No connection to the comma. You can go on: taps are kept on this phone."
      return count && !this.parked ? `${taps} kept on this phone until the truck is in Park.` : ""
    },
  },
  methods: { known, clock, psi,
    called(trailer) { return this.body.trailers.find(item => item.id === trailer)?.name ?? "a removed trailer" },
    // Later than anything known of this list, also when the other phone's clock is ahead.
    moment() { return Math.max(Math.round(Date.now()) / 1000, Math.round(this.counted.latest * 1000 + 1) / 1000) },
    tap(row) {
      if (!this.usable || Date.now() < (this.bounced[row.id] ?? 0)) return
      this.bounced[row.id] = Date.now() + BOUNCE
      this.before = null
      this.$emit("tap", { list: this.list, step: row.id, done: !known(row.time), time: this.moment() })
    },
    over(until) {
      if (!this.usable || Date.now() < (this.bounced.over ?? 0)) return
      const time = this.moment(), undo = known(until)
      this.bounced.over = Date.now() + BOUNCE
      this.before = undo ? null : { list: this.list, until: this.counted.until }
      this.$emit("tap", { list: this.list, time, fresh: { until: undo ? until : this.counted.latest, time } })
    },
    // ---- The list itself. This needs the comma, and says so where the tap was.
    send(event, change, then = () => {}) {
      if (this.busy) return
      Object.assign(this, { busy: true, sent: event })
      this.$emit(event, change, done => { this.busy = false; if (done) then(done) })
    },
    edit(on) { Object.assign(this, { editing: on, sent: null, open: null, adding: false, removed: null }) },
    show(step) { const open = this.open === step.id ? null : step.id; Object.assign(this, { open, adding: false, removed: null, name: step.name, only: step.trailer }) },
    fine() { const length = [...this.name.trim()].length; return !this.busy && length > 0 && length <= NAME_LENGTH },
    save(step) { if (this.fine()) this.send("change", { action: "change", step: step.id, name: this.name.trim(), trailer: this.only }, () => { this.open = null }) },
    begin() { Object.assign(this, { adding: true, open: null, removed: null, name: "", only: null }) },
    add() { if (this.fine()) this.send("change", { action: "add", name: this.name.trim(), trailer: this.only }, () => { this.adding = false }) },
    move(step, by) {
      const order = this.body.steps.map(item => item.id), at = order.indexOf(step.id), to = at + by
      if (to < 0 || to >= order.length) return
      order.splice(to, 0, ...order.splice(at, 1))
      this.send("change", { action: "order", steps: order })
    },
    remove(step) { this.send("change", { action: "remove", step: step.id }, () => Object.assign(this, { open: null, removed: step.id })) },
    restore() { this.send("change", { action: "restore", step: this.removed }, () => { this.removed = null }) },
  },
  template: `<div class="gx-facts gx-trips gx-check">
    <section v-if="!editing" class="gx-card gx-check__list" :class="{ 'is-all': all }">
      <div v-if="body.trailers.length" class="gx-tabs" role="group" aria-label="Trailer behind the truck now"><template v-if="usable"><button v-for="item in trailers" :key="item.id ?? 0" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="body.trailer === item.id" :disabled="busy" @click="body.trailer === item.id || send('trailer', { action: 'now', trailer: item.id })">{{ item.name }}</button></template><strong v-else>{{ body.trailer === null ? 'No trailer' : called(body.trailer) }}</strong></div>
      <small v-if="sent === 'trailer' && note.startsWith('Not saved')" role="status">{{ note }}</small>
      <header><i v-if="all" class="bi bi-check-lg" aria-hidden="true"></i><p><strong>{{ all ? 'All done' : ticked }}</strong>{{ all ? '' : ' of ' + rows.length }}</p><small v-if="last">last tap {{ clock(last, now) }}</small></header>
      <div v-if="rows.length" class="gx-check__steps" :style="{ '--half': Math.ceil(rows.length / 2) }"><component :is="usable ? 'button' : 'div'" v-for="row in rows" :key="row.id" :type="usable ? 'button' : null" class="gx-check__step" :class="{ 'is-done': known(row.time) }" :aria-pressed="usable ? known(row.time) : null" @click="tap(row)">
        <i class="bi" :class="known(row.time) ? 'bi-check-lg' : ''" aria-hidden="true"></i><span>{{ row.name }}</span></component></div>
      <small v-if="!direct">The checklist can only be used with a direct connection to the comma, like on the same Wi-Fi.</small>
      <small v-else-if="!parked">The checklist can be used when the truck is in Park.</small>
      <small v-else>Ticks go away 12 hours after the last tap.</small>
      <div v-if="usable" class="gx-check__buttons"><button v-if="before && before.list === list" type="button" class="gx-btn gx-btn--tonal" @click="over(before.until)">Undo</button><button v-else-if="ticked" type="button" class="gx-btn gx-btn--tonal" @click="over()">Start over</button><button type="button" class="gx-btn gx-btn--tonal" @click="edit(true)">Change the list</button></div>
      <small v-if="direct && kept" role="status">{{ kept }}</small></section>
    <section v-if="!editing && truck" class="gx-card"><h3>From the truck</h3><p class="gx-check__truck"><span v-if="truck.tiresPsi">Truck's tires <strong>{{ psi(truck.tiresPsi) }}</strong> psi</span><span v-if="known(truck.towHaul)">Tow/haul <strong>{{ truck.towHaul ? 'on' : 'off' }}</strong></span></p>
      <small>The tires can still show the last drive. The truck doesn't say anything about the trailer.</small></section>
    <section v-if="editing" class="gx-card gx-check__edit"><article v-for="(step, index) in body.steps" :key="step.id"><button type="button" :aria-expanded="open === step.id" @click="show(step)"><span>{{ step.name }}</span><small v-if="known(step.trailer)">only with {{ called(step.trailer) }}</small><i class="bi bi-pencil" aria-hidden="true"></i></button>
        <form v-if="open === step.id" @submit.prevent="save(step)"><input v-model="name" class="gx-field" type="text" autocomplete="off" :maxlength="80" aria-label="Step">
          <div v-if="body.trailers.length" class="gx-tabs" role="group" aria-label="For which trailer"><button v-for="item in trailers" :key="item.id ?? 0" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="only === item.id" @click="only = item.id">{{ item.id === null ? 'All trailers' : 'Only ' + item.name }}</button></div>
          <div class="gx-check__buttons"><button type="submit" class="gx-btn" :disabled="!fine() || name.trim() === step.name && only === step.trailer">Save</button><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy || index === 0" @click="move(step, -1)"><i class="bi bi-arrow-up" aria-hidden="true"></i> Up</button><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy || index === body.steps.length - 1" @click="move(step, 1)"><i class="bi bi-arrow-down" aria-hidden="true"></i> Down</button><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="remove(step)">Remove</button></div></form></article>
      <form v-if="adding" @submit.prevent="add"><input v-model="name" class="gx-field" type="text" autocomplete="off" :maxlength="80" aria-label="New step" placeholder="Tow mirrors out">
        <div v-if="body.trailers.length" class="gx-tabs" role="group" aria-label="For which trailer"><button v-for="item in trailers" :key="item.id ?? 0" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="only === item.id" @click="only = item.id">{{ item.id === null ? 'All trailers' : 'Only ' + item.name }}</button></div>
        <div class="gx-check__buttons"><button type="submit" class="gx-btn" :disabled="!fine()">Add</button><button type="button" class="gx-btn gx-btn--tonal" @click="adding = false">Cancel</button></div></form>
      <p v-if="removed" role="status">Removed. <button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="restore">Bring it back</button></p>
      <small v-if="sent && note" role="status">{{ note }}</small>
      <div class="gx-check__buttons"><button type="button" class="gx-btn" @click="edit(false)">Done</button><button v-if="!adding" type="button" class="gx-btn gx-btn--tonal" @click="begin">+ New step</button></div></section></div>`,
}

// The other pages ask every five minutes. Here a second phone can be tapping at the same time.
const CheckFeed = class extends pageFeed("checklist", validChecklist) { static interval = 10000 }
const base = page({ name: "checklist", title: "Checklist", view: ChecklistView, check: validChecklist })
export const ChecklistPage = {
  ...base,
  name: "ChecklistPage",
  components: { GxState, ChecklistView },
  props: { ...base.props, direct: { type: Boolean, default: false } },
  // waiting: not sent yet. settled: the comma has them, but the list on the page was asked for before that.
  data() { return { ...base.data(), waiting: [], settled: [], now: Date.now() / 1000, lost: false, refused: false, told: null } },
  created() {
    base.created.call(this)
    this.taps = new Waiting()
    this.waiting = this.taps.items
    this.source = new CheckFeed({ unauthorized: this.unauthorized, publish: update => {
      this.feed = update.data || !this.feed.data ? update : { ...this.feed, error: update.error }
      this.now = Date.now() / 1000
      if (update.status === "ready") { this.lost = false; this.settled = this.settled.filter(item => !shows(update.data.checklist, item)); this.send() }
      else if (update.status === "unavailable") this.lost = true
    } })
    // Whether it is in Park, its tires and tow/haul: asked for until it has answered, and again after a while.
    this.live = new TruckFeed({ unauthorized: this.unauthorized, publish: update => this.hear(update) })
  },
  mounted() {
    if (this.mode !== "local") return
    this.visibility = () => {
      clearTimeout(this.next); clearTimeout(this.later)
      if (document.hidden) { this.source.stop(); this.live.stop() } else { this.source.start(); this.live.start(); this.send() }
    }
    document.addEventListener("visibilitychange", this.visibility)
    this.visibility()
  },
  beforeUnmount() { clearTimeout(this.next); clearTimeout(this.later); this.gone = true; base.beforeUnmount.call(this) },
  computed: {
    ...base.computed,
    moving() { return known(this.told?.gear) && this.told.gear !== "P" },
    parked() { return !this.refused && !this.moving },
  },
  methods: {
    ...base.methods,
    hear({ state, values }) {
      if (!this.live.active || !["current", "off", "other-vehicle"].includes(state)) return
      this.told = values
      this.refused = false
      this.live.stop()
      clearTimeout(this.next)
      this.send()
      if (state !== "other-vehicle") this.next = setTimeout(() => this.live.start(), state === "off" ? TRUCK_OFF_AGAIN : TRUCK_AGAIN)
    },
    tap(item) { this.taps.add(item); this.waiting = this.taps.items; this.now = Date.now() / 1000; this.send() },
    // Everything the comma doesn't have yet, one list after the other. Whatever happens on the way, a tap only goes from here when the comma has said that it is saved.
    async send(fetcher = (...args) => fetch(...args)) {
      if (this.sending || this.gone || !this.direct || this.moving || !this.taps.items.length) return
      this.sending = true
      clearTimeout(this.later)
      let more = false
      try {
        const list = this.taps.items[0].list, items = this.taps.items.filter(item => item.list === list)
        const answer = await fetcher("./api/truck/checklist", { method: "POST", credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(5000), headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ action: "tick", list, ticks: items.filter(item => known(item.step)).map(({ step, done, time }) => ({ step, done, time })), fresh: items.find(item => item.fresh)?.fresh ?? null }) })
        if (answer.status === 401) { this.unauthorized(); return }
        if (answer.ok || answer.status === 400) {  // 400: it will never take these
          this.lost = this.refused = false
          if (answer.ok) this.settled = [...this.settled, ...items]
          this.taps.sent(items)
          this.waiting = this.taps.items
          more = this.waiting.length > 0
          if (!more) this.source.load()
        } else if (answer.status === 409) this.refused = true  // out of Park
        else this.lost = true
      } catch {
        this.lost = true
      } finally {
        this.sending = false
        if (more) this.send()
        else if (this.waiting.length && !this.gone && !document.hidden) this.later = setTimeout(() => this.send(), AGAIN)
      }
    },
    async change(change, done, fetcher = (...args) => fetch(...args)) {
      const body = await this.post("./api/truck/checklist", change, fetcher)
      if (body) this.saved = ""
      await this.source.load()
      done(body)
    },
    async trailer(change, done, fetcher = (...args) => fetch(...args)) {
      const body = await this.post("./api/truck/trailers", change, fetcher)
      if (body) this.saved = ""
      await this.source.load()
      done(body)
    },
  },
  template: `
    <div class="gx-view">
      <header class="gx-settings__header gx-page-header"><div><h2>Checklist</h2></div></header>
      <GxState v-if="mode !== 'local'">This page is available on your device.</GxState>
      <GxState v-else-if="!feed.data" :loading="feed.status === 'loading'">{{ feed.error || 'Loading…' }}</GxState>
      <GxState v-else-if="feed.data.state === 'other-vehicle'" title="Not available for this vehicle">This page reads the Ram 2500 HD with the Cummins engine.</GxState>
      <ChecklistView v-else :data="feed.data" :waiting="[...settled, ...waiting]" :unsent="waiting.length" :now="now" :direct="direct" :lost="lost" :parked="parked" :truck="told" :note="saved" @tap="tap" @change="change" @trailer="trailer" />
    </div>`,
}
