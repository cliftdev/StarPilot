import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { ChecklistPage, ChecklistView, KEPT_HOURS, Waiting, clock, counting, shows, validChecklist } from "../web/js/checklist.js"

const steps = ["Hitch locked, pin in", "Chains crossed, hooked", "Tire pressure"].map((name, index) => ({ id: index + 1, name, trailer: null }))
const body = (changes = {}) => ({ trailer: null, trailers: [], steps, ticks: [], fresh: null, ...changes })
const answer = (value = {}, changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: null, until: null, checklist: body(value), ...changes })
const tick = (step, time, done = true) => ({ step, done, time })
const mount = (component, props) => {
  const view = { ...props, ...component.data?.call(props), events: [], $emit: (...event) => view.events.push(event) }
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get })
  return Object.assign(view, component.methods)
}
const H = 3600, now = 1_800_000_000

// What the comma may answer.
assert.equal(validChecklist(answer({ trailer: 2, trailers: [{ id: 2, name: "Boat" }], ticks: [tick(1, 5.25)], fresh: { until: 0, time: 5 } })), true)
for (const wrong of [{ steps: null }, { ticks: [{ step: 1, done: 1, time: 5 }] }, { ticks: [{ step: 1, done: true, time: null }] }, { fresh: { until: 1 } }, { trailer: "1" }, { steps: [{ id: 1, name: 5, trailer: null }] }])
  assert.equal(validChecklist(answer(wrong)), false, JSON.stringify(wrong))
assert.equal(validChecklist({ ...answer(), checklist: null }), false)

// ---- Which ticks count
const counts = (ticks, { fresh = null, waiting = [], list = 0, at = now } = {}) => counting({ ticks, fresh }, waiting, list, at).taps.filter(item => item.done).map(item => item.step).sort()
{
  assert.deepEqual(counts([tick(1, now - 60), tick(2, now - 30, false), tick(3, now)]), [1, 3])
  // Twelve hours after the last tap all of them go at once, never one after the other.
  const evening = [tick(1, now - 11 * H), tick(2, now - 10 * H)]
  assert.deepEqual([counts(evening), counts(evening, { at: now + 2 * H - 1 }), counts(evening, { at: now + 2 * H + 1 })], [[1, 2], [1, 2], []])
  // Then a tap begins a new list, and what was ticked last week doesn't come back with it.
  assert.deepEqual(counts([tick(1, now - 170 * H), tick(2, now - 169 * H), tick(3, now)]), [3])
  assert.deepEqual(counts([tick(1, now - 170 * H), tick(2, now - 169 * H)], { waiting: [{ list: 0, ...tick(3, now) }] }), [3])
  // Taking a tick away is a tap, too: the rest stays.
  assert.deepEqual(counts([tick(1, now - 11 * H), tick(2, now, false)], { at: now + 11 * H }), [1])
  // Begun in the evening and finished in the morning, with less than twelve hours between.
  assert.deepEqual(counts([tick(1, now - 20 * H), tick(2, now - 9 * H), tick(3, now)]), [1, 2, 3])
  // Of one step the newest counts, wherever it is, and a tap for another trailer doesn't.
  assert.deepEqual(counts([tick(1, now - 9)], { waiting: [{ list: 0, ...tick(1, now - 5, false) }, { list: 0, ...tick(2, now - 4) }, { list: 7, ...tick(3, now) }] }), [2])
  assert.deepEqual(counts([tick(1, now - 2)], { waiting: [{ list: 0, ...tick(1, now - 5, false) }] }), [1])
  // Started over, and taken back again.
  const over = (until, time) => ({ until, time })
  assert.deepEqual(counts([tick(1, now - 9), tick(2, now - 1)], { fresh: over(now - 5, now - 4) }), [2])
  assert.deepEqual(counts([tick(1, now - 9), tick(2, now - 1)], { fresh: over(now - 5, now - 4), waiting: [{ list: 0, time: now, fresh: over(0, now) }] }), [1, 2])
  assert.deepEqual(counts([tick(1, now - 9)], { fresh: over(0, now - 2), waiting: [{ list: 0, time: now - 3, fresh: over(now - 3, now - 3) }] }), [1])
  // Another phone's clock is some minutes ahead.
  assert.deepEqual(counts([tick(1, now + 300), tick(2, now - 5)]), [1, 2])
  assert.equal(KEPT_HOURS, 12)
}

// ---- The page as it is seen and tapped
let time = now * 1000
const realNow = Date.now
Date.now = () => time
{
  const view = mount(ChecklistView, { data: answer(), waiting: [], unsent: 0, now, direct: true, lost: false, parked: true, truck: null, note: "" })
  const taps = () => view.events.filter(event => event[0] === "tap").map(event => event[1])
  assert.deepEqual([view.ticked, view.all, view.kept], [0, false, ""])
  view.tap(view.rows[0])
  view.tap(view.rows[0])  // the glove touches twice
  assert.deepEqual(taps(), [{ list: 0, step: 1, done: true, time: now }])
  view.waiting = taps()
  view.tap(view.rows[1])  // another one right after
  view.waiting = taps()
  time += 700
  view.tap(view.rows[0])
  view.waiting = taps().slice(1)
  assert.deepEqual([taps().length, taps().at(-1).done, view.ticked], [3, false, 1])
  view.waiting = steps.map(step => ({ list: 0, ...tick(step.id, now) }))
  assert.deepEqual([view.all, view.last], [true, now])
  // Start over, and Undo at the same place: not with one double tap.
  view.over(); view.over(view.before?.until)
  const over = taps().at(-1)
  assert.deepEqual([over.fresh.until, over.fresh.time === over.time, over.time > now, view.before], [now, true, true, { list: 0, until: 0 }])
  view.waiting = [...view.waiting, over]
  assert.deepEqual([view.ticked, view.last, view.kept], [0, 0, ""])
  time += 700
  view.over(view.before.until)
  assert.equal(view.before, null)
  view.waiting = [...view.waiting.slice(0, 3), taps().at(-1)]
  assert.equal(view.all, true)
  // A tap after starting over counts, also when the last tick came from a phone whose clock is ahead.
  Object.assign(view, { waiting: [], data: answer({ ticks: [tick(1, now + 300)] }) })
  time += 700; view.over(); view.waiting = [taps().at(-1)]; time += 700
  assert.equal(view.ticked, 0)
  view.tap(view.rows[0]); view.waiting = taps().slice(-2)
  assert.deepEqual(view.done, { 1: taps().at(-1).time })
  // Driving, or not directly connected: only for looking.
  const before = taps().length
  for (const off of [{ parked: false, direct: true }, { parked: true, direct: false }]) { Object.assign(view, off); time += 700; view.tap(view.rows[1]); view.over() }
  assert.equal(taps().length, before)
}
{
  // Steps of other trailers aren't there, and each trailer has its own ticks. A list without steps is never "all done".
  const mine = [...steps, { id: 101, name: "Drain plug in", trailer: 1 }, { id: 102, name: "Ramps up", trailer: 2 }], trailers = [{ id: 1, name: "Boat" }, { id: 2, name: "Flatbed" }]
  const view = trailer => mount(ChecklistView, { data: answer({ trailer, trailers, steps: mine }), waiting: [{ list: 1, ...tick(101, now) }], unsent: 1, now, direct: true, lost: false, parked: true, truck: null, note: "" })
  assert.deepEqual([null, 1, 2].map(trailer => [view(trailer).rows.map(row => row.id), view(trailer).ticked]), [[[1, 2, 3], 0], [[1, 2, 3, 101], 1], [[1, 2, 3, 102], 0]])
  assert.deepEqual([view(1).called(2), view(1).called(9)], ["Flatbed", "a removed trailer"])
  assert.equal(mount(ChecklistView, { data: answer({ steps: [] }), waiting: [], unsent: 0, now, direct: true, parked: true, truck: null, note: "" }).all, false)
  // Where a tap is. Nothing is said while all is well.
  const says = changes => Object.assign(view(1), changes).kept
  assert.deepEqual([{ unsent: 0 }, { unsent: 2 }, { unsent: 0, lost: true }, { unsent: 1, lost: true }, { unsent: 2, lost: true }, { unsent: 2, parked: false }, { unsent: 0, parked: false }].map(says), ["", "",
    "No connection to the comma. You can go on: taps are kept on this phone.", "No connection to the comma. One tap is kept on this phone and sent later.",
    "No connection to the comma. 2 taps are kept on this phone and sent later.", "2 taps are kept on this phone until the truck is in Park.", ""])
}
{
  // Changing the list: one request at a time, and a form stays open when it wasn't saved.
  const view = mount(ChecklistView, { data: answer(), waiting: [], unsent: 0, now, direct: true, parked: true, truck: null, note: "" })
  view.edit(true); view.show(view.body.steps[1])
  assert.deepEqual([view.open, view.name, view.only, view.fine()], [2, "Chains crossed, hooked", null, true])
  view.name = "  "; view.save(view.body.steps[1])
  view.name = "x".repeat(41); view.save(view.body.steps[1])
  assert.equal(view.events.length, 0)
  view.name = " Chains "; view.save(view.body.steps[1]); view.save(view.body.steps[1])
  assert.deepEqual(view.events.map(event => event.slice(0, 2)), [["change", { action: "change", step: 2, name: "Chains", trailer: null }]])
  view.events[0][2](null)
  assert.deepEqual([view.open, view.busy], [2, false])
  view.move(view.body.steps[1], -1); view.events[1][2]({ saved: true })
  view.move(view.body.steps[0], -1); view.move(view.body.steps[2], 1)
  view.move(view.body.steps[0], 1)
  assert.deepEqual(view.events.slice(1).map(event => event[1].steps), [[2, 1, 3], [2, 1, 3]])
  view.events[2][2]({ saved: true })
  view.remove(view.body.steps[1]); view.events[3][2]({ saved: true })
  assert.deepEqual([view.open, view.removed], [null, 2])
  view.restore(); view.events[4][2](null)
  assert.equal(view.removed, 2)
  view.begin(); view.name = "Tow mirrors out"; view.add()
  assert.deepEqual([view.adding, view.events[5][1]], [true, { action: "add", name: "Tow mirrors out", trailer: null }])
}
Date.now = realNow
assert.match(clock(now, now), /^\d{1,2}:\d\d/)
assert.match(clock(now - 24 * H, now), /^[A-Z][a-z]{2} \d{1,2}:\d\d/)

// ---- What waits on the phone
const storage = (start = {}) => ({ all: { ...start }, getItem(key) { return this.all[key] ?? null }, setItem(key, value) { this.all[key] = value }, removeItem(key) { delete this.all[key] } })
{
  const own = storage(), waiting = new Waiting(own), one = { list: 0, ...tick(1, 5) }, two = { list: 1, ...tick(1, 6) }, over = { list: 0, time: 7, fresh: { until: 6, time: 7 } }
  waiting.add(one); waiting.add(two); waiting.add(over)
  assert.deepEqual(new Waiting(own).items, [one, two, over])
  const sent = waiting.items, later = { list: 0, ...tick(1, 9, false) }
  waiting.add(later)  // tapped while the others were on their way
  waiting.sent(sent)
  assert.deepEqual([waiting.items, new Waiting(own).items], [[later], [later]])
  waiting.sent([later])
  assert.deepEqual(own.all, {})  // nothing is left on the phone
  for (const broken of ["", "{", "null", "5", "[null, 5, {\"list\": 0}]", '[{"list":0,"step":1,"done":"yes","time":5}]', '[{"list":0,"time":5,"fresh":{"until":1,"time":4}}]']) assert.deepEqual(new Waiting(storage({ "truck-checklist-waiting": broken })).items, [], broken)
  const none = new Waiting({ getItem() { throw new Error("private") }, setItem() { throw new Error("full") }, removeItem() { throw new Error("private") } })
  none.add(one)
  assert.deepEqual(none.items, [one])  // without a place to keep it, it is still there as long as the page is
  assert.deepEqual([shows(body({ ticks: [tick(1, 5)] }), one), shows(body({ ticks: [tick(1, 4)] }), one), shows(body(), two), shows(body({ steps: [] }), one), shows(body(), over), shows(body({ fresh: { until: 6, time: 7 } }), over)],
    [true, false, true, true, false, true])
}

// ---- The whole way: phones that lose the connection before the request arrives, or before its answer does, against a comma that keeps the newest tap of each step.
const timers = new Map(), saved = Object.fromEntries(["setTimeout", "clearTimeout", "fetch", "document"].map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]))
let ids = 0
globalThis.setTimeout = (run, ms = 0) => { timers.set(++ids, { run, at: time + ms }); return ids }
globalThis.clearTimeout = id => timers.delete(id)
Date.now = () => time
const settle = () => new Promise(done => setImmediate(done))
const pass = async ms => {
  for (const end = time + ms; ;) {
    await settle(); await settle()
    const [id, next] = [...timers].filter(([, timer]) => timer.at <= end).sort((a, b) => a[1].at - b[1].at)[0] ?? []
    if (!next) { time = end; break }
    timers.delete(id); time = Math.max(time, next.at); next.run()
  }
  await settle(); await settle()
}
globalThis.document = { hidden: false, addEventListener() {}, removeEventListener() {} }
const comma = () => ({ gear: "P", ticks: {}, fresh: null, posts: [], refuse: null, live: null,
  async ask(path, options, line) {
    const reply = (status, value) => ({ ok: status === 200, status, json: async () => JSON.parse(JSON.stringify(value)) })
    if (line.down) throw new TypeError("Failed to fetch")
    if (path === "./api/truck/live") return reply(200, { schemaVersion: 1, state: this.live ? "current" : "off", values: this.live })
    if (options.method !== "POST") { const had = reply(200, answer({ ticks: Object.values(this.ticks), fresh: this.fresh })); await line.slow; return had }
    const change = JSON.parse(options.body)
    this.posts.push(change)
    if (this.refuse) return reply(...this.refuse)
    if (this.gear !== "P") return reply(409, { error: "The checklist can be changed while the truck is parked" })
    for (const item of change.ticks) if (!(this.ticks[item.step]?.time >= item.time)) this.ticks[item.step] = item
    if (change.fresh && !(this.fresh?.time >= change.fresh.time)) this.fresh = change.fresh
    if (line.deaf) throw new TypeError("Failed to fetch")  // it got there, the answer didn't
    return reply(200, { saved: true })
  } })
const phone = (from, keeps = storage()) => {
  const line = { down: false, deaf: false }, lost = []
  const props = { mode: "local", unauthorized: () => lost.push("signed out"), go() {}, direct: true }, page = { ...props, $props: props, lost: false }
  Object.assign(page, ChecklistPage.data.call(page), ChecklistPage.methods)
  for (const [name, get] of Object.entries(ChecklistPage.computed)) if (name !== "top") Object.defineProperty(page, name, { get })
  globalThis.localStorage = keeps
  const own = (path, options = {}) => { globalThis.fetch = null; return from.ask(path, options, line) }
  const send = page.send
  page.send = function () { return send.call(this, own) }
  ChecklistPage.created.call(page)
  for (const feed of [page.source, page.live]) feed.fetcher = own
  ChecklistPage.mounted.call(page)
  const view = () => mount(ChecklistView, { data: page.feed.data, waiting: [...page.settled, ...page.waiting], unsent: page.waiting.length, now: time / 1000, direct: true, lost: page.lost, parked: page.parked, truck: page.told, note: "" })
  return { page, line, lost, keeps, view, ticks: () => Object.keys(view().done).map(Number), close: () => ChecklistPage.beforeUnmount.call(page),
    // As the page does it: out of Park nothing can be tapped.
    tap(step) { const now = view(); now.tap(now.rows.find(row => row.id === step)); return now.events.map(event => (page.tap(event[1]), event[1]))[0] },
    over() { const now = view(); now.over(); page.tap(now.events[0][1]) } }
}
{
  const truck = comma(), one = phone(truck)
  await pass(100)
  one.tap(1); one.tap(2)
  await pass(100)
  assert.deepEqual([one.ticks(), Object.keys(truck.ticks), one.page.waiting, one.keeps.all, one.view().kept], [[1, 2], ["1", "2"], [], {}, ""])
  assert.equal(truck.posts.length, 2)  // the second tap waited for the first answer, nothing was sent twice
  // No connection: it goes on, says so once, and sends all of it in one request when the comma is there again.
  one.line.down = true
  one.tap(3)
  await pass(1000)
  one.tap(1)
  await pass(20000)
  assert.deepEqual([one.ticks(), one.view().kept], [[2, 3], "No connection to the comma. 2 taps are kept on this phone and sent later."])
  assert.equal(JSON.parse(one.keeps.all["truck-checklist-waiting"]).length, 2)
  one.line.down = false
  await pass(6000)
  assert.deepEqual([one.ticks(), one.view().kept, truck.posts.length, truck.posts.at(-1).ticks.map(item => [item.step, item.done])], [[2, 3], "", 3, [[3, true], [1, false]]])
  // Only the answer gets lost: it is sent again and changes nothing.
  one.line.deaf = true
  one.tap(1)
  await pass(4000)
  one.line.deaf = false
  await pass(6000)
  assert.deepEqual([one.ticks(), one.page.waiting, truck.posts.at(-1).ticks.length], [[1, 2, 3], [], 1])
  // The list was asked for before a tap and comes after it: the tick doesn't go away in between.
  let arrives
  one.line.slow = new Promise(done => { arrives = done })
  one.page.source.load()
  one.tap(3)
  await pass(10)
  assert.deepEqual([one.ticks(), one.page.waiting, truck.ticks[3].done], [[1, 2], [], false])
  one.line.slow = null
  arrives()
  await settle()
  assert.deepEqual(one.ticks(), [1, 2])
  await pass(100)
  assert.deepEqual([one.ticks(), one.page.settled], [[1, 2], []])
  one.tap(3)
  await pass(100)
  // The second phone sees it without doing anything, and what it does shows up on the first.
  const two = phone(truck)
  await pass(100)
  assert.deepEqual([two.ticks(), two.view().all], [[1, 2, 3], true])
  two.over()
  await pass(11000)
  assert.deepEqual([one.ticks(), two.ticks()], [[], []])
  // The page is closed with a tap that never got away. When it is opened again, the tap is there and is sent.
  one.line.down = true
  one.tap(2)
  await pass(10)
  one.close()
  const again = phone(truck, one.keeps)
  await pass(100)
  assert.deepEqual([again.ticks(), again.keeps.all], [[2], {}])
  await pass(11000)
  assert.deepEqual(two.ticks(), [2])
  // Driven off before the connection was back: the taps wait for Park.
  truck.gear = "D"
  two.tap(3)
  await pass(1000)
  assert.deepEqual([two.ticks(), two.view().usable, two.view().kept], [[2, 3], false, "One tap is kept on this phone until the truck is in Park."])
  truck.gear = "P"
  await pass(60000)
  assert.deepEqual([two.ticks(), two.view().usable, two.view().kept, truck.ticks[3].done], [[2, 3], true, "", true])
  // The truck itself says that it is driving: nothing is sent, and the page is only for looking until it says Park.
  const says = gear => ({ gear, towHaul: true, tiresPsi: [64, 65, 61, 61], exhaustBrake: null, locked: null, cruise: null, doorsOpen: null, ...Object.fromEntries(["speedMph", "engineRpm", "torqueLbFt", "horsepower", "boostPsi",
    "coolantF", "intakeF", "outsideF", "batteryVolts", "fuelGallons", "rangeMiles", "economyMpg", "cruiseSetMph"].map(key => [key, null])) })
  two.line.down = true
  two.tap(3)
  await pass(1000)
  Object.assign(truck, { gear: "D", live: says("D") }); two.line.down = false
  await pass(31000)  // it was off until now, so it is only asked every half minute
  const quiet = truck.posts.length
  await pass(60000)
  assert.deepEqual([truck.posts.length, two.view().usable, two.page.waiting.length, two.view().psi(two.view().truck.tiresPsi)], [quiet, false, 1, "61 to 65"])
  Object.assign(truck, { gear: "P", live: says("P") })
  await pass(10000)
  assert.deepEqual([two.view().usable, two.page.waiting, two.ticks()], [true, [], [2]])
  two.tap(3)
  await pass(100)
  // Refused for good: it doesn't try forever. Signed out: Galaxy is told once, and the tap stays on the phone.
  truck.refuse = [400, { error: "Invalid change" }]
  const before = truck.posts.length
  two.tap(1)
  await pass(60000)
  assert.deepEqual([truck.posts.length, two.page.waiting, two.ticks()], [before + 1, [], [2, 3]])
  truck.refuse = [401, {}]
  two.tap(1)
  two.close()
  await pass(5000)
  assert.deepEqual([two.lost, JSON.parse(two.keeps.all["truck-checklist-waiting"]).length], [["signed out"], 1])
  again.close()
  assert.equal(timers.size, 0)
}
{
  // Four hundred afternoons, two phones and a bad connection. In the end the comma and both phones have the newest tap of each step.
  let seed = 7, tapped = 0
  const random = () => (seed = seed * 48271 % 2147483647) / 2147483647
  for (let day = 0; day < 400; day++) {
    const truck = comma(), phones = [phone(truck), phone(truck)], newest = {}
    await pass(50)
    for (let action = 0; action < 12; action++) {
      const one = phones[random() * 2 | 0], what = random()
      if (what < .5) {
        const item = one.tap(1 + (random() * 3 | 0))
        tapped += item ? 1 : 0
        if (item && !(newest[item.step]?.time >= item.time)) newest[item.step] = item
      } else if (what < .7) one.line.down = !one.line.down
      else if (what < .85) one.line.deaf = !one.line.deaf
      else truck.gear = truck.gear === "P" ? "D" : "P"
      const shown = one.ticks()
      for (const item of one.page.taps.items) if (!one.view().body.ticks.some(tick => tick.step === item.step && tick.time > item.time)) assert.equal(shown.includes(item.step), item.done)
      await pass(random() * 9000)
    }
    truck.gear = "P"
    for (const one of phones) Object.assign(one.line, { down: false, deaf: false })
    await pass(70000)
    const expected = Object.values(newest).filter(item => item.done).map(item => item.step).sort()
    assert.deepEqual([Object.values(truck.ticks).filter(item => item.done).map(item => item.step).sort(), ...phones.map(one => one.ticks().sort()), ...phones.map(one => one.page.waiting.length)], [expected, expected, expected, 0, 0], `day ${day}`)
    for (const one of phones) one.close()
    timers.clear()
    time += 24 * H * 1000
  }
  assert.ok(tapped > 1000, String(tapped))
}
for (const [key, own] of Object.entries(saved)) if (own) Object.defineProperty(globalThis, key, own); else delete globalThis[key]
Date.now = realNow

// It stays quiet: no sound, no question, no badge, no word about a step that wasn't tapped, and nothing outside its own page.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/checklist.js"), styles = read("../web/css/checklist.css"), app = read("../web/js/app.js"), truck = read("../web/js/truck.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /showToast|toast\(/, /setInterval/]) assert.doesNotMatch(source, loud)
for (const unsafe of [/v-html/, /innerHTML/, /console\./]) assert.doesNotMatch(source, unsafe)
for (const nagging of [/missing/i, /forg[oe]t/i, /not (done|checked|ticked)/i, /remind/i, /still open/i, /incomplete/i]) for (const said of ChecklistView.template.match(/>[^<>]+</g)) assert.doesNotMatch(said, nagging)
assert.match(app, /<ChecklistPage [^>]*:direct="authState\.localAccess"/)
assert.ok(app.includes("route.path === '/truck/checklist'") && truck.includes('["/truck/checklist", "bi-card-checklist", "Checklist"]') && read("../web/index.html").includes("./css/checklist.css"))
assert.deepEqual([...new Set([...source.matchAll(/gx-check__[a-z]+/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
