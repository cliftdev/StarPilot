import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { NameField, TrailerPick, nameFits } from "../web/js/trailer-pick.js"
import { SideBySidePage, SideBySideView, TrailerPage, TrailerView, missing, moreTitle, validTrailers, verdict } from "../web/js/trailers.js"
import { TowingPage, TowingView, validTowing } from "../web/js/truck-pages.js"

const usual = { coolantMaxF: 203, oilMaxF: 206, transmissionMaxF: 180, horsepowerMax: 188 }
const trailer = (id, name, changes = {}) => ({ id, name, count: 4, miles: 28.2, mpg: 12, gallons: 2.4, cost: 8.24, cents: 29, seconds: 4300, brakingSeconds: 209, coolantMaxF: 207, oilMaxF: 208, transmissionMaxF: 187, boostMaxPsi: 31,
  horsepowerMax: 368, torqueMaxLbFt: 817, first: "2026-12-17", last: "2026-12-17", usual, averageMph: 23, brakingPer10: 74, steadyMiles: 50, otherMiles: 30, more: 36, low: 17, high: 56,
  speeds: [{ from: 25, to: 35, miles: 0, mpg: null, alone: 25.2 }, { from: 35, to: 45, miles: 1.2, mpg: null, alone: 22.4 }, { from: 65, to: 75, miles: 9, mpg: 13, alone: 20.2 }], weight: null, ...changes })
const empty = (id, name) => trailer(id, name, { count: 0, miles: 0, first: null, last: null, more: null, low: null, high: null, steadyMiles: 0, otherMiles: 0, speeds: [], ...Object.fromEntries(["mpg", "gallons", "cost", "cents", "seconds",
  "brakingSeconds", "coolantMaxF", "oilMaxF", "transmissionMaxF", "boostMaxPsi", "horsepowerMax", "torqueMaxLbFt", "averageMph", "brakingPer10"].map(key => [key, null])), usual: { coolantMaxF: null, oilMaxF: null, transmissionMaxF: null, horsepowerMax: null } })
const needed = { miles: 10, others: 5, both: 40 }
const body = (changes = {}) => ({ needed, alone: { count: 76, miles: 749, mpg: 15.3, gallons: 49, cost: 171, cents: 23, usual, averageMph: 34, brakingPer10: 2 }, trailers: [trailer(1, "Boat"), trailer(2, "Flatbed", { miles: 18 }), empty(3, "Camper")],
  drives: [{ id: "a", trailer: 1, day: "2026-12-17", time: "20:22", miles: 9.6, mpg: 13.3, cost: 2.52 }, { id: "b", trailer: 2, day: "2026-12-09", time: null, miles: 7.8, mpg: null, cost: null }], ...changes })
const answer = (name, value, changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", [name]: value, ...changes })
const mount = (component, props) => {
  const view = { ...props, ...component.data?.call(props), $emit: (...event) => view.events.push(event), events: [] }
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get })
  return Object.assign(view, component.methods)
}

// What the comma may answer.
assert.equal(validTrailers(answer("trailers", body())), true)
assert.equal(validTrailers(answer("trailers", null, { since: null })), true)
for (const wrong of [{ alone: null }, { trailers: null }, { trailers: [trailer(1, 7)] }, { trailers: [trailer(1, "Boat", { low: null })] }, { trailers: [trailer("1", "Boat")] }, { trailers: [trailer(1, "x".repeat(300))] }, { drives: [{ id: "a" }] }, { needed: {} }])
  assert.equal(validTrailers(answer("trailers", body(wrong))), false, JSON.stringify(wrong).slice(0, 80))

// Names: counted as people count, an emoji is one.
assert.deepEqual(["Boat", " Boat ", "x".repeat(24), "🚤".repeat(24), "", "   ", "x".repeat(25), "🚤".repeat(25)].map(nameFits), [true, true, true, true, false, false, false, false])
{
  const field = mount(NameField, { start: "Boat", label: "" })
  assert.equal(field.ready, false)
  field.save()
  field.name = " Ski boat "
  field.save()
  assert.deepEqual(field.events, [["save", "Ski boat"]])
  const pick = mount(TrailerPick, { trailers: [], value: null, label: "" })
  pick.adding = true
  pick.add("Boat")
  assert.deepEqual([pick.adding, pick.events], [false, [["add", "Boat"]]])
}

// Fuel: never a number without its range, never a difference that could be chance.
assert.deepEqual([trailer(1, "a"), trailer(1, "a", { more: -12, low: -20, high: -3 }), trailer(1, "a", { more: 4, low: -5, high: 14 }), trailer(1, "a", { more: 9, low: 0, high: 18 }), empty(1, "a")].map(moreTitle),
  ["About 36% more fuel than the truck alone", "About 12% less fuel than the truck alone", "About as much fuel as the truck alone", "About as much fuel as the truck alone", "Fuel against the truck alone: too early"])
assert.match(missing(trailer(1, "a", { steadyMiles: 9.4 }), needed), /needs 10 miles .* So far there are 9\.4\./)
assert.match(missing(trailer(1, "a", { steadyMiles: 30, otherMiles: 1.2 }), needed), /needs 5 steady miles besides the longest drive\. So far there are 1\.2\./)
{
  const one = (name, more, low, high, steadyMiles = 40) => trailer(1, name, { more, low, high, steadyMiles })
  assert.deepEqual(verdict(one("A", 30, 15, 45), one("B", 60, 46, 80), needed), ["B takes more fuel than A", "About 23% more at the same steady speeds, most likely 4 to 42%."])
  assert.deepEqual(verdict(one("A", 60, 46, 80), one("B", 30, 15, 45), needed)[0], "A takes more fuel than B")
  assert.equal(verdict(one("A", 30, 15, 45), one("B", 60, 45, 80), needed)[0], "No clear difference in fuel")
  assert.deepEqual(verdict(one("A", 30, 15, 45), one("B", 160, 146, 180, 39.4), needed), ["Which one takes more fuel? Too early to say", "Each one needs 40 miles at a steady speed. B has 39."])
  assert.match(verdict(one("A", null, null, null, 60), one("B", 60, 46, 80), needed)[0], /Too early/)
}

// One trailer.
{
  const view = mount(TrailerView, { data: answer("trailers", body()), trailer: "1", note: "" })
  assert.deepEqual([view.one.name, view.drives.map(item => item.id), view.speeds.map(item => item.from), view.fastest], ["Boat", ["a"], [35, 65], 22.4])
  assert.deepEqual([view.scale, view.ticks, view.at(30)], [{ low: 0, high: 60 }, [0, 20, 40, 60], "50%"])
  view.rename("Ski boat"); view.remove(); view.restore()
  assert.deepEqual(view.events, [["trailer", { action: "rename", trailer: 1, name: "Ski boat" }], ["trailer", { action: "remove", trailer: 1 }], ["trailer", { action: "restore", trailer: 1 }]])
  const less = mount(TrailerView, { data: answer("trailers", body({ trailers: [trailer(1, "a", { more: -12, low: -25, high: 145 })] })), trailer: "1", note: "" })
  assert.deepEqual([less.scale, less.ticks], [{ low: -40, high: 160 }, [-40, 0, 40, 80, 120, 160]])
  const none = mount(TrailerView, { data: answer("trailers", body({ trailers: [trailer(1, "a", { speeds: [{ from: 25, to: 35, miles: 2, mpg: null, alone: 25 }] })] })), trailer: "1", note: "" })
  assert.deepEqual(none.speeds, [])  // six times "too few miles" says nothing
  assert.deepEqual(["99", "", "1x", "__proto__"].map(id => mount(TrailerView, { data: answer("trailers", body()), trailer: id, note: "" }).one), [null, null, null, null])
  const heading = id => TrailerPage.computed.top.call({ feed: { data: answer("trailers", body()) }, $props: { trailer: id }, mode: "local", line: "since Oct 31" })
  assert.deepEqual(["1", "3", "99"].map(heading), [["Boat", "4 drives, Dec 17"], ["Camper", ""], ["Trailer", ""]])
  assert.deepEqual(TrailerPage.computed.top.call({ feed: { data: null }, $props: { trailer: "1" }, mode: "local", line: "" }), ["Trailer", ""])
  assert.deepEqual(TowingPage.computed.top.call({ feed: { data: answer("towing", null) }, mode: "local", line: "since Oct 31" }), ["Towing log", "since Oct 31"])
}

// Two next to each other: the ones driven most, and a third one takes the place of the one tapped longest ago.
{
  const more = body({ trailers: [trailer(1, "Boat"), trailer(2, "Flatbed", { miles: 18 }), empty(3, "Camper"), trailer(4, "Dump", { miles: 90, more: null, low: null, high: null, steadyMiles: 3 })] })
  const view = mount(SideBySideView, { data: answer("trailers", more) }), names = () => view.pair.map(item => item.name)
  assert.deepEqual([view.used.map(item => item.name), names()], [["Boat", "Flatbed", "Dump"], ["Boat", "Dump"]])
  view.choose(more.trailers[1])
  assert.equal(names().includes("Flatbed") && names().length === 2, true)
  view.choose(more.trailers[0])
  assert.deepEqual(names(), ["Boat", "Flatbed"])
  view.choose(more.trailers[3])
  assert.deepEqual(names(), ["Boat", "Dump"])
  view.choose(view.pair[1]); view.choose(view.pair[1])  // one that is there already
  assert.deepEqual(names(), ["Boat", "Dump"])
  const fuel = view.rows.find(row => row.label === "Fuel at the same speeds")
  assert.deepEqual([fuel.values, fuel.small], [["+36%", "—", "0%"], ["+17 to +56", "too few", ""]])
  assert.ok(view.rows.every(row => row.values.length === 3 && row.small.length === 3))
  assert.deepEqual(mount(SideBySideView, { data: answer("trailers", body({ trailers: [trailer(1, "Boat"), empty(3, "Camper")] })) }).used.length, 1)
}

// The Towing log: one tap for now, one day or one drive.
{
  const numbers = Object.fromEntries(["mpg", "cost", "averageMph", "seconds", "gallons", "idleSeconds", "brakingSeconds", "hardSeconds", "coolantF", "outsideF", "coolantMaxF", "oilMaxF", "transmissionMaxF", "boostMaxPsi", "torqueMaxLbFt", "horsepowerMax",
    "speedMaxMph"].map(key => [key, 1])), row = (id, day, on) => ({ id, trailer: on, day, time: "20:22", miles: 5, driveMiles: 5, gears: null, ...numbers })
  const page = { engine: { speeds: [], enough: 20 }, weight: null, count: 4, miles: 20, mpg: 12, without: 15, seconds: 1, gallons: 1, cost: 1, brakingSeconds: 1, coolantMaxF: 1, oilMaxF: 1, transmissionMaxF: 1, boostMaxPsi: 1, horsepowerMax: 1, torqueMaxLbFt: 1, now: 1,
    trailers: [{ id: 1, name: "Boat", count: 2, miles: 10, mpg: 12, last: "2026-12-17" }, { id: 2, name: "Camper", count: 0, miles: 0, mpg: null, last: null }],
    drives: [row("a", "2026-12-17", 1), row("b", "2026-12-17", 1), row("c", "2026-12-09", 1), row("d", "2026-12-09", null), row("e", "2026-12-08", null)] }
  assert.equal(validTowing(answer("towing", page)), true)
  assert.equal(validTowing(answer("towing", { ...page, now: "1" })), false)
  const view = mount(TowingView, { data: answer("towing", page), note: "" })
  assert.deepEqual([view.days.map(day => day.trailer), view.days.map(day => view.called(day.trailer)), view.used.length], [[1, undefined, null], ["Boat", "several", "+ Trailer"], 1])
  view.picking = "2026-12-09"
  view.pick(2, view.ids(view.days[1]), "2026-12-09"); view.pick(null); view.add("New"); view.add("New", ["a"], "2026-12-17")
  assert.deepEqual([view.picking, view.at, view.events], [null, "2026-12-17", [["trailer", { action: "drives", trailer: 2, drives: ["c", "d"] }], ["trailer", { action: "now", trailer: null }],
    ["trailer", { action: "add", name: "New" }, { action: "now" }], ["trailer", { action: "add", name: "New" }, { action: "drives", drives: ["a"] }]]])
}

// Saving: the name is only in the request's body, and a new trailer is put where it was asked for.
{
  const page = { ...TowingPage.data(), ...TowingPage.methods }, requests = []
  let loads = 0
  page.source = { load: async () => loads++ }
  const reply = (...answers) => async (url, options) => { requests.push([url, JSON.parse(options.body)]); const [ok, value] = answers.shift(); return { ok, json: async () => value } }
  await page.change({ action: "add", name: "Boat" }, { action: "drives", drives: ["a"] }, reply([true, { saved: true, trailer: 7 }], [true, { saved: true }]))
  assert.deepEqual([requests, page.saved, loads], [[["./api/truck/trailers", { action: "add", name: "Boat" }], ["./api/truck/trailers", { action: "drives", drives: ["a"], trailer: 7 }]], "", 1])
  await page.change({ action: "add", name: "Boat" }, { action: "now" }, reply([false, { error: "There is already a trailer with this name" }]))
  assert.deepEqual([requests.length, page.saved, loads], [3, "Not saved. There is already a trailer with this name", 2])
  await page.change({ action: "add", name: "Camper" }, { action: "now" }, reply([true, { saved: true, trailer: 8 }], [false, { error: "Trailers can be changed while the truck is parked" }]))
  assert.deepEqual([requests.length, page.saved], [5, "Not saved. Trailers can be changed while the truck is parked"])
  await page.change({ action: "now", trailer: 8 }, null, async () => { throw new Error() })
  assert.equal(page.saved, "Not saved. No connection")
}

// It stays quiet, a name is only ever text, and the pages can be reached.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/trailers.js") + read("../web/js/trailer-pick.js"), all = source + read("../web/js/truck-pages.js"), app = read("../web/js/app.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /showToast|toast\(/, /setInterval/]) assert.doesNotMatch(source, loud)
for (const unsafe of [/v-html/, /innerHTML/, /encodeURIComponent\((?!zone\(\)\))/, /console\./, /localStorage/]) assert.doesNotMatch(all, unsafe)
assert.ok([...all.matchAll(/'\/truck\/trailer\/' \+ (\S+?)\)/g)].every(match => match[1] === "item.id"))
assert.ok(app.includes("route.path === '/truck/trailers'") && app.includes("route.path.startsWith('/truck/trailer/')"))
const classes = new Set([...all.matchAll(/gx-(?:facts|trailers)__[a-z]+/g)].map(match => match[0])), styles = read("../web/css/truck-pages.css")
assert.deepEqual([...classes].filter(name => !styles.includes("." + name)), [])

// A name of 24 wide letters breaks in the heading too, instead of making the page wider than the phone.
assert.match(readFileSync(new URL("../web/css/galaxy.css", import.meta.url), "utf8"), /^\.gx-page-header h2 \{ overflow-wrap: anywhere; \}$/m)
