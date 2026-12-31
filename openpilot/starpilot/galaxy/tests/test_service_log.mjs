import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { EntryForm, MAX_NOTE, ServicePage, ServiceView, arrived, asText, at, isoDay, milesSince, money, parseCost, parseMiles, since, sinceItem, validService, when } from "../web/js/service-log.js"

const entry = (id, job, day, changes = {}) => ({ id, job, day, from: day, odometer: 149000, about: false, note: "", cost: null, reset: false, ...changes })
const jobs = [{ id: "oil", name: "Engine oil and filter", manual: "every 15,000 miles" }, { id: "tires", name: "Tires rotated", manual: null }, { id: "own 3", name: "Brake pads", manual: null }]
const reset = entry(null, "oil", "2026-10-31", { from: null, odometer: 145491.3, reset: true })
const body = (changes = {}) => ({ odometer: 149338.4, asOf: "2026-12-18", jobs, oil: { miles: 3847, hours: 112, life: 75 },
  entries: [entry(4, "tires", "2026-12-31", { odometer: 149338.4 }), entry(3, "own 3", "2026-11-14", { about: true, note: "Front", cost: 184.6 }), reset], ...changes })
const answer = (value, changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", service: value, ...changes })
const mount = (component, props) => {
  const view = { ...props, $emit: (...event) => view.events.push(event), events: [], ...component.methods }
  Object.assign(view, component.data?.call(view))
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get, configurable: true })
  return view
}
const today = "2026-12-31"

// What the comma may answer. The page also works before the first drive.
assert.equal(validService(answer(body())), true)
assert.equal(validService(answer(body({ odometer: null, asOf: null, oil: null, entries: [] }), { since: null, until: null })), true)
assert.equal(validService(answer(body({ entries: [entry(1, "oil", today, { note: "🔧".repeat(MAX_NOTE) })] }))), true)
for (const wrong of [{ entries: null }, { jobs: [{ id: "oil" }] }, { entries: [entry("1", "oil", today)] }, { entries: [entry(1, "nothing", today)] }, { entries: [entry(1, "oil", "today")] }, { entries: [entry(1, "oil", today, { note: 7 })] },
  { entries: [entry(1, "oil", today, { note: "x".repeat(2 * MAX_NOTE + 1) })] }, { entries: [entry(1, "oil", today, { cost: "5" })] }, { oil: { miles: 5 } }, { odometer: "5" }]) assert.equal(validService(answer(body(wrong))), false, JSON.stringify(wrong).slice(0, 90))
for (const wrong of [null, {}, answer(null), answer(body(), { schemaVersion: 2 }), answer(body(), { state: "x" })]) assert.equal(validService(wrong), false)

// How long ago, by the calendar.
assert.equal(isoDay(new Date(2026, 0, 5, 23, 59)), "2026-01-05")
for (const [day, words] of [[today, "today"], ["2026-12-30", "1 day ago"], ["2026-12-01", "30 days ago"], ["2026-11-30", "1 month ago"], ["2026-10-31", "2 months ago"], ["2025-12-31", "12 months ago"], ["2026-01-01", "11 months ago"], ["2023-05-14", "43 months ago"], ["2027-01-01", ""]])
  assert.equal(since(day, today), words, day)
assert.deepEqual([since("2026-01-31", "2026-02-28"), since("2026-01-31", "2026-03-01"), since("2026-03-07", "2026-03-09")], ["28 days ago", "1 month ago", "2 days ago"])
assert.deepEqual([when(entry(1, "oil", today)), when(reset), when({ ...reset, from: "2026-10-29" }), sinceItem(reset, today), sinceItem({ ...reset, from: "2026-10-29" }, today)],
  ["Dec 31, 2026", "by Oct 31, 2026", "Oct 29, 2026 to Oct 31, 2026", "over 2 months ago", "2 months ago"])
assert.deepEqual([[entry(1, "oil", today), 149338.4], [entry(1, "oil", today, { about: true }), 149338.4], [entry(1, "oil", today), 148999.6], [entry(1, "oil", today), 12], [entry(1, "oil", today), null], [entry(1, "oil", today, { odometer: null }), 5]].map(args => milesSince(...args)),
  ["338 mi", "about 338 mi", "0 mi", "", "", ""])
assert.deepEqual([at(entry(1, "oil", today, { about: true })), at(entry(1, "oil", today, { odometer: null })), money(612.5), money(1248), money(0)], ["about 149,000 mi", "miles not known", "$612.50", "$1,248.00", "$0.00"])

// What a finger types.
assert.deepEqual(["", "  ", "149338", " 149,338 ", "149338.4", "0", "8x", "1,49", "149.33", "-5", "1234567", "1e5"].map(parseMiles), [null, null, 149338, 149338, 149338.4, 0, undefined, undefined, undefined, undefined, undefined, undefined])
assert.deepEqual(["", "$", "$128.5", "128.50", "$ 1,280", "100000", "100001", "128,50", "-5", "abc", "1.234"].map(parseCost), [null, null, 128.5, 128.5, 1280, 100000, undefined, undefined, undefined, undefined, undefined])

// The form: nothing is lost by opening it, and nothing impossible can be sent.
{
  const own = mount(EntryForm, { item: null, own: true, title: "", today, busy: false })
  assert.deepEqual([own.day, own.ready], [today, false])
  Object.assign(own, { name: "  Brake \n pads ", cost: "$20", note: " a \n b " })
  own.save()
  assert.deepEqual(own.events, [["save", { name: "Brake pads", day: today, odometer: null, cost: 20, note: "a b" }]])
  for (const wrong of [{ day: "2027-01-01" }, { day: "" }, { day: "2017-12-31" }, { miles: "x" }, { cost: "x" }, { name: " " }, { name: "x".repeat(41) }, { note: "x".repeat(161) }, { busy: true }]) {
    const form = Object.assign(mount(EntryForm, { item: null, own: true, title: "Pads", today, busy: false }), wrong)
    form.save()
    assert.deepEqual([form.ready, form.events], [false, []], JSON.stringify(wrong).slice(0, 60))
  }
  const known = mount(EntryForm, { item: entry(4, "oil", "2026-12-30", { odometer: 149338.4, cost: 20, note: "n" }), own: false, title: "Engine oil and filter", today, busy: false })
  assert.deepEqual([known.miles, known.cost], ["149,338", "20.00"])
  known.save()
  assert.deepEqual(known.events[0][1], { name: null, day: "2026-12-30", odometer: 149338.4, cost: 20, note: "n" })  // the tenths stay
  known.miles = "149,000"
  assert.equal(known.typed.odometer, 149000)
  const about = mount(EntryForm, { item: entry(4, "oil", "2026-12-30", { about: true }), own: false, title: "", today, busy: false })
  about.save()
  assert.equal(about.events[0][1].odometer, null)  // miles from the drives stay from the drives
}

// The page: one tap, and a second quick one does nothing.
{
  const view = mount(ServiceView, { data: answer(body()), now: 149400, today, note: "" }), rows = () => view.rows, job = id => rows().find(item => item.id === id)
  assert.deepEqual(rows().map(item => [item.id, item.items.length, item.today]), [["oil", 1, false], ["tires", 1, true], ["own 3", 1, false]])
  assert.deepEqual([view.ago(job("oil").last), view.ago(job("tires").last), view.ago(job("own 3").last)], [["3,909 mi", "over 2 months ago"], ["Today", "149,338 mi"], ["about 400 mi", "1 month ago"]])
  // The truck's own reset today isn't a tap: the work can still be written down.
  assert.deepEqual(mount(ServiceView, { data: answer(body({ entries: [{ ...reset, day: today, from: today }] })), now: 149400, today, note: "" }).rows.map(item => item.today), [false, false, false])
  assert.deepEqual([mount(ServiceView, { data: answer(body()), now: null, today, note: "" }).miles, view.spent], [149338.4, 184.6])
  assert.deepEqual(mount(ServiceView, { data: answer(body({ odometer: null })), now: null, today, note: "" }).ago(reset), ["over 2 months ago", ""])
  view.done(job("oil")); view.done(job("oil")); view.done(job("tires"))
  assert.deepEqual([view.events.length, view.events[0].slice(0, 2), view.open, view.busy, view.place], [1, ["service", { action: "done", job: "oil", name: null, day: today }], "oil", true, "oil"])
  view.events[0][2](null)
  assert.equal(view.busy, false)
  view.done(job("own 3"))
  assert.deepEqual(view.events[1][1], { action: "done", job: null, name: "Brake pads", day: today })
  view.events[1][2]({ entry: 9 })

  // A form closes when it was saved, and keeps what was typed when it wasn't.
  view.show("earlier")
  const value = { name: null, day: "2026-01-01", odometer: 1, cost: null, note: "" }
  view.add(job("own 3"), value); view.add(job("own 3"), value)
  assert.equal(view.events.length, 3)
  view.events[2][2](null)
  assert.equal(view.form, "earlier")
  view.add(job("own 3"), value)
  view.events[3][2]({ entry: 10 })
  assert.deepEqual([view.form, view.events[3][1]], [null, { action: "add", job: null, name: "Brake pads", day: "2026-01-01", odometer: 1, cost: null, note: "", today }])
  view.show("other")
  view.add(null, { ...value, name: "New" })
  assert.deepEqual([view.events[4][1].name, view.events[4][1].job, view.place], ["New", null, "other"])
  view.events[4][2]({ entry: 11 })
  view.show(4)
  view.edit(job("tires").items[0], job("tires"), value)
  assert.deepEqual(view.events[5][1], { action: "edit", entry: 4, ...value, today })
  view.events[5][2]({ entry: 4 })
  assert.equal(view.form, null)

  // Undo, and back. Work that was removed altogether is said where new work is added.
  view.remove(job("own 3").items[0], job("own 3"))
  view.events[6][2]({ entry: 3 })
  assert.deepEqual([view.removed, view.place], [3, "own 3"])
  view.data = answer(body({ jobs: jobs.slice(0, 2), entries: [reset] }))
  assert.equal(view.place, "other")
  view.restore()
  assert.deepEqual([view.events[7][1], view.removed], [{ action: "restore", entry: 3 }, null])
}

// Everything as text.
{
  const more = body({ entries: [entry(5, "oil", today, { note: "15W-40", cost: 1280, reset: true }), entry(6, "oil", "2026-12-30", { reset: true }), { ...reset, from: "2026-10-29" }, ...body().entries.slice(1)] })
  assert.equal(asText(more, 149400, today), `Service log, 2026-12-31, 149,400 mi
Day | Miles | Work | Cost | Note
2026-12-31 | 149,000 mi | Engine oil and filter | $1,280.00 | 15W-40, oil life reset
2026-12-30 | 149,000 mi | Engine oil and filter |  | oil life reset
2026-10-29 to 2026-10-31 | 145,491 mi | Oil life reset in the truck
2026-11-14 | about 149,000 mi | Brake pads | $184.60 | Front
by 2026-10-31 | 145,491 mi | Oil life reset in the truck
`)
  assert.equal(asText(body({ odometer: null, entries: [] }), null, today), "Service log, 2026-12-31\nDay | Miles | Work | Cost | Note\n")
}

// After a lost connection the list says whether it got there.
{
  const service = body(), add = { action: "add", job: null, name: "BRAKE pads", day: "2026-11-14", odometer: null, note: "Front", cost: 184.6, today }
  assert.deepEqual([{ action: "done", job: "tires", name: null, day: today }, { action: "done", job: "oil", name: null, day: "2026-10-31" }, { action: "done", job: "tires", name: null, day: "2026-12-30" }, add, { ...add, note: "Rear" }, { ...add, odometer: 149000 }, { ...add, name: "Other" },
    { action: "edit", entry: 4, name: null, day: today, odometer: 149338.4, note: "", cost: null }, { action: "edit", entry: 4, name: null, day: today, odometer: 149338.4, note: "x", cost: null }, { action: "edit", entry: 4, name: null, day: "2026-12-30", odometer: 149338.4, note: "", cost: null },
    { action: "remove", entry: 4 }, { action: "remove", entry: 9 }, { action: "restore", entry: 4 }, { action: "restore", entry: 9 }].map(change => arrived(service, change)), [true, false, false, true, false, false, false, true, false, false, false, true, true, false])
}

// Saving on the page around it.
{
  const make = data => { const page = { ...ServicePage.data(), ...ServicePage.methods, requests: [], told: [] }; let loads = 0; page.source = { load: async () => { loads++; if (data) page.look(data) }, get loads() { return loads } }; return page }
  const reply = (page, ok, value) => async (url, options) => { page.requests.push([url, JSON.parse(options.body)]); if (ok === null) throw new Error(); return { ok, json: async () => value } }
  const change = { action: "done", job: "tires", name: null, day: today }
  const good = make(); await good.service(change, done => good.told.push(done), reply(good, true, { saved: true, entry: 4 }))
  assert.deepEqual([good.requests, good.told, good.saved, good.source.loads, good.lost], [[["./api/truck/service", change]], [{ saved: true, entry: 4 }], "", 1, null])
  const refused = make(); await refused.service(change, done => refused.told.push(done), reply(refused, false, { error: "The service log can be changed while the truck is parked" }))
  assert.deepEqual([refused.told, refused.saved, refused.source.loads], [[null], "Not saved. The service log can be changed while the truck is parked", 1])
  const waiting = make(); await waiting.service(change, done => waiting.told.push(done), reply(waiting, null))
  assert.deepEqual([waiting.told, waiting.saved], [[], "No answer from the comma. If it got there, it shows up here."])  // nothing can be tapped until somebody knows
  waiting.look(body({ entries: [] }))
  assert.deepEqual([waiting.told, waiting.saved], [[null], "Not saved. No connection"])
  waiting.look(body())  // it came late
  assert.deepEqual([waiting.saved, waiting.lost], ["", null])
  const there = make(body()); await there.service(change, done => there.told.push(done), reply(there, null))
  assert.deepEqual([there.told, there.saved, there.lost], [[{ entry: null }], "", null])
}

// It stays quiet, what was typed is only ever text, and the page can be reached.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/service-log.js"), app = read("../web/js/app.js"), styles = read("../web/css/service-log.css")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /toast/i, /setInterval/, /\b(due|overdue|late|remind\w*|warning|danger|soon)\b/i]) assert.doesNotMatch(source.replace(/^\/\/.*$/gm, ""), loud)
assert.doesNotMatch(styles.replace(/\/\*.*?\*\//gs, ""), /--error|--warning|--danger|red|orange|#[0-9a-f]{3}/i)
for (const unsafe of [/v-html/, /innerHTML/, /console\./, /localStorage/, /encodeURIComponent/]) assert.doesNotMatch(source, unsafe)
assert.ok(app.includes("route.path === '/truck/service'") && read("../web/js/truck.js").includes('"/truck/service"') && read("../web/index.html").includes("./css/service-log.css"))
assert.deepEqual([...new Set([...source.matchAll(/gx-service__[a-z]+/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
