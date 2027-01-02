import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { validTowing } from "../web/js/truck-pages.js"  // first: it loads the other one before itself
import { TowWeight, WEIGHT, sound, tooLittle } from "../web/js/tow-weight.js"
import { validTrailers } from "../web/js/trailers.js"

const weight = (changes = {}) => ({ seconds: 660, needed: 240, miles: 6, drives: 4, together: 9700, alone: 8300, trailer: 1400, within: 800, light: null, low: null, high: null, ...changes })
const early = (changes = {}) => weight({ seconds: 130, together: null, trailer: null, within: null, ...changes })
const light = weight({ trailer: null, light: 1100, together: 8600 })

// A weight never comes without how far off it can be.
for (const right of [null, weight(), early(), early({ alone: null }), light, weight({ low: 1000, high: 7000 })]) assert.ok(sound(right), JSON.stringify(right))
for (const wrong of [{ within: null }, { together: null }, { alone: null }, { trailer: null }, { light: 800 }, { low: 1000 }, { high: 1000 }]) assert.ok(!sound(weight(wrong)), JSON.stringify(wrong))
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
assert.doesNotMatch(template, /role="alert"|gx-badge|is-bad|is-warning/)
assert.doesNotMatch(source, /limit|legal|overweight|too heavy|warning|rating|capacity/i)
assert.deepEqual([TowWeight.methods.number(1400), TowWeight.methods.number(660 / 60), TowWeight.methods.known(0), TowWeight.methods.known(null)], ["1,400", "11", true, false])

// Both pages take it, and both refuse one that looks surer than it is.
const towing = own => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", towing: { count: 0, miles: 0, mpg: null, without: null, seconds: null, gallons: null, cost: null, brakingSeconds: null,
  coolantMaxF: null, oilMaxF: null, transmissionMaxF: null, boostMaxPsi: null, horsepowerMax: null, torqueMaxLbFt: null, now: null, engine: { speeds: [], enough: 20 }, weight: own, trailers: [], drives: [] } })
assert.ok(validTowing(towing(null)))
assert.ok(validTowing(towing({ ...weight(), day: "2026-12-17" })))
for (const wrong of [weight(), { ...weight({ within: null }), day: "2026-12-17" }, { ...weight({ seconds: "9" }), day: "2026-12-17" }, {}, undefined]) assert.ok(!validTowing(towing(wrong)), JSON.stringify(wrong))
const none = { coolantMaxF: null, oilMaxF: null, transmissionMaxF: null, horsepowerMax: null }
const trailers = own => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", trailers: { needed: { miles: 10, others: 5, both: 40 },
  alone: { count: 1, miles: 7, mpg: null, gallons: null, cost: null, cents: null, usual: none, averageMph: null, brakingPer10: null }, drives: [],
  trailers: [{ id: 1, name: "Boat", count: 1, miles: 7, first: null, last: null, more: null, low: null, high: null, steadyMiles: 0, otherMiles: 0, speeds: [], usual: none, weight: own,
    ...Object.fromEntries(["mpg", "gallons", "cost", "cents", "seconds", "brakingSeconds", "coolantMaxF", "oilMaxF", "transmissionMaxF", "boostMaxPsi", "horsepowerMax", "torqueMaxLbFt", "averageMph", "brakingPer10"].map(key => [key, null])) }] } })
for (const right of [null, weight(), early(), light]) assert.ok(validTrailers(trailers(right)))
for (const wrong of [weight({ within: null }), weight({ alone: "8300" }), {}, 1400]) assert.ok(!validTrailers(trailers(wrong)), JSON.stringify(wrong))
