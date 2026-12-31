import { displayLocale } from "./localization.js"
import { GxState } from "./state.js"
import { TruckFeed } from "./truck.js"
import { fits, known, number, page, percent } from "./truck-pages.js"

// The service log: what was done on the truck, when and at how many miles. Quiet: it only says how long ago something was, and beside it the owner's own
// interval. Nothing here asks, moves up, or has a color for "late". Everything can be changed while the truck is parked, and taken along as text.
const ENTRY = { id: "number?", job: "text", name: "text?", day: "day", from: "day?", odometer: "number?", about: "flag", cost: "number?", reset: "flag" }
const SERVICE = { odometer: "number?", asOf: "day?", jobs: [{ id: "text", name: "text", manual: "text?", interval: { maybe: { miles: "number?", months: "number?" } } }], entries: [ENTRY], oil: { maybe: { miles: "number", hours: "number?", life: "number" } } }
export const MAX_NAME = 40, MAX_NOTE = 160, FIRST_DAY = "2018-01-01"
export const validService = data => data?.schemaVersion === 1 && ["ready", "reading", "other-vehicle"].includes(data.state) && fits(data, { pending: "number", since: "day?", until: "day?", service: SERVICE }) &&
  data.service.entries.every(item => typeof item.note === "string" && item.note.length <= 2 * MAX_NOTE && data.service.jobs.some(job => job.id === item.job))

// ---- Days and miles. The day is the phone's: the comma's clock can be weeks behind.
const two = value => String(value).padStart(2, "0")
export const isoDay = (now = new Date()) => `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`
export const longDay = day => new Intl.DateTimeFormat(displayLocale(), { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" }).format(new Date(`${day}T12:00:00Z`))
// The truck's own oil reset is only known to be between two drives, or before the first one here.
export const when = item => item.from === item.day ? longDay(item.day) : known(item.from) ? `${longDay(item.from)} to ${longDay(item.day)}` : `by ${longDay(item.day)}`
const daysBetween = (day, today) => Math.round((Date.parse(today) - Date.parse(day)) / 864e5)
export function monthsBetween(day, today) {
  const [from, to] = [day, today].map(value => value.split("-").map(Number))
  return (to[0] - from[0]) * 12 + to[1] - from[1] - (to[2] < from[2] ? 1 : 0)
}
// The first day on which that many months are over. A month without that day: the first of the next.
export function monthsLater(day, months) {
  const [year, month, date] = day.split("-").map(Number), end = new Date(Date.UTC(year, month - 1 + months, date))
  if (end.getUTCDate() !== date) end.setUTCDate(1)
  return end.toISOString().slice(0, 10)
}
export function since(day, today) {
  const days = daysBetween(day, today), months = monthsBetween(day, today)
  return days < 0 ? "" : !days ? "today" : months < 1 ? `${days} ${days === 1 ? "day" : "days"} ago` : `${months} ${months === 1 ? "month" : "months"} ago`
}
export const sinceItem = (item, today) => { const text = since(item.day, today); return known(item.from) || !text ? text : text === "today" ? longDay(item.day) : `over ${text}` }
export const milesSince = (item, now) => known(now) && known(item.odometer) && now - item.odometer > -1 ? `${item.about ? "about " : ""}${number(Math.max(0, now - item.odometer))} mi` : ""
export const at = item => known(item.odometer) ? `${item.about ? "about " : ""}${number(item.odometer)} mi` : "miles not known"

// ---- The owner's own interval: how much of it is over, and at how many miles or on what day all of it is. Past that the numbers just go on.
export const every = ({ miles, months }) => "every " + [known(miles) ? `${number(miles)} mi` : "", known(months) ? months === 1 ? "month" : `${months} months` : ""].filter(Boolean).join(" or ")
export function along(item, { miles, months }, now, today) {
  const parts = [], ends = [], shares = [], ran = milesSince(item, now), days = daysBetween(item.day, today)
  if (known(miles) && ran) {
    parts.push([ran.replace(/ mi$/, ""), `of ${number(miles)} mi`])
    ends.push(`at ${at({ ...item, odometer: item.odometer + miles })}`)
    shares.push((now - item.odometer) / miles)
  }
  if (known(months) && days >= 0) {
    const over = monthsBetween(item.day, today), end = monthsLater(item.day, months)
    parts.push([`${over && !known(item.from) ? "over " : ""}${over}`, `of ${months} ${months === 1 ? "month" : "months"}`])
    if (known(item.from)) ends.push(longDay(end))  // of the truck's own reset the day isn't always known
    shares.push(days / daysBetween(item.day, end))
  }
  // The bar shows the one that is further along. What has no number of its own above is said below it, as in a row without an interval.
  return parts.length ? { parts, ends: ends.join(" or "), share: 100 * Math.max(...shares), rest: parts.length > 1 ? "" : known(months) && !(known(miles) && ran) ? ran : sinceItem(item, today) } : null
}

export const money = value => "$" + number(value, 2)  // to the cent, as on the receipt

// ---- What is typed in. undefined: can't be right.
export const parseMiles = text => !text.trim() ? null : /^(\d{1,3}(,\d{3})+|\d{1,6})(\.\d)?$/.test(text.trim()) ? Number(text.replaceAll(",", "")) : undefined
export const parseCost = text => { const value = text.trim().replace(/^\$\s*/, ""); return !value ? null : /^(\d{1,3}(,\d{3})+|\d{1,6})(\.\d{1,2})?$/.test(value) && Number(value.replaceAll(",", "")) <= 100000 ? Number(value.replaceAll(",", "")) : undefined }
export const LEAST_MILES = 100, MOST_MILES = 300000, MOST_MONTHS = 240
export const parseWhole = (text, least, most) => { const value = text.trim(); return !value ? null : /^(\d{1,3}(,\d{3})+|\d{1,6})$/.test(value) && Number(value.replaceAll(",", "")) >= least && Number(value.replaceAll(",", "")) <= most ? Number(value.replaceAll(",", "")) : undefined }
const tidy = text => text.normalize("NFC").split(/\s+/).filter(Boolean).join(" ")

// What of an entry can be changed: as it is saved, and as it stands in the form.
const content = ({ name, day, odometer, about, note, cost }) => ({ name, day, odometer: about ? null : odometer, note, cost })
const fields = ({ name, day, odometer, note, cost }) => ({ name: name ?? "", day, miles: known(odometer) ? number(odometer) : "", cost: known(cost) ? cost.toFixed(2) : "", note })
const alike = (one, other) => Object.keys(one).every(key => one[key] === other[key])

export const EntryForm = {
  name: "EntryForm",
  // gone: another phone has removed the entry meanwhile. What was typed can still be saved, as a new one.
  props: { item: { type: Object, default: null }, own: { type: Boolean, default: false }, today: { type: String, required: true }, busy: { type: Boolean, default: false }, gone: { type: Boolean, default: false } },
  emits: ["save", "cancel"],
  // before and start: the entry this form started from. newer: what another phone has made of it since.
  data() {
    const before = this.item && content(this.item), start = fields(before ?? { day: this.today, note: "" })
    return { ...start, start, before, newer: null }
  },
  computed: {
    // Miles that weren't touched go back as they came, with their tenths.
    typed() { return { odometer: this.before && this.miles === this.start.miles ? this.before.odometer : parseMiles(this.miles), cost: parseCost(this.cost) } },
    ready() {
      const name = [...tidy(this.name)].length
      return !this.busy && this.typed.odometer !== undefined && this.typed.cost !== undefined && /^\d{4}-\d{2}-\d{2}$/.test(this.day) && this.day >= FIRST_DAY && this.day <= this.today &&
        [...tidy(this.note)].length <= MAX_NOTE && (!this.own || name > 0 && name <= MAX_NAME)
    },
  },
  created() { Object.assign(this, { MAX_NAME, MAX_NOTE, FIRST_DAY }) },
  watch: { item(item) { this.meanwhile(item) } },
  methods: { known, money, when, at,
    save() { if (this.ready) this.$emit("save", { name: this.own ? tidy(this.name) : null, day: this.day, ...this.typed, note: tidy(this.note), ...(this.before ? { before: this.before } : {}) }) },
    // What was typed stays. A field that wasn't touched takes what the entry says now, so nothing of the other phone's gets lost.
    meanwhile(item) {
      if (!this.before || !item || alike(content(item), this.before)) return
      const now = fields(content(item))
      for (const key of Object.keys(now)) if (this[key] === this.start[key]) this[key] = now[key]
      Object.assign(this, { start: now, before: content(item), newer: Object.keys(now).every(key => this[key] === now[key]) ? null : item })
    },
  },
  template: `<form class="gx-service__form" @submit.prevent="save">
    <p v-if="gone" class="is-wide" role="status">Removed in the meantime. What you typed is still here.</p>
    <p v-else-if="newer" class="is-wide" role="status">Changed in the meantime. It says now: {{ [newer.name, when(newer), at(newer), known(newer.cost) && money(newer.cost), newer.note].filter(Boolean).join(', ') }}</p>
    <label v-if="own" class="is-wide"><span>Work</span><input v-model="name" class="gx-field" type="text" autocomplete="off" :maxlength="2 * MAX_NAME" placeholder="Front brake pads"></label>
    <label><span>Day</span><input v-model="day" class="gx-field" type="date" :min="FIRST_DAY" :max="today"></label>
    <label><span>Miles</span><input v-model="miles" class="gx-field" type="text" inputmode="decimal" autocomplete="off" :placeholder="item?.about ? 'about ' + Math.round(item.odometer).toLocaleString('en-US') : 'from the drives'"></label>
    <label><span>Cost</span><input v-model="cost" class="gx-field" type="text" inputmode="decimal" autocomplete="off" placeholder="$, if you like"></label>
    <label class="is-wide"><span>Note</span><textarea v-model="note" class="gx-field" rows="2" :maxlength="2 * MAX_NOTE" placeholder="Brand, part number, who did it"></textarea></label>
    <div class="gx-service__buttons is-wide"><button type="submit" class="gx-btn" :disabled="!ready">{{ gone ? 'Save as new' : 'Save' }}</button><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('cancel')">Cancel</button><slot v-if="!gone" /></div></form>`,
}

export const IntervalForm = {
  name: "IntervalForm",
  props: { interval: { type: Object, default: null }, busy: { type: Boolean, default: false } },
  emits: ["save", "cancel"],
  data() { return { miles: known(this.interval?.miles) ? number(this.interval.miles) : "", months: known(this.interval?.months) ? String(this.interval.months) : "" } },
  computed: {
    typed() { return { miles: parseWhole(this.miles, LEAST_MILES, MOST_MILES), months: parseWhole(this.months, 1, MOST_MONTHS) } },
    ready() { const { miles, months } = this.typed; return !this.busy && miles !== undefined && months !== undefined && (known(miles) || known(months)) },
  },
  methods: { save() { if (this.ready) this.$emit("save", this.typed) } },
  template: `<form class="gx-service__form" @submit.prevent="save">
    <label><span>Every so many miles</span><input v-model="miles" class="gx-field" type="text" inputmode="numeric" autocomplete="off" placeholder="5,000"></label>
    <label><span>Or months</span><input v-model="months" class="gx-field" type="text" inputmode="numeric" autocomplete="off" placeholder="none"></label>
    <div class="gx-service__buttons is-wide"><button type="submit" class="gx-btn" :disabled="!ready">Save</button><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('cancel')">Cancel</button><slot /></div></form>`,
}

// ---- Everything as text: one line for each entry, the newest first. The day comes first and in the order that sorts.
export function asText({ odometer, jobs, entries }, now, today) {
  const names = Object.fromEntries(jobs.map(job => [job.id, job.name])), miles = known(now) ? now : odometer
  const lines = entries.map(item => [item.from === item.day ? item.day : known(item.from) ? `${item.from} to ${item.day}` : `by ${item.day}`, at(item),
    item.id === null ? "Oil life reset in the truck" : names[item.job], known(item.cost) ? money(item.cost) : "", item.id !== null && item.reset ? [item.note, "oil life reset"].filter(Boolean).join(", ") : item.note].join(" | ").replace(/( \| )+$/, ""))
  const own = jobs.filter(job => job.interval).map(job => `${job.name} ${every(job.interval)}`)
  return [`Service log, ${today}${known(miles) ? `, ${number(miles)} mi` : ""}`, ...(own.length ? [`Own intervals: ${own.join(", ")}`] : []), "Day | Miles | Work | Cost | Note", ...lines, ""].join("\n")
}

export const ServiceView = {
  name: "ServiceView",
  components: { GxState, EntryForm, IntervalForm },
  // now: what the truck said last. fresh: it said so just now. far: not directly connected, so only for looking.
  props: { data: { type: Object, required: true }, now: { type: Number, default: null }, fresh: { type: Boolean, default: false }, far: { type: Boolean, default: false }, today: { type: String, required: true }, note: { type: String, default: "" } },
  emits: ["service"],
  // open: the job that is unfolded. form: an entry's number, "earlier", "interval" or "other". tapped: where the last change was made, it says there how it went. calm: until when a tap is still
  // the second one on a form that has just closed, and not one on what has moved there. held: the entry whose form is open, with its job, after another phone removed it.
  data: () => ({ open: null, form: null, calm: 0, tapped: null, busy: false, removed: null, all: false, text: null, held: null }),
  computed: {
    body() { return this.data.service },
    asked() { return known(this.now) && (this.fresh || !(this.body.odometer > this.now)) },
    miles() { return this.asked ? this.now : this.body.odometer },
    stands() { return this.asked ? this.fresh ? "The odometer now" : "The odometer when the truck last answered" : known(this.body.asOf) ? "After the last drive, " + longDay(this.body.asOf) : "Not known yet. It shows here with the key on." },
    rows() { return this.body.jobs.map(job => { const items = this.body.entries.filter(item => item.job === job.id); return { ...job, items, last: items[0] ?? null, along: job.interval && items[0] ? along(items[0], job.interval, this.miles, this.today) : null, today: items.some(item => item.id !== null && item.day === this.today) } }) },
    // What is drawn: with the form of an entry that is gone, where the entry was. Nothing is counted from it.
    drawn() {
      const { item, job } = this.held ?? {}
      if (!item || this.form !== item.id || this.open !== job.id) return this.rows
      const rows = this.rows.some(row => row.id === job.id) ? this.rows : [...this.rows, { ...job, items: [], last: null, along: null, today: false }]
      return rows.map(row => { if (row.id !== job.id) return row; const later = row.items.filter(one => one.day > item.day).length; return { ...row, items: [...row.items.slice(0, later), item, ...row.items.slice(later)] } })
    },
    names() { return Object.fromEntries(this.body.jobs.map(job => [job.id, job.name])) },
    listed() { return this.all ? this.body.entries : this.body.entries.slice(0, 12) },
    spent() { return this.body.entries.reduce((sum, item) => sum + (item.cost ?? 0), 0) },
    // What was tapped can be gone from the list by now: then it is said at the end.
    place() { return this.drawn.some(job => job.id === this.tapped) ? this.tapped : "other" },
  },
  watch: { data(now, before) { this.hold(now.service, before.service) } },
  methods: { known, number, money, longDay, when, at, every, percent,
    // An open form stays until Cancel, also when its entry goes. If the other phone brings it back, it is that entry's form again.
    hold({ entries }, before) {
      const there = entries.some(item => item.id === this.form), item = before.entries.find(item => item.id === this.form)
      if (typeof this.form !== "number" || there) this.held = null
      else if (item) this.held = { item, job: before.jobs.find(job => job.id === item.job) }
    },
    // How long ago in miles and in time. What was done today says at how many miles.
    ago(item) { const time = sinceItem(item, this.today), miles = milesSince(item, this.miles); return time === "today" ? ["Today", at(item)] : miles ? [miles, time] : [time, ""] },
    toggle(id) { if (Date.now() < this.calm) return; this.open = this.open === id ? null : id; this.form = null },
    waits() { return this.busy || Date.now() < this.calm },
    show(form) { if (!this.waits()) this.form = this.form === form ? null : form },
    close() { this.form = null; this.calm = Date.now() + 500 },
    label(item) { return item.id === null ? "Oil life reset in the truck" : this.names[item.job] },
    send(tapped, change, then = () => {}) {
      if (this.waits()) return  // a second quick tap
      Object.assign(this, { busy: true, tapped, removed: null })
      this.$emit("service", change, done => { this.busy = false; if (done) then(done) })
    },
    work(job) { return job.id.startsWith("own ") ? { job: null, name: job.name } : { job: job.id, name: null } },
    done(job) { if (this.waits()) return; this.open = job.id; this.form = null; this.send(job.id, { action: "done", ...this.work(job), day: this.today, time: Math.round(Date.now() / 1000) }) },
    add(job, value) { const close = () => { if (["earlier", "other"].includes(this.form)) this.close() }
      this.send(job?.id ?? "other", { action: "add", ...value, ...(job ? this.work(job) : { job: null }), today: this.today }, close) },
    edit(item, job, value) { this.send(job.id, { action: "edit", entry: item.id, ...value, today: this.today }, () => { if (this.form === item.id) this.close() }) },
    again(item, job, { before, ...value }) { this.send(job.id, { action: "add", ...value, ...(job.id.startsWith("own ") ? { job: null } : this.work(job)), today: this.today }, () => { if (this.form === item.id) this.close() }) },
    keep(job, interval) { this.send(job.id, { action: "interval", ...this.work(job), ...interval }, () => { if (this.form === "interval") this.close() }) },
    remove(item, job) { this.send(job.id, { action: "remove", entry: item.id }, () => { this.removed = item.id; if (this.form === item.id) this.close() }) },
    restore() { this.send(this.tapped, { action: "restore", entry: this.removed }) },
    save() {
      this.text = asText(this.body, this.miles, this.today)
      const url = URL.createObjectURL(new Blob([this.text], { type: "text/plain" })), link = document.createElement("a")
      try { link.href = url; link.download = `service-log-${this.today}.txt`; document.body.append(link); link.click() } finally { link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000) }
    },
  },
  template: `<div class="gx-facts gx-trips gx-service">
    <section class="gx-card"><p class="gx-facts__hero"><strong>{{ number(miles) }}</strong> miles</p><small>{{ stands }}</small></section>
    <section v-if="far" class="gx-card"><p>Adding or changing something only works with a direct connection to the comma, like on the same Wi-Fi.</p></section>
    <section class="gx-card gx-service__jobs"><article v-for="job in drawn" :key="job.id"><div class="gx-service__row">
        <button type="button" :aria-expanded="open === job.id" @click="toggle(job.id)"><span>{{ job.name }}</span><template v-if="job.along"><strong>{{ job.along.parts[0][0] }}</strong><span class="gx-service__of">{{ job.along.parts[0][1] }}</span><small v-if="job.along.parts[1]">{{ job.along.parts[1].join(' ') }}</small>
          <small v-if="job.last.id === null" class="is-wide">since the truck's oil count was reset</small>
          <span class="gx-service__bar" aria-hidden="true"><i :style="{ width: percent(job.along.share) }"></i></span><small v-if="job.along.rest">{{ job.along.rest }}</small><small v-if="job.along.ends" class="is-end">{{ job.along.ends }}</small></template>
          <template v-else-if="job.last"><strong>{{ ago(job.last)[0] }}</strong><small>{{ ago(job.last)[1] }}</small>
          <small v-if="job.last.id === null" class="is-wide">since the truck's oil count was reset</small><small v-if="job.interval" class="is-wide">{{ every(job.interval) }}</small></template><small v-else class="is-wide">nothing yet{{ job.interval ? ', ' + every(job.interval) : '' }}</small></button>
        <span v-if="job.today" class="gx-service__today"><i class="bi bi-check2" aria-hidden="true"></i> Done</span><button v-else-if="!far" type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="done(job)">Done today</button></div>
      <div v-if="open === job.id" class="gx-service__open">
        <p v-if="note && place === job.id" role="status">{{ note }}</p><p v-if="removed && place === job.id" role="status">Removed. <button type="button" class="gx-btn gx-btn--tonal" @click="restore">Bring it back</button></p>
        <div v-for="item in job.items" :key="item.id ?? 'reset ' + item.day" class="gx-service__entry"><EntryForm v-if="form === item.id && item.id !== null" :item="item" :own="job.id.startsWith('own ')" :gone="held?.item.id === item.id" :today="today" :busy="busy" @cancel="close" @save="value => held?.item.id === item.id ? again(item, job, value) : edit(item, job, value)"><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="remove(item, job)">Remove</button></EntryForm>
          <template v-else><p><strong>{{ when(item) }}</strong><span>{{ at(item) }}</span><b v-if="known(item.cost)">{{ money(item.cost) }}</b></p><small v-if="item.note">{{ item.note }}</small><small v-if="item.reset">{{ item.id === null ? "The truck's own oil count was reset." : "The truck's oil count was reset, too." }}</small>
            <div v-if="item.id !== null && !far" class="gx-service__buttons"><button type="button" class="gx-btn gx-btn--tonal" @click="show(item.id)">{{ item.note || known(item.cost) ? 'Change' : 'Add note or cost' }}</button><button v-if="item.day === today" type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="remove(item, job)">Undo</button></div></template></div>
        <small v-if="job.id === 'oil' && body.oil">The truck counts {{ number(body.oil.miles) }} miles<template v-if="known(body.oil.hours)">, {{ number(body.oil.hours) }} engine hours</template> and {{ body.oil.life }}% oil life since its reset.</small>
        <EntryForm v-if="form === 'earlier'" :today="today" :busy="busy" @cancel="close" @save="value => add(job, value)" />
        <IntervalForm v-else-if="form === 'interval'" :interval="job.interval" :busy="busy" @cancel="close" @save="value => keep(job, value)"><button v-if="job.interval" type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="keep(job, { miles: null, months: null })">Remove</button></IntervalForm>
        <div v-else-if="!far" class="gx-service__buttons"><button type="button" class="gx-btn gx-btn--tonal" @click="show('earlier')">Add earlier work</button><button type="button" class="gx-btn gx-btn--tonal" @click="show('interval')">{{ job.interval ? 'Change interval' : 'Own interval' }}</button></div>
        <p v-if="job.interval || job.manual" class="gx-service__intervals"><small v-if="job.interval">Own interval: {{ every(job.interval) }}.</small><small v-if="job.manual">Owner's manual: {{ job.manual }}.</small></p></div></article></section>
    <section v-if="!far" class="gx-card"><h3>Something else</h3><p v-if="note && place === 'other'" role="status">{{ note }}</p><p v-if="removed && place === 'other'" role="status">Removed. <button type="button" class="gx-btn gx-btn--tonal" @click="restore">Bring it back</button></p>
      <EntryForm v-if="form === 'other'" own :today="today" :busy="busy" @cancel="close" @save="value => add(null, value)" /><div v-else class="gx-service__buttons"><button type="button" class="gx-btn gx-btn--tonal" @click="show('other')">Add other work</button></div></section>
    <section v-if="body.entries.length" class="gx-card gx-service__all"><h3>All work</h3><div v-for="item in listed" :key="item.id ?? 'reset ' + item.day"><p><strong>{{ label(item) }}</strong><b v-if="known(item.cost)">{{ money(item.cost) }}</b></p><small>{{ when(item) }}, {{ at(item) }}</small><small v-if="item.note">{{ item.note }}</small></div>
      <p v-if="spent" class="gx-service__sum"><span>All together</span><b>{{ money(spent) }}</b></p>
      <div class="gx-service__buttons"><button v-if="listed.length < body.entries.length" type="button" class="gx-btn gx-btn--tonal" @click="all = true">Show all {{ body.entries.length }}</button><button type="button" class="gx-btn gx-btn--tonal" @click="save"><i class="bi bi-download" aria-hidden="true"></i> Save as text</button></div>
      <template v-if="text"><small>If no file was saved: press and hold the text to copy it.</small><textarea class="gx-field gx-service__text" readonly rows="8" aria-label="The service log as text" :value="text"></textarea></template></section></div>`,
}

// ---- After a lost connection nobody knows whether the comma got it. The list knows: this finds it there.
export function arrived({ entries, jobs }, change) {
  const item = entries.find(one => one.id === change.entry && one.id !== null), same = one => ["odometer", "note", "cost"].every(key => change[key] === undefined || (key === "odometer" && one.about ? null : one[key]) === change[key])
  if (change.action === "remove") return !item
  if (change.action === "restore") return !!item
  const plain = text => text.normalize("NFKC").toLowerCase()
  if (change.action === "edit") return !!item && item.day === change.day && same(item) &&
    (change.name === null || (known(item.name) ? item.name === change.name : plain(jobs.find(one => one.id === item.job).name) === plain(change.name)))  // a new name can be the one of a job above
  const job = change.job ?? jobs.find(one => plain(one.name) === plain(change.name))?.id
  if (change.action === "interval") { const own = jobs.find(one => one.id === job); return !!own && ["miles", "months"].every(key => (own.interval?.[key] ?? null) === change[key]) }
  return entries.some(one => one.id !== null && one.job === job && one.day === change.day && same(one))
}

const AGAIN = 5000, AGAIN_OFF = 30000  // the odometer
const LOST = "Not saved. No connection", LOOKING = "No answer from the comma. If it got there, it shows up here."
const base = page({ name: "service", title: "Service log", view: ServiceView, check: validService })
export const ServicePage = {
  ...base,
  name: "ServicePage",
  components: { GxState, ServiceView },
  props: { ...base.props, direct: { type: Boolean, required: true } },
  data() { return { ...base.data(), miles: null, fresh: false, today: isoDay(), lost: null } },
  created() {
    base.created.call(this)
    const publish = this.source.publish
    this.source.publish = update => { publish(update); this.today = isoDay(); if (update.data && this.lost) this.look(update.data.service) }
    // The odometer of this moment, asked for until the truck has answered, and again after a while. A drive is only in the trip log after a while in Park.
    this.live = new TruckFeed({ unauthorized: this.unauthorized, publish: update => this.told(update) })
  },
  mounted() {
    if (this.mode !== "local") return
    this.visibility = () => { clearTimeout(this.next); if (document.hidden) { this.source.stop(); this.live.stop(); this.fresh = false } else { this.source.start(); this.live.start() } }
    document.addEventListener("visibilitychange", this.visibility)
    this.visibility()
  },
  beforeUnmount() { clearTimeout(this.next); base.beforeUnmount.call(this) },
  methods: {
    ...base.methods,
    told({ state, values }) {
      if (!this.live.active || state === "waiting") return  // what it says after it was stopped is about the answer before
      const miles = values?.odometerMiles
      this.today = isoDay()
      this.fresh = known(miles)
      if (this.fresh) this.miles = miles
      if (!this.fresh && !["off", "other-vehicle"].includes(state)) return
      this.live.stop()
      clearTimeout(this.next)
      if (state !== "other-vehicle") this.next = setTimeout(() => this.live.start(), state === "off" ? AGAIN_OFF : AGAIN)
    },
    async service(change, done, fetcher = (...args) => fetch(...args)) {
      this.lost = null
      const body = await this.post("./api/truck/service", change, fetcher)
      if (!body && this.saved === LOST) Object.assign(this, { lost: { change, done }, saved: LOOKING })
      else { if (body) this.saved = ""; done(body) }
      await this.source.load()
    },
    look(service) {
      const { change, done } = this.lost
      if (arrived(service, change)) { this.lost = null; this.saved = ""; done({ entry: change.entry ?? null }) }
      else { this.saved = LOST; done(null) }
    },
  },
  template: `
    <div class="gx-view">
      <header class="gx-settings__header gx-page-header"><div><h2>Service log</h2></div></header>
      <GxState v-if="mode !== 'local'">This page is available on your device.</GxState>
      <GxState v-else-if="!feed.data" :loading="feed.status === 'loading'">{{ feed.error || 'Loading…' }}</GxState>
      <GxState v-else-if="feed.data.state === 'other-vehicle'" title="Not available for this vehicle">This page reads the Ram 2500 HD with the Cummins engine.</GxState>
      <ServiceView v-else :data="feed.data" :now="miles" :fresh="fresh" :far="!direct" :today="today" :note="saved" @service="service" />
    </div>`,
}
