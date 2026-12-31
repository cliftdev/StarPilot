import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { FuelPage, FuelView, HealthPage, HealthView, TowingPage, TowingView, WeekDots, Gears, batteryTitle, cents, fits, money, number, pageFeed, pressureLine, short, tireNote, tirePsi, tireTitle, towFacts,
  validFuel, validHealth, validTowing, warmTitle } from "../web/js/truck-pages.js"

const week = "2026-12-14", temperature = { usual: 191, drives: 70, change: -.4, highest: 207, highestDay: "2026-12-17", highestTow: true, weeks: [{ usual: 191.4, highest: 207 }, { usual: null, highest: null }] }
const tire = (changes = {}) => ({ psi: 60, last: "2026-12-17", state: "steady", starts: 12, before: null, drop: -.5, since: "2026-11-02", changed: null, added: null, points: [[0, 60.1], [3, 60.4]], ...changes })
const health = (changes = {}) => ({ weeks: ["2026-12-07", week], tireWeeks: ["2026-11-23", "2026-11-30", "2026-12-07", week], coolant: { ...temperature, hotter: 5 }, oilTemperature: temperature, transmission: temperature,
  tires: { needed: 8, rows: [tire(), tire(), tire(), tire({ state: "early", changed: "2026-12-01", added: true, starts: 2, drop: null })] },
  oil: { life: 75, miles: 3847, hours: 112, changed: null, left: 11200, pressure: "same", pressureChange: .009 },
  battery: { charging: 14.2, verdict: "same", start: 11.7, lowest: 11.1, lowestDay: "2026-12-07", starts: 13, weeks: [{ charging: 14.2, start: 11.1 }, { charging: null, start: null }] },
  fluid: { percent: 71, filled: "2026-11-30", used: 18, usedMiles: 440, weeks: [81, null] }, filter: { step: 0, every: 329, ago: 110, cleanings: [{ first: week, last: "2026-12-15", seconds: 2620, miles: 32 }] },
  peaks: { horsepowerMax: { value: 369, day: week }, torqueMaxLbFt: null, boostMaxPsi: { value: 33, day: week }, rpmMax: null },
  all: { drives: 87, miles: 833, seconds: 94110, odometer: 149338, idlePercent: 24, cruisePercent: 19, gears: [10, 0, 30, 0, 0, 60] }, ...changes })
const towed = (changes = {}) => ({ id: "a", trailer: null, day: "2026-12-17", time: "16:44", miles: 13.5, driveMiles: 13.5, gears: [1, 2, 3, 4, 5, 6], mpg: 11.8, cost: 4.01, averageMph: 33, seconds: 1481, gallons: 1.145, idleSeconds: 360,
  brakingSeconds: 89, hardSeconds: 42, coolantF: 194.6, outsideF: 38.2, coolantMaxF: 203, oilMaxF: 208, transmissionMaxF: 180, boostMaxPsi: 31, torqueMaxLbFt: 817, horsepowerMax: 368, speedMaxMph: 81, ...changes })
const towing = (changes = {}) => ({ count: 2, miles: 46.1, mpg: 12, without: 15.2, seconds: 7700, gallons: 3.8, cost: 13.45, brakingSeconds: 347, coolantMaxF: 207, oilMaxF: 208, transmissionMaxF: 187, boostMaxPsi: 31,
  horsepowerMax: 368, torqueMaxLbFt: 845, now: null, trailers: [], drives: [towed(), towed({ id: "b", time: "09:10" }), towed({ id: "c", day: "2026-12-09" })], ...changes })
const drive = (id, changes = {}) => ({ id, day: "2026-12-17", time: "20:22", miles: 19, mpg: 13.6, gallons: 1.39, cost: 4.87, tow: true, ...changes })
const period = (start, end, changes = {}) => ({ start, end, miles: 95.1, gallons: 6.42, mpg: 14.8, cost: 22.48, towMiles: 17.9, ...changes })
const share = (miles, mpg) => ({ miles, mpg })
const fuel = (changes = {}) => ({ price: { now: 3.5, since: "2026-12-30", first: "2026-12-30" }, miles: 832.8, gallons: 55.69, mpg: 15, cost: 194.9, off: share(786.7, 15.2), on: share(46.1, 12),
  weeks: [period("2026-12-07", "2026-12-13"), period(week, "2026-12-20", { cost: 37.4 }), period("2026-12-21", "2026-12-27", { miles: 0, gallons: null, mpg: null, cost: null, towMiles: 0 })],
  months: [period("2026-12-01", "2026-12-31")], tanks: [{ day: "2026-12-17", added: 26.2, miles: 42, gallons: 3.4, mpg: 12.4, cost: 11.92, current: true }],
  speeds: [{ from: 25, to: 35, off: share(14.4, 21.9), on: share(2.8, null) }, { from: 55, to: 65, off: share(31.9, 23.4), on: share(3.8, 15.6) }], outside: [{ from: null, to: 32, miles: 108, mpg: 20 }],
  lengths: [{ from: 0, to: 5, drives: 24, mpg: 12.5 }, { from: 20, to: null, drives: 0, mpg: null }], warmUp: { starts: 35, gallons: 3.05, each: .09, cost: 10.68, seconds: 333, miles: 1.6, mpg: 8.7, warmMpg: 16.3 },
  idle: { seconds: 22377, gallons: 3.25, percent: 6, cost: 11.38 }, best: drive("x"), worst: drive("y"), drives: Array.from({ length: 9 }, (_, index) => drive(`d${index}`)), count: 87, ...changes })
const answer = (name, body, changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", [name]: body, ...changes })
const PAGES = [["health", validHealth, health], ["towing", validTowing, towing], ["fuel", validFuel, fuel]]

// Only a complete, plausible answer reaches a page. Whatever may be unknown is null, never missing.
const NEVER_NULL = { health: ["weeks", "tireWeeks", "coolant", "oilTemperature", "transmission", "tires", "battery", "peaks", "all"], towing: ["count", "miles", "drives", "trailers"],
  fuel: ["miles", "off", "on", "weeks", "months", "tanks", "speeds", "outside", "lengths", "drives", "count"] }
for (const [name, valid, body] of PAGES) {
  assert.ok(valid(answer(name, body())), name)
  assert.ok(valid(answer(name, null, { since: null, until: null, state: "reading", pending: 4 })), name)
  for (const wrong of [null, {}, answer(name, body(), { schemaVersion: 2 }), answer(name, body(), { state: "?" }), answer(name, body(), { pending: "1" }), answer(name, body(), { since: null }), answer(name, body(), { since: "Oct 31" }),
    answer(name, undefined), answer(name, []), answer(name, {})]) assert.ok(!valid(wrong), JSON.stringify(wrong)?.slice(0, 90))
  for (const key of Object.keys(body())) {
    const { [key]: _, ...less } = body()
    assert.ok(!valid(answer(name, less)), `${name} without ${key}`)
    assert.equal(valid(answer(name, body({ [key]: null }))), !NEVER_NULL[name].includes(key), `${name}.${key}`)
    assert.ok(!valid(answer(name, body({ [key]: "7" }))), `${name}.${key} as text`)
  }
}
assert.ok(!validHealth(answer("health", health({ tires: { ...health().tires, rows: [tire()] } }))))
assert.ok(!validHealth(answer("health", health({ tires: { ...health().tires, rows: [tire({ points: [[1]] }), tire(), tire(), tire()] } }))))
assert.ok(!validFuel(answer("fuel", fuel({ weeks: [] }))))
assert.deepEqual([fits(NaN, "number"), fits(1, "number"), fits(null, "number"), fits(null, "number?"), fits("25:00", "time"), fits("a".repeat(300), "text")], [false, true, false, true, false, false])

// What isn't known is a dash and never a zero.
assert.deepEqual([null, 0, 3.14159, 1234.5].map(value => number(value, 1)), ["—", "0.0", "3.1", "1,234.5"])
assert.deepEqual([null, 0, 4.5, 99.99, 99.996, 1234].map(money), ["—", "$0.00", "$4.50", "$99.99", "$100", "$1,234"])
assert.deepEqual([cents(null, 10), cents(4, 0), cents(4, 20)], ["—", "—", "20"])
assert.deepEqual([null, 0, 42, 99, 100, 347, 5999, 7700].map(short), ["—", "0 s", "42 s", "99 s", "1:40", "5:47", "99:59", "2 h 8 min"])

// Truck health: only words, whatever it finds.
// The headline goes with the worst that was found, one letter for each tire. No tire is ever called fine without a value.
{
  const STATES = { s: tire(), e: tire({ state: "early", starts: 5, drop: null }), l: tire({ state: "low", psi: 45, before: 60 }), k: tire({ state: "leak", drop: -3.1 }),
    o: tire({ state: "lowered", since: "2026-12-09", drop: -3.6 }), p: tire({ state: "lowered", since: "2026-11-30", drop: -15 }), u: tire({ state: "unknown", last: "2026-11-20" }), n: tire({ state: "unknown", psi: null, last: null }) }
  const title = letters => tireTitle({ rows: [...letters].map(letter => STATES[letter]) })
  for (const [letters, expected] of Object.entries({ ssss: "No slow leak seen", eeee: "Too early to see a leak", ssse: "No slow leak seen", sksl: "Tire 4: 45 psi now, 60 before", llss: "Tires 1 and 2 are lower than before",
    llll: "All four tires are lower than before", sskk: "Tires 3 and 4 are losing air", kkks: "Tires 1, 2 and 3 are losing air", kkkk: "All four tires are losing air slowly", skso: "Tire 2 is losing air", ssos: "Tire 3 is lower since Dec 9",
    ooss: "Tires 1 and 2 are lower since Dec 9", oooo: "All four tires are lower since Dec 9", spss: "Tire 2 is lower since Nov 30", soop: "Tires 2, 3 and 4 are lower than before", oopo: "All four tires are lower than before", uuuu: "Tire pressure unknown", nnnn: "Tire pressure unknown", sssu: "Tire 4 is unknown", suus: "Tires 2 and 3 are unknown", ussk: "Tire 4 is losing air" })) assert.equal(title(letters), expected, letters)
  assert.deepEqual([..."selkopun"].map(letter => tireNote(STATES[letter], 8)), [["steady", ""], ["5 of 8", "cold starts"], ["15 psi lower", "60 before"], ["down 3.1 psi", "since Nov 2"], ["4 psi lower", "since Dec 9"], ["15 psi lower", "since Nov 30"], ["unknown", "last Nov 20"], ["unknown", ""]])
  assert.deepEqual([tire({ state: "early", changed: "2026-12-01", added: true }), tire({ changed: "2026-12-01", added: true }), tire({ changed: "2026-12-01", added: false }), tire({ drop: -3.4 }), tire({ state: "leak", drop: -14.4 })].map(row => tireNote(row, 8)),
    [["air added", "Dec 1"], ["steady", "air Dec 1"], ["steady", ""], ["steady", ""], ["down 14 psi", "since Nov 2"]])
  assert.deepEqual([..."slun"].map(letter => tirePsi(STATES[letter])), [tirePsi(tire()), "45", "—", "—"])  // an old value is not today's pressure
}
assert.deepEqual([{ usual: null }, { usual: 191, change: null }, { usual: 191, change: 4.9 }, { usual: 195, change: 5.2 }, { usual: 187, change: -5.2 }].map(item => warmTitle({ hotter: 5, ...item })),
  ["No warm drive yet", "Too early to compare", "Engine as warm as always", "Runs 5 °F hotter than before", "Runs 5 °F cooler than before"])
assert.deepEqual(["same", "lower", null].map(verdict => batteryTitle({ verdict })), ["Charging as always", "Charges lower than before", "Battery"])
assert.deepEqual([{ pressure: null }, { pressure: "same", pressureChange: .009 }, { pressure: "lower", pressureChange: .08 }].map(pressureLine),
  ["Oil pressure: too early to compare.", "Oil pressure as always with a warm engine, within 1%.", "Oil pressure 8% lower than before with a warm engine."])

const mount = (component, props) => {
  const view = { ...props, ...component.data?.(), $emit: (...event) => view.events.push(event), events: [] }
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get })
  Object.assign(view, component.methods)
  component.created?.call(view)
  return view
}
{
  const view = mount(HealthView, { data: answer("health", health()) })
  assert.deepEqual([view.low, view.high, view.months.map(month => month.name)], [59, 62, ["Dec"]])
  assert.deepEqual([view.changed(health().tires.rows[0]), view.changed(health().tires.rows[3])], [null, 8])
  assert.deepEqual(view.peaks.map(item => item[0]), ["Power", "Boost"])
  view.heat = "transmission"
  assert.deepEqual(view.heatDots, [{ main: 191.4, other: 207 }, { main: null, other: null }])
  const empty = mount(HealthView, { data: answer("health", health({ tires: { ...health().tires, rows: Array(4).fill(tire({ psi: null, points: [] })) }, filter: null })) })
  assert.deepEqual([empty.low, empty.high, empty.cleaning], [59, 61, null])
  const dots = mount(WeekDots, { weeks: ["2026-12-07", week], items: view.heatDots, step: 10, label: "" })
  assert.deepEqual([dots.range.low, dots.range.high, dots.dots[1].main, dots.dots[0].main > dots.dots[0].other], [190, 210, null, true])
  assert.equal(mount(WeekDots, { weeks: [week], items: [{ main: null, other: null }], step: 10, label: "" }).range, null)
  // The line shows the middle of a few starts. The big dot of a tire that is low is where its number is.
  const line = state => mount(HealthView.components.TireLine, { row: tire({ state, points: [[0, 60], [2, 60], [4, 60], [6, 45]] }), weeks: [week], low: 40, high: 60, changed: null })
  assert.deepEqual([line("low").end[1], line("steady").end[1]], [32, 2])
  assert.deepEqual([[0, 0], [10, 30]].map(gears => mount(Gears, { gears }).shares.map(item => item.share)), [[0, 0], [25, 75]])
}

// Towing log: grouped by day, one drive open at a time, unknown stays a dash.
{
  const view = mount(TowingView, { data: answer("towing", towing()) })
  assert.deepEqual(view.days.map(day => day.drives.map(item => item.id)), [["a", "b"], ["c"]])
  view.toggle(view.page.drives[0]); view.toggle(view.page.drives[1])
  assert.equal(view.open, "b")
  view.toggle(view.page.drives[1])
  assert.equal(view.open, null)
  const facts = Object.fromEntries(towFacts(towed()).map(item => [item.label, `${item.value} ${item.unit}|${item.note}`]))
  assert.deepEqual([facts.Time, facts.Speed, facts["Most power"], facts.Fuel, facts.Coolant], ["25 min |6 min of it standing", "33 mph|highest 81", "368 hp|817 lb-ft", "1.15 gal|$4.01, 30 ¢ a mile", "195 °F|highest 203"])
  const unknown = towFacts(towed(Object.fromEntries(Object.keys(towed()).filter(key => !["id", "trailer", "day", "time", "miles", "driveMiles"].includes(key)).map(key => [key, null]))))
  assert.ok(unknown.every(item => item.value === "—" && item.note === ""), JSON.stringify(unknown))
}

// Fuel: the week with the last miles is chosen, not an empty one. Without a price the bars show gallons.
{
  const view = mount(FuelView, { data: answer("fuel", fuel()), parked: true, note: "" })
  assert.deepEqual([view.selected, view.costs, view.bars.map(bar => bar.value), view.name(view.period).replace(/\s/g, " ")], [1, true, ["$22", "$37", ""], "Dec 14 – 20"])
  assert.deepEqual([view.listed.length, view.lengths.length, view.towed, view.fastest], [6, 1, true, 23.4])
  view.show("months")
  assert.deepEqual([view.selected, view.name(view.period)], [0, "December 2026"])
  const plain = mount(FuelView, { data: answer("fuel", fuel({ price: null, cost: null, weeks: fuel().weeks.map(item => ({ ...item, cost: null })) })) })
  assert.deepEqual([plain.costs, plain.bars[0].value], [false, "6.4"])
  for (const [text, value] of [["3.459", 3.459], [" $3.50 ", 3.5], ["3,50", 3.5], ["", null], [" ", null], ["0", null], [".4", null], ["21", null], ["350", null], ["abc", null], ["3.5.1", null], ["-3", null]]) {
    view.price = text
    assert.equal(view.typed, value, text)
  }
  view.events = []
  view.edit(true)
  assert.equal(view.price, "3.5")
  view.price = "x"; view.save()
  view.price = "3.60"; view.save()
  FuelView.watch.note.call(view, "Not saved. ")
  assert.equal(view.editing, true)  // what was typed stays there
  FuelView.watch.note.call(view, "Saved")
  assert.deepEqual([view.editing, view.events], [false, [["editing", true], ["price", 3.6], ["editing", false]]])
}

// A page asks with the phone's calendar, keeps its numbers when an answer is lost, and looks at the truck only while a price is typed in.
{
  const Feed = pageFeed("fuel", validFuel)
  assert.match(Feed.endpoint, /^\.\/api\/truck\/fuel\?timezone=[A-Za-z_%0-9+-]+$/)
  assert.ok(Feed.interval >= 60000)
  for (const Page of [HealthPage, TowingPage, FuelPage]) {
    const page = { ...Page.data(), ...Page.methods, unauthorized: () => {}, mode: "local" }
    Page.created.call(page)
    page.source.publish({ status: "ready", data: answer("fuel", fuel()), error: "" })
    page.source.publish({ status: "unavailable", data: null, error: "gone" })
    assert.deepEqual([page.feed.status, page.feed.data.fuel.count, page.feed.error], ["ready", 87, "gone"])
    let running = 0
    page.live = { get active() { return running > 0 }, start: () => running++, stop: () => running-- }
    page.editing(false); page.editing(true); page.editing(true)
    assert.equal(running, 1)
    page.editing(false)
    assert.equal(running, 0)
    const parked = truck => Page.computed.parked.call({ truck })
    assert.deepEqual([{ state: "waiting", values: null }, { state: "current", values: { gear: "D" } }, { state: "current", values: { gear: null } }, { state: "current", values: { gear: "P" } }, { state: "off", values: null },
      { state: "unavailable", values: null }].map(parked), [false, false, false, true, true, false])
    const line = data => Page.computed.line.call({ feed: { data } })
    assert.deepEqual([line(answer("x", null)), line(answer("x", null, { state: "reading", pending: 1 })), line(answer("x", null, { since: null }))], ["since Oct 31", "Reading 1 drive…", ""])
    let loads = 0
    const requests = []
    page.source = { load: async () => loads++ }
    const reply = (ok, body) => async (url, options) => { requests.push([url, options.method, JSON.parse(options.body)]); if (!body) throw new Error(); return { ok, json: async () => body } }
    await page.price(3.5, reply(false, { error: "The price can be changed while the truck is parked" }))
    assert.equal(page.saved, "Not saved. The price can be changed while the truck is parked")
    await page.price(3.5, reply(true, { saved: false }))
    assert.equal(page.saved, "Not saved.")
    await page.price(3.5, reply(true, null))
    assert.deepEqual([page.saved, loads], ["Not saved. No connection", 0])
    await page.price(3.5, reply(true, { saved: true }))
    assert.deepEqual([page.saved, loads, requests[0][0], requests[0][1], requests[0][2].price], ["Saved", 1, "./api/truck/fuel/price", "POST", 3.5])
  }
}

// After a lost answer it asks again soon and not in five minutes, but never while nobody looks.
{
  const timers = new Map(), answers = [null, null, answer("fuel", fuel()), null]
  let next = 1, asked = 0
  const Feed = pageFeed("fuel", validFuel), feed = new Feed({ publish: () => {}, later: (run, wait) => { timers.set(next, { run, wait }); return next++ }, cancelTimer: id => timers.delete(id),
    fetcher: async () => { asked++; const body = answers.shift(); if (!body) throw new TypeError("gone"); return { ok: true, status: 200, json: async () => body } } })
  const waits = () => [...timers.values()].map(timer => timer.wait).sort((a, b) => a - b), run = async wait => { const [id, timer] = [...timers].find(([, item]) => item.wait === wait); timers.delete(id); await timer.run() }
  await feed.start()
  assert.deepEqual([feed.status, waits()], ["unavailable", [5000, 300000]])
  await run(5000)
  assert.deepEqual([asked, waits()], [2, [5000, 300000]])
  await run(5000)
  assert.deepEqual([asked, feed.status, waits()], [3, "ready", [300000]])
  await run(300000)
  assert.deepEqual([asked, feed.status, waits()], [4, "unavailable", [5000, 300000]])
  feed.stop()
  assert.deepEqual([asked, waits()], [4, []])
}

// Two quick taps: the numbers after the first one are still on their way when the second one is saved. They show the first choice, so the page asks once more.
{
  const waiting = [], shown = [], Feed = pageFeed("fuel", validFuel)
  const feed = new Feed({ publish: update => { if (update.data) shown.push(update.data.fuel.count) }, later: () => 0, cancelTimer: () => {}, fetcher: () => new Promise(done => waiting.push(done)) })
  const comes = async count => { waiting.shift()({ ok: true, status: 200, json: async () => answer("fuel", fuel({ count })) }); await new Promise(done => setTimeout(done)) }
  const first = feed.start()
  await comes(1); await first
  const tap = feed.load()
  await feed.load(); await feed.load()  // two more taps while it waits: one more look is enough
  assert.equal(waiting.length, 1)
  await comes(2)
  assert.equal(waiting.length, 1)
  await comes(3); await tap
  assert.deepEqual([shown, waiting.length], [[1, 2, 3], 0])
  const left = feed.load()
  await feed.load(); feed.stop()
  await comes(4); await left
  assert.deepEqual([shown, waiting.length], [[1, 2, 3], 0])  // nobody looks any more
}

// A page that nobody sees asks for nothing, and one that is left stops looking at the truck.
{
  const heard = {}, calls = []
  globalThis.document = { hidden: false, addEventListener: (name, run) => { heard[name] = run }, removeEventListener: name => { delete heard[name] } }
  const page = { mode: "local", source: { start: () => calls.push("start"), stop: () => calls.push("stop") }, live: { stop: () => calls.push("live stop") } }
  FuelPage.mounted.call(page)
  document.hidden = true
  heard.visibilitychange()
  document.hidden = false
  heard.visibilitychange()
  FuelPage.beforeUnmount.call(page)
  assert.deepEqual([calls, Object.keys(heard)], [["start", "stop", "start", "stop", "live stop"], []])
  delete globalThis.document
  const view = mount(FuelView, { data: answer("fuel", fuel()) })
  FuelView.beforeUnmount.call(view)
  assert.deepEqual(view.events, [["editing", false]])
}

// The tire card as it is drawn: a tire nobody knows shows a dash, not the last value and not a zero.
{
  const { compile } = await import("../web/vendor/vue/vue.esm-browser.js")
  const card = HealthView.template.match(/<div v-for="\(row, index\) in page\.tires\.rows"[^]*?<\/small><\/div>/)[0]
  const text = node => typeof node === "string" ? node : Array.isArray(node) ? node.map(text).join("") : node && node.children ? text(node.children) : ""
  const draw = rows => text(compile(card, { decodeEntities: value => value })({ page: { ...health(), tires: { needed: 8, rows } }, TireLine: {}, low: 40, high: 70, changed: () => null, ...HealthView.methods }, []))
  assert.equal(draw([tire()]), "Tire 160 psisteady")
  assert.equal(draw([tire({ state: "unknown", last: "2026-11-20" })]), "Tire 1— psiunknownlast Nov 20")
  assert.equal(draw([tire({ state: "unknown", psi: null, last: null })]), "Tire 1— psiunknown")
  assert.equal(draw([tire({ state: "lowered", psi: 56, drop: -4, since: "2026-11-30" })]), "Tire 156 psi4 psi lowersince Nov 30")
}

// It stays quiet, and it is reachable.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8")
const source = read("../web/js/truck-pages.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /showToast|toast\(/]) assert.doesNotMatch(source, loud)
assert.match(read("../web/index.html"), /css\/truck-pages\.css/)
assert.match(source, /<section v-if="page\.outside\.length > 1"/)  // one band alone compares nothing
// Nothing that isn't proven: no end of the DEF, no full filter, no oil change, no word about the battery from a start.
for (const claim of [/DEF lasts/, /<\/strong> of 4/, /oil change/, /cold start than/, /at this rate/i, /Battery as always/]) assert.doesNotMatch(source, claim)
for (const path of ["/truck/health", "/truck/towing", "/truck/fuel"]) {
  assert.ok(read("../web/js/app.js").includes(`route.path === '${path}'`), path)
  assert.ok(read("../web/js/truck.js").includes(`"${path}"`), path)
}
assert.doesNotMatch(read("../web/js/trips.js"), /Cold tires|tiresPsi/)
const classes = new Set([...source.matchAll(/gx-facts__[a-z]+/g)].map(match => match[0])), styles = read("../web/css/truck-pages.css")
assert.deepEqual([...classes].filter(name => !styles.includes("." + name)), [])
