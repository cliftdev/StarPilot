import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { TowingView, validTowing } from "../web/js/truck-pages.js"  // first: it loads the other one before itself
import { TowWeight, WEIGHT, lastSaid, sound, tooLittle } from "../web/js/tow-weight.js"
import { validTrailers } from "../web/js/trailers.js"

const weight = (changes = {}) => ({ seconds: 660, needed: 240, miles: 6, drives: 4, together: 9700, alone: 8300, trailer: 1400, within: 800, light: null, low: null, high: null, last: null, ...changes })
const last = (changes = {}) => ({ day: "2026-12-17", tow: true, trailer: 1400, within: 800, light: null, ...changes })
const range = (changes = {}) => weight({ together: null, trailer: null, within: 1200, low: 200, high: 6000, last: last(), ...changes })
const early = (changes = {}) => weight({ seconds: 130, together: null, trailer: null, within: null, ...changes })
const light = weight({ trailer: null, light: 1100, together: 8600 })

// A weight never comes without how far off it can be.
for (const right of [null, weight(), early(), early({ alone: null }), light, range(), range({ low: 0 }), range({ last: last({ trailer: null, within: null }) }), range({ last: last({ trailer: null, light: 900 }) })]) assert.ok(sound(right), JSON.stringify(right))
for (const wrong of [{ within: null }, { together: null }, { alone: null }, { trailer: null }, { light: 800 }, { low: 1000 }, { high: 1000 }, { last: last() }, { low: 1000, high: 7000 }]) assert.ok(!sound(weight(wrong)), JSON.stringify(wrong))
// A range never has a single number beside it, never goes below nothing, and never stands without the last tow.
for (const wrong of [{ trailer: 1400 }, { light: 1400 }, { together: 9700 }, { within: null }, { alone: null }, { low: -900 }, { low: 7000 }, { high: null }, { last: null }, { last: last({ within: null }) }, { last: last({ light: 900 }) }, { last: last({ trailer: null }) }])
  assert.ok(!sound(range(wrong)), JSON.stringify(wrong))
assert.deepEqual([last(), last({ trailer: null, light: 900 }), last({ trailer: null, within: null })].map(lastSaid), ["about 1,400 lb, give or take 800", "less than 900 lb, or none", "too short to say"])
assert.deepEqual(Object.keys(WEIGHT.maybe).sort(), Object.keys(weight()).sort())

// How much is missing, never rounded up to what would be enough.
assert.equal(tooLittle(early()), "A first number needs about 6 miles with tow/haul on. So far 2.1 of 4 minutes could be used.")
assert.match(tooLittle(early({ seconds: 239 })), /So far 3\.9 of 4 minutes/)
assert.match(tooLittle(early({ seconds: 0 })), /So far 0\.0 of 4 minutes/)
assert.match(tooLittle(early({ seconds: 240, alone: null })), /longer drives of the truck alone/)

// The page says it is no scale, and no word of it warns or judges.
const source = readFileSync(new URL("../web/js/tow-weight.js", import.meta.url), "utf8"), template = TowWeight.template
assert.match(template, /lb, <span>give or take \{\{ number\(weight\.within\) \}\}<\/span>/)
assert.match(template, /never checked on a scale/)
assert.match(template, /v-if="weight\.drives > 1">\{\{ number\(weight\.drives\) \}\} drives together: the average, if the load changed in between\./)
assert.match(template, /weight\.low \? number\(weight\.low\) : 'None'/)
assert.doesNotMatch(template, /role="alert"|gx-badge|is-bad|is-warning/)
assert.doesNotMatch(source, /limit|legal|overweight|too heavy|warning|rating|capacity/i)
assert.deepEqual([TowWeight.methods.number(1400), TowWeight.methods.number(660 / 60), TowWeight.methods.known(0), TowWeight.methods.known(null)], ["1,400", "11", true, false])

// Both pages take it, and both refuse one that looks surer than it is.
const towing = own => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", towing: { count: 0, miles: 0, mpg: null, without: null, seconds: null, gallons: null, cost: null, brakingSeconds: null,
  coolantMaxF: null, oilMaxF: null, transmissionMaxF: null, boostMaxPsi: null, horsepowerMax: null, torqueMaxLbFt: null, now: null, engine: { speeds: [], enough: 20 }, weight: own, trailers: [], drives: [] } })
assert.ok(validTowing(towing(null)))
const tow = (own, changes = {}) => ({ ...own, day: "2026-12-17", behind: 1, ...changes })
for (const right of [tow(weight()), tow(range()), tow(early(), { behind: null })]) assert.ok(validTowing(towing(right)))
for (const wrong of [weight(), tow(weight({ within: null })), tow(weight({ seconds: "9" })), tow(weight(), { behind: undefined }), tow(weight(), { behind: "Boat" }), tow(range({ last: null })), {}, undefined]) assert.ok(!validTowing(towing(wrong)), JSON.stringify(wrong))
const none = { coolantMaxF: null, oilMaxF: null, transmissionMaxF: null, horsepowerMax: null }
const trailers = own => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", trailers: { needed: { miles: 10, others: 5, both: 40 },
  alone: { count: 1, miles: 7, mpg: null, gallons: null, cost: null, cents: null, usual: none, averageMph: null, brakingPer10: null }, drives: [],
  trailers: [{ id: 1, name: "Boat", count: 1, miles: 7, first: null, last: null, more: null, low: null, high: null, steadyMiles: 0, otherMiles: 0, speeds: [], usual: none, weight: own,
    ...Object.fromEntries(["mpg", "gallons", "cost", "cents", "seconds", "brakingSeconds", "coolantMaxF", "oilMaxF", "transmissionMaxF", "boostMaxPsi", "horsepowerMax", "torqueMaxLbFt", "averageMph", "brakingPer10"].map(key => [key, null])) }] } })
for (const right of [null, weight(), early(), light, range()]) assert.ok(validTrailers(trailers(right)))
for (const wrong of [weight({ within: null }), weight({ alone: "8300" }), range({ trailer: 1400 }), {}, 1400]) assert.ok(!validTrailers(trailers(wrong)), JSON.stringify(wrong))

// The last tow's weight says whose it is, also when another trailer is chosen now.
const whose = (behind, now) => { const view = { data: towing(tow(weight(), { behind })), ...TowingView.methods }; Object.assign(view.data.towing, { now, trailers: [{ id: 1, name: "Boat" }, { id: 2, name: "Camper" }] })
  for (const name of ["page", "lastTow"]) Object.defineProperty(view, name, { get: () => TowingView.computed[name].call(view) }); return view.lastTow }
assert.deepEqual([whose(1, 1), whose(1, 2), whose(2, null), whose(null, 1)].map(text => text.replace(/\s/g, " ")), ["Dec 17, Boat", "Dec 17, Boat", "Dec 17, Camper", "Dec 17, no trailer was chosen for it"])
const card = TowingView.template.split("<section").filter(part => part.includes("<TowWeight"))
assert.equal(card.length, 1)
assert.doesNotMatch(card[0], /Behind the truck now|TrailerPick/)
assert.match(card[0], /:whose="lastTow"/)
