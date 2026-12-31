import { displayLocale } from "./localization.js"
import { SnapshotFeed } from "./snapshot-feed.js"
import { GxState } from "./state.js"

// The truck's doors and locks while it's parked, and when the comma would have locked it. Only for looking: nothing here can lock.
const NAMES = { driver: "Driver door", passenger: "Passenger door", rearLeft: "Rear left door", rearRight: "Rear right door", tailgate: "Tailgate" }
const BY = { key: "with the key", handle: "at the door handle", app: "with the app", switch: "with the switch inside", remote: "from outside", itself: "by itself" }
const MOVES = ["open", "close", "lock", "unlock"], KINDS = [...MOVES, "remote", "switch", "alarm", "asleep", "awake", "quiet", "gap"]
export const SOON_MINUTES = 10  // back at the truck this soon after it would have locked: maybe never really gone

const finite = value => typeof value === "number" && Number.isFinite(value) && value >= 0
const either = (value, ...valid) => valid.includes(value)
const flag = value => typeof value === "boolean"
const doors = value => Array.isArray(value) && value.length <= 5 && value.every(name => Object.hasOwn(NAMES, name))
const word = value => typeof value === "string" && value.length <= 20
const note = item => Array.isArray(item) && item.length === 3 && finite(item[0]) && KINDS.includes(item[1]) && word(item[2])
const judged = item => finite(item?.at) && either(item.after, null, ...MOVES, "remote", "switch", "gap", "key") && word(item.by) && finite(item.minutes)
const now = value => flag(value?.locked) && doors(value.open) && finite(value.seconds) && finite(value.forSeconds) && flag(value.used) && flag(value.whole) &&
  (value.wouldLockIn === null || finite(value.wouldLockIn)) && flag(value.would)
const rest = value => value === null || finite(value?.at) && finite(value.seconds) && flag(value.locked) && doors(value.open)
const parking = value => typeof value?.id === "string" && value.id.length <= 80 && (value.start === null || finite(value.start) && value.start < 1e10) &&
  finite(value.seconds) && flag(value.whole) && flag(value.used) && rest(value.rest) && Array.isArray(value.notes) && value.notes.length <= 400 && value.notes.every(note) &&
  Array.isArray(value.would) && value.would.length <= 50 && value.would.every(judged) && finite(value.more) && either(value.end, null, "key") && flag(value.inside) && flag(value.leftUnlocked)
export const validParked = data => data?.schemaVersion === 1 && either(data.state, "watching", "on", "waiting", "other-vehicle", "unavailable") && (data.now === null || now(data.now)) &&
  finite(data.lockAfterSeconds) && Array.isArray(data.parkings) && data.parkings.length <= 60 && data.parkings.every(parking)

export class ParkedFeed extends SnapshotFeed {
  static interval = 2000
  static endpoint = "./api/truck/parked"
  static subject = "the parked truck"
  static unavailable = "The parked truck is unavailable."
  static invalid = "The parked truck is unavailable."
  static valid = validParked
}

export function span(seconds) {
  const minutes = Math.round(seconds / 60)
  if (seconds < 59.5) return `${Math.round(seconds)} s`
  if (minutes < 60) return `${minutes} min`
  const hours = Math.floor(minutes / 60)
  return hours < 48 ? `${hours} h${hours < 10 && minutes % 60 ? ` ${minutes % 60} min` : ""}` : `${Math.round(hours / 24)} days`
}
const format = (seconds, options) => new Intl.DateTimeFormat(displayLocale(), options).format(new Date(seconds * 1000))
const TIME = { hour: "numeric", minute: "2-digit" }, DATE = { weekday: "short", month: "short", day: "numeric" }
// Always with the day when it isn't the one on which it was parked. Without a time of day it counts from the key.
export const clock = (start, seconds) => start === null ? `${span(seconds)} after the key` : format(start + seconds, format(start, DATE) === format(start + seconds, DATE) ? TIME : { weekday: "short", ...TIME })
const at = (start, seconds) => start === null ? clock(start, seconds) : `at ${clock(start, seconds)}`
export const openDoors = open => !open.length ? "All doors closed" : `${open.map(name => NAMES[name]).join(", ")} open`

export function nowText(data) {
  const value = data.now
  if (!value) return null
  const rule = value.locked ? "" : value.open.length ? "It wouldn't lock with a door open." : value.would ? "By now it would have locked itself." :
    value.wouldLockIn !== null ? `It would lock itself in ${span(value.wouldLockIn)}.` : value.used ? "" : value.whole ? "Nobody got out yet, so it wouldn't lock." : "The comma started after the truck was parked. Nobody got out since, so it wouldn't lock."
  return { icon: value.locked ? "bi-lock" : "bi-unlock", lock: value.locked ? "Locked" : "Unlocked", doors: openDoors(value.open), since: `for ${span(value.forSeconds)}`, rule }
}

// What happened after the moment at which it would have locked. good: true, false, or null when nobody can tell.
export function verdict({ after, by, minutes }) {
  const later = span(minutes * 60)
  if (after === null) return { good: minutes < SOON_MINUTES ? null : true, text: `Nobody came back for ${later}.` }
  if (after === "gap") return { good: minutes < SOON_MINUTES ? null : true, text: `${later} later the comma stopped listening for a while.` }
  if (after === "key") return { good: null, text: `${later} later the truck was switched on without a door opening. Somebody was inside, or it was a remote start.` }
  if (after === "switch") return { good: null, text: `Somebody inside pressed the lock switch ${later} later.` }
  if (after === "lock") return { good: by === "switch" ? null : true, text: by === "itself" ? `The truck locked by itself ${later} later.` : `It was locked ${BY[by] ?? "from outside"} ${later} later.` }
  return minutes < SOON_MINUTES ? { good: false, text: `Too early? Somebody was at the truck ${later} later.` } : { good: true, text: `The next person came ${later} later.` }
}
const worst = would => would.map(item => ({ at: item.at, ...verdict(item) })).sort((a, b) => [false, null, true].indexOf(a.good) - [false, null, true].indexOf(b.good))

export function parkingRow(item) {
  const still = item.rest, would = worst(item.would), lines = []
  const title = !still ? item.end === null || !item.whole ? "Not clear" : !item.used ? "Nobody got out" : item.seconds < 900 ? "Short stop" : "In and out" :
    item.inside && !still.locked && !still.open.length ? "Unlocked, maybe with somebody inside" : still.open.length ? "A door was left open" : still.locked ? "Locked" : "Left unlocked"
  if (still) {
    const lock = still.locked ? item.notes.findLast(([time, kind]) => kind === "lock" && time <= still.at + .1 && time >= still.at - .1) : null
    lines.push(still.open.length ? `${openDoors(still.open)} for ${span(still.seconds)}` : lock ? `Locked ${BY[lock[2]] ?? ""} ${at(item.start, lock[0])}`.replace("  ", " ") :
      still.locked ? `Locked for ${span(still.seconds)}` : `Unlocked for ${span(still.seconds)}`)
  }
  if (item.end === null) lines.push(`The comma stopped watching some time after ${span(item.seconds)}. What came then isn't known.`)
  return { id: item.id, day: item.start === null ? "Date unknown" : format(item.start, { ...DATE, ...TIME }), span: span(item.seconds), title, forgotten: item.leftUnlocked, lines,
    would: would.length ? { ...would[0], at: `It would have locked itself ${at(item.start, would[0].at)}.`, others: would.length - 1 } : null,
    notes: item.notes.map(entry => noteText(item.start, entry)), more: item.more }
}

export function noteText(start, [time, kind, detail]) {
  const text = { open: `${NAMES[detail] ?? "A door"} opened`, close: `${NAMES[detail] ?? "A door"} closed`, lock: `Locked ${BY[detail] ?? ""}`.trim(), unlock: `Unlocked ${BY[detail] ?? ""}`.trim(),
    remote: `Key or door handle used (${detail})`, switch: `Lock switch pressed (${detail})`, alarm: `The alarm changed (${detail})`, asleep: "The truck went to sleep", awake: "The truck woke up",
    quiet: "The truck stopped telling about its doors", gap: "The comma wasn't listening for a while" }[kind]
  return { at: clock(start, time), text }
}

export function sums(parkings) {
  const would = parkings.filter(item => item.would.length).map(item => worst(item.would)[0])
  return { count: parkings.length, forgotten: parkings.filter(item => item.leftUnlocked).length, would: would.length, early: would.filter(item => item.good !== true).length }
}

const NOTHING = { on: ["The key is on", "This page watches the doors while the truck is parked."], waiting: ["Waiting for the truck", "This page keeps trying by itself."],
  "other-vehicle": ["Not available for this vehicle", "This page reads the Ram 2500 HD."], unavailable: ["Not watching right now", "This page keeps trying by itself."],
  watching: ["Nothing heard about the doors", "The comma has power, but the truck is silent."] }

export const ParkedView = {
  name: "ParkedView",
  components: { GxState },
  props: { data: { type: Object, required: true } },
  data: () => ({ opened: null }),
  computed: {
    now() { return nowText(this.data) },
    nothing() { return NOTHING[this.data.state] },
    rows() { return this.data.parkings.map(parkingRow) },
    sums() { return sums(this.data.parkings) },
    minutes() { return Math.round(this.data.lockAfterSeconds / 60) },
  },
  template: `<div class="gx-facts gx-trips gx-parked">
    <section v-if="now" class="gx-card gx-parked__now" aria-label="Now"><p class="gx-facts__hero"><i class="bi" :class="now.icon" aria-hidden="true"></i> <strong>{{ now.lock }}</strong> {{ now.since }}</p>
      <p>{{ now.doors }}</p><small v-if="now.rule">{{ now.rule }}</small></section>
    <GxState v-else :title="nothing[0]">{{ nothing[1] }}</GxState>
    <section v-if="sums.count" class="gx-card" aria-label="Lately"><h3>{{ sums.count === 1 ? 'The last time parked' : 'The last ' + sums.count + ' times parked' }}</h3><div class="gx-facts__stats gx-parked__stats">
      <p><strong>{{ sums.forgotten }}</strong><small>left<br>unlocked</small></p><p><strong>{{ sums.would }}</strong><small>would have<br>locked itself</small></p>
      <p><strong>{{ sums.early }}</strong><small>of these maybe<br>too early</small></p></div></section>
    <section v-if="rows.length" class="gx-card gx-parked__list" aria-label="Parked before">
      <article v-for="row in rows" :key="row.id" :class="{ 'is-forgotten': row.forgotten }">
        <button type="button" :aria-expanded="opened === row.id" @click="opened = opened === row.id ? null : row.id">
          <span>{{ row.day }}</span><span>{{ row.span }}</span><strong>{{ row.title }}</strong><i class="bi" :class="opened === row.id ? 'bi-chevron-up' : 'bi-chevron-down'" aria-hidden="true"></i></button>
        <p v-for="line in row.lines" :key="line">{{ line }}</p>
        <p v-if="row.would">{{ row.would.at }} <span :class="{ 'is-early': row.would.good !== true }">{{ row.would.text }}</span><template v-if="row.would.others"> And {{ row.would.others }} more {{ row.would.others === 1 ? 'time' : 'times' }}.</template></p>
        <ol v-if="opened === row.id"><li v-for="(entry, index) in row.notes" :key="index"><time>{{ entry.at }}</time> {{ entry.text }}</li><li v-if="row.more">and {{ row.more }} more</li><li v-if="!row.notes.length">Nothing moved.</li></ol>
      </article></section>
    <p class="gx-note">The comma only watches, it can't lock the truck. This tries out a rule: lock {{ minutes }} minutes after the last door, lock or key moved, with all doors closed. It doesn't know if the hood is open, a key is inside or somebody sits in it.</p>
  </div>`,
}

export const ParkedPage = {
  name: "ParkedPage",
  components: { GxState, ParkedView },
  props: { mode: { type: String, required: true }, unauthorized: { type: Function, required: true } },
  data: () => ({ feed: { status: "loading", data: null, error: "" } }),
  created() { this.source = new ParkedFeed({ publish: update => { this.feed = update }, unauthorized: this.unauthorized }) },
  mounted() {
    if (this.mode !== "local") return
    this.visibility = () => { if (document.hidden) this.source.stop(); else this.source.start() }
    document.addEventListener("visibilitychange", this.visibility)
    this.visibility()
  },
  beforeUnmount() {
    if (this.visibility) document.removeEventListener("visibilitychange", this.visibility)
    this.source.stop()
  },
  template: `<div class="gx-view"><header class="gx-settings__header gx-page-header"><div><h2>Parked</h2></div></header>
    <GxState v-if="mode !== 'local'">This page is available on your device.</GxState>
    <ParkedView v-else-if="feed.data" :data="feed.data" />
    <GxState v-else>{{ feed.error || 'Reading the truck' }}</GxState></div>`,
}
