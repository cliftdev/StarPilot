import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { HillLines, HillsPage, HillsView, WAYS, feet, from, gearOf, gearShare, key, ranked, slowing, validHills, withTow } from "../web/js/hills.js"

const line = (total, miles, count = 12) => Array.from({ length: count }, (_, index) => [Math.round(miles * 10 * (index + 1) / count) / 10, Math.round(total * (index + 1) / count), 60 + index, 160 + index])
const hill = (id, total, miles, steepest, changes = {}) => ({ id, day: "2026-12-17", time: "14:05", tow: false, trailer: null, feet: total, miles, steepest, average: 3.4, seconds: 753, standing: 0, rpm: 2024, mph: 74, speeds: [64, 78], gear: 6,
  gears: [0, 0, 0, 0, 4, 749], coolantF: [189, 192], oilF: [154, 181], transmissionF: [120, 160], slowed: { foot: 0, cruiseBrakes: 7, exhaust: 92, noFuel: 300, cruise: 751 }, line: line(total, miles), times: 1, again: [], ...changes })
const nothing = { coolantF: [null, null], oilF: [null, null], transmissionF: [null, null], speeds: [null, null] }
const bare = (id, total, changes = {}) => hill(id, total, 1, 2.6, { time: null, standing: null, rpm: null, mph: null, gear: null, gears: null, ...nothing, slowed: { foot: null, cruiseBrakes: null, exhaust: null, noFuel: null, cruise: null },
  line: line(total, 1, 1).map(point => [point[0], point[1], null, null]), ...changes })
const again = { id: "x", day: "2026-11-02", time: "07:10", tow: true, trailer: "Boat", seconds: 196, mph: 56, gear: 5, transmissionF: 205 }
const body = (hills = [hill("a", 2730, 15.2, 5.9), hill("b", 690, 2.7, 6.3), hill("c", 320, 17, 2, { times: 2, again: [again] }), hill("d", -2740, 15.4, 6.2), hill("e", 350, 2, 4, { tow: true, trailer: "Boat" })], changes = {}) =>
  ({ limits: { feet: 120, half: .5 }, count: hills.length, miles: 835, seen: { drives: 80, miles: 752.4, towMiles: 40 }, hills, ...changes })
const answer = (hills = body(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", hills, ...changes })

for (const good of [answer(), answer(body([])), answer(null, { since: null, until: null }), answer(body([bare("a", 130)]))]) assert.equal(validHills(good), true)
for (const broken of [answer(body([hill("a", "130", 1, 2)])), answer(body([hill("a", 130, 1, 2, { line: [] })])), answer(body([hill("a", 130, 1, 2, { line: [[.1, 20, 60]] })])), answer(body([hill("a", 130, 1, 2, { line: [[.1, null, 60, 160]] })])),
  answer(body([hill("a", 130, 1, 2, { speeds: [64] })])), answer(body([hill("a", 130, 1, 2, { seconds: 0 })])), answer(body([hill("a", 130, 1, 2, { slowed: { foot: 1 } })])), answer(body([], { seen: null })), answer(body(), { since: null }), null]) assert.equal(validHills(broken), false)

// Words: feet in tens, what never happened is "never", what nobody saw is a dash.
assert.deepEqual([2728, -2740, 124, -125, 126].map(feet), ["2,730", "2,740", "120", "130", "130"])
assert.deepEqual([gearOf({ gear: 6 }), gearOf({ gear: 1 }), gearOf({ gear: null })], ["6th", "1st", "—"])
assert.deepEqual([gearShare(hill("a", 300, 2, 3)), gearShare({ gear: 5, gears: [0, 0, 0, 0, 67, 33] }), gearShare({ gear: null, gears: null })], ["99% of it", "67% of it", ""])
assert.deepEqual([from([120, 160]), from([171, 171]), from([null, 160]), from([null, null])], ["from 120", "from 171", "", ""])
assert.deepEqual([withTow({ tow: false, trailer: null }), withTow({ tow: true, trailer: null }), withTow({ tow: true, trailer: "Boat" })], ["", "tow/haul", "Boat"])
assert.deepEqual(slowing(hill("a", -300, 2, 3)), [["Foot on the brake", "never", ""], ["Cruise braked", "7 s", "1% of the time"], ["Exhaust brake", "92 s", "12% of the time"], ["Rolling without fuel", "5:00", "40% of the time"]])
assert.deepEqual(slowing(bare("a", -130)).map(item => item.slice(1)), Array(4).fill(["—", ""]))
assert.equal(slowing(hill("a", -300, 2, 3, { slowed: { foot: 1, cruiseBrakes: 0, exhaust: 0, noFuel: 0, cruise: 0 } }))[0][2], "1% of the time") // never 0% of something that happened

const bound = (component, values) => {
  const view = { ...values }
  for (const [name, method] of Object.entries(component.methods ?? {})) view[name] = method.bind(view)
  for (const [name, compute] of Object.entries(component.computed)) Object.defineProperty(view, name, { get: compute.bind(view) })
  return view
}
// The charts: everything is inside its own frame, up or down, large or small, and each has its own scale with few lines.
for (const item of [hill("a", 2730, 15.2, 6), hill("b", -2740, 15.4, 6), hill("c", 120, .3, 4, { line: line(120, .3, 3) }), hill("d", 9000, 60, 6), hill("e", -124, 1.3, 3), bare("f", 130), bare("g", -130)]) {
  const chart = bound(HillLines, { hill: item, touched: null })
  assert.equal(chart.panels.length, item.mph === null ? 1 : 3)
  for (const panel of chart.panels) {
    assert.doesNotMatch(panel.path + panel.fill, /NaN|undefined|Infinity/)
    for (const [, x, y] of panel.path.matchAll(/[ML]([\d.-]+) ([\d.-]+)/g)) assert.ok(x >= 40 && x <= 346 && y >= panel.top - .1 && y <= panel.bottom + .1, `${item.id} ${panel.name} ${x} ${y}`)
    assert.ok(panel.ticks.length >= 2 && panel.ticks.length <= 4, `${item.id} ${panel.name} ${panel.ticks.length}`)
  }
  const first = chart.panels[0].path.match(/^M([\d.-]+) ([\d.-]+)/), heights = [...chart.panels[0].path.matchAll(/ ([\d.-]+)/g)].map(match => Number(match[1]))
  assert.equal(Number(first[1]), 40)
  assert.ok(item.feet > 0 ? heights[0] === 92 && heights.at(-1) < 92 : heights[0] < 92 && heights.at(-1) === 92)
  assert.ok(chart.miles.length >= 2 && chart.miles.length <= 7 && chart.miles.every(tick => chart.x(tick.mile) <= 346.5))
}
{ // a minute without a temperature is a gap in the line, never a line to zero
  const item = hill("h", 300, 2.4, 4), chart = () => bound(HillLines, { hill: item, touched: null }).panels[2].path
  assert.equal(chart().match(/M/g).length, 1)
  item.line[5][3] = null
  assert.deepEqual([chart().match(/M/g).length, chart().match(/L/g).length], [2, 9])
}
// A tap anywhere takes the piece of the way under it, twice the same one, and its numbers.
{
  const chart = bound(HillLines, { hill: hill("b", -2740, 15.4, 6), touched: null }), box = { left: 10, top: 20, width: 712, height: 540 }
  const tap = x => chart.touch({ clientX: 10 + x * 2, clientY: 200, currentTarget: { getBoundingClientRect: () => box } })
  assert.equal(chart.at, null)
  for (const [x, index] of [[0, 0], [41, 0], [200, 6], [200, 6], [346, 11], [356, 11]]) {
    tap(x)
    assert.equal(chart.touched, index, `at ${x}`)
    assert.equal(chart.at.dots.length, 3)
    assert.ok(chart.at.dots.every(dot => dot[0] === chart.at.x && dot[1] >= 20 && dot[1] <= 248))
  }
  assert.equal(chart.at.text, "After 15.4 mi: 0 ft above the bottom, 71 mph, 171 °F")
  assert.equal(bound(HillLines, { hill: bare("f", 130), touched: 0 }).at.text, "After 1.0 mi: 130 ft above the bottom")
}

// The page: climbs and descents, and tow/haul never among the others.
const view = (hills = body(), changes = {}) => bound(HillsView, { data: answer(hills), up: true, by: "feet", chosen: null, all: [], ways: WAYS, $refs: {}, ...changes })
const ids = list => list.hills.map(item => item.id)
assert.deepEqual(view().lists.map(ids), [["a", "b", "c"], ["e"]])
assert.deepEqual(view(body(), { by: "miles" }).lists.map(ids), [["c", "a", "b"], ["e"]])
assert.deepEqual(view(body(), { by: "steepest" }).lists.map(ids), [["b", "a", "c"], ["e"]])
assert.deepEqual(view(body(), { up: false }).lists.map(ids), [["d"], []])
assert.deepEqual(ranked([hill("s", -130, 1, 3), hill("t", -900, 1, 3)], "steepest").map(item => item.id), ["t", "s"])
assert.equal(view().hill.id, "a")
assert.equal(view(body(), { by: "steepest" }).hill.id, "b")
assert.equal(view(body(), { chosen: key(body().hills[2]) }).hill.id, "c")
assert.equal(view(body(), { chosen: "gone" }).hill.id, "a")
assert.equal(view(body([hill("e", 350, 2, 4, { tow: true })])).hill.id, "e")
assert.equal(view(body([hill("a", 350, 2, 4)]), { up: false }).hill, null)
{ // two hills of one drive can't be mixed up, and turning to the descents forgets what was chosen
  const two = body([hill("a", 350, 2, 4), hill("a", 150, 1, 3, { time: "15:00" })]), page = view(two)
  page.choose(two.hills[1])
  assert.equal(page.hill.feet, 150)
  page.turn(false)
  assert.equal(page.hill, null)
  page.turn(true)
  assert.equal(page.hill.feet, 350)
  const twins = body([hill("a", 350, 2, 4), hill("a", 350, 2, 4, { time: "15:00" })]), other = view(twins)
  other.choose(twins.hills[1])
  assert.equal(other.hill.time, "15:00")
}
assert.deepEqual(view().lists.map(list => view().none(list)), ["No climb of 120 feet or more yet.", "No climb of 120 feet or more in 40 miles with tow/haul on."])
assert.equal(view(body([], { seen: { drives: 1, miles: 9, towMiles: 0 } }), { up: false }).none({ tow: true }), "No miles with tow/haul on yet.")
assert.deepEqual([view().changes, view(body([bare("a", 130)])).changes ?? false, view(body([hill("a", 130, 1, 2, { gears: [0, 0, 0, 0, 33, 67] })])).changes], [false, false, true])
{
  const many = body(Array.from({ length: 30 }, (_, index) => hill("h" + index, 130 + index, 1, 2))), page = view(many)
  assert.equal(page.shown(page.lists[0]).length, 10)
  page.all = [false]
  assert.equal(page.shown(page.lists[0]).length, 30)
}

// The words: only what was measured. Two roads can be of one size.
{
  const words = HillsView.template.replaceAll(/\s+/g, " ")
  assert.match(words, /\{\{ hill\.times \}\} \{\{ word \}\}s of about the same size/)
  assert.doesNotMatch(words, /times a|same hill|the same road<|right within about 30/)
  for (const part of ["Without GPS near both ends it isn't listed", "nine out of ten were within 22 feet, and within 1% on the steepest half mile", "The worst was 75 feet off", "They can be on different roads"]) assert.ok(words.includes(part), part)
}

const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/hills.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /method: "POST"/, /latitude|longitude/, /should|warning|too hot|careful/i]) assert.doesNotMatch(source, loud)
for (const part of ["'/truck/hills'", "HillsPage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/hills"'))
assert.equal(HillsPage.name, "HillsPage")
const styles = read("../web/css/long-trip.css") + read("../web/css/truck-pages.css") + read("../web/css/trips.css")
assert.deepEqual([...new Set([...source.matchAll(/gx-(?:long|facts|trips|hills)(?:__[a-z]+)?/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
