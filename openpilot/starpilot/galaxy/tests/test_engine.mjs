import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { DriveDots, EnginePage, EngineView, MOMENTS, NAMES, Spark, rpm, shown, title, told, usual, validEngine } from "../web/js/engine.js"

const VALUE = { turbo: 94.83, compressor: 63.2, vanes: 77.1, air: 78.4, cooler: 88.6, exhaust: 1.991, filter: .561, fluid: 72.5, rail: 211, line: 158.2, converter: 5.1 }
const days = count => Array.from({ length: count }, (_, index) => new Date(Date.parse("2026-10-31T00:00:00Z") + index * 86400000).toISOString().slice(0, 10))
const system = (id, changes = {}, count = 40) => ({ id, value: VALUE[id], day: days(count).at(-1), drive: "r" + count, usual: [VALUE[id] * .98, VALUE[id] * 1.02], drives: count, takes: id === "filter" ? 20 : 25, verdict: "same", change: 0, since: null, anew: null, silent: null, neverEmpty: null,
  first: { drives: 30, from: "2026-10-31", until: "2026-11-29" }, weather: { low: 28, high: 65, now: 40, other: null, enough: false },
  points: days(count).map((day, index) => [day, VALUE[id] * (1 + .002 * (index % 5)), true]), ...changes })
const moment = { rpm: 2673, mph: 51, boost: 25.3, turbo: 108.7, vanes: 50, exhaust: 32, asked: 28263, rail: 28000, exhaustF: 318, timing: 12.8, airFuel: 21.4 }
const last = (changes = {}) => ({ id: "r40", day: "2026-12-09", time: "13:23", step: 0, pull: { ...moment, horsepower: 347, cleaning: false }, cruise: { ...moment, mph: 70 }, peaks: { boost: 27, turbo: 112, exhaust: 40, rail: 28300, exhaustF: 400 }, ...changes })
const body = (changes = {}) => ({ plugged: true, drives: 40, since: "2026-10-31", seconds: 93600, systems: Object.keys(VALUE).map(id => system(id)), cleanings: ["2026-11-20", "2026-12-05"], cycles: [{ day: null, psi: .58, drives: 20 }, { day: "2026-11-20", psi: .57, drives: 9 }],
  locked: 98.2, last: last(), pulls: [{ id: "a", day: "2026-11-02", time: null, horsepower: 365, boost: 30, turbo: 117.1, rpm: 2700, airFuel: 20 }, { id: "b", day: "2026-11-03", time: "08:00", horsepower: 350, boost: null, turbo: null, rpm: null, airFuel: null }],
  best: [{ id: "boost", value: 32.9, day: "2026-12-02" }, { id: "turbo", value: 120, day: "2026-11-30" }, { id: "rail", value: 29522, day: "2026-11-02" }], limits: { last: 10, first: 60, outside: 45, miles: 8 }, ...changes })
const empty = body({ plugged: false, drives: 0, since: null, seconds: 0, systems: [], cleanings: [], cycles: [], locked: null, last: null, pulls: [], best: [] })
const answer = (engine = body(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", engine, ...changes })

const unknown = { value: null, day: null, drive: null, usual: null, drives: 0, verdict: null, change: null, first: null, weather: null, points: [] }
for (const good of [answer(), answer(empty), answer(null, { since: null, until: null }), answer(body({ last: last({ pull: null, cruise: null, time: null, step: null }), locked: null })), answer(body({ systems: [system("turbo", unknown), system("fluid", { silent: 12 }), system("filter", { neverEmpty: { drives: 41, since: "2026-11-30" } })] }))]) assert.equal(validEngine(good), true)
for (const broken of [answer(body({ last: null })), answer({ ...empty, last: last() }), answer(body({ systems: [system("turbo", { points: [["2026-11-01", "1", true]] })] })), answer(body({ systems: [system("turbo", { points: [["yesterday", 1, true]] })] })), answer(body({ systems: [system("turbo", { points: [["2026-11-01", 1, 1]] })] })),
  answer(body({ systems: [{ ...system("turbo"), id: "oil" }] })), answer(body({ systems: [system("turbo", { usual: [1] })] })), answer(body({ systems: [system("turbo", { points: null })] })), answer(body({ drives: null })), answer(body({ plugged: null })),
  answer(body({ last: last({ pull: { ...moment, horsepower: "1", cleaning: false } }) })), answer(body(), { schemaVersion: 2 }), answer(body(), { since: null }), answer(body({ systems: [system("fluid", { silent: "12" })] })), null]) assert.equal(validEngine(broken), false)

// Words
assert.deepEqual([rpm(94.83), rpm(7.7), rpm(119.96), rpm(null)], ["94,800", "7,700", "120,000", "—"])
assert.deepEqual(Object.keys(VALUE).map(id => shown(system(id))), ["94,800", "63", "77", "78", "89", "1.99", "0.56", "72.5", "211", "158", "5"])
assert.deepEqual(Object.keys(NAMES), Object.keys(VALUE))
assert.equal(usual(system("line", { usual: [157.2, 158.9] })), "157 to 159")
assert.equal(usual(system("line", { usual: [158.1, 158.3] })), "158")
assert.equal(told(system("turbo", { usual: [94.1, 95.4] })), "usually 94,100 to 95,400")
assert.equal(told(system("filter", { usual: [.49, .64] })), "empty: 0.49 to 0.64")
assert.equal(told(system("cooler", { usual: [86, 91], verdict: "less", since: "2026-12-03" })), "usually 86 to 91, worse since Dec 3")
assert.equal(told(system("rail", { usual: [171, 283], verdict: "more", since: "2026-12-03" })), "usually 171 to 283, further under since Dec 3")
assert.equal(told(system("fluid", { silent: 12, day: "2026-11-30" })), "no value since Nov 30")
assert.equal(shown(system("fluid", { silent: 12 })), "—")
assert.equal(told(system("filter", { neverEmpty: { drives: 41, since: "2026-11-30" } })), "never empty since Nov 30")
assert.equal(told(system("vanes", { usual: null, verdict: null, drives: 1 }, 1)), "not enough yet, 1 drive")
assert.equal(told(system("vanes", { usual: null, verdict: null, drives: 7 }, 7)), "not enough yet, 7 drives")
assert.equal(told(system("vanes", unknown)), "nothing to compare yet")
assert.equal(title(body().systems), "Runs as always")
assert.equal(title([system("turbo"), system("fluid", { verdict: "less" }), system("cooler", { verdict: "less" })]), "Changed: DEF pump, charge cooler")
assert.equal(title([system("turbo", { verdict: null })]), "Too early to compare")
{ // A part that gives no values any more isn't as always, and what may only be the weather is said so.
  const silent = system("fluid", { silent: 12 }), warm = system("air", { verdict: "more", weather: { low: 28, high: 65, now: 91, other: "warmer", enough: true } })
  assert.equal(title([system("turbo"), silent]), "No new values: DEF pump")
  assert.equal(title([system("turbo"), system("filter", { neverEmpty: { drives: 41, since: "2026-11-30" } })]), "No new values: exhaust filter")
  assert.equal(title([system("turbo"), { ...silent, verdict: "less" }, system("cooler", { verdict: "less" })]), "Changed: charge cooler. No new values: DEF pump")
  assert.equal(title([system("turbo"), warm]), "Different in warmer weather: fresh air")
  assert.equal(title([warm, system("line", { verdict: "less" })]), "Changed: transmission. Different in warmer weather: fresh air")
  assert.equal(title([system("turbo"), { ...warm, weather: { ...warm.weather, enough: false } }]), "Changed: fresh air")
  for (const quiet of [silent, warm]) for (const id of Object.keys(VALUE)) assert.doesNotMatch(title([system(id), quiet]), /as always/)
}
assert.equal(title([system("turbo", { verdict: null }), system("cooler")]), "What can be compared runs as always")

const bound = (component, values) => {
  const view = { ...values }
  component.created?.call(view)
  for (const [name, method] of Object.entries(component.methods ?? {})) view[name] = method.bind(view)
  for (const [name, compute] of Object.entries(component.computed)) Object.defineProperty(view, name, { get: compute.bind(view) })
  return view
}
// The charts: every drive is a dot inside the frame, at its own day, the chosen one on top; weeks without a drive stay empty.
const gray = (item, index) => [item[0], item[1] * 1.3, index % 3 === 0]
for (const id of Object.keys(VALUE)) for (const count of [1, 2, 9, 40, 200]) for (const usually of [null, [VALUE[id] * .97, VALUE[id] * 1.03]]) for (const points of [system(id, {}, count).points, system(id, {}, count).points.map(gray)]) {
  const own = system(id, { points, usual: usually }), chart = bound(DriveDots, { system: own, cleanings: body().cleanings, chosen: 0 })
  assert.equal(chart.dots.length, count)
  assert.equal(chart.dots.at(-1).index, 0)
  for (const dot of chart.dots) assert.ok(dot.x >= 40 && dot.x <= 346 && dot.y >= 12 && dot.y <= 150, `${id} ${count} ${dot.x} ${dot.y}`)
  for (const line of chart.lines) assert.ok(line >= 46 && line <= 340)
  assert.equal(chart.lines.length > 0, id === "filter" && count > 20)
  assert.ok(chart.range.ticks.length >= 2 && chart.range.ticks.length <= 7, `${id} ${count} ${chart.range.ticks}`)
  const labels = chart.range.ticks.map(tick => chart.number(tick * chart.step, chart.digits))
  assert.equal(new Set(labels).size, labels.length, labels.join())
  assert.ok(!labels.every(label => /\.\d*0$/.test(label)), `${id} ${labels}: no digit too many`)
  for (const [index, label] of labels.entries()) assert.ok(Math.abs(Number(label.replaceAll(",", "")) - chart.range.ticks[index] * chart.step) < 1e-6, `${id} ${label}`)
  assert.ok(chart.ticks.every(tick => /^[A-Z][a-z]{2} \d+$/.test(chart.name(tick))), chart.ticks.map(chart.name).join())
  if (usually) assert.ok(chart.band.height >= 2 && chart.band.y >= 12 && chart.band.y + chart.band.height <= 152)
  const small = bound(Spark, { system: own })
  for (const dot of small.dots.dots) assert.ok(dot.x >= 4 && dot.x <= 80 && dot.y >= 4 && dot.y <= 26)
  assert.deepEqual(small.dots.dots.map(dot => dot.last).indexOf(true), count - 1)
}
{
  const points = [["2026-11-01", 94, true], ["2026-11-02", 95, true], ["2026-11-29", 96, true]], picked = []
  const chart = bound(DriveDots, { system: system("turbo", { points }), cleanings: [], chosen: 2, $emit: (_, index) => picked.push(index) }), at = chart.dots.slice().sort((a, b) => a.index - b.index).map(dot => dot.x)
  assert.ok((at[2] - at[1]) / (at[1] - at[0]) > 26.9 && (at[2] - at[1]) / (at[1] - at[0]) < 27.1)
  const box = { left: 10, top: 20, width: 712, height: 344 }, touch = (x, y) => chart.tap({ clientX: 10 + x * 2, clientY: 20 + y * 2, currentTarget: { getBoundingClientRect: () => box } })
  for (const dot of chart.dots) touch(dot.x + 3, dot.y - 3)
  assert.deepEqual(picked, chart.dots.map(dot => dot.index))
  touch(190, 80)
  assert.equal(picked.length, 3)
}

// The page
const view = (engine, changes = {}) => bound(EngineView, { data: answer(engine), open: null, chosen: null, ...changes })
assert.deepEqual(view(body()).rows.map(item => item[0]), MOMENTS.map(item => item[0]))
assert.deepEqual(view(body({ last: last({ pull: null, cruise: { ...moment, boost: null, turbo: null } }) })).rows.map(item => item[0]).includes("boost"), false)
assert.deepEqual(view(body({ last: last({ pull: null }) })).rows.length, MOMENTS.length)
assert.deepEqual(view(body({ last: last({ pull: null, cruise: null }) })).rows, [])
assert.deepEqual([view(body()).over, view(body({ last: last({ cruise: { ...moment, asked: 15406, rail: 15557 } }) })).over, view(body({ last: last({ pull: null, cruise: { ...moment, rail: null } }) })).over], [false, true, false])
assert.deepEqual(view(body()).best, [["Most boost", "32.9 psi", "Dec 2"], ["Fastest turbo", "120,000 rpm", "Nov 30"], ["Highest injection pressure", "29,522 psi", "Nov 2"]])
assert.equal(view(body()).about(system("turbo")), "Dec 9: 95,600 rpm. Compared with your first 30 drives with a value, Oct 31 to Nov 29, at 28 to 65 °F outside. The last 10 are like them. At 60 that stays fixed.")
assert.match(view(body(), { chosen: 0 }).about(system("turbo")), /^Oct 31: 94,800 rpm\. Compared with /)
const first = (drives, changes = {}) => ({ drives, from: "2026-10-31", until: "2026-12-05", ...changes })
assert.match(view(body()).about(system("turbo", { first: first(60), weather: null })), /Compared with your first 60 drives with a value, Oct 31 to Dec 5\. The last 10 are like them\.$/)
assert.equal(view(body()).about(system("turbo", { verdict: "more", change: .9, since: "2026-12-03" })), "Dec 9: 95,600 rpm. Compared with your first 30 drives with a value, Oct 31 to Nov 29, at 28 to 65 °F outside. The middle of the last 10 is 900 rpm faster, since about Dec 3. After a repair, an entry “Turbo speed” in the Service log starts it anew.")
assert.match(view(body()).about(system("cooler", { verdict: "less", change: -9, since: "2026-12-03", weather: { low: 28, high: 65, now: 91, other: "warmer", enough: false } })), /is 9 % worse, since about Dec 3\. It was warmer then, 91 °F, but by these drives that makes less\. After/)
assert.match(view(body()).about(system("rail", { verdict: "less", change: -60, since: "2026-12-03" })), /^Dec 9: 213 psi under\. Compared with .* outside\. The middle of the last 10 is 60 psi closer, since about Dec 3\. After a repair, an entry “Injection” in the Service log starts it anew\.$/)
assert.match(view(body()).about(system("turbo", { verdict: "less", change: -.9, since: "2026-12-03", weather: { low: 28, high: 65, now: 91, other: "warmer", enough: true } })), /outside\. The middle of the last 10 is 900 rpm slower, since about Dec 3\. It was warmer then, 91 °F, and that alone can be the reason\. After a repair, an entry “Turbo speed” in the Service log starts it anew\.$/)
assert.equal(view(body()).about(system("cooler", { verdict: null, first: null, usual: null }, 4)), "Nov 3: 89 %. It takes 25 drives to compare.")
assert.match(view(body()).about(system("filter", { verdict: null, first: null, usual: null }, 4)), /It takes 20 drives with it empty to compare\./)
assert.match(view(body()).about(system("cooler", { verdict: null, first: null, usual: null, anew: "2026-12-01" }, 40)), /It takes 25 drives to compare, from Dec 1 on\.$/)
assert.match(view(body()).about(system("cooler", { anew: "2026-12-01" })), /Compared with the first 30 drives with a value since the entry in the Service log, Oct 31 /)
assert.equal(view(body()).about(system("fluid", { silent: 12, day: "2026-11-30" })), "Dec 9: 73.1 psi. The last 12 drives over 8 miles have no value. Before, nearly all of them had one. Compared with your first 30 drives with a value, Oct 31 to Nov 29, at 28 to 65 °F outside.")
assert.match(view(body()).about(system("filter", { neverEmpty: { drives: 41, since: "2026-11-30" } })), /It wasn't empty in 41 drives over 8 miles since Nov 30\. Compared/)
assert.match(view(body()).about(system("filter", { points: [["2026-12-09", .8, false]] })), /^Dec 9: 0\.80 psi, filling up\. Compared with your first 30 drives with it empty, .* The last 10 are like them\. .* Empty, after each cleaning: 0\.58, 0\.57 psi\.$/)
assert.match(view(body()).about(system("converter")), /Over 50 mph it was locked 98% of the time in the last 10 drives\.$/)
for (const id of Object.keys(VALUE)) for (const verdict of ["same", "more", "less", null]) {
  const own = system(id, { verdict, change: verdict ? 1 : null, since: verdict && verdict !== "same" ? "2026-12-03" : null, first: verdict && first(30), usual: verdict && [1, 2] })
  assert.doesNotMatch(view(body()).about(own) + view(body()).what(own) + told(own), /undefined|null|NaN|—|=>|true|false/)
}
assert.match(view(body()).what(system("exhaust")), /45 °F outside/)
{ // One line open at a time, and another line starts at its newest drive again.
  const page = view(body())
  page.turn(system("turbo")); page.chosen = 3
  page.turn(system("cooler"))
  assert.deepEqual([page.open, page.chosen], ["cooler", null])
  page.turn(system("cooler"))
  assert.equal(page.open, null)
}

const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/engine.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /method: "POST"/, /latitude|longitude/, /should|warning/i, /localStorage/, /\bfetch\(/]) assert.doesNotMatch(source, loud)
for (const part of ["'/truck/engine'", "EnginePage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/engine"'))
assert.ok(read("../web/index.html").includes("css/engine.css"))
assert.equal(EnginePage.name, "EnginePage")
const styles = read("../web/css/engine.css") + read("../web/css/long-trip.css") + read("../web/css/truck-pages.css") + read("../web/css/trips.css")
assert.deepEqual([...new Set([...source.matchAll(/gx-(?:engine|long|facts|trips)(?:__[a-z]+)?/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
// A change has no color of its own: nothing here looks at the verdict but the words.
assert.doesNotMatch(source.match(/template: `\n[\s\S]*?`,\n}/)[0], /verdict/)
