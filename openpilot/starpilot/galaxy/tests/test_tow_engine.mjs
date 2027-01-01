import assert from "node:assert/strict"
import { validTowing } from "../web/js/truck-pages.js"  // first: it loads the other one before itself
import { ROWS, TowEngine, ready, rows } from "../web/js/tow-engine.js"

const ON = { boost: 8.13, turbo: 63.09, exhaust: 16.2, exhaustF: 406, rail: 17941, vanes: 78, line: 136, rpm: 1605, horsepower: 109, gallonsPerHour: 5.38 }
const OFF = { boost: 4.6, turbo: 50.22, exhaust: 9.5, exhaustF: 346, rail: 16238, vanes: 78, line: 97, rpm: 1636, horsepower: 71, gallonsPerHour: 3.51 }
const none = Object.fromEntries(Object.keys(ON).map(key => [key, null])), nothing = { seconds: 0, drives: 0, ...none }
const at = (from, on, off) => ({ from, to: from + 10, on: on ? { seconds: on, drives: 4, ...ON } : nothing, off: off ? { seconds: off, drives: 50, ...OFF } : nothing })
const engine = (...speeds) => ({ speeds, enough: 20 })
const view = own => { const page = { ...TowEngine.data(), engine: own, ...TowEngine.methods }; for (const [name, compute] of Object.entries(TowEngine.computed)) Object.defineProperty(page, name, { get: () => compute.call(page) }); return page }

const byName = Object.fromEntries(rows(at(65, 194, 3432)).map(row => [row.name, [row.on, row.off, row.more]]))
assert.deepEqual(byName, { Power: ["109", "71", "+38"], Fuel: ["5.4", "3.5", "+1.9"], Boost: ["8.1", "4.6", "+3.5"], Turbo: ["63,100", "50,200", "+12,900"], "Exhaust before the turbo": ["16.2", "9.5", "+6.7"],
  "Exhaust behind the turbo": ["406", "346", "+60"], Injection: ["17,900", "16,200", "+1,700"], "Turbo vanes closed": ["78", "78", "same"], "Transmission pressure": ["136", "97", "+39"], "Engine speed": ["1,605", "1,636", "−31"] })
// The difference is the one of the two numbers that stand there.
for (const [, on, off, more] of rows(at(65, 194, 3432)).map(row => [row.name, row.on, row.off, row.more])) if (more !== "same") assert.ok(Math.abs(Number(on.replaceAll(",", "")) - Number(off.replaceAll(",", "")) - Number(more.replaceAll(",", "").replace("−", "-"))) < 1e-9)
assert.equal(ROWS.length, Object.keys(ON).length)
assert.deepEqual(rows({ on: { ...ON, boost: null }, off: { ...OFF, boost: null } }).map(row => row.name).includes("Boost"), false)
assert.deepEqual(rows({ on: { ...ON, boost: null }, off: OFF }).find(row => row.name === "Boost"), { name: "Boost", unit: "psi", on: "—", off: "4.6", more: "" })

// It opens at the fastest speed with a minute of both, and a tap changes it.
const many = engine(at(35, 347, 1268), at(45, 10, 498), at(65, 194, 3432), at(75, 34, 4483))
assert.deepEqual(ready(many).map(item => item.from), [35, 65, 75])
assert.equal(view(many).shown.from, 65)
{ const page = view(many); page.picked = 35; assert.equal(page.shown.from, 35); page.picked = 45; assert.equal(page.shown.from, 65) }
assert.equal(view(engine(at(35, 30, 1268), at(65, 25, 3432))).shown.from, 65)
assert.equal(view(engine(at(35, 0, 1268))).shown, undefined)
assert.deepEqual([view(engine(at(35, 0, 1268))).any, view(engine(at(35, 0, 0))).any], [true, false])
assert.deepEqual([view(many).drives(1), view(many).drives(50), view(many).short(194)], ["1 drive", "50 drives", "3:14"])
assert.equal(validTowing({}), false)
assert.doesNotMatch(TowEngine.template, /role="alert"|gx-badge|warning/i)
