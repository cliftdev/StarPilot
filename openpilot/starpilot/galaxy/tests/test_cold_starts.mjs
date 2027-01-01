import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { ColdStartsPage, ColdStartsView, StartDots, VALUES, compared, early, minutes, parked, title, until, validColdStarts } from "../web/js/cold-starts.js"

const row = (id, changes = {}) => ({ id, day: "2026-12-18", time: "12:11", engineF: 70, roadF: 48, parkedMinutes: 884, seconds: 414, miles: 1.8, gallons: .178, volts: 11.7, same: .197,
  oilF: 70, oilSeconds: 684, transmissionSeconds: 781, driven: 1200, notWarm: [], ...changes })
const bare = (id, changes = {}) => row(id, { time: null, roadF: null, parkedMinutes: null, seconds: null, miles: null, gallons: null, volts: null, same: null, oilF: null, oilSeconds: null, transmissionSeconds: null, ...changes })
const limits = { cold: 110, warm: 160, oil: 160, transmission: 140, stand: 4080, engine: 60, road: 45 }
const body = (changes = {}) => ({ limits, count: 3, last: row("c"), starts: [row("c"), row("b", { day: "2026-12-14", engineF: 55, volts: 11.1, gallons: .23, same: .209 }), bare("a", { day: "2026-10-31" })],
  weeks: [{ week: "2026-12-14", starts: 2, coldest: 55, seconds: 400, volts: 11.1 }], usual: { seconds: 341, gallons: .191, same: .2102, oilSeconds: 640, transmissionSeconds: 770 }, line: [[55, .2162], [108, .1314]], change: .002, verdict: "same",
  coldest: row("b"), longest: row("c"), lowest: row("b"), measured: 2, ...changes })
const empty = body({ count: 0, last: null, starts: [], weeks: [], usual: { seconds: null, gallons: null, same: null, oilSeconds: null, transmissionSeconds: null }, line: null, change: null, verdict: null, coldest: null, longest: null, lowest: null, measured: 0 })
const answer = (coldstarts = body(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", coldstarts, ...changes })

for (const good of [answer(), answer(empty), answer(null, { since: null, until: null }), answer(body({ line: null, change: null, verdict: null }))]) assert.equal(validColdStarts(good), true)
for (const broken of [answer(body({ last: null })), answer(body({ starts: [] })), answer(body({ line: [[1, 2, 3]] })), answer(body({ starts: [{ ...row("a"), engineF: "70" }] })), answer(body({ count: null })), answer(body({ starts: [{ ...row("a"), notWarm: null }] })),
  answer(body(), { schemaVersion: 2 }), answer(body(), { since: null }), null]) assert.equal(validColdStarts(broken), false)

// Words
assert.deepEqual([parked(null, 4080), parked(46, 4080), parked(258, 4080), parked(884, 4080), parked(4079, 4080), parked(4080, 4080)], ["—", "46 min", "4.3 h", "15 h", "68 h", "68 h +"])
assert.deepEqual([minutes(414), minutes(null)], ["6.9", "—"])
assert.deepEqual(["same", "more", "less", null].map(verdict => title({ verdict })), ["Warms up as always", "Takes more fuel to get warm than before", "Takes less fuel to get warm than before", "Too early to compare"])
assert.equal(compared(body()), " The last ten starts are within 1% of those before.")
assert.deepEqual([.014, .01, 0].map(part => compared({ change: -part * .2, usual: { same: .2 }, verdict: "same" }).match(/\d+%/)[0]), ["2%", "1%", "1%"]) // never "within" less than it is
assert.equal(compared(body({ change: .03, verdict: "more" })), " The last ten starts took 14% more than those before.")
assert.equal(compared(body({ change: -.03, verdict: "less" })), " The last ten starts took 14% less than those before.")
assert.equal(compared(body({ change: null, verdict: null })), "")

// A drive that ended too early says so, never a wrong number.
{
  const short = row("s", { seconds: null, oilSeconds: null, transmissionSeconds: null, driven: 577, notWarm: ["engine", "oil"] })
  assert.deepEqual([until(row("a"), "oilSeconds", "oil"), early(row("a"))], ["11.4 min", ""])
  assert.deepEqual([until(short, "seconds", "engine"), until(short, "oilSeconds", "oil"), until(short, "transmissionSeconds", "transmission")], ["not yet", "not yet", "—"])
  assert.equal(early(short), "This drive was over after 9 min, before the engine and the oil were warm. ")
  assert.equal(early({ ...short, notWarm: ["transmission"] }), "This drive was over after 9 min, before the transmission was warm. ")
  assert.equal(early({ ...short, notWarm: ["engine", "oil", "transmission"] }), "This drive was over after 9 min, before the engine, the oil and the transmission were warm. ")
  assert.deepEqual([until({ ...short, driven: null }, "seconds", "engine"), early({ ...short, driven: null })], ["—", ""])
}

const bound = (component, values) => {
  const view = { ...values }
  for (const [name, method] of Object.entries(component.methods ?? {})) view[name] = method.bind(view)
  for (const [name, compute] of Object.entries(component.computed)) Object.defineProperty(view, name, { get: compute.bind(view) })
  return view
}
// The chart: every known value is a dot inside the frame, the chosen one is drawn last, on top.
for (const value of VALUES) for (const by of ["day", "engine"]) for (const rows of [body().starts, [row("a")], [row("a"), row("b")], Array.from({ length: 100 }, (_, index) => row("r" + index, { day: `2026-0${1 + index % 9}-11`, engineF: index - 20 }))]) {
  const chart = bound(StartDots, { rows, value, by, line: by === "engine" && value.id === "fuel" ? body().line : null, chosen: rows[0].id })
  assert.equal(chart.dots.length, rows.filter(item => item.id !== "a" || rows.length < 3).length)
  assert.equal(chart.dots.at(-1).id, rows[0].id)
  for (const dot of chart.dots) assert.ok(dot.x >= 40 && dot.x <= 346 && dot.y >= 12 && dot.y <= 150, `${value.id} ${by} ${dot.x} ${dot.y}`)
  assert.doesNotMatch(chart.path, /NaN/)
  assert.ok(chart.across.ticks.length >= 2 && chart.range.ticks.length >= 2 && chart.range.ticks.length <= 5)
  assert.ok(chart.across.ticks.every(tick => !/NaN|undefined/.test(chart.name(tick))))
}
assert.equal(bound(StartDots, { rows: [bare("a")], value: VALUES[0], by: "day", line: null, chosen: null }).range, null)
// A tap takes the nearest dot, one far away takes none.
{
  const picked = [], chart = bound(StartDots, { rows: body().starts, value: VALUES[0], by: "day", line: null, chosen: "c", $emit: (_, id) => picked.push(id) }), box = { left: 10, top: 20, width: 712, height: 344 }
  const touch = (x, y) => chart.tap({ clientX: 10 + x * 2, clientY: 20 + y * 2, currentTarget: { getBoundingClientRect: () => box } })
  for (const dot of chart.dots) touch(dot.x + 3, dot.y - 3)
  assert.deepEqual(picked, chart.dots.map(dot => dot.id))
  touch(200, chart.dots[0].y > 80 ? 14 : 148)
  assert.equal(picked.length, chart.dots.length)
}

// The page: only what is known has a button, and a start that never got warm has no chart at all.
const view = (coldstarts, changes = {}) => bound(ColdStartsView, { data: answer(coldstarts), shown: "fuel", by: "day", chosen: null, all: false, ...changes })
assert.deepEqual(view(body()).values.map(item => item.id), ["fuel", "engine", "oil", "transmission", "battery"])
assert.deepEqual(view(body({ starts: [row("c", { oilSeconds: null, transmissionSeconds: null })] })).values.map(item => item.id), ["fuel", "engine", "battery"])  // drives from before these were stored
assert.equal(view(body({ last: bare("a"), starts: [bare("a")] })).value, undefined)
assert.equal(view(body({ starts: [row("c", { gallons: null, same: null })] })).value.id, "engine")
assert.equal(view(body()).line, null)
assert.deepEqual(view(body(), { by: "engine" }).line, body().line)
assert.equal(view(body(), { by: "engine", shown: "battery" }).line, null)
assert.equal(view(body(), { chosen: "b" }).row.engineF, 55)
assert.equal(view(body(), { chosen: "gone" }).row.id, "c")
assert.deepEqual(view(body()).records.map(item => item[0]), ["Coldest engine", "Slowest to get warm", "Lowest battery"])
assert.deepEqual(view(body({ longest: null, lowest: null })).records.map(item => item[0]), ["Coldest engine"])
assert.equal(view(body()).told, "70 °F, 6.9 min, 0.18 gal, 11.7 V")
assert.equal(view(body(), { shown: "oil" }).told, "70 °F, engine 6.9 min, oil 11.4, trans. 13.0")
assert.equal(view(body(), { shown: "fuel", chosen: "a" }).told, "70 °F")
for (const shown of ["fuel", "engine", "oil", "transmission", "battery"]) for (const by of ["day", "engine"]) assert.doesNotMatch(view(body(), { shown, by }).note + view(body(), { shown, by }).heading, /undefined|null|NaN|—/)

const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/cold-starts.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /method: "POST"/, /latitude|longitude/, /should|warning/i]) assert.doesNotMatch(source, loud)
for (const part of ["'/truck/coldstarts'", "ColdStartsPage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/coldstarts"'))
assert.equal(ColdStartsPage.name, "ColdstartsPage")
const styles = read("../web/css/long-trip.css") + read("../web/css/truck-pages.css") + read("../web/css/trips.css")
assert.deepEqual([...new Set([...source.matchAll(/gx-(?:long|facts|trips)(?:__[a-z]+)?/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
