import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { DARK_MS, FAR_MPH, LATEST_MS, MIN_MILES, ParkReport, TOUCHED_MS } from "../web/js/park-report.js"
import { DashboardFeed, validateDashboard } from "../web/js/dashboard.js"

const flush = async () => { for (let i = 0; i < 12; i++) await Promise.resolve() }
const amounts = { miles: 9.1, seconds: 900, gallons: .6, mpg: 14.6, idleSeconds: 60, idleGallons: 0, towMiles: 0, towSeconds: 0, exhaustBrakeMiles: 0, exhaustBrakeSeconds: 0,
  steeringPercent: 60, cruisePercent: 70, takeovers: 2, coolantMaxF: 199, boostMaxPsi: 20, horsepowerMax: 300, torqueMaxLbFt: 700, outsideMinF: 20, outsideMaxF: 25, unrecordedMiles: 0, tiresPsi: null }
const answer = (changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, newest: true, calm: { word: "none", minutes: 0, ratio: null }, before: [], marks: [],
  drive: { id: "a", day: "2026-12-29", time: "18:10", parked: true, ...amounts, ...changes },
  trend: [{ id: "a", day: "2026-12-29", time: "18:10", miles: 9.1, steeringMiles: 1, calm: null, newSoftware: false }],
  report: { hands: 0, gas: 0, brake: 0, itself: 0, attention: 0, unknown: 0, step: 1, miles: { steering: 1, slow: 0, openpilot: 0, cruise: 0 }, why: {}, strip: [[0, 0, 5]], speed: [3], places: [] } })
const full = answer()

function phone({ report = full } = {}) {
  const shown = [], asked = [], timers = new Map()
  let now = 100_000, index = 0, made = 0, reply = async () => ({ ok: true, json: async () => structuredClone(report) })
  const park = new ParkReport({ publish: data => shown.push(data), now: () => now, later: (fn, ms) => { timers.set(++index, { fn, due: now + ms }); return index }, cancel: id => timers.delete(id),
    fetcher: (url, options) => { asked.push({ url, options }); return reply(url, options) } })
  const run = async milliseconds => {
    const end = now + milliseconds
    for (;;) {
      const next = [...timers].filter(([, item]) => item.due <= end).sort((a, b) => a[1].due - b[1].due)[0]
      if (!next) break
      now = Math.max(now, next[1].due)
      timers.delete(next[0])
      next[1].fn()
      await flush()
    }
    now = end
  }
  return { park, asked, shown, run, get view() { return park.shown ? "report" : "dashboard" }, make: () => ++made, answers: fn => { reply = fn },
    // What the comma says twice a second, for so long.
    async hear(gear, speedMph, seconds = .5, { miles = 9.1, state = "current", drive = "a", told = true } = {}) {
      for (let passed = 0; passed < seconds; passed += .5) {
        park.received({ state, rows: gear ? [{ gear, speedMph }] : [], report: told && made ? { drive, made, miles } : null })
        await flush()
        await run(500)
      }
    } }
}
const soon = structuredClone(full)
soon.drive.parked = false

assert.deepEqual([MIN_MILES, LATEST_MS, TOUCHED_MS, DARK_MS, FAR_MPH], [2, 1500, 5000, 10000, 25])

// Fetched while the truck rolls slowly, shown in Park, gone as soon as the gear leaves it.
{
  const it = phone({ report: soon })
  it.make()
  await it.hear("D5", 60, 5)
  assert.equal(it.asked.length, 0, "not at speed")
  await it.hear("D1", 8, 3)
  assert.deepEqual([it.asked.length, it.view], [1, "dashboard"], "fetched once, and nothing changes while driving")
  assert.match(it.asked[0].url, /^\.\/api\/truck\/trips\/report\?timezone=[^&]+&drive=a$/)
  it.answers(async () => ({ ok: true, json: async () => full }))
  it.make()
  await it.hear("P", 0)
  assert.deepEqual([it.view, it.shown.at(-1).drive.parked], ["report", true])
  await it.hear("P", 0, 60)
  assert.equal(it.asked.length, 2, "nothing is asked twice")
  for (const gear of ["R", "N", "D1"]) {
    await it.hear(gear, 0)
    assert.equal(it.view, "dashboard", gear)
    await it.hear("P", 0, 2)
    assert.equal(it.view, "dashboard", "the one from before is out of date")
    it.make()
    await it.hear("P", 0, 1)
    assert.equal(it.view, "report")
  }
}
// An answer that comes after the truck has left Park again is thrown away, and that version isn't asked for again.
{
  const it = phone()
  let give
  it.answers(() => new Promise(resolve => { give = resolve }))
  it.make()
  await it.hear("P", 0, 1)
  await it.hear("D1", 3, 1)
  give({ ok: true, json: async () => full })
  await flush()
  await it.hear("D1", 3, 5)
  await it.hear("P", 0, 10)
  assert.deepEqual([it.view, it.asked.length], ["dashboard", 1])
  it.answers(async () => ({ ok: true, json: async () => full }))
  it.make()
  await it.hear("P", 0, 1)
  assert.equal(it.view, "report")
}
// The newest version doesn't come: the one from just before is shown, and it says so itself.
{
  const it = phone({ report: soon })
  it.make()
  await it.hear("D1", 5, 2)
  await it.hear("P", 0, 1)
  assert.equal(it.view, "dashboard")
  await it.run(LATEST_MS) // and the comma is gone
  assert.deepEqual([it.view, it.shown.at(-1).drive.parked], ["report", false])
  await it.run(3600_000)
  assert.equal(it.view, "report", "it stays without any connection")
}
// Dark before the phone heard of Park.
for (const [mph, seconds, view] of [[0, DARK_MS / 1000 - 1, "dashboard"], [0, DARK_MS / 1000 + 1, "report"], [4, 3600, "dashboard"]]) {
  const it = phone({ report: soon })
  it.make()
  await it.hear("D1", mph, 2)
  await it.run(seconds * 1000 - 500)
  assert.equal(it.view, view, `${mph} mph, ${seconds} s`)
  await it.hear("D1", 3)
  assert.equal(it.view, "dashboard", "only a hole in the connection")
}
// Reverse, neutral and a red light aren't Park. Neither is a short drive one.
{
  const it = phone()
  it.make()
  for (const gear of ["R", "N", "D1", null]) { await it.hear(gear, 0, 30); assert.equal(it.view, "dashboard", String(gear)) }
  const short = phone()
  short.make()
  await short.hear("P", 0, 30, { miles: MIN_MILES - .1 })
  assert.deepEqual([short.view, short.asked.length], ["dashboard", 0])
}
// Never over what the driver has just touched, never twice for the same Park.
{
  for (const [before, view] of [[TOUCHED_MS - 1000, "dashboard"], [TOUCHED_MS + 1000, "report"]]) {
    const it = phone()
    it.make()
    await it.hear("D1", 5, 1)
    it.park.touch()
    await it.hear("D1", 5, before / 1000)
    await it.hear("P", 0, 20)
    assert.equal(it.view, view, `touched ${before} ms before`)
  }
  const it = phone({ report: soon })
  it.make()
  await it.hear("D1", 5, 1)
  await it.hear("P", 0, .5)
  it.park.touch()
  it.make()
  await it.hear("P", 0, 60)
  assert.equal(it.view, "dashboard", "touched in Park before it came")
  await it.hear("D1", 5, 10)
  it.answers(async () => ({ ok: true, json: async () => full }))
  it.make()
  await it.hear("P", 0, 1)
  assert.equal(it.view, "report", "the next Park is another one")
  it.park.touch()
  assert.equal(it.view, "report", "reading it is no reason to leave")
  it.answers(async () => ({ ok: true, json: async () => answer({ miles: 9.2 }) }))
  it.make()
  await it.hear("P", 0, 1)
  assert.equal(it.shown.at(-1).drive.miles, 9.2, "nor to miss the newest version")
  it.park.close()
  it.make()
  await it.hear("P", 0, 600)
  assert.equal(it.view, "dashboard", "closed by hand")
}
// An old one never comes back after a stretch at speed.
{
  const it = phone({ report: soon })
  it.make()
  await it.hear("D1", 5, 2)
  await it.hear("D5", FAR_MPH + 1, 60)
  await it.hear("P", 0, 20)
  assert.equal(it.view, "dashboard")
}
// Whatever comes back that is no report changes nothing, and the next answer asks again.
for (const bad of [async () => { throw new TypeError("Failed to fetch") }, async () => ({ ok: false, status: 401, json: async () => ({}) }), async () => ({ ok: true, json: async () => { throw new SyntaxError() } }),
  async () => ({ ok: true, json: async () => ({ ...full, report: null }) }), async () => ({ ok: true, json: async () => answer({ day: 5 }) }), (url, { signal }) => new Promise((resolve, reject) => signal.addEventListener("abort", () => reject(new Error("aborted"))))]) {
  const it = phone()
  it.make()
  it.answers(bad)
  await it.hear("P", 0, 5)
  assert.equal(it.view, "dashboard")
  assert.ok(it.asked.length >= 2)
  it.answers(async () => ({ ok: true, json: async () => full }))
  await it.hear("P", 0, 4)
  assert.equal(it.view, "report")
}
// The page stays open between two drives, and the comma starts counting its reports from one again: still a new one.
for (const quietly of [false, true]) {
  const it = phone()
  it.make()
  await it.hear("P", 0, 5)
  assert.deepEqual([it.view, it.asked.length], ["report", 1])
  if (quietly) await it.run(3_600_000) // the key was off for an hour, and the comma dark
  await it.hear("D3", 30, 60, { told: false }) // nothing to tell of the new drive before Park
  assert.equal(it.view, "dashboard")
  await it.hear("P", 0, 5, { drive: "b" })
  assert.deepEqual([it.view, it.asked.length], ["report", 2])
  assert.match(it.asked[1].url, /&drive=b$/)
}

// After leaving the page nothing happens any more.
{
  const it = phone({ report: soon })
  it.make()
  await it.hear("D1", 0, 1)
  await it.hear("P", 0, .5)
  it.park.stop()
  await it.run(60_000)
  assert.equal(it.view, "dashboard")
}

// The Dashboard's feed passes on what it hears, and only a sound answer.
const row = Object.fromEntries(["speedMph", "engineRpm", "torqueLbFt", "horsepower", "boostPsi", "cruiseSetMph", "youBrake", "youGas", "autoBrake", "autoGas", "asked", "given", "laneLeftIn", "laneRightIn",
  "aheadFt", "aheadMph", "gapS", "closingMph", "steers", "left", "right", "cruise", "autoPedals"].map(key => [key, null]))
const off = { schemaVersion: 1, state: "off", values: null, rows: [{ ...row, ms: 5, gear: "P" }] }
for (const report of [undefined, null, { drive: "a", made: 3, miles: 2.5 }]) assert.ok(validateDashboard({ ...off, report }))
for (const report of [7, {}, { drive: 5, made: 1, miles: 1 }, { drive: "a", made: 1.5, miles: 1 }, { drive: "a", made: 1, miles: null }]) assert.throws(() => validateDashboard({ ...off, report }), /Invalid report/)
const heard = [], feed = new DashboardFeed({ publish: () => {}, heard: data => heard.push(data), later: () => 0, cancel: () => {}, now: () => 0,
  fetcher: async () => ({ ok: true, status: 200, json: async () => ({ ...off, report: { drive: "a", made: 3, miles: 2.5 } }) }) })
await feed.start()
assert.deepEqual([heard.length, heard[0].report.made, heard[0].rows[0].gear], [1, 3, "P"])
feed.stop()

// The page: everything the report needs is loaded with the Dashboard, and every touch counts.
const page = readFileSync(new URL("../web/js/dashboard.js", import.meta.url), "utf8")
assert.match(page, /^import \{ ReportView, reportLength, reportName \} from "\.\/drive-report\.js"$/m)
assert.match(page, /@pointerdown\.capture="park\.touch\(\)"/)
assert.match(page, /@click="park\.close\(\)"/)
