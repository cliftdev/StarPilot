import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { facts } from "../web/js/trips.js"
import { BAND, CALM_CONFIRMED, ReportPage, ReportView, SHAPES, WIDTH, calmNote, calmTitle, clock, line, moment, placeText, places, reasons, reportFeed, shares, slowNote, slowing, stepped, swayAt, title, tone,
         used, validReport } from "../web/js/drive-report.js"

const amounts = { miles: 20.4, seconds: 1500, gallons: 1.4, mpg: 14.6, idleSeconds: 60, idleGallons: 0, towMiles: 0, towSeconds: 0, exhaustBrakeMiles: 0, exhaustBrakeSeconds: 0,
  steeringPercent: 60, cruisePercent: 70, takeovers: 2, coolantMaxF: 199, boostMaxPsi: 20, horsepowerMax: 300, torqueMaxLbFt: 700, outsideMinF: 20, outsideMaxF: 25, unrecordedMiles: 0 }
const drive = { id: "0000002a--0123456789", day: "2026-12-17", time: "20:22", ...amounts }
const spot = (kind, t, changes = {}) => ({ kind, t, until: t, mph: 70, n: 1, ...changes })
const report = (changes = {}) => ({ hands: 4, gas: 1, brake: 1, itself: 0, attention: 0, unknown: 0, why: { swing: 2, unknown: 1, along: 1 }, step: 1,
  miles: { steering: 12.3, slow: 1.1, openpilot: 0, cruise: 14 }, strip: [[0, 0, 60], [2, 1, 600], [1, 1, 40], [3, 3, 20], [2, 2, 480]], speed: Array(120).fill(70),
  places: [spot("swing", 100), spot("gas", 300, { who: "cruise", slowed: true, seconds: 3 }), spot("end", 660, { what: "both", how: "brake" })], ...changes })
const judged = (word = "same", ratio = 1.05, minutes = 6.2) => ({ word, ratio, minutes })
const earlier = (index, changes = {}) => ({ id: `d${index}`, day: `2026-12-${10 + index}`, time: "08:00", miles: 10 + index, steeringMiles: 5, calm: judged(), newSoftware: false, ...changes })
const trend = [earlier(1), earlier(2, { newSoftware: true, calm: judged("more", 1.7) }), earlier(3, { calm: judged("short", null, 1) }), earlier(4, { steeringMiles: null, calm: null }), earlier(7)]
const answer = (changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, newest: true, drive, report: report(), calm: judged(), before: [.9, 1, 1.2], trend, marks: [], ...changes })

// Only a complete, plausible answer reaches the page.
for (const right of [answer(), answer({ report: null, calm: null }), answer({ drive: null, report: null, calm: null, trend: [], before: [] }), answer({ marks: [{ id: "a:5", t: 5, word: "" }] }),
  answer({ calm: judged("short", null, 1.2) }), answer({ report: report({ places: [] }) })]) assert.ok(validReport(right))
for (const wrong of [null, {}, answer({ schemaVersion: 2 }), answer({ state: "?" }), answer({ pending: -1 }), answer({ newest: 1 }), answer({ drive: { ...drive, day: "Dec 17" } }), answer({ drive: undefined }),
  answer({ drive: null }), answer({ report: undefined }), answer({ report: null }), answer({ calm: null }), answer({ calm: judged("great") }), answer({ calm: judged("same", 0) }), answer({ before: ["1"] }),
  answer({ trend: [] }), answer({ trend: [earlier(1, { newSoftware: undefined })] }), answer({ trend: [earlier(1, { steeringMiles: "5" })] }), answer({ marks: [{ id: "a:1", t: 1.5, word: "" }] }), answer({ marks: [{ id: "a:1", t: 1 }] }), answer({ marks: [{ t: 1, word: "" }] }),
  ...[{ hands: -1 }, { gas: "1" }, { step: 0 }, { miles: { steering: 1 } }, { why: null }, { why: { swing: 1.5 } }, { strip: [] }, { strip: [[4, 0, 1]] }, { strip: [[0, 0, 0]] }, { strip: [[0, 0]] }, { speed: [] },
    { speed: [null] }, { places: [spot("crash", 1)] }, { places: [spot("swing", -1)] }, { places: [spot("end", 1, { how: "magic" })] }, { places: null }].map(changes => answer({ report: report(changes) }))]) {
  assert.ok(!validReport(wrong), JSON.stringify(wrong)?.slice(0, 200))
}

// What slowed the truck: an answer without it has no card, one of a damaged kind none at all.
const slowed = (changes = {}) => ({ needed: 2, percent: { pads: 63, air: 29, engine: 8, exhaust: 0 }, tow: false, usual: [50, 66], ...changes })
for (const right of [undefined, null, slowed(), slowed({ percent: null }), slowed({ usual: null }), slowed({ tow: true })]) assert.ok(validReport(answer({ slowed: right })), JSON.stringify(right))
for (const wrong of [{}, 5, slowed({ needed: "2" }), slowed({ tow: null }), slowed({ usual: [50] }), slowed({ usual: [50, null] }), slowed({ percent: { pads: 63, air: 29, engine: 8 } }), slowed({ percent: { pads: 63, air: 29, engine: 8, exhaust: 5 } }),
  slowed({ percent: { pads: 105, air: -5, engine: 0, exhaust: 0 } })]) assert.ok(!validReport(answer({ slowed: wrong })), JSON.stringify(wrong))
assert.deepEqual(slowing(slowed()).map(part => `${part.name} ${part.text}`), ["Brake pads 63%", "Air and rolling 29%", "Engine, no fuel 8%", "Exhaust brake under 1%"])
assert.equal(slowNote(slowed()), "Whenever the engine wasn't pushing. The pads' share can be off by about 3 points. Eight of ten drives: 50 to 66% pads.")
assert.equal(slowNote(slowed({ tow: true })), "Whenever the engine wasn't pushing. The pads' share can be off by about 3 points. Eight of ten drives without tow/haul: 50 to 66% pads. A trailer's own brakes and wind aren't seen.")
assert.doesNotMatch(slowNote(slowed({ usual: null })), /Eight/)
assert.deepEqual([slowed(), slowed({ percent: null }), undefined, null].map(own => ReportView.computed.slowed.call({ data: { slowed: own } })?.length), [4, undefined, undefined, undefined])
assert.match(ReportView.template, /v-if="data\.slowed" class="gx-card gx-report__slowed"/)

// Miles: what openpilot, the truck's cruise and the driver had adds up to the drive, and what rounds to nothing isn't named.
assert.deepEqual(shares(drive, report()).map(share => share.parts.map(part => `${part.name} ${part.text}`)),
  [["openpilot 12.3", "you 7.0", "you, under 36 mph 1.1"], ["truck's cruise 14.0", "you 6.4"]])
assert.deepEqual(shares(drive, report({ miles: { steering: 20.41, slow: .04, openpilot: 3, cruise: 0 } })).map(share => share.parts.map(part => part.key)), [["openpilot"], ["openpilot", "you"]])

// Stepping in: hands, gas and brake. Going off by itself is openpilot's, and nothing is praised or blamed.
assert.deepEqual([report(), report({ hands: 1, gas: 0, brake: 0 }), report({ hands: 2, gas: 0, brake: 0 }), report({ hands: 0, gas: 0, brake: 0 }), report({ hands: 0, gas: 0, brake: 0, itself: 1 }),
  report({ hands: 0, gas: 0, brake: 0, itself: 2, miles: { steering: 0, slow: 0, openpilot: 0, cruise: 5 } }),
  report({ hands: 0, gas: 0, brake: 0, miles: { steering: 0, slow: 3, openpilot: 0, cruise: 0 } })].map(title),
  ["You stepped in 6 times", "You stepped in once", "You stepped in twice", "You never stepped in", "It went off by itself once", "The cruise went off by itself twice", "openpilot and the cruise stayed off"])
assert.deepEqual([stepped(report({ itself: 9, attention: 9, unknown: 9 })), used(report({ miles: { steering: 0, slow: 9, openpilot: 0, cruise: 0 } }))], [6, false])
assert.equal(reasons(report()), "Hands on the wheel: 2 to steady a swing, 2 with no reason in the log.")
assert.equal(reasons(report({ why: { cut: 1, limit: 3 }, attention: 2, unknown: 1 })),
  "Hands on the wheel: 1 in a cut curve, 3 in a curve where it ran out of strength. The attention alarm switched it off twice. It went off once, the log doesn't say why.")
assert.equal(reasons(report({ why: {} })), "")

// Calm: a first try until a drive has confirmed it, and the page says so.
assert.equal(CALM_CONFIRMED, false)
assert.match(ReportView.computed.calmNote.call({ calm: judged(), data: { before: [1, 1, 1] } }), /Small dots: those drives\. A first try, not confirmed yet\.$/)
assert.match(ReportView.computed.calmNote.call({ calm: judged("short", null, 1.2), data: { before: [1, 1, 1] } }), /^Only 1\.2 minutes on straight road without your hands\. It takes 2\. A first try, not confirmed yet\.$/)
assert.deepEqual(["more", "same", "calmer", "short"].map(word => calmTitle({ word })), ["Swayed more than your own hands", "As calm as your own hands", "Calmer than your own hands", "Calm or not: too short to judge"])
assert.deepEqual([[1.4, [1, 1.1, 1.2]], [.6, [1, 1.1, 1.2]], [1.3, [1, 1.1, 1.2]], [1.4, [1, 1]]].map(([ratio, before]) => calmNote(judged("same", ratio), before).split("hands.")[1].trim()),
  ["Busier than your last 3 drives.", "Calmer than your last 3 drives.", "Within the range of your last 3 drives.", ""])
assert.match(calmNote(judged("short", null, 5), []), /Not enough for an answer yet/)
assert.deepEqual([swayAt(.1), swayAt(.6), Math.round(swayAt(1.095)), swayAt(2), swayAt(9)], [0, 0, 50, 100, 100])
assert.ok(BAND[0] > .7 && BAND[1] < 1.3)

// Every place has its own words and its own sign, and a mark says what the driver wrote.
const all = [["swing"], ["cut"], ["limit"], ["along", { seconds: 12 }], ["unknown"], ["sway"], ["steadied"], ["weak"], ["mark", { word: "" }], ["mark", { word: "jerky" }],
  ...["cruise", "openpilot"].flatMap(who => [["gas", { who, slowed: true, seconds: 3 }], ["gas", { who, slowed: false, seconds: 30 }], ...["cut in", "car", "none"].map(ahead => ["braked", { who, ahead }])]),
  ...["steering", "cruise", "both"].flatMap(what => ["attention", "itself", "brake", "button", "unknown"].map(how => ["end", { what, how }]))].map(([kind, changes]) => spot(kind, 1, changes))
const texts = all.map(placeText)
assert.ok(texts.every(text => text && !/undefined|null|NaN/.test(text)), texts.join("\n"))
assert.equal(new Set(texts).size, all.length - 1)  // the gas pressed without slowing down before is the same for both
assert.ok(all.every(item => SHAPES[tone(item)]))
const said = (kind, changes) => placeText(spot(kind, 1, changes))
assert.deepEqual([said("gas", { who: "cruise", slowed: true, seconds: 3 }), said("gas", { who: "openpilot", slowed: false, seconds: 25 }), said("end", { what: "both", how: "itself" }),
  said("end", { what: "cruise", how: "unknown" }), said("braked", { who: "openpilot", ahead: "none" }), said("mark", { word: "jerky" })],
  ["The truck's cruise slowed down, you pressed the gas", "You pressed the gas for 25 seconds", "Steering and cruise went off by themselves", "The cruise went off, the log doesn't say why",
    "openpilot braked hard with no car seen ahead", "You marked this moment: jerky"])
assert.deepEqual([{ how: "brake" }, { how: "button" }, { how: "itself" }, { how: "attention" }, { how: "unknown" }].map(changes => tone(spot("end", 1, changes))), ["you", "you", "off", "off", "off"])
const listed = places(answer({ marks: [{ t: 200, word: "" }], report: report({ places: [spot("sway", 100, { until: 220, n: 3 }), spot("sway", 400, { until: 420, n: 2 }), spot("swing", 500)] }) }))
assert.deepEqual(listed.map(item => [item.clock, item.text + item.more, item.mph]), [["1:40", "Swayed, 3 times until 3:40", 70], ["3:20", "You marked this moment", null], ["6:40", "Swayed, 2 times", 70], ["8:20", "The wheel swung, you steadied it", 70]])
assert.deepEqual([clock(0), clock(59.9), clock(3671)], ["0:00", "0:59", "61:11"])
assert.deepEqual(places(answer({ report: null, calm: null, marks: [{ t: 7, word: "" }] })).map(item => item.kind), ["mark"])

// The picture: every second is somebody's or not recorded, and nothing leaves the frame.
const picture = line(report(), listed), [steering, pedals] = picture.lanes
assert.equal(picture.seconds, 1200)
assert.deepEqual([steering.runs.map(run => run.key), pedals.runs.map(run => run.key)], [["you", "openpilot", "slow", "openpilot"], ["you", "cruise", "openpilot"]])
assert.deepEqual([pedals.runs[1].at, pedals.runs[1].length, Math.round(steering.runs[3].x)], [60, 640, Math.round(720 / 1200 * WIDTH)])
for (const run of [...steering.runs, ...pedals.runs]) assert.ok(run.x >= 0 && run.x + run.width <= WIDTH + .01 && run.width > 0)
assert.deepEqual(picture.ticks.map(tick => tick.text), ["0 min", "5", "10", "15"])
assert.ok(!/NaN|Infinity/.test(picture.path) && picture.path.startsWith("M0.0 "))
assert.deepEqual(line(report(), [100, 101, 102, 103, 500].map((t, index) => ({ t, index, tone: "you" }))).spots.map(item => item.row), [0, 1, 2, 0, 0])  // close together: on top of each other
assert.ok(line(report(), [{ t: 99999, index: 0, tone: "you" }]).spots[0].at <= WIDTH)
assert.deepEqual([600, 3600, 36000].map(seconds => line(report({ strip: [[0, 0, 1200]], step: seconds / 1200 }), []).ticks.length <= 7), [true, true, true])
assert.equal(line(report({ strip: [[3, 3, 60]], speed: [0] }), []).lanes[0].runs.length, 0)

// Touching it says what went on, or what the nearest place was.
assert.deepEqual([moment(report(), listed, 105, 10).text, moment(report(), listed, 30, 10).text, moment(report(), listed, 710, 10).text, moment(report(), listed, 1100, 10).text],
  ["Swayed, 3 times until 3:40, 70 mph", "you steer, your foot, 70 mph", "not recorded", "openpilot steers, openpilot on the pedals, 70 mph"])
assert.equal(moment(report(), listed, 680, 10).text, "you steer, under 36 mph, truck's cruise, 70 mph")
assert.equal(moment(report(), listed, 201, 10).text, "You marked this moment")
assert.ok(moment(report(), [], 1200, 10).text)

// The view without a browser: its own state and computed values.
function mount(component, props) {
  const view = { ...props }
  Object.assign(view, component.data?.call(view))
  for (const [name, get] of Object.entries(component.computed)) Object.defineProperty(view, name, { get })
  return Object.assign(view, component.methods)
}
const view = mount(ReportView, { data: answer({ report: report({ places: Array.from({ length: 12 }, (_, index) => spot("swing", index * 100)) }) }) })
assert.deepEqual([view.steered, view.used, view.title, view.listed.length, view.places.length], [true, true, "You stepped in 6 times", 8, 12])
view.all = true
assert.equal(view.listed.length, 12)
assert.deepEqual(view.headline.map(item => item.value), ["25 min", "14.6", "1.4"])
assert.equal(mount(ReportView, { data: answer({ calm: judged("none", null, 0) }) }).calm, null)
// One short line if the end of the drive is missing, and none if nobody knows. Over the Dashboard no other drive can be opened: the comma may be dark by then.
assert.match(ReportView.template, /<small v-if="drive\.parked === false">The last moments before Park are missing\.<\/small>/)
assert.match(ReportView.template, /:linked="linked" @drive/)
assert.match(ReportView.components.LastDrives.template, /<button v-if="linked && chosen !== trend\.length - 1"/)
// One page, one count of stepping in. The trip log's other one shows only where there is no report.
assert.deepEqual(facts(view.truck).map(item => item.id), ["power", "coolant", "outside", "idle"])
assert.deepEqual(facts(mount(ReportView, { data: answer({ report: null, calm: null }) }).truck).slice(-2).map(item => item.id), ["steering", "cruise"])
const last = mount(ReportView.components.LastDrives, { trend })
assert.deepEqual([last.chosen, last.picked.id, last.days], [4, "d7", ["Dec 11", "", "Dec 13", "", "Dec 17"]])
assert.equal(last.software, " Dashed line: new software, Dec 12.")
assert.deepEqual(last.columns.map(item => [item.dot !== null, item.short, item.steered > 0, item.isNew]), [[true, false, true, false], [true, false, true, true], [false, true, true, false], [false, false, false, false], [true, false, true, false]])
assert.deepEqual([1, 2, 3].map(index => { last.chosen = index; return last.text }), ["openpilot steered 5.0 of 12.0 miles. Swayed more than your hands.", "openpilot steered 5.0 of 13.0 miles. Too short to judge how calm.", "No report for these 14.0 miles."])
assert.equal(mount(ReportView.components.LastDrives, { trend: trend.map(item => ({ ...item, newSoftware: false })) }).software, "")

// The feed asks for one drive or the newest, in the viewer's own time zone. A lost answer keeps the last one on the page.
assert.match(reportFeed("").endpoint, /^\.\/api\/truck\/trips\/report\?timezone=[A-Za-z_%0-9+-]+$/)
assert.match(reportFeed("0000002a--01").endpoint, /&drive=0000002a--01$/)
assert.match(reportFeed("a&b=1").endpoint, /&drive=a%26b%3D1$/)
const page = { drive: "", ...ReportPage.data(), unauthorized: () => {} }
ReportPage.created.call(page)
page.source.publish({ status: "ready", data: answer(), error: "" })
page.source.publish({ status: "unavailable", data: null, error: "gone" })
assert.deepEqual([page.feed.data.drive.id, page.feed.error], [drive.id, "gone"])
const shown = data => ["name", "length", "pending"].map(name => ReportPage.computed[name].call({ feed: { data } }).replace(/\s/g, " "))
assert.deepEqual(shown(answer()), ["Thu, Dec 17, 8:22 PM", "20.4 mi, 25 min", ""])
assert.deepEqual(shown(answer({ state: "reading", pending: 2 }))[2], "Reading 2 drives…")
assert.deepEqual(shown(answer({ state: "reading", pending: 1, newest: false }))[2], "")
assert.deepEqual([shown(null), shown(answer({ drive: null }))[0]], [["Last drive", "", ""], "Last drive"])
const went = []
ReportPage.methods.open.call({ go: path => went.push(path) }, "d3")
assert.deepEqual(went, ["/truck/drive/d3"])

// Running only while somebody looks at it, and only on the device.
{
  const calls = [], listeners = new Map(), local = { mode: "local", source: { start: () => calls.push("on"), stop: () => calls.push("off") } }
  globalThis.document = { hidden: false, addEventListener: (name, fn) => listeners.set(name, fn), removeEventListener: name => listeners.delete(name) }
  ReportPage.mounted.call(local)
  document.hidden = true
  listeners.get("visibilitychange")()
  document.hidden = false
  listeners.get("visibilitychange")()
  local.live = { stop: () => calls.push("truck off") }
  ReportPage.beforeUnmount.call(local)
  assert.deepEqual([calls, listeners.size], [["on", "off", "on", "off", "truck off"], 0])
  ReportPage.mounted.call({ mode: "offline-preview", source: { start: () => calls.push("on") } })
  assert.equal(calls.length, 5)
  delete globalThis.document
}

// The page exists, one tap from the Truck page, and is quiet: it only reads.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8")
const app = read("../web/js/app.js"), source = read("../web/js/drive-report.js")
assert.match(app, /<ReportPage v-else-if="route\.path === '\/truck\/drive' \|\| route\.path\.startsWith\('\/truck\/drive\/'\)" :key="'report ' \+ route\.path"/)  // another drive is another page
assert.match(app, /:drive="route\.path\.slice\('\/truck\/drive\/'\.length\)"/)
assert.match(app, /components: \{[^}]*ReportPage/)
assert.match(read("../web/index.html"), /css\/drive-report\.css/)
assert.doesNotMatch(source, /Audio|vibrate|Notification|alert\(|POST|localStorage|fetch\(/)
assert.match(ReportView.template, /<DriveLine[^]*<LastDrives[^]*<TripFacts/)  // the numbers first, then the drive from start to end, then the drives before
