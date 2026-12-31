import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { TripFeed, TripsPage, TripsView, WORDS, clipsNote, driving, duration, facts, headline, linePaths, missed, periodName, periodTick, scale, tripName, validTrips } from "../web/js/trips.js"

const amounts = { miles: 123.4, seconds: 14520, gallons: 8.81, mpg: 14, idleSeconds: 3240, idleGallons: .52, towMiles: 19.9, towSeconds: 3840, exhaustBrakeMiles: 0,
  exhaustBrakeSeconds: 0, steeringPercent: 16, cruisePercent: 22, takeovers: 31, coolantMaxF: 207, boostMaxPsi: 25, horsepowerMax: 351, torqueMaxLbFt: 790,
  outsideMinF: -4, outsideMaxF: 49, unrecordedMiles: 11.7 }
const nothing = Object.fromEntries(Object.keys(amounts).map(key => [key, key === "unrecordedMiles" ? 0 : null]))
const week = (start, end, changes = {}) => ({ start, end, drives: 2, ...amounts, ...changes })
const empty = (start, end) => ({ start, end, drives: 0, ...nothing })
const weeks = [week("2026-11-30", "2026-12-06"), week("2026-12-07", "2026-12-13", { mpg: null }), week("2026-12-14", "2026-12-20"), empty("2026-12-21", "2026-12-27"), empty("2026-12-28", "2027-01-03")]
const months = [empty("2026-11-01", "2026-11-30"), week("2026-12-01", "2026-12-31")]
const drive = (id, day, changes = {}) => ({ id, day, time: "20:22", ...amounts, ...changes })
const drives = [...Array(7)].map((_, index) => drive(`d${index}`, "2026-12-17")).concat(drive("old", "2026-12-01"))
const mark = (id, day, changes = {}) => ({ id, day, time: "17:42", source: "phone", speedMph: 68, driving: [false, "you"], before: [true, "cruise"], beforeSeconds: 4.2, word: "", ...changes })
const marks = [mark("m1", "2026-12-17"), mark("m2", "2026-12-16", { source: "screen", word: "jerky" }), mark("m3", "2026-12-01", { time: null, speedMph: null, driving: null, before: null, beforeSeconds: null })]
const answer = (changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, drivesLeftOut: 0, weeks, months, drives, marks, ...changes })

// Only a complete, plausible answer reaches the page.
assert.ok(validTrips(answer()))
assert.ok(validTrips(answer({ drives: [], state: "reading", pending: 3 })))
const clips = { kept: 12, megabytes: 8, room: 300, why: null }
for (const right of [null, clips, { ...clips, why: "full" }, { ...clips, why: "disk" }]) assert.ok(validTrips(answer({ clips: right })))
for (const wrong of [{}, { ...clips, kept: "12" }, { ...clips, megabytes: null }, { ...clips, why: "?" }]) assert.ok(!validTrips(answer({ clips: wrong })))
assert.deepEqual([null, undefined, { ...clips, kept: 0 }, clips, { ...clips, kept: 1, megabytes: 1 }, { ...clips, why: "full" }, { ...clips, kept: 0, why: "disk" }].map(clipsNote),
  ["", "", "", "12 clips kept, 8 of 300 MB.", "1 clip kept, 1 of 300 MB.", "The room for clips is used up (300 MB). New marks only get one again when you delete some.",
    "The comma's storage is almost full, so new clips have to wait."])
assert.match(TripsView.template, /:clips="clipsNote\(data\.clips\)"/)
assert.match(TripsView.components.TripMarks.template, /<small v-if="clips">\{\{ clips \}\}<\/small>/)
for (const wrong of [null, {}, answer({ schemaVersion: 2 }), answer({ state: "?" }), answer({ pending: "1" }), answer({ weeks: [] }), answer({ months: null }), answer({ drives: null }),
  answer({ weeks: [week("Dec 14", "2026-12-20")] }), answer({ weeks: [week("2026-12-14", "2026-12-20", { miles: "9" })] }), answer({ weeks: [week("2026-12-14", "2026-12-20", { mpg: undefined })] }),
  answer({ drives: [drive(7, "2026-12-17")] }), answer({ drives: [drive("a", "2026-12-17", { time: "8 PM" })] }),
  answer({ marks: undefined }), ...[{ id: 7 }, { day: "Dec 17" }, { time: "5 PM" }, { source: "?" }, { speedMph: "68" }, { driving: ["you"] }, { driving: [true, "nobody"] }, { driving: undefined },
    { before: [1, "you"] }, { word: null }].map(changes => answer({ marks: [mark("m", "2026-12-17", changes)] }))]) {
  assert.ok(!validTrips(wrong), JSON.stringify(wrong)?.slice(0, 80))
}

assert.deepEqual([0, 29, 31, 3569, 3571, 7200, 14520].map(duration), ["0 min", "0 min", "1 min", "59 min", "1 h 0 min", "2 h 0 min", "4 h 2 min"])
assert.deepEqual(headline(week()).map(item => `${item.value} ${item.unit}`.trim()), ["123 mi", "4 h 2 min", "14.0 mpg", "8.8 gal"])
assert.equal(headline(week("", "", { miles: 99.94 }))[0].value, "99.9")
assert.equal(headline(week("", "", { miles: 99.96 }))[0].value, "100")
assert.deepEqual(headline(empty()).map(item => item.value), ["0", "0 min", "—", "—"])
assert.equal(periodName(weeks[2], "weeks").replace(/\s/g, " "), "Dec 14 – 20")
assert.match(periodName(weeks[4], "weeks"), /Dec 28.*Jan 3/)
assert.equal(periodName(months[1], "months"), "December 2026")
assert.deepEqual([periodTick(weeks[2], "weeks"), periodTick(months[1], "months")], ["Dec 14", "Dec"])
assert.deepEqual(tripName({ day: "2026-12-17", time: null }), { day: "Thu, Dec 17", time: "" })
// Day and time come from one source, so they stay together in whatever time zone the browser is.
for (const zone of ["UTC", "America/Boise", "Pacific/Kiritimati", "Pacific/Pago_Pago"]) {
  process.env.TZ = zone
  const { day, time } = tripName(drive("a", "2026-12-17"))
  assert.deepEqual([day, time.replace(/\s/g, " ")], ["Thu, Dec 17", "8:22 PM"], zone)
}

// A fact is there or it isn't: nothing unknown, and no line about a switch that was never used.
const fact = (id, changes = {}) => facts({ ...amounts, ...changes }).find(item => item.id === id)
assert.deepEqual(facts(amounts).map(item => item.id), ["power", "coolant", "outside", "idle", "tow", "steering", "cruise"])
assert.deepEqual(facts(nothing), [])
assert.equal(fact("power").note, "790 lb-ft, 25 psi boost")
assert.equal(fact("power", { torqueMaxLbFt: null, boostMaxPsi: null }).note, "")
assert.deepEqual([fact("outside").value, fact("outside", { outsideMinF: 49 }).value], ["-4 to 49", "49"])
assert.deepEqual([fact("idle").note, fact("idle", { idleGallons: .01 }).note, fact("idle", { idleGallons: null }).note], ["0.5 gal", "", ""])
assert.deepEqual([fact("exhaust", { exhaustBrakeMiles: 20.4, exhaustBrakeSeconds: 4020 }).value, fact("exhaust", { exhaustBrakeMiles: 20.4, exhaustBrakeSeconds: 4020 }).note], ["20.4", "1 h 7 min"])
assert.deepEqual([31, 1, 0, null].map(takeovers => fact("cruise", { takeovers }).note), ["Went off 31 times while driving", "Went off 1 time while driving", "Went off 0 times while driving", ""])
assert.equal(fact("cruise", { cruisePercent: 0 }).note, "")
assert.deepEqual([missed({ unrecordedMiles: .9 }), missed(amounts)], ["", "11.7 more miles were driven without a recording."])

// Who drove, and who until shortly before: at the press the driver has often taken over.
assert.deepEqual([[false, "you"], [false, "cruise"], [false, "openpilot"], [true, "you"], [true, "cruise"], [true, "openpilot"]].map(state => driving(mark("m", "", { driving: state, before: null }))),
  ["You drove", "You steered, truck's cruise on", "You steered, openpilot had the pedals", "openpilot steered, you had the pedals", "openpilot steered, truck's cruise on", "openpilot drove"])
assert.equal(driving(marks[0]), "You drove. Until 4 s before: openpilot steered, truck's cruise on")
assert.match(driving(mark("m", "", { beforeSeconds: 110 })), /Until 2 min before/)
assert.equal(driving(marks[2]), "")

// Charts: whole steps around the data, gaps stay gaps.
assert.equal(scale([null, null], 1), null)
assert.deepEqual(scale([14.2, null, 16.1], 1), { low: 14, high: 17, ticks: [14, 15, 16, 17] })
assert.deepEqual(scale([60, 60], 2).ticks, [58, 60, 62])
for (const values of [[53, 63], [8, 31], [59.5, 60.5], [0, 80]]) {
  const { low, high, ticks } = scale(values, 2)
  assert.ok(low <= values[0] && high >= values[1] && ticks.length <= 5 && ticks.length >= 2 && ticks.at(-1) === high, JSON.stringify([values, ticks]))
}
const line = linePaths([14, null, 15, 16, null], { low: 14, high: 16 })
assert.deepEqual(line.paths, ["M10 100", "M50 50L70 0"])
assert.deepEqual(line.points.map(point => point.index), [0, 2, 3])
assert.deepEqual(linePaths([null], { low: 0, high: 1 }), { points: [], paths: [] })

// The view without a browser: its own state, computed values and choices.
function mount(data) {
  const view = { data, ...TripsView.data() }
  for (const [name, get] of Object.entries(TripsView.computed)) Object.defineProperty(view, name, { get })
  return Object.assign(view, TripsView.methods)
}
const view = mount(answer())
assert.deepEqual([view.name.replace(/\s/g, " "), view.ago, view.selected], ["Dec 14 – 20", "2 weeks ago", 2])  // the newest period with drives, not an empty one
assert.deepEqual([view.drives.length, view.listed.length], [7, 5])
assert.deepEqual(view.marks.map(item => item.id), ["m1", "m2"])
view.all = true
assert.equal(view.listed.length, 7)
view.select(0)
assert.deepEqual([view.selected, view.all, view.drives.map(item => item.id)], [0, false, ["old"]])
assert.deepEqual(view.marks.map(item => item.id), ["m3"])
view.select(-1)
view.select(99)
assert.equal(view.selected, 0)
assert.deepEqual(view.bars.map(bar => Math.round(bar.height)), [100, 100, 100, 0, 0])
assert.match(view.bars[3].name, /: 0 miles$/)
view.select(1)
view.show("months")
assert.deepEqual([view.name, view.ago, view.ticks], ["December 2026", "This month", ["Nov", "Dec"]])
const silent = mount(answer({ weeks: weeks.map(item => ({ ...item, mpg: null })) }))
assert.equal(silent.hasMpg, false)
assert.equal(mount(answer({ weeks: weeks.slice(3) })).selected, 0)
assert.deepEqual(mount(answer({ weeks: Array.from({ length: 10 }, () => weeks[0]) })).ticks.filter(Boolean).length, 4)

// The feed asks for the viewer's own calendar, and a lost answer keeps the last one on the page.
const states = [], requests = []
let reply = answer(), unauthorized = 0
const feed = new TripFeed({ publish: state => states.push(state), unauthorized: () => unauthorized++, later: () => 1, cancelTimer: () => {},
  fetcher: async url => { requests.push(url); if (reply instanceof Error) throw reply; return { ok: reply.status === undefined, status: reply.status ?? 200, json: async () => reply } } })
await feed.start()
assert.equal(states.at(-1).status, "ready")
assert.match(requests[0], /^\.\/api\/truck\/trips\?timezone=[A-Za-z_%0-9+-]+$/)
reply = { ...answer(), weeks: null }
await feed.load()
assert.deepEqual([states.at(-1).status, states.at(-1).data], ["unavailable", null])
const page = { ...TripsPage.data(), ...TripsPage.methods, unauthorized: () => {} }
TripsPage.created.call(page)
page.source.publish({ status: "ready", data: answer(), error: "" })
page.source.publish({ status: "unavailable", data: null, error: "gone" })
assert.deepEqual([page.feed.data.drives.length, page.feed.error], [8, "gone"])
// A word for a mark: only offered while parked, and the page says whether it was saved.
const parked = truck => TripsPage.computed.parked.call({ truck })
assert.deepEqual([{ state: "off", values: null }, { state: "current", values: { gear: "P" } }, { state: "current", values: { gear: "D" } }, { state: "current", values: { gear: null } },
  { state: "waiting", values: null }, { state: "unavailable", values: null }, { state: "other-vehicle", values: null }].map(parked), [true, true, false, false, false, false, false])
let loads = 0, polls = []
page.source.load = async () => { loads++ }
page.live = { active: false, start() { this.active = true; polls.push("start") }, stop() { this.active = false; polls.push("stop") } }
page.opened(true); page.opened(true); page.opened(false); page.opened(false)
assert.deepEqual(polls, ["start", "stop"])
const sent = []
const say = async answered => { await page.word({ id: "m1", word: "good" }, async (url, options) => { sent.push([url, options.method, options.body]); return answered() }); return page.saved }
assert.equal(await say(() => ({ ok: true, json: async () => ({ saved: true }) })), "Saved")
assert.deepEqual([loads, sent[0]], [1, ["./api/truck/marks/word", "POST", '{"id":"m1","word":"good"}']])
assert.equal(await say(() => ({ ok: false, json: async () => ({ error: "Words can be added while the truck is parked" }) })), "Not saved. Words can be added while the truck is parked")
assert.equal(await say(() => ({ ok: true, json: async () => { throw new Error() } })), "Not saved.")
assert.equal(await say(() => { throw new TypeError("gone") }), "Not saved. No connection")
assert.equal(loads, 1)
assert.deepEqual(WORDS, ["jerky", "braked late", "too close", "good"])
reply = { status: 401 }
await feed.load()
assert.equal(unauthorized, 1)

const note = data => TripsPage.computed.note.call({ feed: { data } })
assert.equal(note(answer({ state: "reading", pending: 1 })), "Reading 1 drive…")
assert.equal(note(answer({ state: "reading", pending: 3 })), "Reading 3 drives…")
assert.match(note(answer()), /truck is off/)
assert.equal(TripsPage.computed.empty.call({ feed: { data: answer({ weeks: weeks.slice(3), months: months.slice(0, 1), marks: [] }) } }), true)
assert.equal(TripsPage.computed.empty.call({ feed: { data: answer({ weeks: weeks.slice(3), months: months.slice(0, 1) }) } }), false)  // a mark is there before its drive has been read

// The page exists, is reachable, and stays quiet: it reads, and saves one thing, a word for a mark.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8")
const app = read("../web/js/app.js"), source = read("../web/js/trips.js")
assert.match(app, /route\.path === '\/truck\/trips'/)
assert.match(read("../web/js/truck.js"), /go\('\/truck\/trips'\)/)
assert.match(read("../web/index.html"), /css\/trips\.css/)
// A drive opens its report: the whole row is the button.
assert.match(TripsView.template, /<button v-for="drive in listed"[^>]*class="gx-trips__drive" @click="\$emit\('drive', drive\.id\)">/)
assert.ok(TripsView.emits.includes("drive") && TripsPage.props.go.required)
assert.match(TripsPage.template, /@drive="id => go\('\/truck\/drive\/' \+ id\)"/)
assert.match(app, /<TripsPage [^>]*:go="go"/)
assert.deepEqual(JSON.parse(read("../web/data/catalog.json")).tools.find(tool => tool.path === "/truck").children.map(child => child.path), ["/truck/dashboard", "/truck/drive", "/truck/trips"])
assert.doesNotMatch(source, /Audio|vibrate|Notification|alert\(/)
assert.deepEqual(source.match(/\bfetcher\([^,)]*, \{ method: "POST"/g), ['fetcher("./api/truck/marks/word", { method: "POST"'])
assert.equal(source.match(/POST/g).length, 1)
