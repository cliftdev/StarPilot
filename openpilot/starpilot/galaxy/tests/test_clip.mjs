import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { ClipLoader, MarkClip, NAMES, TEXTS, WIDTH, clock, moving, pedals, picture, rowAt, shortNote, steering, tiles, validClip, validNumbers } from "../web/js/clip.js"
import { pedalsBy } from "../web/js/dashboard.js"
import { ReportPage, ReportView } from "../web/js/drive-report.js"
import { TripsPage, TripsView } from "../web/js/trips.js"

const none = { speedMph: null, cruiseSetMph: null, autoGas: null, autoBrake: null, youGas: null, youBrake: null, wheelDeg: null, laneLeftIn: null, laneRightIn: null, aheadFt: null, gapS: null,
  closingMph: null, steers: null, hands: null, cruise: null, autoPedals: null }
const some = { speedMph: 71.6, cruiseSetMph: 73, autoGas: 30, autoBrake: 0, youGas: 0, youBrake: 0, wheelDeg: -3.4, laneLeftIn: 50, laneRightIn: 62, aheadFt: 142, gapS: 1.4, closingMph: 3.2,
  steers: true, hands: false, cruise: "active", autoPedals: "openpilot" }
// rows: [how many, changes]
const columns = (...spells) => {
  const rows = spells.flatMap(([count, changes]) => Array.from({ length: count }, () => ({ ...some, ...changes })))
  return { schemaVersion: 1, step: .1, ...Object.fromEntries(Object.keys(some).map(key => [key, rows.map(row => row[key])])) }
}
const ready = { schemaVersion: 1, state: "ready", seconds: 20, mark: 12, kept: false }
const deleted = { schemaVersion: 1, state: "deleted", undo: true }

// Only a complete, plausible answer reaches the page.
for (const right of [ready, { ...ready, kept: true }, deleted, { ...deleted, undo: false }, ...["gone", "recording", "unreadable", "driving"].map(state => ({ schemaVersion: 1, state }))]) assert.ok(validClip(right), JSON.stringify(right))
for (const wrong of [null, {}, { ...ready, schemaVersion: 2 }, { ...ready, state: "?" }, { ...ready, kept: undefined }, { ...deleted, undo: undefined }, { ...ready, seconds: 0 }, { ...ready, seconds: 1e9 }, { ...ready, seconds: "20" }, { ...ready, mark: null }]) assert.ok(!validClip(wrong), JSON.stringify(wrong))
const all = columns([200, {}])
assert.ok(validNumbers(all) && validNumbers(columns([5, none])))
for (const wrong of [null, {}, { ...all, step: .2 }, { ...all, schemaVersion: 2 }, { ...all, steers: [] }, { ...all, hands: undefined }, { ...all, speedMph: all.speedMph.slice(1) }, columns([5, { speedMph: "70" }]),
  columns([5, { steers: 1 }]), columns([5, { cruise: "on" }]), columns([5, { autoPedals: "nobody" }]), columns([600, {}])]) assert.ok(!validNumbers(wrong))

// The number for a second of the video, and nothing invented behind the last one.
const two = columns([10, { speedMph: 50 }], [10, { speedMph: 60 }])
assert.deepEqual([0, .99, 1, 1.1, 1.95, 2, 20, -1].map(at => rowAt(two, at).speedMph), [50, 50, 60, 60, 60, null, null, 50])
assert.equal(rowAt(columns(...Array.from({ length: 30 }, (_, index) => [1, { speedMph: index }])), .3).speedMph, 3)  // .3 / .1 is a little less than 3

// Who drove: the same word as the Dashboard has for every state, and a foot on the gas is the driver's.
for (const cruise of ["active", "ready", "off", null]) {
  for (const autoPedals of ["openpilot", "cruise", null]) {
    assert.equal(pedals({ ...none, cruise, autoPedals }), pedalsBy({ cruise, autoPedals }), `${cruise} ${autoPedals}`)
    assert.equal(pedals({ ...none, cruise, autoPedals, youGas: 5 }), "you")
    assert.equal(pedals({ ...none, cruise, autoPedals, youGas: 1 }), pedalsBy({ cruise, autoPedals }))
  }
}
assert.deepEqual([[true, false], [true, true], [false, true], [null, null]].map(([steers, hands]) => steering({ steers, hands })), ["openpilot", "both", "you", null])

const said = changes => tiles({ ...some, ...changes }).map(item => `${item.name}: ${item.value} ${item.unit ?? ""}`.trim() + ` (${item.note})`)
assert.deepEqual(said({}), ["Speed: 72 mph (cruise set to 73)", "Car ahead: 142 ft (1.4 s, closing 3 mph)", "Steering: openpilot (wheel 3° right, 6 in left of center)", "Gas and brake: openpilot (gas 30%)"])
assert.deepEqual(said({ cruise: "ready", steers: false, youBrake: 40, wheelDeg: 12.2, laneLeftIn: 60, laneRightIn: 58, closingMph: -8, aheadFt: 90 }),
  ["Speed: 72 mph (cruise ready)", "Car ahead: 90 ft (1.4 s, 8 mph faster)", "Steering: you (wheel 12° left, centered in the lane)", "Gas and brake: you (brake 40%)"])
assert.deepEqual(said({ cruise: "active", autoPedals: "cruise", autoGas: 0, autoBrake: 12, hands: true, laneLeftIn: null, wheelDeg: .4, closingMph: .3, cruiseSetMph: null }),
  ["Speed: 72 mph (cruise on)", "Car ahead: 142 ft (1.4 s, same speed)", "Steering: openpilot and you (wheel straight)", "Gas and brake: truck's cruise (brake 12%)"])
assert.deepEqual(said({ cruise: "off", youGas: 1, aheadFt: null, gapS: null, closingMph: null }).filter((_, index) => index !== 2), ["Speed: 72 mph (cruise off)", "Car ahead: —  (none seen)".replace("  ", " "), "Gas and brake: you (no gas, no brake)"])
assert.deepEqual(said(none), ["Speed: — mph ()", "Car ahead: — (none seen)", "Steering: — ()", "Gas and brake: — ()"])
assert.deepEqual(said({ youGas: 22 })[3], "Gas and brake: you (gas 22%)")
assert.deepEqual(Object.keys(NAMES), ["openpilot", "cruise", "you", "both"])

// The picture under the video: a second of the video is at the same place in every row.
const drawn = picture(columns([50, { steers: false, cruise: "off" }], [100, {}], [20, { hands: true, speedMph: 50, wheelDeg: 20 }], [30, { steers: null, cruise: null, youGas: null, aheadFt: null }]), ready)
assert.deepEqual(drawn.lanes.map(lane => lane.runs.map(run => [run.key, run.x, Math.round(run.width)])), [[["you", 0, 85], ["openpilot", 85, 170], ["both", 255, 34]], [["you", 0, 85], ["openpilot", 85, 204]]])
assert.deepEqual(drawn.charts.map(chart => [chart.id, chart.name]), [["speed", "Speed, 50 to 72 mph"], ["wheel", "Steering wheel, up to 20° left (up) and 3° right"], ["ahead", "Car ahead, 142 ft"]])
assert.deepEqual([drawn.mark, drawn.ticks.map(tick => [tick.text, Math.round(tick.x)])], [204, [["−10 s", 34], ["−5 s", 119], ["+5 s", 289]]])
for (const chart of drawn.charts) {
  for (const { path } of chart.lines) {
    for (const [, x, y] of path.matchAll(/[ML](\S+) ([\d.-]+)/g)) assert.ok(x >= 0 && x <= WIDTH && y >= chart.top + 7.9 && y <= chart.top + 44.1, `${chart.id} ${x} ${y}`)
  }
}
const at = (id, seconds) => { const step = drawn.charts.find(chart => chart.id === id).lines.at(-1).path.split(/(?=[ML])/)[Math.round(seconds * 10)]; return step.slice(1).split(" ").map(Number) }
assert.ok(at("speed", 16)[1] > at("speed", 14)[1] && at("wheel", 16)[1] < at("wheel", 14)[1])  // slower is lower, to the left is up
assert.equal(at("speed", 10)[0], 170)
// What isn't known is a gap and no line, and a chart without a value isn't there.
const holes = picture(columns([10, {}], [10, { speedMph: null }], [10, {}]), ready).charts[0].lines.at(-1).path
assert.deepEqual([holes.match(/M/g).length, holes.match(/L/g).length], [2, 18])
assert.deepEqual(picture(columns([10, none]), ready).charts, [])
assert.deepEqual(picture(columns([10, none]), ready).lanes.map(lane => lane.runs), [[], []])
assert.equal(picture(all, { seconds: 8, mark: 0 }).mark, 1)

// Something is only said when a part of the video is missing.
assert.deepEqual([[12.4, 20.4], [3, 11], [12, 14.6], [2.2, 5.1]].map(([mark, end]) => shortNote({ mark }, end)),
  ["", "The video starts 3 s before your mark.", "The video ends 3 s after your mark.", "The video starts 2 s before your mark. It ends 3 s after."])
// The last pictures of a drive can be missing, or the mark lies just outside of it: then the video ends before the mark, or starts after it.
assert.deepEqual([[12.4, 7.5], [12.4, 11.4], [12.4, 12.1], [12.4, 12.8], [5, 3], [5, 5.2], [-1, 7], [-1.6, 4], [.3, 8.3], [-.4, 7.6]].map(([mark, end]) => shortNote({ mark }, end)),
  ["The video ends 5 s before your mark.", "The video ends 1 s before your mark.", "The video ends at your mark.", "The video ends at your mark.", "The video starts 5 s before your mark. It ends 2 s before.",
    "The video starts 5 s before your mark. It ends at your mark.", "The video starts 1 s after your mark.", "The video starts 2 s after your mark. It ends 6 s after.",
    "The video starts at your mark.", "The video starts at your mark."])
assert.deepEqual([0, 11.8, 14].map(second => clock(second, 12)), ["12 s before your mark", "At your mark", "2 s after your mark"])
assert.deepEqual([{ values: null }, { values: { gear: null } }, { values: { gear: "P" } }, { values: { gear: "D4" } }, { values: { gear: "N" } }].map(moving), [false, false, false, true, true])

// Asks for the video first and then for the numbers. Every answer has its words.
const reply = (status, body) => ({ ok: status < 300, status, json: async () => { if (body === undefined) throw new Error(); return body } })
function loader(answers) {
  const seen = { asked: [], states: [], timers: [], unauthorized: 0 }
  seen.loader = new ClipLoader({ mark: "0000002a--0123456789:5", publish: state => seen.states.push(state), unauthorized: () => seen.unauthorized++,
    later: (fn, ms) => { seen.timers.push({ fn, ms }); return seen.timers.length }, cancel: id => { if (id) seen.timers[id - 1].cancelled = true },
    fetcher: async (url, options) => { seen.asked.push([url, options]); const answer = answers.shift(); if (answer instanceof Error) throw answer; return typeof answer === "function" ? answer() : answer } })
  return seen
}
{
  const seen = loader([reply(200, ready), reply(200, all)])
  await seen.loader.start()
  assert.deepEqual(seen.asked.map(([url]) => url), ["./api/truck/clip?mark=0000002a--0123456789%3A5", "./api/truck/clip/numbers?mark=0000002a--0123456789%3A5"])
  assert.ok(seen.asked.every(([, options]) => options.credentials === "same-origin" && options.method === undefined))
  assert.deepEqual(seen.states.map(state => [state.state, Boolean(state.clip), Boolean(state.numbers), state.missing]), [["ready", true, false, false], ["ready", true, true, false]])
  assert.ok(seen.timers.every(timer => timer.cancelled))
}
for (const [answer, state, again] of [[reply(200, { schemaVersion: 1, state: "gone" }), "gone"], [reply(200, { schemaVersion: 1, state: "driving" }), "driving"], [reply(200, { schemaVersion: 1, state: "unreadable" }), "unreadable"],
  [reply(200, { schemaVersion: 1, state: "recording" }), "recording", 10000], [new TypeError("no network"), "offline", 5000], [reply(403, { code: "local_only" }), "remote"], [reply(404, {}), "gone"], [reply(503, { error: "x" }), "unreadable"],
  [reply(200, { ...ready, seconds: null }), "unreadable"], [reply(200), "unreadable"]]) {
  const seen = loader([answer, reply(200, ready), reply(200, all)])
  await seen.loader.start()
  assert.deepEqual([seen.asked.length, seen.states], [1, [{ state, clip: null, numbers: null, missing: false, undo: false }]], state)
  assert.ok(TEXTS[state]?.length > 20, state)
  const waiting = seen.timers.filter(timer => !timer.cancelled)
  assert.deepEqual(waiting.map(timer => timer.ms), again ? [again] : [], state)
  if (again) { await waiting[0].fn(); assert.equal(seen.states.at(-1).state, "ready") }  // by itself, once it is there
}
{
  const seen = loader([reply(200, ready), reply(503, { error: "This can't be read" })])
  await seen.loader.start()
  assert.deepEqual([seen.states.at(-1).state, seen.states.at(-1).missing], ["ready", true])  // the video stays
  for (const answer of [reply(401, {}), reply(503, { code: "setup_required" })]) {
    const out = loader([answer])
    await out.loader.start()
    assert.deepEqual([out.unauthorized, out.states.length], [1, 0])
  }
}
{ // Whoever has left gets nothing more, and nothing is asked again.
  let free
  const seen = loader([() => new Promise(resolve => { free = () => resolve(reply(200, ready)) })])
  const running = seen.loader.start()
  seen.loader.stop()
  assert.ok(seen.asked[0][1].signal.aborted)
  free()
  await running
  assert.deepEqual([seen.states, seen.asked.length], [[], 1])
  const later = loader([reply(200, { schemaVersion: 1, state: "recording" })])
  await later.loader.start()
  later.loader.stop()
  assert.ok(later.timers.every(timer => timer.cancelled))
}

// The page's part: the video leads, a touch leads the video, and nothing plays out of Park or behind the page.
function mount(props = {}) {
  const calls = [], video = { currentTime: 0, paused: false, pause() { this.paused = true; calls.push("pause") }, removeAttribute: name => calls.push("no " + name), load: () => calls.push("load") }
  const view = { mark: "a:5", moving: false, unauthorized: () => {}, ...MarkClip.data(), $refs: { video, picture: { getBoundingClientRect: () => ({ left: 10, width: 340 }) } }, ...props }
  for (const [name, get] of Object.entries(MarkClip.computed)) Object.defineProperty(view, name, { get })
  Object.assign(view, MarkClip.methods)
  MarkClip.created.call(view)
  view.loader = { url: view.loader.url.bind(view.loader), start: () => calls.push("start"), stop: () => calls.push("stop") }
  return { view, calls, video }
}
// Deleting a clip that was put away, and bringing it back. Whatever goes wrong is said, and nothing on the page changes then.
{
  const asked = [], states = []
  let answer = { status: 200, body: deleted }, unauthorized = 0
  const loader = new ClipLoader({ mark: "a:5", publish: state => states.push(state), unauthorized: () => unauthorized++, later: () => 0, cancel: () => {},
    fetcher: async (url, options) => { asked.push([url, options]); if (answer instanceof Error) throw answer; return { ok: answer.status === 200, status: answer.status, json: async () => answer.body } } })
  assert.equal(await loader.change("delete"), "")
  const [url, { method, headers, body, credentials }] = asked[0]
  assert.deepEqual([url, method, headers, JSON.parse(body), credentials], ["./api/truck/clip", "POST", { "Content-Type": "application/json" }, { mark: "a:5", action: "delete" }, "same-origin"])
  for (const [next, said] of [[{ status: 409, body: { error: "Clips can be deleted while the truck is parked" } }, "Clips can be deleted while the truck is parked"],
    [{ status: 500, body: null }, "That didn't work."], [{ status: 200, body: { schemaVersion: 1 } }, "That didn't work."], [new Error("gone"), "No connection to the comma."],
    [{ status: 403, body: { code: "local_only" } }, "That didn't work."]]) {
    answer = next
    assert.equal(await loader.change("restore"), said)
  }
  assert.deepEqual([states, unauthorized], [[], 0])
  answer = { status: 401, body: null }
  assert.equal(await loader.change("delete"), "Sign in again.")
  assert.equal(unauthorized, 1)
  answer = { status: 200, body: deleted }
  await loader.start()
  assert.deepEqual(states, [{ state: "deleted", clip: null, numbers: null, missing: false, undo: true }])
}
const listeners = new Map()
globalThis.document = { hidden: false, addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: name => listeners.delete(name) }
{
  const { view, calls, video } = mount()
  MarkClip.mounted.call(view)
  assert.deepEqual([calls.splice(0), view.text, view.url], [["start"], TEXTS.loading, "./api/truck/clip/video?mark=a%3A5"])
  Object.assign(view, { state: "ready", clip: ready, numbers: all })
  assert.deepEqual([view.text, view.short, view.legend.map(item => item[0])], ["", "", ["openpilot"]])
  view.loaded({ target: { duration: 14 } })
  assert.equal(view.short, "The video ends 2 s after your mark.")  // the power went before the last pictures were written
  view.loaded({ target: { duration: Infinity } })
  assert.equal(view.length, 14)
  view.moved({ target: { currentTime: 5.04 } })  // a browser that doesn't say which picture it shows
  assert.deepEqual([view.at, view.cursor], [5, 85])
  // One that does: the numbers go by the picture on the screen, and not by the second the player is on its way to.
  let shown = []
  video.requestVideoFrameCallback = fn => shown.push(fn)
  Object.assign(video, { duration: 14, currentTime: 9 })
  view.loaded({ target: video })
  view.moved({ target: video })
  assert.deepEqual([view.at, shown.length], [5, 1])
  shown.pop()(0, { mediaTime: 6.25 })
  assert.deepEqual([view.at, shown.length], [6.3, 1])
  view.$refs.video = {}
  shown.pop()(0, { mediaTime: 8 })
  assert.deepEqual([view.at, shown.length], [6.3, 0])  // that video is no longer on the page
  view.$refs.video = video
  view.touch({ type: "pointerdown", clientX: 10 + 170 })
  assert.deepEqual([view.at, video.currentTime, video.paused], [10, 10, true])
  view.touch({ type: "pointermove", pointerType: "mouse", buttons: 0, clientX: 10 })
  assert.equal(view.at, 10)
  view.touch({ type: "pointermove", pointerType: "touch", clientX: 9999 })
  assert.deepEqual([view.at, video.currentTime], [13.9, 13.9])  // no farther than the video goes: numbers and picture stay together
  view.$refs.video = undefined
  view.touch({ type: "pointerdown", clientX: 9999 })
  assert.equal(view.at, 19.9)  // without a video that plays the numbers can still be looked at
  view.$refs.video = video
  view.touch({ type: "pointerdown", clientX: -50 })
  assert.equal(view.at, 0)
  calls.length = 0
  document.hidden = true
  listeners.get("visibilitychange")()
  assert.deepEqual(calls.splice(0), ["pause"])
  // The truck leaves Park: the video goes at once, and comes back by itself in Park.
  view.moving = true
  MarkClip.watch.moving.call(view, true)
  assert.deepEqual([calls.splice(0), view.text, view.clip, view.numbers], [["stop", "pause", "no src", "load"], TEXTS.driving, null, null])
  view.moving = false
  MarkClip.watch.moving.call(view, false)
  assert.deepEqual([calls.splice(0), view.text], [["start"], TEXTS.loading])
  MarkClip.beforeUnmount.call(view)
  assert.deepEqual([calls.splice(0), listeners.size], [["stop", "pause", "no src", "load"], 0])
  const other = mount({ moving: true })
  MarkClip.mounted.call(other.view)
  assert.deepEqual([other.calls, other.view.text], [[], TEXTS.driving])
  other.view.failed()
  assert.equal(other.view.broken, true)

  const kept = mount(), said = []
  kept.view.loader.change = async action => { said.push(action); return kept.answer }
  Object.assign(kept.view, { state: "ready", clip: { ...ready, kept: true }, numbers: all })
  kept.answer = "That didn't work."
  await kept.view.change("delete")
  assert.deepEqual([said.splice(0), kept.calls.splice(0), kept.view.state, kept.view.note, kept.view.busy], [["delete"], [], "ready", "That didn't work.", false])
  kept.answer = ""
  const running = kept.view.change("delete")
  await kept.view.change("delete")  // a second tap
  await running
  assert.deepEqual([said.splice(0), kept.calls.splice(0), kept.view.state, kept.view.note, kept.view.clip], [["delete"], ["pause", "no src", "load", "start"], "loading", "", null])
  Object.assign(kept.view, { state: "deleted", undo: true })
  assert.equal(kept.view.text, TEXTS.deleted)
  const leaving = kept.view.change("restore")
  MarkClip.beforeUnmount.call(kept.view)
  kept.calls.length = 0
  await leaving
  assert.deepEqual([said, kept.calls], [["restore"], []])  // the page was left meanwhile: nothing is asked any more
}
delete globalThis.document
assert.match(MarkClip.template, /<video v-if="!broken"[^>]*controls playsinline muted autoplay/)
assert.match(MarkClip.template, /<p v-else role="status">The video can't be played\.<\/p>/)
assert.match(MarkClip.template, /<div v-if="clip\.kept" class="gx-clip__kept">[^]*:disabled="busy" @click="change\('delete'\)">Delete clip</)
assert.match(MarkClip.template, /<div v-if="undo && !moving" class="gx-clip__kept"><button[^>]*:disabled="busy" @click="change\('restore'\)">Undo</)

// Both pages have it: in an opened mark of the trip log, and behind a button in the drive's report. There only where links lead somewhere.
const marks = TripsView.components.TripMarks
assert.match(marks.template, /<div v-if="opened === mark\.id" class="gx-trips__word">\s*<MarkClip :mark="mark\.id" :moving="moving" :unauthorized="unauthorized" \/>/)
assert.match(ReportView.template, /<button v-if="linked && item\.id"[^>]*@click="watch\(item\.id\)">/)
assert.match(ReportView.template, /<MarkClip v-if="linked && item\.id && watched === item\.id" :mark="item\.id" :moving="moving" :unauthorized="unauthorized" \/>/)
const opened = [], report = { watched: null, $emit: (name, value) => opened.push([name, value]) }
for (const id of ["a", "b", "b"]) ReportView.methods.watch.call(report, id)
assert.deepEqual(opened, [["open", true], ["open", true], ["open", false]])
for (const [page, open] of [[TripsPage, "opened"], [ReportPage, "watched"]]) {
  assert.match(page.template, /:moving="moving"[^>]*:unauthorized="unauthorized"/)
  assert.equal(page.computed.moving.call({ truck: { state: "current", values: { gear: "D" } } }), true)
  assert.equal(page.computed.moving.call({ truck: page.data().truck }), false)
  const polls = [], view = { live: { active: false, start() { this.active = true; polls.push("on") }, stop() { this.active = false; polls.push("off") } } }
  for (const state of [true, true, false, false]) page.methods[open].call(view, state)
  assert.deepEqual(polls, ["on", "off"])  // the truck is only asked while a mark is open
}

const read = path => readFileSync(new URL(path, import.meta.url), "utf8")
assert.match(read("../web/index.html"), /css\/clip\.css/)
assert.doesNotMatch(read("../web/js/clip.js"), /Audio|vibrate|Notification|alert\(|confirm\(|localStorage/)
