import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { TrailerPage, TrailerView } from "../web/js/trailers.js"
import { FuelPage, FuelView, TowingPage, TowingView } from "../web/js/truck-pages.js"
import { compile } from "../web/vendor/vue/vue.esm-browser.js"

// Through Galaxy's remote access the pages are for looking: what can't be used isn't there, and one sentence says why.
const warn = console.warn
console.warn = (...said) => { if (!/resolveComponent/.test(String(said[0]))) warn(...said) }  // the parts inside keep their names here
const mount = (component, props) => {
  const view = { ...props, ...component.data?.call(props), $emit: () => {} }
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get })
  return Object.assign(view, component.methods)
}
const flat = node => node === null || node === undefined || typeof node === "boolean" ? [] : typeof node === "string" ? [{ text: node }] : Array.isArray(node) ? node.flatMap(flat) :
  [{ type: typeof node.type === "string" ? node.type : "", text: typeof node.children === "string" ? node.children : "" }, ...(typeof node.children === "string" ? [] : Array.isArray(node.children) ? flat(node.children) : Object.values(node.children ?? {}).flatMap(part => typeof part === "function" ? flat(part()) : []))]
const draw = (component, view) => {
  const parts = flat(compile(component.template, { decodeEntities: value => value })(view, []))
  return { text: parts.map(part => part.text).join(" ").replace(/\s+/g, " "), has: type => parts.filter(part => part.type === type).length }
}
const answer = (name, value) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-10-31", until: "2026-12-18", [name]: value })
const facts = Object.fromEntries(["mpg", "cost", "averageMph", "seconds", "gallons", "idleSeconds", "brakingSeconds", "hardSeconds", "coolantF", "outsideF", "coolantMaxF", "oilMaxF", "transmissionMaxF", "boostMaxPsi", "torqueMaxLbFt",
  "horsepowerMax", "speedMaxMph", "gears"].map(key => [key, null]))
const drive = (id, trailer, day) => ({ ...facts, id, trailer, day, time: "20:22", miles: 9, driveMiles: 9 })

for (const direct of [true, false]) {
  const say = [direct ? 0 : 1, direct]
  const said = (drawn, sentence) => assert.deepEqual([drawn.text.split(sentence).length - 1, !drawn.text.includes("direct connection")], say)
  {
    const towing = { ...facts, engine: { speeds: [], enough: 20 }, count: 4, miles: 28, without: 15, now: 1, trailers: [{ id: 1, name: "Boat", count: 2, miles: 28, mpg: 12, last: "2026-12-17" }, { id: 2, name: "Flatbed", count: 0, miles: 0, mpg: null, last: null }],
      drives: [drive("a", 1, "2026-12-17"), drive("b", 1, "2026-12-17"), drive("c", null, "2026-12-09"), drive("d", null, "2026-12-09")] }
    const view = mount(TowingView, { data: answer("towing", towing), direct, note: "" })
    Object.assign(view, { open: "a", picking: "2026-12-17" })
    const drawn = draw(TowingView, view)
    said(drawn, "Trailers can only be changed with a direct connection to the comma, like on the same Wi-Fi.")
    assert.equal(drawn.has("TrailerPick"), direct ? 3 : 0)  // now, this day, this drive
    assert.equal(drawn.has("button"), 1 + (direct ? 2 : 0) + 2 + 4 + 1)  // the checklist, the days, the trailers, the drives, the open one's report
    assert.match(drawn.text, direct ? /Behind the truck now Checklist Stays/ : /Behind the truck now Checklist Boat Trailers/)
    assert.equal(drawn.text.includes("+ Trailer"), direct)
    assert.match(draw(TowingView, mount(TowingView, { data: answer("towing", { ...towing, now: null }), direct, note: "" })).text, direct ? /Behind the truck now Checklist Stays/ : /Behind the truck now Checklist None /)
  }
  {
    const numbers = Object.fromEntries(["mpg", "gallons", "cost", "cents", "seconds", "brakingSeconds", "coolantMaxF", "oilMaxF", "transmissionMaxF", "boostMaxPsi", "horsepowerMax", "torqueMaxLbFt", "averageMph", "brakingPer10", "more", "low", "high"].map(key => [key, null]))
    const usual = { coolantMaxF: null, oilMaxF: null, transmissionMaxF: null, horsepowerMax: null }, alone = { ...numbers, usual, count: 5, miles: 40 }
    const trailers = [{ ...alone, id: 1, name: "Boat", first: null, last: null, steadyMiles: 1, otherMiles: 0, speeds: [] }]
    const drawn = draw(TrailerView, mount(TrailerView, { data: answer("trailers", { needed: { miles: 10, others: 5, both: 40 }, alone, trailers, drives: [] }), trailer: "1", direct, note: "" }))
    said(drawn, "Trailers can only be changed with a direct connection to the comma, like on the same Wi-Fi.")
    assert.equal(/Rename.*Remove/.test(drawn.text), direct)
  }
  {
    const share = { miles: 0, mpg: null }, period = { start: "2026-12-14", end: "2026-12-20", miles: 5, gallons: 1, mpg: 5, cost: 3.5, towMiles: 0 }
    const tank = { day: "2026-12-14", drive: "a", added: 14, pump: 14.2, counted: 14, compared: "counts", miles: 100, gallons: 7, mpg: 14, cost: 24, current: true }
    const fuel = { range: null, price: { now: 3.5, since: "2026-12-01", first: "2026-12-01" }, miles: 5, gallons: 1, mpg: 5, cost: 3.5, off: share, on: share, weeks: [period], months: [period], tanks: [tank], pump: null, speeds: [], outside: [], lengths: [],
      warmUp: null, idle: null, best: null, worst: null, drives: [], count: 0 }
    const view = mount(FuelView, { data: answer("fuel", fuel), parked: true, direct, note: "" })
    const drawn = draw(FuelView, view)
    said(drawn, "The price and the pump's gallons can only be changed with a direct connection to the comma, like on the same Wi-Fi.")
    assert.equal(/\$3\.50 +Change/.test(drawn.text), direct)
    assert.match(drawn.text, /\$3\.50/)
    view.editing = true
    assert.equal(draw(FuelView, view).has("form"), direct ? 1 : 0)
    assert.match(draw(FuelView, mount(FuelView, { data: answer("fuel", { ...fuel, price: null }), parked: true, direct, note: "" })).text, direct ? /Type in a price/ : /^(?!.*Type in a price)/)
  }
}

// Without a word from Galaxy itself a page is for looking, and Galaxy says it for each of them.
const app = readFileSync(new URL("../web/js/app.js", import.meta.url), "utf8")
for (const name of ["TowingPage", "TrailerPage", "FuelPage", "ServicePage"]) assert.match(app, new RegExp(`<${name} [^>]*:direct="authState\\.localAccess"`))
for (const component of [TowingPage, TrailerPage, FuelPage, TowingView, TrailerView, FuelView]) assert.equal(component.props.direct.default, false)
for (const component of [TowingPage, TrailerPage, FuelPage]) for (const direct of [true, false]) assert.equal(component.computed.extra.call({ direct, saved: "", trailer: "1", parked: true }).direct, direct)
