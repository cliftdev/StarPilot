import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { NAMES, Strip, TrendsPage, TrendsView, about, age, apart, axis, honest, place, raced, shown, strip, title, told, validTrends, what } from "../web/js/trends.js"

const VALUE = { oil: 87.3, coolant: 191.2, warmup: .2104, economy: 20.1, turbo: 94.83, cooler: 88.9, rail: 371, filter: .561, cleanings: 292, line: 158.4, converter: 5.1, shifting: .497, battery: 11.55, wheels: 3.58, shaft: 142.9 }
const day = (from, number) => new Date(Date.parse(from + "T00:00:00Z") + number * 86400000).toISOString().slice(0, 10)
const FROM = "2026-10-31"
const span = (from, until) => ({ from, until, drives: 27 })
const line = (id, count, step = "week", changes = {}, compared = {}) => ({ id, drives: count * 8, step, state: changes.state ?? (changes.compared === null ? "early" : "compared"), anew: null, known: null, newest: count ? day(FROM, count * 7) : null, perDegree: null, usual: count ? [VALUE[id] * .99, VALUE[id] * 1.01] : null,
  dots: Array.from({ length: count }, (_, index) => [day(FROM, index * (step === "week" ? 7 : 30)), 148500 + index * 120, VALUE[id] * (1 + .004 * (index % 5 - 2)), index % 7 ? 9 : 1]),
  compared: { before: VALUE[id], now: VALUE[id] * 1.001, change: VALUE[id] * .001, takes: VALUE[id] * .008, shows: VALUE[id] * .012, verdict: "same", weather: false, warmer: -9, first: span(FROM, "2026-11-16"), last: span("2026-12-02", "2026-12-18"), ...compared }, around: [], ...changes })
const body = (changes = {}, lines = Object.keys(VALUE).map(id => line(id, 7))) => ({ from: FROM, until: "2026-12-18", miles: [148499, 149338], drives: 93, step: "week", work: [], racing: { times: 0, shifts: 2724, newest: null }, rotated: null, lines, limits: { outside: 45, oil: 190, stand: 24, around: 60 }, ...changes })
const work = [{ day: "2027-06-01", name: "Engine oil and filter", miles: 153000 }, { day: "2028-02-10", name: "New batteries", miles: null }]
const years = (changes = {}) => body({ until: "2029-10-31", miles: [148499, 162000], drives: 1500, step: "month", work, ...changes },
  Object.keys(VALUE).map(id => line(id, 36, "month", { around: [[VALUE[id], VALUE[id] * 1.03, true], null] }, { first: span(FROM, "2027-10-31"), last: span("2029-08-01", "2029-10-31") })))
const answer = (trends = body(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: FROM, until: trends?.until ?? FROM, trends, ...changes })

const unknown = { compared: null, dots: [], usual: null, newest: null, drives: 0 }
for (const good of [body(), years(), body({ miles: null }), body({ racing: null }), body({ racing: { times: 2, shifts: 30, newest: "2026-12-14" } }), body({}, [line("oil", 0, "week", unknown)]), body({}, [line("turbo", 2, "week", { compared: null })]), body({}, [line("oil", 3, "week", {}, { shows: null, takes: null })]), body({}, [line("oil", 3, "week", { compared: null, state: "silent" })]), body({}, [line("oil", 3, "week", { anew: { day: "2026-11-20", name: "Battery", miles: null } })]), body({ rotated: "2026-11-20" }, [line("wheels", 3, "week", { compared: null, known: "2027-07-31" })]), null])
  assert.equal(validTrends(answer(good)), true)
for (const broken of [body({}, [line("oil", 3, "week", { id: "tires" })]), body({}, [line("oil", 3, "week", { dots: [["2026-11-01", 1, "2", 3]] })]), body({}, [line("oil", 3, "week", { usual: null })]), body({}, [line("oil", 3, "week", { state: "silent" })]), body({}, [line("oil", 3, "week", { compared: null, state: "compared" })]), body({}, [line("oil", 3, "week", { anew: {} })]), body({}, [line("oil", 3, "week", { around: [null] })]),
  years({ work: [] }), body({ rotated: undefined }), body({ rotated: "Nov 20" }), body({}, [line("wheels", 3, "week", { known: 9 })]), body({}, [line("wheels", 3, "week", { anew: { day: "2026-11-20", miles: null } })]), body({ racing: undefined }), body({ racing: { times: "0", shifts: 3, newest: null } }), body({ racing: { times: null, shifts: 3, newest: null } }), body({ from: null }), body({}, [line("oil", 3, "week", { dots: null })]), body({}, [line("oil", 3, "week", { dots: [["yesterday", 1, 2, 3]] })]), body({ limits: {} })]) assert.equal(validTrends(answer(broken)), false)

// Words
assert.deepEqual(body().lines.map(item => shown(item, VALUE[item.id])), ["100.0", "191.2", "0.210", "20.1", "94,800", "88.9", "371", "0.56", "292", "158", "5.1", "0.50", "11.6", "100", "100"])
assert.deepEqual(body().lines.map(item => apart(item, item.compared.shows)), ["1.2%", "2.3 °F", "0.003 gal", "0.2 mpg", "1,100 rpm", "1.1%", "4 psi", "0.01 psi", "4 mi", "2 psi", "0.1 rpm", "0.01 s", "0.1 V", "1%", "1%"])
assert.equal(apart(body().lines[10], .001), "0.1 rpm")  // never a change of nothing
// What would show is never written as less than it is.
assert.deepEqual(body().lines.map(item => apart(item, item.compared.shows, true)), ["1.2%", "2.3 °F", "0.003 gal", "0.3 mpg", "1,200 rpm", "1.1%", "5 psi", "0.01 psi", "4 mi", "2 psi", "0.1 rpm", "0.01 s", "0.2 V", "2%", "2%"])
for (const item of body().lines) for (const size of [.0101, .0149, .02, .0333]) {
  const { of, times = 1 } = NAMES[item.id], real = VALUE[item.id] * size, said = Number(apart(item, real, true).replace(/[^\d.]/g, ""))
  assert.ok(said >= (of ? size * 100 : real * times) - 1e-6, `${item.id} ${real} ${said}`)
}
assert.equal(told(line("turbo", 7), body()), "no change, 1,200 rpm would show")
assert.equal(told(line("wheels", 7, "week", {}, { verdict: "more", change: 1.22 }), body()), "34% more than in the first weeks")
assert.equal(told(line("shifting", 7, "week", {}, { verdict: "more", change: .048 }), years()), "0.05 s longer than in the first year")
assert.equal(raced(body(), false), "The engine raced between two gears 0 times in 2,724 upshifts, by 200 rpm or more.")
assert.equal(raced(body({ racing: { times: 1, shifts: 2724, newest: "2026-12-14" } }), false), "The engine raced between two gears once in 2,724 upshifts, by 200 rpm or more. The last time: Dec 14.")
assert.deepEqual([raced(body({ racing: null }), false), raced(body({ racing: { times: 0, shifts: 0, newest: null } }), false)], ["", ""])
// Nobody may think that this line watches the steering.
assert.match(what(line("wheels", 7), body()), /Death wobble can't be seen here\.$/)
// Nor that the joints are fine, or that a few percent more are something.
assert.match(what(line("shaft", 7), body()), /A worn U-joint can shake twice a turn\. That can't be seen here, so this line says nothing about the joints\.$/)
for (const id of ["wheels", "shaft"]) assert.match(what(line(id, 7), body()), /It wanders by 10 to 20% for weeks with nothing done to the truck\./)
const entry = { day: "2026-11-20", name: "Tires rotated and balanced", miles: 148800 }
for (const id of ["oil", "wheels", "shaft"]) assert.deepEqual([{}, { anew: entry }, { compared: null }, { compared: null, anew: entry }].map(changes => what(line(id, 7, "week", changes), body()).match(/in percent of ([^.]+)\./)[1]),
  ["the first months", "what it was right after Nov 20", "the middle so far", "the middle so far"])
// They wait until it is known how far they wander, and then only more is told.
const waiting = line("wheels", 7, "week", { compared: null, known: "2027-07-31" }), rotation = " No tire rotation is in the Service log. One can move this line."
assert.equal(told(waiting, body()), "compared from Jul 31 on")
assert.equal(about(waiting, body()), "A change is told from Jul 31 on, after nine months: until then nobody knows how far it wanders by itself. An entry “Tires balanced” in the Service log would start this line anew." + rotation)
assert.equal(told(line("wheels", 7), body()), "no rise, 2% would show")
assert.match(about(line("wheels", 7), body()), / Less than 1% more can be chance\. 2% more in all drives since Dec 2 would show\. An entry “Tires balanced”/)
// The last rotation always stands there, the year with it when it is long ago.
for (const [rotated, day] of [["2026-11-20", "Nov 20"], ["2025-11-20", "Nov 2025"]]) for (const own of [waiting, line("wheels", 7), line("wheels", 7, "week", { state: "silent", compared: null })])
  assert.ok(about(own, body({ rotated })).endsWith(` Tires last rotated ${day}: that puts other wheels near the comma and can move this line.`))
assert.doesNotMatch(about(line("shaft", 7), body({ rotated: "2026-11-20" })), /rotat/)
assert.equal(told(line("turbo", 7, "week", {}, { verdict: "more", change: 1.24 }), body()), "1,200 rpm faster than in the first weeks")
assert.equal(told(line("battery", 7, "week", {}, { verdict: "less", change: -.4 }), years()), "0.4 V lower than in the first year")
assert.equal(told(line("oil", 7, "week", {}, { shows: null }), body()), "the weather hides any change so far")
assert.deepEqual([told(line("oil", 0, "week", unknown), body()), told(line("oil", 1, "week", { compared: null }), body()), told(line("cleanings", 1, "week", { compared: null, drives: 1 }), body())], ["nothing yet", "not enough yet, 8 drives", "not enough yet, 1 time"])
const mute = (id, newest = "2027-08-26") => line(id, 7, "month", { state: "silent", compared: null, newest })
assert.deepEqual([told(mute("turbo"), years()), told(mute("turbo", "2026-11-26"), body())], ["no value since Aug 2027", "no value since Nov 26"])
assert.equal(about(mute("turbo"), years()), "No drive since then has this value, so nothing can be said about today. An entry “Turbo speed” in the Service log would start this line anew.")
assert.equal(told(line("filter", 7, "week", { state: "few", compared: null }), body()), "too few lately to compare")
const anew = { day: "2028-11-20", name: "New batteries", miles: 157000 }
assert.equal(told(line("battery", 7, "month", { state: "early", compared: null, anew, drives: 5 }), years()), "begun anew Nov 2028, 5 drives")
assert.equal(told(line("battery", 7, "month", { anew }, { verdict: "less", change: -.4 }), years()), "0.4 V lower than right after Nov 2028")
assert.match(about(line("battery", 7, "month", { anew }), years()), / It counts from Nov 2028 on: “New batteries” in the Service log\.$/)
assert.match(about(line("battery", 7, "month", { state: "early", compared: null, anew }), years()), /^It takes at least five drives .* It counts from Nov 2028 on: “New batteries” in the Service log\.$/)
assert.match(about(line("battery", 7, "month", {}, { verdict: "less", change: -.4 }), years()), / An entry “Battery” in the Service log would start this line anew\.$/)
assert.equal(title(body()), "No change that shows")
assert.equal(title(body({}, [mute("turbo"), line("oil", 7)])), "No change that shows")  // only of the others
assert.equal(title(body({}, [mute("turbo"), line("oil", 7, "week", { compared: null })])), "Nothing to compare")
assert.equal(title(body({}, [line("oil", 7, "week", {}, { verdict: "less" }), line("turbo", 7)])), "Changed: oil pressure")
assert.equal(title(body({}, [line("oil", 7, "week", { compared: null })])), "Too early to compare")
assert.deepEqual([age(body()), age(body({ until: "2027-05-01" })), age(years()), age(body({ until: "2029-05-15" }))], ["7 weeks", "6 months", "3 years", "2.5 years"])
assert.match(honest(body()), /^7 weeks are little: only larger changes would show/)
assert.match(honest(years()), /against the first year, with the weather taken out/)
assert.equal(about(line("turbo", 7), body()), "Dec 2 to Dec 18: 94,900 rpm. Oct 31 to Nov 16: 94,800 rpm. 27 and 27 drives. Less than 800 rpm can be chance. 1,200 rpm in all drives since Dec 2 would show. An entry “Turbo speed” in the Service log would start this line anew.")
assert.match(about(line("turbo", 7, "week", { perDegree: .004 }, { weather: true }), body()), /can be chance or the weather, it was 9 °F colder\. 1,200 rpm in all drives since Dec 2 would show\. It follows the weather, that is taken out\. An entry/)
assert.match(about(line("turbo", 36), years()), /^Dec 2026: /)
for (const id of Object.keys(VALUE)) for (const trends of [body(), years()]) for (const verdict of ["same", "more", "less"]) {
  const own = line(id, 7, "week", {}, { verdict })
  assert.doesNotMatch(told(own, trends) + about(own, trends) + what(own, trends), /undefined|null|NaN|—|=>|true|false/)
}

// Strips: every dot inside the frame, the same day at the same place in all of them, gaps stay gaps.
for (const trends of [body(), years()]) for (const by of ["date", "miles"]) {
  const x = place(trends, by)
  for (const own of trends.lines) {
    const drawn = strip(own, trends, by, 40)
    assert.equal(drawn.dots.length, own.dots.length)
    for (const dot of drawn.dots) assert.ok(dot.x >= 5.9 && dot.x <= 324.1 && dot.y >= 3.9 && dot.y <= 36.1, `${own.id} ${by} ${dot.x} ${dot.y}`)
    assert.ok(drawn.band.height > 4 && drawn.band.y >= 0 && drawn.band.y + drawn.band.height <= 40)
    assert.equal(drawn.dots[0].x, x(by === "miles" ? own.dots[0][1] : Date.parse(own.dots[0][0] + "T00:00:00Z") / 86400000))
  }
  const ticks = axis(trends, by)
  assert.ok(ticks.length >= 2 && ticks.length <= 8, `${by} ${ticks.length}`)
  assert.equal(new Set(ticks.map(tick => tick.name)).size, ticks.length, ticks.map(tick => tick.name).join())
  for (const tick of ticks) assert.ok(tick.x >= 0 && tick.x <= 330)
}
assert.equal(strip(line("oil", 0, "week", unknown), body(), "date", 40), null)
assert.equal((strip(line("oil", 7, "week", { dots: [["2026-10-31", 1, 87, 9], ["2026-11-07", 2, 87, 9], ["2026-12-12", 3, 87, 9]] }), body(), "date", 40).path.match(/M/g) ?? []).length, 2)
assert.equal(strip(line("oil", 1, "week", { dots: [["2026-10-31", null, 87, 9]] }), body(), "miles", 40).dots.length, 0)

// The newest dot stands out, but not one from long ago. After a repair the band begins with it.
assert.deepEqual([strip(line("turbo", 7), body(), "date", 40).last, strip(mute("turbo"), years(), "date", 40).last], [6, -1])
for (const [by, at] of [["date", Date.parse("2028-11-20T00:00:00Z") / 86400000], ["miles", 157000]]) {
  const { band } = strip(line("battery", 7, "month", { anew }), years(), by, 40)
  assert.deepEqual([band.x, band.x + band.width], [place(years(), by)(at), 330])
}
assert.equal(strip(line("battery", 7, "month", { anew: { day: "2028-11-20", miles: null } }), years(), "miles", 40).band.x, 0)

// The page
const bound = (component, props) => {
  const own = { ...component.data?.(), ...props }
  component.created?.call(own)
  for (const [name, method] of Object.entries(component.methods ?? {})) own[name] = method.bind(own)
  for (const [name, compute] of Object.entries(component.computed ?? {})) Object.defineProperty(own, name, { get: () => compute.call(own), configurable: true })
  return own
}
{
  const view = bound(TrendsView, { data: answer(years()) })
  assert.equal(view.newest(mute("turbo")), null)
  assert.equal(view.shown(mute("turbo"), view.newest(mute("turbo"))), "—")
  assert.equal(view.newest(line("turbo", 7)), line("turbo", 7).dots.at(-1)[2])
  assert.deepEqual(view.work.map(item => [item.index, item.name]), [[1, "New batteries"], [0, "Engine oil and filter"]])
  view.pick(0)
  assert.equal(view.heading, "Engine oil and filter")
  assert.equal(view.after(view.page.lines[0]), "3.0% higher after it")
  assert.equal(view.after({ ...line("wheels", 7), around: [[4.5, 3.6, true]] }), "20% less after it")  // of the 4.5, whatever it was in the first months
  assert.equal(view.after({ ...line("turbo", 7), around: [[95.0, 97.0, true]] }), "2,000 rpm faster after it")
  view.pick(1)
  assert.match(view.after(view.page.lines[0]), /^too few drives within 60 days of it$/)
  view.pick(1)
  assert.deepEqual([view.chosen, view.heading], [null, "No change that shows"])
  assert.deepEqual(bound(Strip, { line: view.page.lines[0], trends: view.page, by: "miles", chosen: null, height: 40 }).work.map(item => item.index), [0])  // without miles it has no place there
}

const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/trends.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /method: "POST"/, /latitude|longitude/, /should|warning/i, /localStorage/, /\bfetch\(/]) assert.doesNotMatch(source, loud)
for (const part of ["'/truck/trends'", "TrendsPage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/trends"'))
assert.ok(read("../web/index.html").includes("css/trends.css"))
assert.equal(TrendsPage.name, "TrendsPage")
const styles = ["trends", "truck-pages", "trips"].map(name => read(`../web/css/${name}.css`)).join()
assert.deepEqual([...new Set([...source.matchAll(/gx-(?:trends|facts|trips)(?:__[a-z]+)?/g)].map(match => match[0]))].filter(name => !styles.includes("." + name)), [])
// A change has no color of its own: nothing in the page's template looks at the verdict.
assert.doesNotMatch(source.match(/name: "TrendsView"[\s\S]*?template: `\n([\s\S]*?)`,\n}/)[1], /verdict/)
