import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { EntryForm, IntervalForm, MAX_NOTE, ServicePage, ServiceView, along, arrived, asText, at, every, isoDay, milesSince, money, monthsBetween, monthsLater, parseCost, parseMiles, parseWhole, since, sinceItem, validService, when } from "../web/js/service-log.js"

const entry = (id, job, day, changes = {}) => ({ id, job, name: null, day, from: day, odometer: 149000, about: false, note: "", cost: null, reset: false, ...changes })
const jobs = [{ id: "oil", name: "Engine oil and filter", manual: "every 15,000 miles", interval: null }, { id: "tires", name: "Tires rotated", manual: null, interval: null }, { id: "own 3", name: "Brake pads", manual: null, interval: null }]
const owning = (id, miles, months) => jobs.map(job => job.id === id ? { ...job, interval: { miles, months } } : job)
const reset = entry(null, "oil", "2026-10-31", { from: null, odometer: 145491.3, reset: true })
const body = (changes = {}) => ({ odometer: 149338.4, asOf: "2026-12-18", jobs, oil: { miles: 3847, hours: 112, life: 75 },
  entries: [entry(4, "tires", "2026-12-31", { odometer: 149338.4 }), entry(3, "own 3", "2026-11-14", { name: "Brake pads", about: true, note: "Front", cost: 184.6 }), reset], ...changes })
const answer = (value, changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", service: value, ...changes })
const mount = (component, props) => {
  const view = { ...props, $emit: (...event) => view.events.push(event), events: [], ...component.methods }
  Object.assign(view, component.data?.call(view))
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get, configurable: true })
  return view
}
const today = "2026-12-31"
let clock = 0, slowly = 1000
Date.now = () => clock += slowly  // so much time between two taps

// What the comma may answer. The page also works before the first drive.
assert.equal(validService(answer(body())), true)
assert.equal(validService(answer(body({ odometer: null, asOf: null, oil: null, entries: [] }), { since: null, until: null })), true)
assert.equal(validService(answer(body({ entries: [entry(1, "oil", today, { note: "🔧".repeat(MAX_NOTE) })] }))), true)
for (const wrong of [{ entries: null }, { jobs: [{ id: "oil" }] }, { jobs: jobs.map(({ interval, ...job }) => job) }, { jobs: owning("oil", "5000", null) }, { jobs: owning("oil", 5000, undefined) }, { entries: [entry("1", "oil", today)] }, { entries: [entry(1, "nothing", today)] }, { entries: [entry(1, "oil", "today")] }, { entries: [entry(1, "oil", today, { name: undefined })] }, { entries: [entry(1, "oil", today, { note: 7 })] },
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

// The owner's own interval: beside what has run, and where it ends.
assert.equal(validService(answer(body({ jobs: owning("oil", 5000, null) }))), true)
assert.deepEqual([[5000, null], [10000, 12], [null, 24], [null, 1]].map(([miles, months]) => every({ miles, months })), ["every 5,000 mi", "every 10,000 mi or 12 months", "every 24 months", "every month"])
{
  const oil = { ...reset, odometer: 145491.3 }, tires = entry(4, "tires", "2026-08-15", { odometer: 144018 }), run = (item, miles, months, now = 149338.4) => { const row = along(item, { miles, months }, now, today); return row && [...row.parts.map(part => part.join(" ")), row.rest, row.ends, Math.round(row.share)] }
  assert.deepEqual(run(oil, 5000, null), ["3,847 of 5,000 mi", "over 2 months ago", "at 150,491 mi", 77])
  assert.deepEqual(run(tires, 5000, null), ["5,320 of 5,000 mi", "4 months ago", "at 149,018 mi", 106])  // past it, only the number is larger
  assert.deepEqual(run(tires, 10000, 6), ["5,320 of 10,000 mi", "4 of 6 months", "", "at 154,018 mi or Feb 15, 2027", 75])  // the bar is the one that is further along
  assert.deepEqual(run(tires, 6000, 60), ["5,320 of 6,000 mi", "4 of 60 months", "", "at 150,018 mi or Aug 15, 2031", 89])
  assert.deepEqual(run(tires, null, 1), ["4 of 1 month", "5,320 mi", "Sep 15, 2026", 445])
  assert.deepEqual(run({ ...tires, about: true }, 5000, null), ["about 5,320 of 5,000 mi", "4 months ago", "at about 149,018 mi", 106])
  assert.deepEqual(run({ ...tires, day: today, from: today, odometer: 149338.4 }, 5000, 6), ["0 of 5,000 mi", "0 of 6 months", "", "at 154,338 mi or Jul 1, 2027", 0])
  // The day of the truck's own reset is only known when it was between two drives.
  assert.deepEqual([run(oil, null, 12), run({ ...oil, from: "2026-10-29" }, null, 12), run({ ...oil, day: "2026-12-20" }, null, 12)],
    [["over 2 of 12 months", "3,847 mi", "", 17], ["2 of 12 months", "3,847 mi", "Oct 31, 2027", 17], ["0 of 12 months", "3,847 mi", "", 3]])
  // Without the miles there is nothing to put beside them.
  assert.deepEqual([run(tires, 5000, null, null), run({ ...tires, odometer: null }, 5000, null), run(tires, 5000, null, 12), run({ ...tires, odometer: null }, 5000, 6), run({ ...tires, day: "2027-02-01" }, null, 6)],
    [null, null, null, ["4 of 6 months", "", "Feb 15, 2027", 75], null])
  assert.deepEqual(run({ ...tires, day: "2027-02-01" }, 5000, 6), ["5,320 of 5,000 mi", "", "at 149,018 mi", 106])  // the phone's calendar is behind
}
for (const [day, months, end] of [["2026-08-15", 6, "2027-02-15"], ["2026-01-31", 1, "2026-03-01"], ["2026-12-31", 2, "2027-03-01"], ["2024-02-29", 12, "2025-03-01"], ["2024-02-29", 48, "2028-02-29"], ["2026-12-01", 240, "2046-12-01"]]) {
  assert.equal(monthsLater(day, months), end, day)
  const before = new Date(Date.parse(end) - 864e5).toISOString().slice(0, 10)
  assert.deepEqual([monthsBetween(day, before), monthsBetween(day, end)], [months - 1, months], day)  // the number is full on that day and not before
}

// What a finger types.
assert.deepEqual(["", " ", "5000", " 5,000 ", "100", "99", "300,000", "300001", "5k", "5000.5", "50,00", "-5"].map(text => parseWhole(text, 100, 300000)), [null, null, 5000, 5000, 100, undefined, 300000, undefined, undefined, undefined, undefined, undefined])
{
  const form = (interval, changes = {}) => { const view = Object.assign(mount(IntervalForm, { interval, busy: false }), changes); view.save(); return [view.ready, view.events[0]?.[1] ?? null] }
  assert.deepEqual([form({ miles: 5000, months: null }), form({ miles: 10000, months: 12 }, { miles: "" }), form(null, { miles: "7,500", months: "6" })], [[true, { miles: 5000, months: null }], [true, { miles: null, months: 12 }], [true, { miles: 7500, months: 6 }]])
  for (const wrong of [{}, { miles: "5" }, { miles: "x" }, { months: "0" }, { months: "241" }, { miles: "5000", months: "1.5" }, { miles: "5000", busy: true }]) assert.deepEqual(form(null, wrong), [false, null], JSON.stringify(wrong))
}
assert.deepEqual(["", "  ", "149338", " 149,338 ", "149338.4", "0", "8x", "1,49", "149.33", "-5", "1234567", "1e5"].map(parseMiles), [null, null, 149338, 149338, 149338.4, 0, undefined, undefined, undefined, undefined, undefined, undefined])
assert.deepEqual(["", "$", "$128.5", "128.50", "$ 1,280", "100000", "100001", "128,50", "-5", "abc", "1.234"].map(parseCost), [null, null, 128.5, 128.5, 1280, 100000, undefined, undefined, undefined, undefined, undefined])

// The form: nothing is lost by opening it, and nothing impossible can be sent.
{
  const own = mount(EntryForm, { item: null, own: true, today, busy: false })
  assert.deepEqual([own.day, own.ready], [today, false])
  Object.assign(own, { name: "  Brake \n pads ", cost: "$20", note: " a \n b " })
  own.save()
  assert.deepEqual(own.events, [["save", { name: "Brake pads", day: today, odometer: null, cost: 20, note: "a b" }]])
  Object.assign(own, { name: "Ba\u0308nder" })
  own.save()
  assert.equal(own.events[1][1].name, "B\u00e4nder")  // as the comma keeps it, so that it is found again after a lost answer
  for (const wrong of [{ day: "2027-01-01" }, { day: "" }, { day: "2017-12-31" }, { miles: "x" }, { cost: "x" }, { name: " " }, { name: "x".repeat(41) }, { note: "x".repeat(161) }, { busy: true }]) {
    const form = Object.assign(mount(EntryForm, { item: null, own: true, today, busy: false }), { name: "Pads" }, wrong)
    form.save()
    assert.deepEqual([form.ready, form.events], [false, []], JSON.stringify(wrong).slice(0, 60))
  }
  const known = mount(EntryForm, { item: entry(4, "oil", "2026-12-30", { odometer: 149338.4, cost: 20, note: "n" }), own: false, today, busy: false })
  assert.deepEqual([known.miles, known.cost], ["149,338", "20.00"])
  known.save()
  const was = { name: null, day: "2026-12-30", odometer: 149338.4, cost: 20, note: "n" }
  assert.deepEqual(known.events[0][1], { ...was, before: was })  // the tenths stay, and the comma hears what the form started from
  known.miles = "149,000"
  assert.equal(known.typed.odometer, 149000)
  const about = mount(EntryForm, { item: entry(4, "oil", "2026-12-30", { about: true }), own: false, today, busy: false })
  about.save()
  assert.deepEqual([about.events[0][1].odometer, about.events[0][1].before.odometer], [null, null])  // miles from the drives stay from the drives
}

// Another phone changed the entry while the form is open: what was typed stays, what wasn't touched is the newer one, and the newer entry is shown.
{
  const old = entry(3, "own 3", "2026-11-14", { name: "Brake pads", note: "Front", cost: 184.6 }), open = (typed = {}) => Object.assign(mount(EntryForm, { item: old, own: true, today, busy: false }), typed), was = { name: "Brake pads", day: "2026-11-14", odometer: 149000, note: "Front", cost: 184.6 }
  const newer = { ...old, note: "EBC", odometer: 149010.5 }, form = open({ cost: "190" })
  form.meanwhile({ ...old }); form.meanwhile(undefined)
  assert.deepEqual([form.newer, form.before, form.cost], [null, was, "190"])  // only asked again, or gone
  form.save()
  assert.deepEqual(form.events[0][1].before, was)
  EntryForm.watch.item.call(form, newer)
  assert.deepEqual([form.newer, form.note, form.miles, form.cost], [newer, "EBC", "149,011", "190"])
  form.save()
  assert.deepEqual(form.events[1][1], { ...was, note: "EBC", odometer: 149010.5, cost: 190, before: { ...was, note: "EBC", odometer: 149010.5 } })
  const both = open({ note: "Rear" })
  both.meanwhile(newer)
  assert.deepEqual([both.note, both.newer.note, both.before.note], ["Rear", "EBC", "EBC"])  // typed on both phones: this one's stays, the other's can be read
  const mine = open({ note: "EBC", miles: "149,011" })
  mine.meanwhile(newer)
  assert.deepEqual([mine.newer, mine.before.note], [null, "EBC"])  // it got there after all
  const drives = mount(EntryForm, { item: { ...old, about: true }, own: true, today, busy: false })
  drives.meanwhile({ ...old, about: true, odometer: 148990 })
  assert.equal(drives.newer, null)  // miles from the drives can change by themselves
  const fresh = mount(EntryForm, { item: null, own: true, today, busy: false })
  fresh.meanwhile(old)
  assert.deepEqual([fresh.name, fresh.newer], ["", null])
}

// Another phone removes the entry while its form is open here: the form and what was typed stay until Cancel, and it can be saved as a new entry.
{
  const all = body(), without = (id, some = all) => body({ entries: some.entries.filter(item => item.id !== id), jobs: some.jobs.filter(job => !job.id.startsWith("own ") || some.entries.some(item => item.id !== id && item.job === job.id)) })
  const page = service => mount(ServiceView, { data: answer(service), now: null, fresh: false, far: false, today, note: "" })
  const comes = (view, service) => { const before = view.data; view.data = answer(service); ServiceView.watch.data.call(view, view.data, before) }
  const shown = view => view.drawn.map(job => [job.id, job.items.map(item => item.id)]), value = { name: null, day: "2026-11-14", odometer: null, cost: null, note: "Rear, EBC", before: { note: "Front" } }
  // Oil three times, the middle one goes: its form stays where it was, and nothing is counted from it.
  const oils = body({ entries: [entry(4, "tires", today), entry(9, "oil", "2026-12-30"), entry(8, "oil", "2026-12-20"), entry(7, "oil", "2026-12-10")] }), view = page(oils)
  view.toggle("oil"); view.show(8)
  comes(view, without(8, oils))
  assert.deepEqual([shown(view), view.rows[0].items.map(item => item.id), view.held.item.id], [[["oil", [9, 8, 7]], ["tires", [4]]], [9, 7], 8])
  comes(view, without(8, oils))  // the page is asked again
  assert.deepEqual([view.held.item.id, view.form], [8, 8])
  view.again(view.held.item, view.drawn[0], value); view.again(view.held.item, view.drawn[0], value)  // a second quick tap
  const [, change, done] = view.events[0]
  assert.deepEqual([view.events.length, change], [1, { action: "add", job: "oil", name: null, day: "2026-11-14", odometer: null, cost: null, note: "Rear, EBC", today }])
  done(null)  // refused, or no connection: it is all still there
  assert.deepEqual([view.form, view.drawn[0].items.length], [8, 3])
  view.again(view.held.item, view.drawn[0], value); view.events[1][2]({ entry: 12 })
  assert.deepEqual([view.form, shown(view)[0]], [null, ["oil", [9, 7]]])

  // The last entry of the driver's own work: the work itself has left the list, and its form is still there with its name.
  const own = page(all)
  own.toggle("own 3"); own.show(3)
  comes(own, without(3))
  assert.deepEqual([shown(own).at(-1), own.drawn.at(-1).name, own.drawn.at(-1).last, own.place], [["own 3", [3]], "Brake pads", null, "other"])
  own.again(own.held.item, own.drawn.at(-1), { ...value, name: "Brake shoes" })
  assert.deepEqual([own.events[0][1].job, own.events[0][1].name, "before" in own.events[0][1], own.place], [null, "Brake shoes", false, "own 3"])
  own.events[0][2](null)
  own.close()
  assert.deepEqual(shown(own).map(([id]) => id), ["oil", "tires"])

  // It comes back while the form is open: it is that entry's form again. A form that isn't open holds nothing.
  const back = page(all)
  back.toggle("tires"); back.show(4)
  comes(back, without(4)); comes(back, all)
  assert.deepEqual([back.held, back.form, shown(back)[1]], [null, 4, ["tires", [4]]])
  back.close(); comes(back, without(4))
  assert.deepEqual([back.held, shown(back)[1]], [null, ["tires", []]])
  for (const form of ["earlier", "interval", "other"]) { back.form = form; comes(back, all); comes(back, without(4)); assert.equal(back.held, null) }
  // Folded, or another form opened: gone for good.
  const folded = page(all)
  folded.toggle("tires"); folded.show(4); comes(folded, without(4)); folded.toggle("tires"); folded.toggle("tires")
  assert.deepEqual(shown(folded)[1], ["tires", []])
  assert.match(EntryForm.template, /<p v-if="gone"[^>]*>Removed in the meantime\. What you typed is still here\.<\/p>/)
  assert.match(ServiceView.template, /:gone="held\?\.item\.id === item\.id"[^>]*@save="value => held\?\.item\.id === item\.id \? again\(item, job, value\) : edit\(item, job, value\)"/)
  assert.match(ServiceView.template, /v-for="job in drawn"/)
  assert.match(EntryForm.template, /gone \? 'Save as new' : 'Save'.*<slot v-if="!gone" \/>/)  // nothing left to remove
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
  assert.deepEqual([view.events.length, view.events[0].slice(0, 2), view.open, view.busy, view.place], [1, ["service", { action: "done", job: "oil", name: null, day: today, time: view.events[0][1].time }], "oil", true, "oil"])
  assert.ok(Number.isInteger(view.events[0][1].time) && Math.abs(view.events[0][1].time - clock / 1000) < 60)  // the phone's
  view.events[0][2](null)
  assert.equal(view.busy, false)
  view.done(job("own 3"))
  assert.deepEqual([view.events[1][1].job, view.events[1][1].name, view.events[1][1].day], [null, "Brake pads", today])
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

// An interval of one's own: in the row, and changed with one form. Two quick taps are one.
{
  const view = mount(ServiceView, { data: answer(body({ jobs: owning("oil", 5000, null) })), now: 151400, today, note: "" }), job = id => view.rows.find(item => item.id === id), value = { miles: 7500, months: null }
  assert.deepEqual([view.rows.map(item => item.id), view.rows.map(item => item.along?.parts ?? null)], [["oil", "tires", "own 3"], [[["5,909", "of 5,000 mi"]], null, null]])  // past it, the job stays where it is
  assert.equal(mount(ServiceView, { data: answer(body({ jobs: owning("oil", 5000, null), entries: [] })), now: 151400, today, note: "" }).rows[0].along, null)
  // The count starts at the truck's own reset, until an entry is newer.
  const oil = entries => mount(ServiceView, { data: answer(body({ jobs: owning("oil", 5000, null), entries })), now: 149338.4, today, note: "" }).rows[0].along.parts[0][0]
  assert.deepEqual([oil([reset, entry(1, "oil", "2026-05-01", { odometer: 141000 })]), oil([entry(1, "oil", "2026-12-20", { odometer: 149000 }), reset])], ["3,847", "338"])
  view.show("interval")
  view.keep(job("oil"), value); view.keep(job("oil"), value)
  assert.deepEqual([view.events.length, view.events[0].slice(0, 2), view.place], [1, ["service", { action: "interval", job: "oil", name: null, miles: 7500, months: null }], "oil"])
  view.events[0][2](null)
  assert.equal(view.form, "interval")  // what was typed stays when it wasn't saved
  view.keep(job("own 3"), { miles: null, months: null })
  assert.deepEqual(view.events[1][1], { action: "interval", job: null, name: "Brake pads", miles: null, months: null })
  view.events[1][2]({ saved: true, entry: null })
  assert.deepEqual([view.form, view.busy, view.removed], [null, false, null])
  // The second of two quick taps on Save, when the form has already closed: it isn't one on what has moved there.
  for (const quickly of [() => view.toggle("tires"), () => view.show("earlier"), () => view.keep(job("oil"), value), () => view.done(job("own 3"))]) {
    slowly = 1000; view.open = "oil"; view.show("interval"); view.keep(job("oil"), value)
    const count = view.events.length
    slowly = 0; view.events.at(-1)[2]({ saved: true, entry: null }); quickly()
    assert.deepEqual([view.events.length, view.form, view.open], [count, null, "oil"])
  }
  view.close(); view.show("earlier")
  assert.equal(view.form, null)
  slowly = 1000; view.show("earlier")
  assert.equal(view.form, "earlier")
}

// The odometer is only the one of now when the truck has just said so. Without a direct connection the page is only for looking.
{
  const says = (changes, data = {}) => { const view = mount(ServiceView, { data: answer(body(data)), now: 149401, fresh: false, today, note: "", ...changes }); return [view.miles, view.stands] }
  assert.deepEqual([says({ fresh: true }), says({}), says({ now: null }), says({}, { odometer: 149420 }), says({ fresh: true }, { odometer: 149420 }), says({ now: null }, { odometer: null, asOf: null })],
    [[149401, "The odometer now"], [149401, "The odometer when the truck last answered"], [149338.4, "After the last drive, Dec 18, 2026"], [149420, "After the last drive, Dec 18, 2026"], [149401, "The odometer now"], [null, "Not known yet. It shows here with the key on."]])
  const later = setTimeout, stop = clearTimeout, waiting = new Map()
  let number = 0
  globalThis.setTimeout = (run, ms) => { waiting.set(++number, [run, ms]); return number }
  globalThis.clearTimeout = id => waiting.delete(id)
  try {
    const page = { ...ServicePage.data(), ...ServicePage.methods, live: { active: true, starts: 0, stop() { this.active = false }, start() { this.active = true; this.starts++ } } }, tell = (state, odometerMiles) => { page.told({ state, values: odometerMiles === undefined ? null : { odometerMiles } }); return [page.miles, page.fresh, page.live.active, waiting.size] }
    page.today = "2026-01-01"
    assert.deepEqual([tell("waiting"), tell("unavailable"), tell("current", null)], Array(3).fill([null, false, true, 0]))
    assert.equal(page.today, isoDay())  // also when the page is open past midnight
    assert.deepEqual(tell("current", 149338.4), [149338.4, true, false, 1])
    assert.deepEqual(tell("unavailable"), [149338.4, true, false, 1])  // the feed's own aging after it was stopped
    const [run, ms] = [...waiting.values()][0]
    assert.equal(ms, 5000)
    waiting.clear(); run()
    assert.deepEqual([page.live.starts, tell("waiting"), tell("current", 149401)], [1, [149338.4, true, true, 0], [149401, true, false, 1]])
    waiting.clear(); page.live.start()
    assert.deepEqual([tell("unavailable"), tell("off")], [[149401, false, true, 0], [149401, false, false, 1]])
    assert.equal([...waiting.values()][0][1], 30000)
    waiting.clear(); page.live.start()
    assert.deepEqual(tell("other-vehicle"), [149401, false, false, 0])
  } finally { globalThis.setTimeout = later; globalThis.clearTimeout = stop }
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
  assert.equal(asText({ ...body({ entries: [] }), jobs: owning("oil", 5000, null).map(job => job.id === "tires" ? { ...job, interval: { miles: 7500, months: 6 } } : job) }, 149400, today),
    "Service log, 2026-12-31, 149,400 mi\nOwn intervals: Engine oil and filter every 5,000 mi, Tires rotated every 7,500 mi or 6 months\nDay | Miles | Work | Cost | Note\n")
  assert.equal(asText(body({ odometer: null, entries: [] }), null, today), "Service log, 2026-12-31\nDay | Miles | Work | Cost | Note\n")
}

// After a lost connection the list says whether it got there.
{
  const service = body(), add = { action: "add", job: null, name: "BRAKE pads", day: "2026-11-14", odometer: null, note: "Front", cost: 184.6, today }
  assert.deepEqual([{ action: "done", job: "tires", name: null, day: today }, { action: "done", job: "oil", name: null, day: "2026-10-31" }, { action: "done", job: "tires", name: null, day: "2026-12-30" }, add, { ...add, note: "Rear" }, { ...add, odometer: 149000 }, { ...add, name: "Other" },
    { action: "edit", entry: 4, name: null, day: today, odometer: 149338.4, note: "", cost: null }, { action: "edit", entry: 4, name: null, day: today, odometer: 149338.4, note: "x", cost: null }, { action: "edit", entry: 4, name: null, day: "2026-12-30", odometer: 149338.4, note: "", cost: null },
    { action: "remove", entry: 4 }, { action: "remove", entry: 9 }, { action: "restore", entry: 4 }, { action: "restore", entry: 9 }].map(change => arrived(service, change)), [true, false, false, true, false, false, false, true, false, false, false, true, true, false])
  // A new name that never got there isn't saved, also one that only differs in its capitals. Or it is the name of a job above.
  const renamed = { action: "edit", entry: 3, name: "Rear pads", day: "2026-11-14", odometer: null, note: "Front", cost: 184.6 }, oil = { ...entry(3, "oil", "2026-11-14", { about: true, note: "Front", cost: 184.6 }) }
  assert.deepEqual([arrived(service, renamed), arrived(service, { ...renamed, name: "BRAKE pads" }), arrived(service, { ...renamed, name: "Brake pads" }), arrived(body({ entries: [oil] }), { ...renamed, name: "engine OIL and filter" }), arrived(body({ entries: [oil] }), renamed)], [false, false, true, true, false])
  const own = { action: "interval", job: "oil", name: null, miles: 7500, months: null }, none = { ...own, miles: null }
  assert.deepEqual([[own, 7500, null], [own, 5000, null], [own, 7500, 6], [none, 7500, null], [{ ...own, job: null, name: "Coolant" }, 7500, null]].map(([change, miles, months]) => arrived(body({ jobs: owning("oil", miles, months) }), change)), [true, false, false, false, false])
  assert.deepEqual([arrived(service, none), arrived(service, own), arrived(body({ jobs: owning("own 3", 7500, null) }), { ...own, job: null, name: "BRAKE pads" })], [true, false, true])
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
assert.match(app, /<ServicePage [^>]*:direct="authState\.localAccess"/)
assert.ok(app.includes("route.path === '/truck/service'") && read("../web/js/truck.js").includes('"/truck/service"') && read("../web/index.html").includes("./css/service-log.css"))
assert.deepEqual([...new Set([...source.matchAll(/gx-service__[a-z]+/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
