import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { PICTURE, YearPage, YearView, because, climb, clock, draw, far, hours, level, months, notRecorded, tall, tiles, validYear, weekday } from "../web/js/truck-year.js"

const drive = (changes = {}) => ({ day: "2026-11-02", miles: 20, mpg: 20.5, feet: null, tow: false, cleaning: false, ...changes })
const best = value => ({ value, day: "2026-11-04" })
const numbers = (changes = {}) => ({ miles: 2800, recorded: 800, drives: 90, odometer: { start: 146000, end: 148800 }, drivingSeconds: 72000, idleSeconds: 22000, idleGallons: 3.3,
  calendar: [{ day: "2026-09-08", miles: 2.4 }, { day: "2026-10-30", miles: 53 }, { day: "2026-11-04", miles: 71 }],
  gaps: [{ from: "2026-08-12", to: "2026-09-07", after: "2026-08-11", before: "2026-09-08", miles: 670 }, { from: null, to: null, after: "2026-10-30", before: "2026-11-01", miles: 40 }],
  longest: { day: "2026-11-04", miles: 71, drives: 6 }, weekdays: [30, 210, 95, 120, 160, 110, 105], early: { day: "2026-11-03", time: "06:20" }, late: { day: "2026-10-30", time: "00:18" },
  pull: { horsepower: best(362), torque: best(845), boost: best(33) }, fuel: { gallons: 56, mpg: 14.9, cost: 196, fills: 3, filled: 65, best: drive({ feet: -2190 }), worst: drive({ mpg: 10.8, cleaning: true }) },
  height: { high: best(7020), climb: 20310, miles: 790 }, heat: { coolant: best(207), transmission: best(196), cold: best(24), warm: best(85) },
  openpilot: { miles: 310, percent: 38, longest: best(11.4), cruise: 357 }, tow: { miles: 46, days: 2 }, marks: 6, cleanings: 2, ...changes })
const year = (changes = {}) => ({ year: 2026, ongoing: true, years: [{ year: 2026, ready: true }], needed: { days: 5, miles: 100 }, first: "2026-08-11", last: "2026-11-04", days: 28, recorded: 800.4, numbers: numbers(), ...changes })
const answer = (body = year(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-08-11", until: "2026-11-04", year: body, ...changes })
// Only what a single plain year has.
const little = numbers({ odometer: null, gaps: [], weekdays: null, early: null, late: null, pull: { horsepower: null, torque: null, boost: null }, height: null, openpilot: null, tow: null, marks: 0, cleanings: 0,
  fuel: { gallons: null, mpg: null, cost: null, fills: 0, filled: 0, best: null, worst: null }, heat: { coolant: null, transmission: null, cold: null, warm: null } })
const starting = year({ year: 2027, years: [{ year: 2027, ready: false }, { year: 2026, ready: true }], first: null, last: null, days: 0, recorded: 0, numbers: null })

for (const good of [answer(), answer(year({ numbers: little })), answer(starting), answer(null, { since: null, until: null })]) assert.equal(validYear(good), true)
for (const broken of [null, answer(null), { ...answer(), schemaVersion: 2 }, answer(year({ years: [] })), answer(year({ years: [{ year: 2026, ready: false }] })), answer(year({ first: null })),
  answer(year({ numbers: numbers({ calendar: [] }) })), answer(year({ numbers: numbers({ weekdays: [1] }) })), answer(year({ numbers: numbers({ miles: "1" }) }))]) assert.equal(validYear(broken), false)

// Words
assert.deepEqual(["00:18", "06:20", "12:05", "22:18"].map(clock), ["12:18 AM", "6:20 AM", "12:05 PM", "10:18 PM"])
assert.deepEqual([climb(20310), climb(9449), climb(134200)], [20000, 9400, 134000])
assert.deepEqual([2000, 2850, 4200, 5600].map(far), ["", "About the drive from New York to Los Angeles.", "1.5 times the drive from New York to Los Angeles.", "2 times the drive from New York to Los Angeles."])
assert.deepEqual([1000, 20310, 29000, 58000].map(tall), ["", "70% of the way up Mount Everest, from sea level.", "About Mount Everest, from sea level.", "2 times Mount Everest, from sea level."])
assert.deepEqual([because(drive()), because(drive({ feet: -2190 })), because(drive({ feet: 1840, tow: true, cleaning: true }))], ["", "2,200 ft downhill", "1,800 ft uphill, with tow/haul, cleaning its exhaust filter"])
assert.equal(weekday("2026-11-04"), "Wednesday, November 4")
assert.equal(hours(72100), "20 h")
assert.deepEqual([0, 14.9, 15, 30, 60, 400].map(level), [1, 1, 2, 3, 4, 4])

// The calendar begins with the first drive and ends with the last: nobody knows about the days outside.
{
  const [august, september, october, november, ...rest] = months(year())
  assert.deepEqual([august.name, august.days[0].day, august.days.length, rest.length], ["Aug", "2026-08-11", 21, 0])
  assert.equal(august.before, 6 + 10, "August 1 was a Saturday, and 10 days are left out")
  assert.deepEqual([august.days[0].missing, august.days[1].missing, september.days[6].missing, september.days[7]], [false, true, true, { day: "2026-09-08", level: 1, missing: false }])
  assert.deepEqual([september.before, september.days.length, october.days[29].level, november.days.length, november.days.at(-1).level], [2, 30, 3, 4, 4])
  // A year that went on without the comma is striped to its end.
  const over = months(year({ numbers: numbers({ gaps: [{ from: "2026-11-05", to: "2026-12-31", after: "2026-11-04", before: "2027-01-04", miles: null }] }) }))
  assert.deepEqual([over.at(-1).name, over.at(-1).days.length, over.at(-1).days[30].missing], ["Dec", 31, true])
}
assert.deepEqual(notRecorded(numbers().gaps), ["670 mi between Aug 11 and Sep 8", "40 mi between Oct 30 and Nov 1"])
assert.deepEqual(notRecorded([{ after: "2026-11-04", before: "2027-01-04", miles: null }]), [])

// The picture: every text inside it and none on another one, with twelve months and with almost nothing.
const context = () => {
  const drawn = [], size = own => Number(own.font.match(/ (\d+)px/)[1])
  return { drawn, font: "", measureText(text) { return { width: text.length * size(this) * .56 } }, fillText(text, x, y) { drawn.push({ text, x, y, size: size(this), width: this.measureText(text).width }) },
    createLinearGradient: () => ({ addColorStop() {} }), fillRect() {}, beginPath() {}, roundRect(...box) { assert.ok(box.flat().every(Number.isFinite)); this.boxes = [...this.boxes ?? [], box] }, fill() {}, stroke() {} }
}
const long = year({ first: "2027-01-01", last: "2027-12-31", days: 365, numbers: numbers({ miles: 123456, recorded: 98765, calendar: [{ day: "2027-01-01", miles: 5 }], gaps: [] }) })
for (const body of [year(), long, year({ numbers: little })]) {
  const ctx = context()
  draw(ctx, body, "sans-serif")
  for (const [index, one] of ctx.drawn.entries()) {
    assert.ok(one.x >= 60 && one.x + one.width <= PICTURE.width - 60 && one.y > one.size && one.y < PICTURE.height - 40, one.text)
    for (const other of ctx.drawn.slice(index + 1)) assert.ok(one.x + one.width <= other.x || other.x + other.width <= one.x || one.y <= other.y - other.size * .8 || other.y <= one.y - one.size * .8, `${one.text} on ${other.text}`)
  }
  const lowest = Math.max(...ctx.boxes.map(([, y, , height]) => y + height)), first = ctx.drawn.find(item => item.text === tiles(body)[0][0])
  assert.ok(first.y - first.size > lowest, "the calendar ends above the numbers")
}
assert.equal(tiles(year()).length, 10)
assert.doesNotMatch(JSON.stringify([tiles(year({ numbers: little })), tiles(year())]), /null|undefined|NaN/)

// Drawn as the phone does it
const { compile } = await import("../web/vendor/vue/vue.esm-browser.js")
const view = data => {
  const own = { ...YearView.data(), ...YearView.methods, data, $emit: (...sent) => own.sent.push(sent), sent: [] }
  for (const [name, compute] of Object.entries(YearView.computed)) Object.defineProperty(own, name, { get: compute.bind(own) })
  return own
}
const render = compile(YearView.template, { decodeEntities: value => value })
const text = node => typeof node === "string" ? node : Array.isArray(node) ? node.map(text).join(" ") : node?.children ? text(node.children) : ""
const page = data => text(render(view(data), [])).replace(/[\s\u00a0]+/g, " ")
{
  const drawn = page(answer())
  for (const part of [/2,800 miles/, /800 of them with the comma\. Everything below is from those/, /Odometer: 146,000 to 148,800/, /28 days on the road/, /670 mi between Aug 11 and Sep 8/, /71 miles on Wednesday, November 4, in 6 drives/,
    /362 hp of the 370/, /20,000 ft/, /7,000 ft/, /14\.9 mpg, \$196, 3 fill-ups/, /2,200 ft downhill/, /310 miles steered, 38%/, /Most miles on Mondays/, /12:18 AM/, /2 times/]) assert.match(drawn, part)
  assert.doesNotMatch(drawn, /null|undefined|NaN|Too little/)
  const less = page(answer(year({ numbers: little })))
  assert.doesNotMatch(less, /null|undefined|NaN|—|hp|ft |Odometer|Diesel|openpilot|Most miles|start/)
  const same = page(answer(year({ numbers: numbers({ miles: 800 }) })))
  assert.doesNotMatch(same, /with the comma\. /, "nothing is missing, so nothing is said about it")
  assert.match(page(answer(starting)), /2027 2026 .*Too little yet 2027 shows up here by itself after 5 days on the road and 100 miles\. *$/)
  assert.match(page(answer({ ...starting, first: "2027-01-05", last: "2027-01-05", days: 1, recorded: 2.9 })), /So far: 1 day and 3 miles\./)
}

// Save as picture: two quick taps make one, nothing is sent, and a browser that can't says so.
{
  const made = [], gone = [], clicks = [], own = view(answer())
  globalThis.getComputedStyle = () => ({ fontFamily: "sans-serif" })
  let works = true
  globalThis.document = { body: { append() {} }, createElement: kind => kind === "canvas" ? { getContext: () => context(), toBlob: done => setTimeout(() => done(works ? new Blob(["x"]) : null)) } : { click() { clicks.push([this.href, this.download]) }, remove() {} } }
  const { createObjectURL, revokeObjectURL } = URL
  URL.createObjectURL = blob => { if (!blob) throw new TypeError("no picture"); made.push(blob); return `blob:${made.length}` }
  URL.revokeObjectURL = url => gone.push(url)
  await Promise.all([own.save(), own.save()])
  assert.deepEqual([made.length, clicks, own.picture, own.busy, gone], [1, [["blob:1", "my-truck-2026.png"]], "blob:1", false, []])
  assert.match(own.note, /downloads.*hold the picture/)
  await own.save()
  assert.deepEqual([clicks.length, own.picture, gone], [2, "blob:2", ["blob:1"]])
  works = false
  await own.save()
  assert.deepEqual([own.note, own.busy, clicks.length, own.picture, gone], ["This browser can't make the picture.", false, 2, "blob:2", ["blob:1"]])
  YearView.beforeUnmount.call(own)
  assert.ok(gone.includes("blob:2"))
  Object.assign(URL, { createObjectURL, revokeObjectURL })
}

// Quiet, still, reachable, and nothing that could nag.
const read = path => readFileSync(new URL(path, import.meta.url), "utf8")
const source = read("../web/js/truck-year.js"), styles = read("../web/css/truck-year.css")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /setInterval|requestAnimationFrame/, /fetch\(|XMLHttp|sendBeacon|navigator\./, /latitude|longitude/, /top speed|mph|brak|takeover|hands/i]) assert.doesNotMatch(source, loud)
assert.doesNotMatch(styles, /animation|transition|@keyframes/)
assert.match(read("../web/index.html"), /css\/truck-year\.css/)
for (const part of ["'/truck/year'", "'/truck/year/'", "YearPage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/year"'))
assert.equal(YearPage.props.year.default, "")
const classes = new Set([...source.matchAll(/gx-year__[a-z]+/g)].map(match => match[0]))
assert.deepEqual([...classes].filter(name => !styles.includes("." + name)), [])
