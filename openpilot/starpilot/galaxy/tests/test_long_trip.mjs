import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { LINES, LongTripPage, LongTripView, RoadLine, heat, hundreds, slope, spell, stops, validLongTrips } from "../web/js/long-trip.js"

const stop = (mile, changes = {}) => ({ mile, seconds: 600, time: "09:10", filled: null, running: false, ...changes })
const leg = (mile, changes = {}) => ({ day: "2026-12-17", time: "08:00", mile, miles: 60, seconds: 3600, idleSeconds: 60, towMiles: 0, trailer: null, gallons: 4, mpg: 15, cost: null,
  coolant: 200, oil: 205, transmission: 180, stops: [], stop: stop(mile + 60), ...changes })
const row = (id, changes = {}) => ({ id, first: "2026-12-17", last: "2026-12-18", miles: 120, legs: 2, towMiles: 30, gallons: 8, mpg: 15, cost: null, ...changes })
const line = Array.from({ length: 20 }, (_, index) => [(index + 1) * 6, null, 60, 190 + index, 170, index > 9 ? 1 : 0])
const shown = (changes = {}) => ({ ...row("a"), start: "08:00", end: "11:00", missingMiles: 0, movingSeconds: 7000, standingSeconds: 3800, idleSeconds: 120, filled: 22,
  tow: { miles: 30, mpg: 11, without: 16.2 }, hottest: { coolant: { value: 209, mile: 120, from: 60, to: 120 }, oil: { value: 212, mile: null, from: 0, to: 60 }, transmission: null },
  road: { lowFeet: null, highFeet: null, up: [6.4, 23.8], down: [-5.6, 33], climb: null, descent: [12.6, -3.7, 32.5] }, driver: null, marks: [{ drive: "x", mile: 4.2, time: null }],
  rows: [leg(0, { stops: [stop(20, { running: true, filled: 22 })] }), leg(60, { stop: null })], line, ...changes })
const page = (changes = {}) => ({ needed: { miles: 100, stretch: 50 }, trips: [row("a")], days: [row("b")], shown: shown(), ...changes })
const answer = (longtrips = page(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", longtrips, ...changes })

assert.equal(validLongTrips(answer()), true)
assert.equal(validLongTrips(answer(null, { since: null, until: null })), true)
assert.equal(validLongTrips(answer(page({ trips: [], days: [], shown: null }))), true)
for (const broken of [answer(null), answer(page({ trips: null })), answer(page({ shown: shown({ rows: [] }) })), answer(page({ shown: shown({ line: [[1, 2]] }) })), answer(page({ shown: shown({ miles: "1" }) })),
  answer(page({ shown: shown({ road: { ...shown().road, up: [1] } }) })), { ...answer(), schemaVersion: 2 }, null]) assert.equal(validLongTrips(broken), false)

// Words
assert.deepEqual([spell(20), spell(600), spell(7300), spell(null)], ["1 min", "10 min", "2 h 2 min", ""])
assert.deepEqual([heat({ mile: 23.6 }), heat({ mile: null, from: 10.2, to: 40.4 }), heat(null)], ["at mile 24", "mile 10 to 40", ""])
assert.deepEqual([slope([6.4, 23]), slope([-5.6, 33]), slope([12.6, -3.7, 32.5]), slope(null), hundreds(8040)], ["6%", "6%", "4%", "—", "8,000"])
assert.deepEqual(stops(shown()).map(item => [item.stops.map(own => own.number), item.stop?.number]), [[[1], 2], [[], undefined]])

// The chart
const own = { ...RoadLine.props, trip: shown(), line: LINES[1], stops: [stop(20), stop(21), stop(60)].map((item, index) => ({ ...item, number: index + 1 })), points: [] }
const bound = (component, values) => {
  const view = { ...values }
  for (const [name, method] of Object.entries(component.methods ?? {})) view[name] = method.bind(view)
  for (const [name, compute] of Object.entries(component.computed)) Object.defineProperty(view, name, { get: compute.bind(view) })
  return view
}
const chart = bound(RoadLine, own)
assert.deepEqual(chart.towed, [{ from: 60, to: 120 }])
assert.deepEqual(chart.pins.map(pin => pin.clear), [true, false, true])
assert.ok(chart.range.high - chart.range.low >= 40, "a steady speed stays a calm line")
assert.ok(chart.miles.length <= 7)
assert.doesNotMatch(chart.path, /NaN/)
const gap = bound(RoadLine, { ...own, trip: shown({ line: line.map((point, index) => index === 5 ? [36, null, null, null, null, 0] : point) }) })
assert.equal(gap.path.match(/M/g).length, 2)

// What isn't known has no button, and height is one of those.
const view = bound(LongTripView, { data: answer(), chosen: "height" })
assert.deepEqual(view.lines.map(item => item.id), ["speed", "coolant", "transmission"])
assert.equal(view.line.id, "speed")
assert.deepEqual(view.lists.map(item => item[0]), ["Long trips", "Other long days"])
assert.deepEqual(bound(LongTripView, { data: answer(page({ trips: [] })), chosen: "height" }).lists.map(item => item[0]), ["Longest days"])
assert.deepEqual(bound(LongTripView, { data: answer(), chosen: "coolant" }).points, [{ name: "209°", mile: 120, value: 209 }])

// Drawn: the grades are there without a height, and only what is known.
{
  const { compile } = await import("../web/vendor/vue/vue.esm-browser.js")
  const text = node => typeof node === "string" ? node : Array.isArray(node) ? node.map(text).join(" ") : node && node.children ? text(node.children) : ""
  const draw = trip => text(compile(LongTripView.template.match(/<section v-if="trip\.road\.up[^]*?<\/section>/)[0], { decodeEntities: value => value })({ ...LongTripView.methods, trip }, []))
  const drawn = draw(shown())
  assert.match(drawn, /Steepest up.*6%.*at mile 24.*Steepest down.*6%.*at mile 33.*Longest downhill.*12\.6 mi.*4% from mile 33/s)
  assert.doesNotMatch(drawn, /Height|Longest climb/)
  assert.match(draw(shown({ road: { ...shown().road, lowFeet: 5180, highFeet: 8040 } })), /8,000 ft.*lowest 5,200 ft/s)
  assert.doesNotMatch(draw(shown({ road: { ...shown().road, up: null, down: null } })), /Steepest|Grades/)
}

// Quiet, reachable, and nothing about places.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8")
const source = read("../web/js/long-trip.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /latitude|longitude/]) assert.doesNotMatch(source, loud)
assert.match(read("../web/index.html"), /css\/long-trip\.css/)
for (const part of ["'/truck/longtrips'", "'/truck/longtrips/'", "LongTripPage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/longtrips"'))
assert.equal(LongTripPage.props.trip.default, "")
const classes = new Set([...source.matchAll(/gx-long__[a-z]+/g)].map(match => match[0])), styles = read("../web/css/long-trip.css")
assert.deepEqual([...classes].filter(name => !styles.includes("." + name)), [])
