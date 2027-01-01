import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
globalThis.location = { hash: "#/" }
const { EngineLive, TILES, tiles, validEngineLive } = await import("../web/js/engine-live.js")
const { DashboardFeed, DashboardPage, DashboardView, GONE_MS, OLD_MS, validateDashboard } = await import("../web/js/dashboard.js")

const engine = (changes = {}) => ({ heard: true, values: { boost: 7.6, turbo: 61.3, exhaust: 16.9, exhaustF: 383, rail: 17497, asked: 17739, line: 111, transmissionF: 171, ...changes.values },
  usual: { boost: [3.6, 7.4], turbo: [46, 63], exhaust: [7.5, 15.6], exhaustF: [310, 386], rail: [16809, 18819], line: [95, 156], transmissionF: [144, 179], ...changes.usual }, ...Object.fromEntries(Object.entries(changes).filter(([key]) => !["values", "usual"].includes(key))) })
const nothing = Object.fromEntries(TILES.map(({ id }) => [id, null]))
const quiet = heard => engine({ heard, values: { ...nothing, asked: null }, usual: nothing })

// Seven numbers as they are read at a glance
assert.deepEqual(tiles(engine()).map(item => [item.name, item.text, item.unit, item.more].filter(Boolean).join(" ")),
  ["Boost 8 psi", "Turbo speed 61 k rpm", "Exhaust pressure 17 psi", "Exhaust temp 383 °F behind the turbo", "Fuel rail 17.5 k psi asked 17.7", "Trans pressure 111 psi", "Trans temp 171 °F"])
// The mark and the band lie on the same scale and never leave the bar.
{
  const [boost] = tiles(engine()), ends = tiles(engine({ values: { boost: 40, turbo: 0, line: 248, transmissionF: 20 }, usual: { boost: [20, 40] } }))
  assert.deepEqual([boost.at, boost.band.from, boost.band.to].map(value => Math.round(value * 10) / 10), [23, 10.9, 22.4])
  assert.deepEqual([ends[0].at, ends[0].band.to, ends[1].at, ends[5].at, ends[5].text, ends[6].at, ends[6].text], [100, 100, 0, 100, "248", 0, "20"])
}
// The ends of each bar: what 93 drives showed
assert.deepEqual(Object.fromEntries(TILES.map(({ id, from, to }) => [id, [from, to]])),
  { boost: [0, 33], turbo: [0, 120], exhaust: [0, 60], exhaustF: [50, 600], rail: [5000, 30000], line: [50, 175], transmissionF: [50, 200] })
// What isn't known is a dash, without a mark or a band, one by one or all of it. A zero is a zero.
assert.deepEqual([tiles(engine({ values: { boost: null } }))[0], tiles(engine({ values: { boost: 0 } }))[0].text], [{ id: "boost", name: "Boost", unit: "psi", wide: false, text: "—", at: null, band: null, more: "" }, "0"])
for (const none of [null, quiet(null), quiet(false)]) assert.ok(tiles(none).every(item => item.text === "—" && item.at === null && item.band === null && !/asked/.test(item.more)))
assert.equal(tiles(engine({ values: { asked: null }, usual: { rail: null } }))[4].more, "")

// The line under them says what the gray is, or why there is nothing.
const view = props => { const self = { engine: null, note: "", ...props }; for (const [name, get] of Object.entries(EngineLive.computed)) Object.defineProperty(self, name, { get: () => get.call(self) }); return self }
assert.deepEqual([view({ engine: engine() }), view({}), view({ engine: quiet(null) }), view({ note: "No connection" }), view({ engine: engine(), note: "Old values" })].map(shown => [shown.line, shown.silent]),
  [["Gray: usual on earlier drives", false], ["Listening for the gauge", false], ["Listening for the gauge", false], ["No connection", false], ["Old values", false]])
assert.deepEqual([view({ engine: quiet(false) }).silent, view({ engine: quiet(false), note: "The truck is off" }).silent], [true, false])
// It looks the same whatever a number does: no class, color or role that depends on a value.
assert.doesNotMatch(EngineLive.template, /:class="(?!\{ 'is-wide': item\.wide \}")|role="(alert|status)"|aria-live|color/)
assert.doesNotMatch(readFileSync(new URL("../web/css/engine-live.css", import.meta.url), "utf8"), /--dash-(warn|openpilot|cruise|ahead)|\bred\b|orange|animation/)

// Anything odd costs this page its values and nothing else of the Dashboard.
for (const right of [null, engine(), quiet(null), quiet(false), engine({ usual: { boost: null } })]) assert.equal(validEngineLive(right), true)
for (const wrong of [undefined, 5, {}, engine({ heard: 1 }), engine({ values: { boost: "7" } }), engine({ values: { asked: undefined } }), engine({ usual: { boost: [1] } }), engine({ usual: { boost: [5, 1] } }), engine({ usual: { boost: [1, "2"] } }), engine({ usual: undefined }), { ...engine(), values: null }, { ...engine(), usual: null }])
  assert.equal(Boolean(validEngineLive(wrong)), wrong !== undefined && JSON.stringify(wrong) === JSON.stringify(engine()), JSON.stringify(wrong))
// One takes two places, so that seven leave no hole beside each other, two or four in a row.
assert.deepEqual(TILES.filter(({ wide }) => wide).map(({ id }) => id), ["rail"])
for (const row of [2, 4]) { let place = 0; for (const { wide } of TILES) { assert.ok(!wide || place % row + 2 <= row); place += wide ? 2 : 1 } assert.equal(place % row, 0) }
// The names the comma sends
const source = readFileSync(new URL("../engine_live.py", import.meta.url), "utf8")
assert.deepEqual(source.match(/DIGITS = \{([^}]*)\}/)[1].match(/[a-zA-Z]+/g).sort(), [...TILES.map(({ id }) => id), "asked"].sort())

// The feed: asked for only while the page is in sight, and gone at once with the phone asleep.
{
  const truckValues = Object.fromEntries(["speedMph", "engineRpm", "torqueLbFt", "horsepower", "boostPsi", "coolantF", "intakeF", "outsideF", "batteryVolts", "fuelGallons", "rangeMiles", "economyMpg",
    "cruiseSetMph", "gear", "tiresPsi", "towHaul", "exhaustBrake", "cruise", "doorsOpen", "locked"].map(key => [key, null]))
  const keys = readFileSync(new URL("../truck_rows.py", import.meta.url), "utf8").match(/ROW_KEYS = \(([^)]*)\)/)[1].match(/\w+/g), row = ms => ({ ...Object.fromEntries(keys.map(key => [key, null])), ms })
  const reply = (rows, more = {}) => ({ schemaVersion: 1, state: "current", values: truckValues, rows, ...more })
  assert.deepEqual([validateDashboard(reply([row(1)], { engine: engine() })).engine, validateDashboard(reply([row(1)])).engine, validateDashboard(reply([row(1)], { engine: { heard: "yes" } })).engine], [engine(), null, null])
  let clock = 0, answer = () => reply([]), timers = []
  const urls = [], states = [], settle = async () => { for (let turn = 0; turn < 10; turn++) await null }
  const feed = new DashboardFeed({ publish: state => states.push(state), now: () => clock, later: (fn, ms) => { const timer = { fn, at: clock + ms }; timers.push(timer); return timer }, cancel: timer => { timers = timers.filter(item => item !== timer) },
    fetcher: async url => { urls.push(url); const body = answer(); if (!body) throw new Error("lost"); return { ok: true, status: 200, json: async () => body } } })
  const advance = async ms => { const end = clock + ms; for (;;) { const next = timers.filter(timer => timer.at <= end).sort((a, b) => a.at - b.at)[0]; if (!next) break; clock = next.at; timers = timers.filter(timer => timer !== next); next.fn(); await settle() } clock = end }
  let ms = 1000
  answer = () => reply([row(ms += 100), row(ms += 100)], feed.engineSeen ? { engine: engine() } : {})
  feed.start(); await settle()
  assert.deepEqual([urls.at(-1).includes("engine"), feed.engine], [false, null])
  feed.engineSeen = true; await advance(600)
  assert.match(urls.at(-1), /dashboard\?after=\d+&engine=1$/)
  assert.deepEqual(feed.engine, engine())
  feed.truck = true; await advance(600); assert.match(urls.at(-1), /after=\d+&filter=1&engine=1$/); feed.truck = false
  // The connection is lost: gray after two seconds, gone after four. The page is told by the age alone.
  answer = () => null; await advance(OLD_MS + 600); assert.equal(states.at(-1).age, OLD_MS); await advance(GONE_MS); assert.equal(states.at(-1).age, GONE_MS)
  const shown = age => { const gone = DashboardView.computed.gone.call({ age }); return { gone, old: DashboardView.computed.old.call({ age, gone }) } }
  assert.deepEqual([0, OLD_MS, GONE_MS].map(age => shown(age)), [{ gone: false, old: false }, { gone: false, old: true }, { gone: true, old: false }])
  // It comes back by itself.
  answer = () => reply([row(ms += 100)], { engine: engine({ values: { line: 50 } }) }); await advance(1200); assert.deepEqual([feed.engine.values.line, states.at(-1).age], [50, 0])
  feed.stop(); feed.start(); assert.equal(feed.engine, null) // the phone slept
  await settle(); feed.engineSeen = false; answer = () => reply([row(ms += 100)]); await advance(600)
  assert.deepEqual([feed.engine, urls.at(-1).includes("engine")], [null, false])
  feed.stop()
}
// In the page: dashes when the connection is gone, and only its own view asks.
assert.match(DashboardView.template, /<main v-if="page === 'engine'" class="dp-engine"><EngineLive :engine="gone \? null : engineLive" :note="gone \? note : old \? 'Old values' : ''" @seen="\$emit\('engineSeen', \$event\)" \/><\/main>/)
assert.match(DashboardPage.template, /:engine-live="feed\.engine"[^>]*@engine-seen="feed\.engineSeen = \$event"/)
{
  const told = [], self = { $emit: (...what) => told.push(what) }
  EngineLive.mounted.call(self); EngineLive.beforeUnmount.call(self)
  assert.deepEqual(told, [["seen", true], ["seen", false]])
}
console.log("engine live: ok")
