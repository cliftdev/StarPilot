import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { GIVE_UP_MS, MarkButton, Marker, SAVED_MS, TRY_MS, markable } from "../web/js/mark.js"
import { TruckPage, TruckView } from "../web/js/truck.js"

const flush = async () => { for (let count = 0; count < 20; count++) await Promise.resolve() }
const saved = { ok: true, status: 200, json: async () => ({ saved: true, id: "x:1" }) }
const refused = (status, error = "") => ({ ok: false, status, json: async () => ({ error }) })

// answers: one per request. An answer is a response, an error, or null for one that never comes. took: how long each one takes.
function fixture(answers, took = 0) {
  let now = 0, id = 0, number = 0
  const timers = new Map(), states = [], requests = []
  const later = (fn, ms) => { timers.set(++id, { fn, due: now + ms }); return id }
  const marker = new Marker({ publish: state => states.push({ ...state, at: now }), now: () => now, later, cancel: timer => timers.delete(timer), number: () => `press${++number}`,
    fetcher: (url, options) => new Promise((resolve, reject) => {
      requests.push({ url, ...options, body: JSON.parse(options.body), at: now })
      const answer = answers.length > 1 ? answers.shift() : answers[0]
      options.signal.addEventListener("abort", () => reject(new Error("aborted")))
      if (answer !== null) later(() => answer instanceof Error ? reject(answer) : resolve(answer), took)
    }) })
  const advance = async ms => {
    const end = now + ms
    await flush()
    for (;;) {
      const next = [...timers].filter(([, timer]) => timer.due <= end).sort((a, b) => a[1].due - b[1].due || a[0] - b[0])[0]
      if (!next) break
      now = next[1].due; timers.delete(next[0]); next[1].fn(); await flush()
    }
    now = end
  }
  return { marker, states, requests, timers, advance, shown: () => states.map(state => state.status) }
}

{ // One press: saved, "Marked" for two seconds, then ready again.
  const f = fixture([saved], 40)
  f.marker.press()
  assert.deepEqual(f.shown(), ["saving"])
  await f.advance(40)
  assert.deepEqual([f.shown(), f.requests.length], [["saving", "saved"], 1])
  const { url, method, body, headers } = f.requests[0]
  assert.deepEqual([url, method, body, headers], ["./api/truck/marks", "POST", { press: "press1", agoMs: 0 }, { "Content-Type": "application/json" }])
  await f.advance(SAVED_MS - 1)
  assert.equal(f.shown().at(-1), "saved")
  await f.advance(1)
  assert.deepEqual([f.shown().at(-1), SAVED_MS, f.timers.size], ["ready", 2000, 0])
  // The next press is a new one.
  f.marker.press()
  await f.advance(100)
  assert.equal(f.requests[1].body.press, "press2")
}
{ // A second tap while it saves, or while it says "Marked", is the same press.
  const f = fixture([saved], 300)
  f.marker.press(); f.marker.press()
  await f.advance(300)
  f.marker.press()
  await f.advance(10_000)
  assert.deepEqual([f.requests.length, f.shown()], [1, ["saving", "saved", "ready"]])
}
{ // A lost answer: asked again with the same number and the age of the press.
  const f = fixture([null, new TypeError("network"), refused(503), saved], 20)
  f.marker.press()
  await f.advance(20_000)
  assert.deepEqual(f.shown(), ["saving", "saved", "ready"])
  assert.deepEqual(new Set(f.requests.map(request => request.body.press)), new Set(["press1"]))
  assert.deepEqual(f.requests.map(request => request.body.agoMs), f.requests.map(request => request.at))
  assert.ok(f.requests[1].at >= TRY_MS && f.requests.length === 4)
}
for (const [answer, note] of [[null, "No connection"], [new TypeError("network"), "No connection"], [refused(503), "Press again"], [refused(401), "Press again"],
  [{ ok: true, status: 200, json: async () => ({}) }, "Press again"], [{ ok: true, status: 200, json: async () => { throw new Error("html") } }, "Press again"]]) {
  // Never silently lost: it says "Not saved" in time, and keeps saying it until the next press.
  const f = fixture([answer], 20)
  f.marker.press()
  await f.advance(60_000)
  assert.deepEqual([f.shown(), f.states.at(-1).note], [["saving", "failed"], note], String(answer?.status ?? answer))
  assert.ok(f.states.at(-1).at <= GIVE_UP_MS + TRY_MS && f.timers.size === 0)
  assert.ok(f.requests.length <= 9)
  f.marker.press()
  assert.equal(f.shown().at(-1), "saving")
}
{ // Galaxy started again and the page signs in anew: the press waits for that.
  const f = fixture([refused(401), refused(401), saved], 20)
  f.marker.press()
  await f.advance(5000)
  assert.deepEqual([f.requests.length, f.shown()], [3, ["saving", "saved", "ready"]])
}
{ // Asking again doesn't help here, so the answer comes at once.
  for (const [status, note] of [[409, "Nothing is being recorded"], [400, "Press again"], [403, "Press again"]]) {
    const f = fixture([refused(status, "x")], 20)
    f.marker.press()
    await f.advance(20)
    assert.deepEqual([f.requests.length, f.shown().at(-1), f.states.at(-1).note], [1, "failed", note])
  }
}
{ // The page is left while a press is being saved: it still arrives, and nothing is shown any more.
  const f = fixture([null, saved], 20)
  f.marker.press()
  f.marker.close()
  await f.advance(20_000)
  assert.deepEqual([f.requests.length, f.shown(), f.timers.size], [2, ["saving"], 0])
}

// Every press has its own number, in the form the server takes.
const numbers = Array.from({ length: 200 }, () => { let seen; new Marker({ publish: () => {}, later: () => 1, fetcher: async (_, options) => { seen = JSON.parse(options.body).press; return saved } }).press(); return seen })
assert.ok(new Set(numbers).size === 200 && numbers.every(value => /^[0-9a-f]{16}$/.test(value)))

const label = status => MarkButton.computed.label.call({ status })
assert.deepEqual(["ready", "saving", "saved", "failed"].map(label), ["Mark", "Saving…", "Marked", "Not saved"])

// The button is there while the truck is on, and stays when the connection is lost, or the press could not even be tried.
assert.deepEqual(["waiting", "off", "other-vehicle", "unavailable"].map(state => markable(state, false)), [false, false, false, false])
assert.deepEqual(["current", "waiting", "unavailable", "off", "other-vehicle"].map(state => markable(state, true)), [true, true, true, false, false])
const page = { ...TruckPage.data(), unauthorized: () => {} }
TruckPage.created.call(page)
for (const [state, there] of [["waiting", false], ["current", true], ["unavailable", true], ["current", true], ["off", false], ["unavailable", false]]) {
  page.feed.publish({ state, values: null, old: false })
  assert.equal(page.marking, there, state)
}
assert.match(TruckPage.template, /<MarkButton v-if="mode === 'local' && marking" \/>/)
assert.doesNotMatch(TruckView.template, /MarkButton/)

// Quiet: no sound, no pop-up, and one address.
const source = readFileSync(new URL("../web/js/mark.js", import.meta.url), "utf8")
assert.doesNotMatch(source, /Audio|vibrate|Notification|alert\(/)
assert.deepEqual(source.match(/\.\/api\/[a-z/]+/g), ["./api/truck/marks"])
console.log("Mark button checks passed")
