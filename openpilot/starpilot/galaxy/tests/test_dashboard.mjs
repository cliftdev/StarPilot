import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
globalThis.location = { hash: "#/" }
const { ASK_MS, DashboardFeed, DashboardPage, DashboardView, GONE_MS, OLD_MS, PAGES, PHONE, calm, closing, driving, lane, filterRows, shortDriving, milesLeft, steadyDriving, validFilter, validRange, validateDashboard } = await import("../web/js/dashboard.js")
const { KeepAwake } = await import("../web/js/keep-awake.js")
const { TIRES_PROVEN, tireName } = await import("../web/js/truck.js")

const row = { cruise: "active", autoPedals: "openpilot", steers: true, youGas: 0, youBrake: 0 }
const say = changes => { const state = driving({ ...row, ...changes }); return `${state.word}|${state.line}|${shortDriving(state)}|${state.part ? "outlined" : "filled"}` }
assert.equal(say({}), "openpilot|Steering, gas and brake|Steering, gas and brake|filled")
assert.equal(say({ youGas: 20 }), "openpilot|Steering only. You're on the gas|Steering only|outlined")
assert.equal(say({ autoPedals: "cruise" }), "openpilot|Steering only. Truck's cruise does gas and brake|Steering only|outlined")
assert.equal(say({ cruise: "off", autoPedals: null }), "openpilot|Steering only. You do gas and brake|Steering only|outlined")
assert.equal(say({ steers: false }), "openpilot|Gas and brake only. You steer|Gas and brake only|outlined")
assert.equal(say({ steers: false, autoPedals: "cruise" }), "Truck's cruise|Gas and brake. You steer|You steer|outlined")
assert.equal(say({ steers: false, cruise: "ready", autoPedals: null }), "You|Cruise is ready|Cruise is ready|outlined")
assert.equal(say({ steers: false, cruise: "off", autoPedals: null }), "You|Cruise is off|Cruise is off|outlined")
// Unknown stays unknown: never "You" because something is missing.
for (const missing of [null, {}, { ...row, steers: null }, { ...row, cruise: null }, { ...row, autoPedals: null }]) assert.equal(driving(missing).word, "—", JSON.stringify(missing))
// Filled only when openpilot does all of it.
for (const steers of [true, false]) for (const cruise of ["off", "ready", "active"]) for (const autoPedals of ["openpilot", "cruise"]) for (const youGas of [0, 30]) {
  const state = driving({ steers, cruise, autoPedals: cruise === "active" ? autoPedals : null, youGas })
  assert.equal(!state.part, steers && cruise === "active" && autoPedals === "openpilot" && !youGas)
}
// A change of 0.4 s doesn't show, one of 0.5 s does.
const many = (count, changes) => Array.from({ length: count }, () => ({ ...row, ...changes }))
assert.equal(steadyDriving([...many(20), ...many(4, { autoPedals: "cruise" })]).line, "Steering, gas and brake")
assert.match(steadyDriving([...many(20), ...many(5, { autoPedals: "cruise" })]).line, /Truck's cruise/)
assert.equal(steadyDriving(many(2)).word, "openpilot")
// Means over half a second; a car lost for a moment stays that long, a lost engine value doesn't.
assert.equal(calm([{ aheadFt: 100 }, { aheadFt: 104 }]).aheadFt, 102)
assert.equal(calm([{ aheadFt: 100, engineRpm: 900 }, { aheadFt: null, engineRpm: null }]).aheadFt, 100)
assert.equal(calm([{ aheadFt: 100, engineRpm: 900 }, { aheadFt: null, engineRpm: null }]).engineRpm, null)
assert.equal(calm([]), null)
assert.deepEqual([-3, .4, 12, null].map(closingMph => closing({ closingMph })), ["Pulling away 3 mph", "Same speed", "Closing 12 mph", "—"])
assert.deepEqual([[80, 60], [60, 80], [70, 69], [null, 70]].map(([laneLeftIn, laneRightIn]) => lane({ laneLeftIn, laneRightIn })?.text),
  ["10 in right of center", "10 in left of center", "Centered in the lane", undefined])
assert.deepEqual([OLD_MS, GONE_MS, ASK_MS, PAGES.map(([id]) => id)], [2000, 4000, 500, ["drive", "charts", "truck", "engine"]])

// What the page computes, without a browser.
const view = (props, data = {}) => {
  const self = { age: 0, tick: 1, note: "No connection", look: "", history: [], cursor: null, phone: true, page: "drive", bright: false, ...data, ...props }
  for (const [name, get] of Object.entries(DashboardView.computed)) Object.defineProperty(self, name, { get: () => get.call(self) })
  return self
}
const values = { speedMph: 57.4, cruiseSetMph: 70, gear: "D5", engineRpm: 1500, torqueLbFt: 200, horsepower: 60, boostPsi: 7.2, coolantF: 192, intakeF: 100, outsideF: 60, batteryVolts: 13.9,
  fuelGallons: 28, rangeMiles: 390, economyMpg: 14.2, tiresPsi: [56, 57, 61, 61], towHaul: true, exhaustBrake: false, doorsOpen: [], locked: true, autoGas: 30, autoBrake: 0, aheadFt: 182, gapS: 2.1, closingMph: 3 }
const full = Array.from({ length: 10 }, (_, index) => ({ ...row, ...values, t: index / 10 }))
{
  const now = view({ history: full })
  assert.deepEqual([now.whoShort, now.value.boost.value, now.value.coolant.value, now.value.exhaust.value, now.value.tow.value, now.ahead.feet, now.ahead.gap],
    ["Steering, gas and brake", "7", "192", "Off", "On", "182", "2.1"])
  assert.deepEqual(now.bars.map(bar => [bar.label, bar.by, bar.height]), [["Brake", "openpilot", 0], ["Gas", "openpilot", 30]])
  const mine = view({ history: full.map(item => ({ ...item, youGas: 40 })) })
  assert.deepEqual(mine.bars.map(bar => [bar.by, bar.height]), [["openpilot", 0], ["you", 40]])
  const old = view({ history: full, age: OLD_MS }), gone = view({ history: full, age: GONE_MS, note: "The truck is off" })
  assert.deepEqual([old.old, old.gone, old.whoShort, old.value.boost.value], [true, false, "Old values", "7"])
  assert.deepEqual([gone.old, gone.gone, gone.who.word, gone.whoShort, gone.value.boost.value, gone.ahead.seen, gone.truck.lock, gone.truck.wheels.map(wheel => wheel.psi).join(""), gone.steering.text, gone.lane],
    [false, true, "—", "The truck is off", "—", false, "—", "————", "—", null])
  assert.ok(gone.bars.every(bar => bar.height === 0) && gone.more.every(item => item.value === "—"))
  // Four tires in the truck's own order. Places only once they are proven, by one constant for the dashboard and the trip log.
  assert.deepEqual(now.truck.wheels, [{ name: "Front left", psi: "56", x: 10, y: 58 }, { name: "Front right", psi: "57", x: 110, y: 58 }, { name: "Rear left", psi: "61", x: 10, y: 170 }, { name: "Rear right", psi: "61", x: 110, y: 170 }])
  assert.deepEqual([DashboardView.props.tiresProven.default, tireName(3), tireName(3, true), tireName(0, false), tireName(0, true)], [TIRES_PROVEN, TIRES_PROVEN ? "Rear right" : "Tire 4", "Rear right", "Tire 1", "Front left"])
  assert.equal(DashboardView.template.match(/<g v-if="tiresProven" class="psi">/g).length, 2)
  assert.equal(DashboardView.template.match(/<p v-if="tiresProven"[^\n]*\n\s*<p v-else>[^\n]*Which wheel is which isn't known yet/g).length, 2)
  // Night and day by the phone's own setting.
  assert.deepEqual([view({}).day, view({}, { bright: true }).day, view({ look: "night" }, { bright: true }).day], [false, true, false])
}
// Miles left: one number as the truck is now, and the other case in two words, on the page Truck. The same when it is low: no class, no color, no word more.
{
  const one = (kind, miles) => ({ with: kind, miles, low: 1, high: 2, mpg: 12 }), range = (now, other, unknown = null) => ({ gallons: 20, now, other, unknown })
  assert.deepEqual([range(one("alone", 350), one("tow", 280)), range(one("tow", 280), one("alone", 350)), range(one("trailer", 280), one("alone", 350)), range(one("alone", 15), null)].map(item => milesLeft(item, 390).join(" ").trim()),
    ["About 350 mi left tow/haul 280", "About 280 mi left tow/haul off 350", "About 280 mi left without 350", "About 15 mi left"])
  // The truck's own number never stands in for a trailer that is new, only for a comma without any drives.
  assert.deepEqual([milesLeft(range(null, one("alone", 350), { with: "trailer", name: "Boat" }), 390), milesLeft(null, 390), milesLeft(null, null)],
    [["Too few miles yet", "", "", "without 350"], ["Truck's range", "390", "mi", ""], ["Truck's range", "—", "mi", ""]])
  assert.deepEqual([null, range(one("alone", 1), null), range(null, one("alone", 1))].map(validRange), [true, true, true])
  assert.deepEqual([undefined, 5, {}, range(null, null), range(one("boat", 1), null), range(one("alone", "1"), null), { ...range(one("alone", 1), null), gallons: "20" }].map(value => Boolean(validRange(value))), Array(7).fill(false))
  for (const none of [null, undefined]) assert.deepEqual(view({ history: full.map(item => ({ ...item, rangeMiles: 387.4, milesLeft: none })) }).left, ["Truck's range", "387", "mi", ""])
  const towed = range(one("tow", 280), one("alone", 350))
  assert.deepEqual(view({ history: full.map(item => ({ ...item, milesLeft: towed })) }).left, ["About", "280", "mi left", "tow/haul off 350"])
  assert.equal(view({ history: full.map(item => ({ ...item, milesLeft: towed })), age: GONE_MS }).left[1], "—")
  const drive = DashboardView.template.slice(DashboardView.template.indexOf('class="dp-drive"'), DashboardView.template.indexOf('class="dp-charts"'))
  assert.doesNotMatch(drive, /left\[|mi left/)
  const lines = DashboardView.template.match(/<p [^>]*class="dash-truck__more">.*<\/p>/g)
  assert.equal(lines.length, 6)
  for (const line of lines) assert.doesNotMatch(line, /:class|:style|role=/)
}
// The exhaust filter: a line on Drive only while a cleaning isn't finished, two rows on Truck, always the same gray.
{
  const filter = changes => ({ load: 3, state: "cleaning", minutes: 16, least: false, usual: [44, 63], since: null, ...changes })
  const say = changes => filterRows(filter(changes)).map(row => row.filter(Boolean).join(" "))
  assert.deepEqual(say({}), ["Filter load 3 Cleaning", "About 16 min so far last two 44 and 63"])
  assert.deepEqual(say({ least: true, usual: [63] }), ["Filter load 3 Cleaning", "At least 16 min so far last one 63"])
  assert.deepEqual(say({ state: "paused" }), ["Filter load 3 Cleaning paused", "About 16 min so far goes on when you drive"])
  assert.deepEqual(say({ minutes: null, usual: [] }), ["Filter load 3 Cleaning"]) // not counted yet
  assert.deepEqual(say({ minutes: 0 }), ["Filter load 3 Cleaning", "last two 44 and 63"]) // never "0 min"
  assert.deepEqual(say({ state: "none", minutes: null, since: 106 }), ["Filter load 3 cleaned 106 mi ago"])
  assert.deepEqual(say({ state: "none", minutes: null, load: 0 }), ["Filter load 0"])
  for (const none of [null, undefined]) assert.deepEqual(filterRows(none).map(row => row.filter(Boolean).join(" ")), ["Filter load —"]) // one row, so the page doesn't jump
  assert.deepEqual([null, filter({}), filter({ state: "none", minutes: null, usual: [], since: 5.5 })].map(validFilter), [true, true, true])
  assert.deepEqual([undefined, 5, {}, filter({ load: null }), filter({ load: "3" }), filter({ state: "full" }), filter({ minutes: "16" }), filter({ least: 1 }), filter({ usual: null }), filter({ usual: ["44"] }), filter({ since: undefined })].map(validFilter), Array(11).fill(false))
  const shownWith = (item, more = {}) => view({ history: full.map(row => ({ ...row, filter: item })), ...more })
  assert.deepEqual([shownWith(filter({})), shownWith(filter({}), { age: GONE_MS }), view({ history: full })].map(shown => shown.filter[0][1]), ["3", "—", "—"])
  // On the page Truck and nowhere else, always in the same gray.
  assert.equal(DashboardView.template.match(/[^.]\bfilter\b/g).length, 2) // the two layouts
  assert.match(DashboardView.template, /<p v-for="\(item, index\) in filter" :key="index" class="dash-truck__more">/)
  // And only while that page is in sight the comma is asked.
  const seen = (phone, page) => DashboardView.computed.truckSeen.call({ phone, page })
  assert.deepEqual([["drive", "charts", "truck"].map(page => seen(true, page)), ["drive", "charts", "truck"].map(page => seen(false, page))], [[false, false, true], [true, true, true]])
  const told = []
  DashboardView.watch.truckSeen.call({ $emit: (...what) => told.push(what) }, true)
  DashboardView.beforeUnmount.call({ $emit: (...what) => told.push(what), size: { removeEventListener() {} }, light: { removeEventListener() {} }, observer: { disconnect() {} } })
  for (const phone of [true, false]) { // opened on the page Drive, or with every panel at once
    const self = { page: "drive", $refs: {}, draw() {}, $emit: (...what) => told.push(what), get truckSeen() { return seen(this.phone, this.page) } }, { matchMedia, ResizeObserver } = globalThis
    Object.assign(globalThis, { matchMedia: query => ({ matches: query === PHONE && phone, addEventListener() {} }), ResizeObserver: class { observe() {} } })
    try { DashboardView.mounted.call(self) } finally { Object.assign(globalThis, { matchMedia, ResizeObserver }) }
  }
  assert.deepEqual(told, [["truck", true], ["truck", false], ["truck", false], ["truck", true]])
  assert.match(DashboardPage.template, /@truck="feed\.truck = \$event"/)
}
// A swipe changes the page, a slow finger on a chart or a scroll doesn't.
{
  const self = { page: "drive", start: null, ...DashboardView.methods }
  const swipe = (x, y, ms) => { self.press({ clientX: 300, clientY: 200, timeStamp: 0, pointerId: 1 }); self.release({ clientX: 300 + x, clientY: 200 + y, timeStamp: ms, pointerId: 1 }); return self.page }
  assert.deepEqual([swipe(60, 0, 200), swipe(-60, 10, 200), swipe(-60, 0, 700), swipe(-60, 80, 200), swipe(-49, 0, 200), swipe(-80, 0, 200), swipe(-80, 0, 200), swipe(-80, 0, 200), swipe(80, 0, 200)],
    ["drive", "charts", "charts", "charts", "charts", "truck", "engine", "engine", "truck"])
}

// The feed.
const truckValues = Object.fromEntries(["speedMph", "engineRpm", "torqueLbFt", "horsepower", "boostPsi", "coolantF", "intakeF", "outsideF", "batteryVolts", "fuelGallons", "rangeMiles", "economyMpg",
  "cruiseSetMph", "gear", "tiresPsi", "towHaul", "exhaustBrake", "cruise", "doorsOpen", "locked"].map(key => [key, values[key] ?? null]))
const rowKeys = readFileSync(new URL("../truck_rows.py", import.meta.url), "utf8").match(/ROW_KEYS = \(([^)]*)\)/)[1].match(/\w+/g)
const wire = (ms, changes = {}) => ({ ...Object.fromEntries(rowKeys.map(key => [key, null])), ...row, speedMph: 50, ...changes, ms })
const reply = (rows, state = "current") => ({ schemaVersion: 1, state, values: state === "current" ? truckValues : null, rows })
validateDashboard(reply([wire(1), wire(2)]))
for (const wrong of [{ ...reply([]), rows: undefined }, reply([wire(2), wire(1)]), reply([wire(1), wire(1)]), reply([wire("1")]), reply([null]), reply([wire(1, { speedMph: "50" })]),
  reply([wire(1, { steers: 1 })]), reply([wire(1, { gear: "<b>" })]), reply([wire(1, { autoPedals: "you" })]), reply([wire(1, { cruise: "on" })]), reply(Array.from({ length: 101 }, (_, index) => wire(index + 1))),
  ...rowKeys.map(key => { const broken = wire(1); delete broken[key]; return reply([broken]) })]) assert.throws(() => validateDashboard(wrong), /Invalid/, JSON.stringify(wrong).slice(0, 200))

for (const wrong of [5, {}, { gallons: 1, now: null, other: null }]) assert.deepEqual([validateDashboard({ ...reply([wire(1)]), range: wrong })].map(data => [data.range, data.rows.length]), [[null, 1]])
for (const wrong of [5, {}, { load: 3, state: "cleaning" }]) assert.deepEqual([validateDashboard({ ...reply([wire(1)]), filter: wrong })].map(data => [data.filter, data.rows.length]), [[null, 1]])
const flush = async () => { for (let index = 0; index < 12; index++) await Promise.resolve() }
function fixture() {
  const requests = [], states = [], timers = new Map()
  let now = 1000, number = 0, unauthorized = 0
  const feed = new DashboardFeed({ publish: state => states.push(state), unauthorized: () => unauthorized++, now: () => now,
    fetcher: (url, options) => new Promise((resolve, reject) => requests.push({ url, options, resolve, reject })),
    later: (fn, ms) => { timers.set(++number, { fn, due: now + ms }); return number }, cancel: id => timers.delete(id) })
  const answer = async (body, status = 200) => { requests.at(-1).resolve({ ok: status === 200, status, json: async () => body }); await flush() }
  const advance = async milliseconds => {
    const end = now + milliseconds
    for (;;) {
      const next = [...timers].filter(([, timer]) => timer.due <= end).sort((a, b) => a[1].due - b[1].due)[0]
      if (!next) break
      now = next[1].due; timers.delete(next[0]); next[1].fn(); await flush()
    }
    now = end
  }
  return { feed, requests, states, timers, answer, advance, unauthorized: () => unauthorized }
}
const batch = (from, count = 5) => reply(Array.from({ length: count }, (_, index) => wire(from + index * 100)))
{
  const f = fixture()
  assert.deepEqual([f.requests.length, f.timers.size], [0, 0])
  f.feed.start()
  assert.deepEqual([f.requests.length, f.requests[0].url, f.requests[0].options.method], [1, "./api/truck/dashboard?after=0", undefined])
  assert.deepEqual(f.states.at(-1), { tick: 0, age: GONE_MS, state: "waiting" })
  await f.answer(batch(10_000))
  // Shown one by one, at their own pace; the next question goes out half a second after the last one.
  await f.advance(100); assert.deepEqual([f.states.at(-1), f.feed.history.length], [{ tick: 1, age: 0, state: "current" }, 1])
  await f.advance(300); assert.deepEqual([f.feed.history.length, f.requests.length], [4, 1])
  await f.advance(100); assert.deepEqual([f.requests.length, f.requests[1].url], [2, "./api/truck/dashboard?after=10400"])
  assert.deepEqual([f.feed.history.at(-1).coolantF, f.feed.history.at(-1).speedMph, f.feed.history.at(-1).t], [192, 50, 10.4])
  // It hangs: old after two seconds, gone after four, by the clock alone.
  await f.advance(1450); assert.equal(f.states.at(-1).age, 0)
  await f.advance(100); assert.equal(f.states.at(-1).age, OLD_MS)
  await f.advance(1900); assert.equal(f.states.at(-1).age, OLD_MS)
  await f.advance(100); assert.equal(f.states.at(-1).age, GONE_MS)
  assert.ok(f.requests[1].options.signal.aborted && f.requests.length === 3 && f.requests[2].url.endsWith("after=10400"))
  // An answer to a question that was given up counts no more.
  f.requests[1].resolve({ ok: true, status: 200, json: async () => batch(10_500) }); await flush()
  assert.equal(f.feed.waiting.length, 0)
  const asked = f.requests.length
  await f.advance(3000)
  f.requests[asked - 1].resolve({ ok: false, status: 401, json: async () => ({}) }); await flush()
  assert.deepEqual([f.requests.length, f.requests.at(-1).url.includes("session"), f.unauthorized()], [asked + 1, false, 0])
  // Four seconds at once: the page catches up instead of staying behind, and nothing is missing in the charts.
  await f.answer(batch(10_500, 40))
  await f.advance(100); assert.deepEqual([f.feed.waiting.length, f.feed.history.length, f.states.at(-1).age], [7, 5 + 33, 0])
  assert.equal(f.feed.newest, 14_400)
}
{ // The exhaust filter is asked for only while its page is in sight, from the next question on.
  const f = fixture()
  f.feed.start(); await f.answer(batch(10_000)); await f.advance(ASK_MS)
  f.feed.truck = true; await f.answer(batch(10_500)); await f.advance(ASK_MS)
  const filter = { load: 3, state: "cleaning", minutes: 16, least: false, usual: [], since: null }
  f.feed.truck = false; await f.answer({ ...batch(11_000), filter }); await f.advance(ASK_MS)
  assert.deepEqual([f.feed.history.at(0).filter, f.feed.history.at(-1).filter], [null, filter])
  assert.deepEqual(f.requests.map(({ url }) => /&filter=1$/.test(url)), [false, false, true, false])
  assert.match(f.requests[2].url, /dashboard\?after=\d+&filter=1$/)
}
{ // The phone is locked: everything stops. Unlocked: old values don't come back, the charts do.
  const f = fixture()
  f.feed.start(); await f.answer(batch(10_000)); await f.advance(400)
  f.feed.stop()
  assert.ok(f.requests.at(-1) && f.timers.size === 0)
  const states = f.states.length
  await f.advance(60_000); assert.deepEqual([f.states.length, f.requests.length], [states, 1])
  f.feed.start()
  assert.deepEqual([f.states.at(-1).age, f.feed.history.length > 0], [GONE_MS, true])
  await f.answer(batch(70_500)); await f.advance(100)
  assert.deepEqual([f.states.at(-1).age, f.feed.history.length], [0, 1]) // more than a minute has passed
}
{ // No more than a minute is kept.
  const f = fixture()
  f.feed.start()
  for (let second = 0; second < 90; second++) { await f.answer(batch(10_000 + second * 500)); await f.advance(500) }
  for (let second = 90; second < 200; second++) { await f.answer(batch(10_000 + second * 500)); await f.advance(500) }
  assert.ok(f.feed.history.length <= 601 && f.feed.history.length > 590, f.feed.history.length)
}
{ // The comma was started again: its clock begins anew.
  const f = fixture()
  f.feed.start(); await f.answer(batch(500_000)); await f.advance(500); await f.answer(batch(20_000)); await f.advance(100)
  assert.deepEqual(f.feed.history.map(item => item.ms), [20_000])
}
{ // The truck is switched off: values go at once and say why.
  const f = fixture()
  f.feed.start(); await f.answer(batch(10_000)); await f.advance(500)
  await f.answer(reply([], "off")); await f.advance(100)
  assert.deepEqual(f.states.at(-1), { tick: 5, age: GONE_MS, state: "off" })
}
{ // The session ends every half hour: next to the comma a new one comes by itself, from far away the sign-in opens.
  const f = fixture()
  f.feed.start(); await f.answer(batch(10_000)); await f.advance(500); await f.answer({}, 401)
  assert.equal(f.requests.at(-1).url, "./api/auth/session")
  await f.answer({ authenticated: true }); await f.advance(500)
  assert.deepEqual([f.requests.at(-1).url, f.unauthorized(), f.states.at(-1).age], ["./api/truck/dashboard?after=10400", 0, 0])
  await f.answer({}, 401); await f.answer({ authenticated: false })
  assert.deepEqual([f.unauthorized(), f.timers.size], [1, 0])
}
for (const [body, status] of [[{}, 500], [{ rows: "x" }, 200], [null, 503]]) { // One bad answer changes nothing.
  const f = fixture()
  f.feed.start(); await f.answer(batch(10_000)); await f.advance(500); await f.answer(body, status); await f.advance(500)
  assert.deepEqual([f.requests.length, f.states.at(-1).age, f.unauthorized()], [3, 0, 0])
}
{ const f = fixture(); f.feed.start(); await f.answer({ code: "setup_required" }, 503); assert.deepEqual([f.unauthorized(), f.timers.size], [1, 0]) }

// Keeping the screen on.
function phone({ vendor = "Google Inc.", wakeLock, refuse = false } = {}) {
  const log = [], track = { stop: () => log.push("track stopped") }, stream = { getTracks: () => [track] }
  const page = { body: { append: () => log.push("video in page") }, createElement: name => name === "canvas"
    ? { getContext: () => ({ fillRect() {} }), captureStream: () => stream }
    : { style: {}, setAttribute() {}, remove: () => log.push("video removed"), play() { log.push(this.muted && this.playsInline ? this.srcObject === stream ? "plays own picture" : "plays call" : "WITH SOUND"); return refuse ? Promise.reject(new Error("no")) : Promise.resolve() } } }
  class Peer {
    addTrack(item) { Peer.track = item }
    createOffer() { return {} } createAnswer() { return {} }
    async setLocalDescription(value) { this.localDescription = value }
    async setRemoteDescription() { this.ontrack?.({ streams: [{ call: true }] }) }
    addIceCandidate() { return Promise.resolve() }
    close() { log.push("call ended") }
  }
  return { log, awake: new KeepAwake({ page, browser: { vendor, wakeLock }, Peer, every: () => log.push("paints"), end: () => log.push("stops painting") }) }
}
{
  const android = phone(); assert.equal(await android.awake.start(), true)
  assert.deepEqual(android.log, ["paints", "video in page", "plays own picture"])
  android.awake.stop(); assert.deepEqual(android.log.slice(3), ["video removed", "stops painting", "track stopped"])
  const iphone = phone({ vendor: "Apple Computer, Inc." }); assert.equal(await iphone.awake.start(), true)
  assert.equal(iphone.log.at(-1), "plays call")
  iphone.awake.stop(); assert.equal(iphone.log.filter(item => item === "call ended").length, 2)
  // On https the proper way, and then no video.
  let released = 0
  const secure = phone({ wakeLock: { request: async () => ({ release: async () => released++ }) } }); assert.equal(await secure.awake.start(), true)
  assert.deepEqual(secure.log, []); secure.awake.stop(); assert.equal(released, 1)
  let give
  const late = phone({ wakeLock: { request: () => new Promise(resolve => { give = resolve }) } }), waiting = late.awake.start(); late.awake.stop(); give({ release: async () => released++ })
  assert.deepEqual([await waiting, released, late.log], [false, 2, []])
  const denied = phone({ wakeLock: { request: async () => { throw new Error("low battery") } } }); assert.equal(await denied.awake.start(), true); assert.equal(denied.log.at(-1), "plays own picture")
  // Refused: it says so and leaves nothing behind. Closed while it was starting: the same.
  const refused = phone({ refuse: true }); assert.equal(await refused.awake.start(), false); assert.deepEqual([refused.awake.undo.length, refused.log.includes("video removed")], [0, true])
  const early = phone({ vendor: "Apple Computer, Inc." }), starting = early.awake.start(); early.awake.stop()
  assert.equal(await starting, false); assert.deepEqual([early.awake.undo.length, early.log.includes("plays call"), early.log.filter(item => item === "call ended").length], [0, false, 2])
}

// The page: nothing on another device than the comma, stops with the phone, one Mark button, and a way back.
{
  const listeners = {}, calls = []
  globalThis.document = { hidden: false, querySelector: () => null, addEventListener: (name, fn) => { listeners[name] = fn }, removeEventListener: name => { delete listeners[name] } }
  const page = mode => ({ mode, feed: { start: () => calls.push("feed on"), stop: () => calls.push("feed off") }, park: { stop: () => calls.push("park off") }, resting: false, awake: { start: () => calls.push("awake on"), stop: () => calls.push("awake off") } })
  const local = page("local")
  DashboardPage.mounted.call(local); assert.deepEqual(calls.splice(0), ["feed on", "awake on"])
  document.hidden = true; listeners.visibilitychange(); assert.deepEqual(calls.splice(0), ["feed off", "awake off"])
  document.hidden = false; listeners.visibilitychange(); calls.length = 0
  DashboardPage.beforeUnmount.call(local); assert.deepEqual([calls.splice(0), listeners], [["feed off", "park off", "awake off"], {}])
  DashboardPage.mounted.call(page("offline-preview")); assert.deepEqual([calls, listeners], [[], {}])
  // A report over a dark comma stays, but the phone's screen may go off. Until the comma answers again.
  const rests = (report, age, slept = false) => DashboardPage.computed.resting.call({ report, slept, live: { age } })
  assert.deepEqual([rests(null, GONE_MS), rests({}, 0), rests({}, OLD_MS), rests({}, GONE_MS), rests(null, GONE_MS, true)], [false, false, false, true, true])
  // Without a report it may go off after two minutes without the truck, also when the comma still answers on the desk.
  const quiet = (age, state) => DashboardPage.computed.quiet.call({ live: { age, state } })
  assert.deepEqual([quiet(GONE_MS, "current"), quiet(0, "off"), quiet(0, "current"), quiet(OLD_MS, "waiting")], [true, true, false, false])
  assert.equal(DashboardPage.watch.quiet.immediate, true) // opened when the comma was dark already
  const real = [globalThis.setTimeout, globalThis.clearTimeout], timers = new Map(), sleeper = { slept: false }
  globalThis.setTimeout = (fn, ms) => { timers.set(timers.size + 1, { fn, ms }); return timers.size }
  globalThis.clearTimeout = id => { if (timers.has(id)) timers.get(id).fn = () => {} }
  const turns = value => DashboardPage.watch.quiet.handler.call(sleeper, value), ring = () => timers.get(timers.size).fn()
  turns(false); assert.equal(timers.size, 0)
  turns(true); assert.deepEqual([timers.get(1).ms, sleeper.slept], [120_000, false]); ring(); assert.equal(sleeper.slept, true)
  turns(false); assert.equal(sleeper.slept, false)
  turns(true); turns(false); ring(); assert.equal(sleeper.slept, false, "back within two minutes: the screen stays on")
  ;[globalThis.setTimeout, globalThis.clearTimeout] = real
  for (const resting of [true, false]) DashboardPage.watch.resting.call(local, resting)
  assert.deepEqual(calls.splice(0), ["awake off", "awake on"])
  local.resting = true; DashboardPage.mounted.call(local); assert.deepEqual(calls.splice(0), ["feed on"]) // looked at again an hour later
}
assert.equal(DashboardPage.template.match(/<MarkButton/g).length, 1)
assert.match(DashboardPage.template, /@close="go\('\/truck'\)"/)
const read = name => readFileSync(new URL(name, import.meta.url), "utf8")
assert.match(read("../web/js/app.js"), /<DashboardPage v-else-if="route.path === '\/truck\/dashboard'"/)
assert.match(read("../web/js/truck.js"), /go\('\/truck\/dashboard'\)/)
assert.match(read("../web/index.html"), /css\/dashboard\.css/)
// The answer of the Mark button is not thrown away with a look at another page, and it can be read on its red.
assert.match(DashboardView.template, /<main v-show="page === 'drive'"[^]*<slot name="mark" \/>[^]*<main v-if="page === 'charts'"/)
assert.match(read("../web/css/dashboard.css"), /\.dash \.gx-mark small \{ color: inherit; \}/)
// Quiet: no sounds, no pop-ups, nothing that blinks or moves by itself, and nothing is sent but questions.
for (const name of ["../web/js/dashboard.js", "../web/js/keep-awake.js"]) assert.doesNotMatch(read(name), /new Audio|AudioContext|vibrate|alert\(|Notification|method:/, name)
assert.doesNotMatch(read("../web/css/dashboard.css"), /animation|@keyframes|transition/)

// A phone gets the phone's layout, also an open foldable one; a tablet keeps its own.
{
  const phone = (width, height) => PHONE.split(", ").some(part => part.split(" and ").every(rule => {
    const [, name, value] = rule.match(/^\(([a-z-]+): ([a-z0-9]+)\)$/), at = parseInt(value)
    return name === "orientation" ? value === (height >= width ? "portrait" : "landscape") : name === "max-width" ? width <= at : name === "max-height" ? height <= at : assert.fail(name)
  }))
  for (const [width, height] of [[344, 882], [390, 844], [600, 960], [690, 829], [740, 800], [844, 390], [882, 344], [829, 690], [932, 430]]) assert.equal(phone(width, height), true, `${width} x ${height}`)
  for (const [width, height] of [[744, 1090], [820, 1100], [1024, 700], [1180, 740], [1280, 800]]) assert.equal(phone(width, height), false, `${width} x ${height}`)
}
console.log("Dashboard checks passed")
