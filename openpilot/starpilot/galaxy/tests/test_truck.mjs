import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { HOLD_MS, LastDrivesFeed, OLD_MS, POLL_MS, TruckFeed, TruckPage, TruckView, doorSummary, driveRows, truckModes, truckTiles, validateTruck } from "../web/js/truck.js"

const values = { speedMph: 50, gear: "D5", engineRpm: 1500, torqueLbFt: 109, horsepower: 31, boostPsi: 10, coolantF: 194, intakeF: 68, outsideF: 68,
  batteryVolts: 14, fuelGallons: 13.2, rangeMiles: 200, economyMpg: 15, tiresPsi: [61, 63, 70, 72], towHaul: true, exhaustBrake: false,
  cruise: "active", cruiseSetMph: 55, doorsOpen: [], locked: true }
const unknown = Object.fromEntries(Object.keys(values).map(key => [key, null]))
const current = (changes = {}) => ({ schemaVersion: 1, state: "current", values: { ...values, ...changes } })

// Only a complete, plausible answer reaches the page.
assert.equal(validateTruck(current()).values.gear, "D5")
validateTruck({ schemaVersion: 1, state: "current", values: unknown })
validateTruck({ schemaVersion: 1, state: "off", values: null })
for (const wrong of [null, {}, { ...current(), schemaVersion: 2 }, { ...current(), state: "stale" }, { ...current(), values: null }, { ...current(), state: "off" },
  current({ speedMph: "50" }), current({ gear: "D9" }), current({ gear: "<b>" }), current({ cruise: "on" }), current({ tiresPsi: [60, 60] }),
  current({ doorsOpen: ["constructor"] }), current({ locked: 1 }), current({ boostPsi: undefined })]) {
  assert.throws(() => validateTruck(wrong), /Invalid truck values/, JSON.stringify(wrong))
}

// Unknown values show a dash, never a zero.
for (const tile of truckTiles(unknown)) assert.deepEqual([tile.value, tile.note ?? ""], ["—", ""], tile.id)
assert.deepEqual(truckModes(unknown).map(mode => [mode.value, mode.on]), [["—", false], ["—", false], ["—", false]])
assert.deepEqual([doorSummary(unknown).doors, doorSummary(unknown).lock], ["—", "—"])

const tile = (id, changes = {}) => truckTiles({ ...values, ...changes }).find(item => item.id === id)
assert.deepEqual([tile("tires").value, tile("tires").note], ["61–72", "Lowest and highest"])
assert.deepEqual([tile("tires", { tiresPsi: [60, 60, 60, 60] }).value, tile("tires", { tiresPsi: [60, 60, 60, 60] }).note], ["60", "All four"])
assert.equal(tile("battery").value, "14.0")
assert.equal(tile("power").note, "109 lb-ft")
assert.equal(tile("power", { torqueLbFt: -207, horsepower: 0 }).note, "Engine braking, 207 lb-ft")
assert.deepEqual(truckModes(values).map(mode => mode.value), ["On", "Off", "55 mph"])
assert.deepEqual([null, "off", "ready", "active"].map(cruise => truckModes({ ...values, cruise, cruiseSetMph: null })[2].value), ["—", "Off", "Ready", "On"])
assert.deepEqual([true, false].map(locked => doorSummary({ ...values, locked }).lock), ["Locked", "Unlocked"])
// A padlock only when the state is known.
assert.deepEqual([values, { ...values, locked: false }, unknown, null].map(item => doorSummary(item).icon), ["bi-lock", "bi-unlock", "bi-door-closed", "bi-door-closed"])
assert.equal(doorSummary(values).doors, "All doors closed")
assert.equal(doorSummary({ ...values, doorsOpen: ["driver", "rearLeft"] }).doors, "Driver door, Rear left door open")

const drive = { routeId: "a", startTime: 1796000000, distanceMeters: 16093.44, durationSeconds: 1500, steeringPercent: 19.6, cruisePercent: 0, takeovers: 0 }
const lastDrives = (...drives) => ({ schemaVersion: 1, drives })
const [row] = driveRows(lastDrives(drive))
assert.match(row.date, /\d/)
assert.deepEqual({ ...row, date: "" }, { id: "a", date: "", miles: "10.0", minutes: "25", steering: 20, cruise: 0, takeovers: 0 })
const gap = { ...drive, routeId: "b", steeringPercent: null, cruisePercent: null, takeovers: null }
assert.deepEqual(driveRows(lastDrives(gap)).map(row => [row.id, row.steering, row.takeovers]), [["b", null, null]])
assert.deepEqual(driveRows(null), [])
assert.ok(LastDrivesFeed.valid(lastDrives(drive, gap)) && LastDrivesFeed.valid(lastDrives()))
assert.equal(LastDrivesFeed.endpoint, "./api/truck/drives")
assert.ok(!LastDrivesFeed.valid(lastDrives(...Array(21).fill(drive))))
for (const wrong of [null, { drives: [] }, lastDrives({ ...drive, startTime: null }), lastDrives({ ...drive, takeovers: "2" }), lastDrives({ ...drive, routeId: 5 }), lastDrives(null)])
  assert.ok(!LastDrivesFeed.valid(wrong), JSON.stringify(wrong))

// The feed: one request at a time, once a second, nothing after stop, and no old values.
const flush = async () => { for (let i = 0; i < 8; i++) await Promise.resolve() }
function fixture() {
  const requests = [], states = [], timers = new Map()
  let now = 1000, index = 0, unauthorized = 0
  const feed = new TruckFeed({ publish: state => states.push(state), unauthorized: () => unauthorized++, now: () => now,
    fetcher: (url, options) => new Promise((resolve, reject) => requests.push({ url, options, resolve, reject })),
    later: (fn, ms) => { timers.set(++index, { fn, due: now + ms }); return index }, cancel: id => timers.delete(id) })
  const reply = async (body, status = 200) => { requests.at(-1).resolve({ ok: status === 200, status, json: async () => body }); await flush() }
  const advance = async milliseconds => {
    const end = now + milliseconds
    for (;;) {
      const next = [...timers].filter(([, timer]) => timer.due <= end).sort((a, b) => a[1].due - b[1].due)[0]
      if (!next) break
      now = next[1].due; timers.delete(next[0]); next[1].fn(); await flush()
    }
    now = end
  }
  return { feed, requests, states, timers, reply, advance, unauthorized: () => unauthorized }
}
{
  const f = fixture()
  assert.equal(f.requests.length, 0)
  f.feed.start()
  assert.deepEqual([f.requests.length, f.requests[0].url, f.requests[0].options.method], [1, "./api/truck/live", undefined])
  assert.equal(f.states.at(-1).state, "waiting")
  await f.reply(current())
  assert.equal(f.states.at(-1).values.speedMph, 50)
  await f.advance(POLL_MS - 1)
  assert.equal(f.requests.length, 1)
  await f.advance(1)
  assert.equal(f.requests.length, 2)
  // One lost reply keeps the values, a longer silence clears them.
  await f.reply({}, 500)
  assert.equal(f.states.at(-1).state, "current")
  while (f.states.at(-1).state === "current") { await f.advance(POLL_MS); await f.reply({}, 500); assert.ok(f.requests.length < 10) }
  assert.deepEqual(f.states.at(-1), { state: "unavailable", values: null, old: false })
  assert.ok(f.requests.length >= HOLD_MS / POLL_MS)
  // It recovers by itself.
  await f.advance(POLL_MS)
  await f.reply(current({ speedMph: 51 }))
  assert.equal(f.states.at(-1).values.speedMph, 51)
  // A request that never answers is given up and asked again.
  await f.advance(POLL_MS)
  const stuck = f.requests.at(-1), count = f.requests.length
  await f.advance(3000 + POLL_MS)
  assert.equal(stuck.options.signal.aborted, true)
  assert.equal(f.requests.length, count + 1)
  // Leaving the page: nothing runs on, and a late reply changes nothing.
  const published = f.states.length
  f.feed.stop()
  await f.reply(current())
  await f.advance(20000)
  assert.deepEqual([f.requests.length, f.timers.size, f.states.length], [count + 1, 0, published])
}
// Values are marked as old by the clock, whether requests hang or fail at once, and a new reply clears the mark.
// The last reply comes at once or took a while, so that nothing else happens to fall on the same moments.
for (const [fail, took] of [async () => {}, async f => f.reply({}, 500)].flatMap(fail => [[fail, 0], [fail, 300], [fail, 700]])) {
  const f = fixture(), step = 100
  f.feed.start()
  await f.reply(current())
  await f.advance(POLL_MS)
  await f.advance(took)
  await f.reply(current({ speedMph: 52 }))
  let answered = f.requests.length
  for (let age = step; age <= HOLD_MS + 3000; age += step) {
    await f.advance(step)
    if (f.requests.length > answered) { answered = f.requests.length; await fail(f) }
    const { state, values, old } = f.states.at(-1)
    assert.deepEqual([state, values?.speedMph, old], age < OLD_MS ? ["current", 52, false] : age < HOLD_MS ? ["current", 52, true] : ["unavailable", undefined, false], `${age} ms`)
  }
  while (f.requests.length === answered) await f.advance(step)
  await f.reply(current({ speedMph: 53 }))
  assert.deepEqual([f.states.at(-1).values.speedMph, f.states.at(-1).old], [53, false])
}
{
  // Replies once a second never carry the mark, not even slow ones, and a page that was left never gets it.
  const f = fixture()
  f.feed.start()
  for (let count = 0; count < 20; count++) { await f.advance(700); await f.reply(current()); await f.advance(POLL_MS - 700) }
  assert.ok(f.states.every(state => state.old === false))
  await f.reply(current())
  f.feed.stop()
  const published = f.states.length
  await f.advance(20000)
  assert.deepEqual([f.states.length, f.timers.size], [published, 0])
}
assert.match(TruckView.template, /'is-old': old/)
assert.match(TruckView.template, /v-if="old"/)
assert.match(TruckPage.template, /:old="live.old"/)
for (const [status, body] of [[401, {}], [503, { code: "setup_required" }]]) {
  const f = fixture()
  f.feed.start()
  await f.reply(body, status)
  await f.advance(20000)
  assert.deepEqual([f.unauthorized(), f.requests.length, f.feed.active], [1, 1, false])
}

// Hidden page or phone in the pocket: no polling. Other modes: none at all.
{
  const calls = [], page = mode => ({ mode, feed: { start: () => calls.push("on"), stop: () => calls.push("off") }, history: { start() {}, stop() {} } })
  const listeners = new Map()
  globalThis.document = { hidden: false, addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: name => listeners.delete(name) }
  const local = page("local")
  TruckPage.mounted.call(local)
  document.hidden = true
  listeners.get("visibilitychange")()
  document.hidden = false
  listeners.get("visibilitychange")()
  TruckPage.beforeUnmount.call(local)
  assert.deepEqual([calls, listeners.size], [["on", "off", "on", "off"], 0])
  TruckPage.mounted.call(page("offline-preview"))
  assert.equal(calls.length, 4)
  delete globalThis.document
}

// The page itself marks old values and leads to the trip log: both came from different changes to the same lines.
assert.equal(TruckPage.data().live.old, false)
assert.equal(TruckPage.props.go.required, true)
assert.match(TruckPage.template, /@click="go\('\/truck\/trips'\)"/)
assert.match(TruckPage.template, /@click="go\('\/truck\/drive'\)"/)  // the newest drive's report is one tap away
assert.match(readFileSync(new URL("../web/js/app.js", import.meta.url), "utf8"), /<TruckPage [^>]*:go="go"/)

// The page only shows: no button, no handler, and nothing in it can send anything.
const source = readFileSync(new URL("../web/js/truck.js", import.meta.url), "utf8")
assert.doesNotMatch(TruckView.template, /<button|<input|@click|Unlock<|Not yet/)
assert.doesNotMatch(source, /method:\s*["']|POST|Audio\(|Notification|vibrate|alert\(/)
assert.match(TruckView.template, /body\.lock/)
assert.match(TruckView.template, /body\.doors/)
console.log("Truck page checks passed")
