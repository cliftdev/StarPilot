import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { compile } from "../web/vendor/vue/vue.esm-browser.js"
import { RouteCard, RoutesPage, RoutesView, Spread, about, counted, distance, elsewhere, minutes, title, unit, validRoutes, when } from "../web/js/usual-routes.js"

const trip = (id, changes = {}) => ({ id, day: "2026-12-16", time: "07:31", part: "mornings", seconds: 1020, miles: 21.3, mpg: 15.4, tow: false, cleaning: false, stops: 0, ...changes })
const side = (changes = {}) => ({ count: 3, seconds: 1020, secondsTrips: 3, secondsBest: "b", secondsWorst: "c", mpg: 15.4, mpgTrips: 3, mpgBest: "c", mpgWorst: "b", parts: [], ...changes })
const route = (changes = {}) => ({ id: "a", name: null, miles: 21.3, toward: "east", days: "weekdays", part: "mornings", always: true, count: 3, plain: side(), tow: null,
  trips: [trip("c", { seconds: 1146, mpg: 17 }), trip("b", { seconds: 900, mpg: 13, cleaning: true, day: "2026-12-14" }), trip("a", { day: "2026-12-11" })], ...changes })
const body = (changes = {}) => ({ needed: 3, least: 2, drives: 50, without: 12, on: 3, twice: 3, once: 29, cards: [[route()]], ...changes })
const answer = (routes = body(), changes = {}) => ({ schemaVersion: 1, state: "ready", pending: 0, since: "2026-08-13", until: "2026-12-16", routes, onlyOnTheComma: true, ...changes })
const few = { seconds: null, secondsBest: null, secondsWorst: null, mpg: null, mpgBest: null, mpgWorst: null }

// What the comma may answer
for (const good of [answer(), answer(body({ cards: [] })), answer(null, { since: null, until: null }), answer(body({ cards: [[route(), route({ id: "b" })], [route({ id: "x", tow: side(few), days: null, part: null, toward: null })]] }))]) assert.equal(validRoutes(good), true)
for (const cards of [null, [[]], [route()], [[route(), route(), route()]], [[route({ trips: [] })]], [[route({ trips: null })]], [[route({ plain: null })]], [[route({ plain: side({ parts: null }) })]], [[route({ plain: side({ count: null }) })]], [[route({ id: 7 })]],
  [[route({ name: 7 })]], [[route({ miles: null })]], [[route({ tow: {} })]], [[route({ trips: [trip("a", { day: "gestern" })] })]], [[route({ trips: [trip("a", { seconds: "9" })] })]], [[route({ always: "yes" })]]]) assert.equal(validRoutes(answer(body({ cards }))), false, JSON.stringify(cards)?.slice(0, 90))
for (const wrong of [{ needed: null }, { without: "1" }, { on: null }]) assert.equal(validRoutes(answer(body(wrong))), false)
assert.equal(validRoutes(answer(body(), { schemaVersion: 2 })), false)

// Words
assert.deepEqual([null, 899, 1020, 5969, 5970, 7230].map(seconds => `${minutes(seconds)} ${unit(seconds)}`), ["— min", "15.0 min", "17.0 min", "99.5 min", "1:40 h", "2:01 h"])
assert.deepEqual([["weekdays", "mornings", true], ["weekdays", "mornings", false], ["weekends", "evenings", true], ["weekdays", null, false], [null, "afternoons", true], [null, null, false]].map(([days, part, always]) => when({ days, part, always })),
  ["weekday mornings", "mostly weekday mornings", "weekend evenings", "mostly weekdays", "afternoons", "at any time"])
assert.deepEqual([[21.3, "east"], [5.4, "northwest"], [9.96, "south"], [3, null], [120.4, "west"]].map(([miles, toward]) => distance({ miles, toward })), ["21 mi east", "5.4 mi northwest", "10 mi south", "3 mi round trip", "120 mi west"])
assert.deepEqual([title(route()), title(route({ name: "To work" })), about(route()), about(route({ name: "To work" }))], ["21 mi east", "To work", "3 trips, weekday mornings", "3 trips, 21 mi east, weekday mornings"])
assert.deepEqual([counted(1), counted(2), counted(1, "drive")], ["1 trip", "2 trips", "1 drive"])

const mount = (component, props) => {
  const view = { ...props, events: [], answers: [] }
  Object.assign(view, component.data?.call(view))
  view.$emit = (...event) => { view.events.push(event); if (typeof event[2] === "function") view.answers.push(event[2]) }
  for (const [name, get] of Object.entries(component.computed ?? {})) Object.defineProperty(view, name, { get })
  return Object.assign(view, component.methods)
}

// Every trip is a dot inside the line, the usual one between the ends, and the chosen one is drawn on top.
for (const values of [[900, 1020, 1146], [900, 900, 900], [1], Array.from({ length: 60 }, (_, index) => index * 7 % 31)]) {
  const trips = values.map((seconds, index) => trip("t" + index, { seconds })), spread = mount(Spread, { trips, usual: values[0], best: "t0", chosen: "t" + (values.length - 1), of: item => item.seconds, label: "" })
  assert.equal(spread.dots.all.length, values.length)
  assert.equal(spread.dots.all.at(-1).id, "t" + (values.length - 1))
  for (const x of [spread.dots.usual, ...spread.dots.all.map(dot => dot.x)]) assert.ok(x >= 8 && x <= 192, String(x))
}
{
  const spread = mount(Spread, { trips: route().trips, usual: 1020, best: "b", chosen: null, of: item => item.seconds, label: "" }), box = { left: 20, width: 400 }
  for (const dot of spread.dots.all) spread.tap({ clientX: 20 + dot.x * 2 + 5, currentTarget: { getBoundingClientRect: () => box } })
  assert.deepEqual(spread.events.map(event => event[1]), spread.dots.all.map(dot => dot.id))
  assert.deepEqual(spread.dots.all.map(dot => dot.kind), ["is-high", "is-high", "is-usual"])
}

// A card: each number with its best and worst trip, and nothing where there are too few.
{
  const card = mount(RouteCard, { route: route(), needed: 3 })
  assert.deepEqual(card.values.map(item => [item.text(item.value), item.unit, ...item.ends.map(([what, one]) => `${what} ${one.id}`)]), [["17.0", "min", "fastest b", "slowest c"], ["15.4", "mpg", "best c", "worst b"]])
  assert.deepEqual(card.notes, ["On Dec 14 the exhaust filter cleaned itself. That takes more fuel."])
  assert.equal(card.trip.id, "c")
  card.chosen = "b"
  assert.deepEqual([card.trip.id, card.told(card.trip), card.extras(card.trip)], ["b", "15.0 min, 13.0 mpg", "filter cleaning"])
  card.chosen = "gone"
  assert.equal(card.trip.id, "c")
  assert.equal(card.extras(trip("x", { tow: true, stops: 2, cleaning: true })), "tow/haul, filter cleaning, with a short stop")
  assert.equal(card.told(trip("x", { mpg: null })), "17.0 min")
}
{
  const towing = count => mount(RouteCard, { needed: 3, route: route({ tow: side({ count, ...(count < 3 ? few : { seconds: 1500, mpg: 8.3 }) }), trips: [trip("t", { tow: true, seconds: 1500, mpg: 8.3 }), ...route().trips] }) })
  assert.deepEqual([1, 2, 3].map(count => towing(count).notes.at(-1)), ["One more trip with tow/haul isn't in these numbers.", "2 more trips with tow/haul aren't in these numbers.", "With tow/haul usually 25.0 min and 8.3 mpg, 3 trips. They aren't in the numbers above."])
  assert.ok(towing(3).values.every(item => item.trips.every(one => !one.tow)))
  const only = mount(RouteCard, { needed: 3, route: route({ plain: side({ count: 1, ...few }), tow: side({ seconds: 1500 }) }) })
  assert.deepEqual([only.values.map(item => [item.text(item.value), item.ends]), only.notes[0]], [[["—", []], ["—", []]], "1 trip without tow/haul. Numbers need 3."])
}

// The words under the routes
const view = (changes = {}, props = {}) => mount(RoutesView, { data: answer(body(changes)), parked: true, direct: true, note: "", ...props })
assert.equal(view().others, "3 of 50 drives of 2 miles and more were on it. 3 more ways were driven twice and show up here with trip number 3. 12 drives are left out: the beginning, a piece or the direction is missing in their recordings.")
assert.equal(view({ twice: 1, without: 1, cards: [[route(), route({ id: "b" })]] }).others, "3 of 50 drives of 2 miles and more were on them. One more way was driven twice and shows up here with trip number 3. 1 drive is left out: the beginning, a piece or the direction is missing in its recording.")
assert.equal(view({ twice: 0, without: 0 }).others, "3 of 50 drives of 2 miles and more were on it.")

// A name: opened by a tap, sent once, and the page itself says whether the comma has it.
const comes = (view, name, error = false) => { if (!error) view.data = answer(body({ cards: [[route({ name })]] })); view.answers.shift()() }
const names = view => view.events.filter(event => event[0] === "name").map(event => event[1])
{
  const page = view(), own = () => page.routes[0]
  page.edit(own(), true)
  assert.deepEqual([page.naming, page.events], ["a", [["editing", true]]])
  page.send(own(), "To work"); page.send(own(), "To work"); page.edit(own(), false); page.edit(own(), true)  // quick taps while it is on its way
  assert.deepEqual([names(page), page.busy, page.naming], [[{ route: "a", name: "To work", before: null }], true, "a"])
  comes(page, "To work")
  assert.deepEqual([page.busy, page.naming, page.events.at(-1)], [false, null, ["editing", false]])
  page.edit(own(), true)  // the second tap on Save lands on the button that is there now
  assert.equal(page.naming, null)
  page.calm = 0
  page.edit(own(), true); page.send(own(), null)
  assert.deepEqual(names(page)[1], { route: "a", name: null, before: "To work" })
  comes(page, null)
  assert.equal(page.naming, null)
}
{
  const lost = view()
  lost.edit(lost.routes[0], true); lost.send(lost.routes[0], "To work")
  comes(lost, null, true)  // no connection: the form stays, with what was typed in
  assert.deepEqual([lost.naming, lost.busy, lost.told], ["a", false, "a"])
  lost.send(lost.routes[0], "To work")
  comes(lost, "To work")
  assert.deepEqual([names(lost).length, lost.naming], [2, null])
}

// The whole page against a comma that answers, one that says no, and one that is gone.
const response = (status, value) => ({ ok: status === 200, status, json: async () => value, clone() { return this }, headers: new Map() })
const opened = (replies) => {
  const asked = [], page = { ...mount(RoutesPage, { mode: "local", direct: true, unauthorized: () => asked.push("signed out"), go: () => {} }) }
  for (const [name, get] of Object.entries(RoutesPage.computed)) Object.defineProperty(page, name, { get, configurable: true })
  const before = globalThis.fetch
  globalThis.fetch = async (path, options) => { asked.push(`${options?.method ?? "GET"} ${String(path).replace(/[?].*/, "")}`); const reply = replies(asked.length, options); if (reply instanceof Error) throw reply; return reply }
  RoutesPage.created.call(page)
  return { page, asked, close() { page.source.stop(); page.live.stop(); globalThis.fetch = before } }
}
{
  const { page, asked, close } = opened(() => response(200, answer()))
  page.source.active = true
  await page.source.load()
  assert.deepEqual([page.away, page.feed.data?.routes.on, asked], [false, 3, ["GET ./api/truck/routes"]])
  close()
}
{
  const { page, asked, close } = opened((_, options) => options?.method === "POST" ? response(200, { saved: true, onlyOnTheComma: true }) : response(200, answer(body({ cards: [[route({ name: "To work" })]] }))))
  let done = 0
  page.source.active = true
  await page.name({ route: "a", name: "To work", before: null }, () => done++)
  assert.deepEqual([asked, done, page.saved], [["POST ./api/truck/routes", "GET ./api/truck/routes"], 1, ""])
  close()
}
{
  const { page, close } = opened(() => new TypeError("offline"))
  let done = 0
  page.source.active = true
  await page.name({ route: "a", name: "To work", before: null }, () => done++)
  assert.deepEqual([done, page.saved, page.away], [1, "Not saved. No connection", false])
  close()
}
// Nobody may ask from elsewhere: that is no fault, so no error and no second question.
for (const body of [{ error: "Usual routes only open with a direct connection to the comma", code: "local_only" }, { error: "Places stay on the comma", code: "local_only" }]) {
  const { page, asked, close } = opened(() => response(403, body))
  page.source.start()
  await new Promise(resolve => setTimeout(resolve, 20))
  assert.deepEqual([page.away, page.source.active, asked.length], [true, false, 1])
  close()
}
assert.deepEqual(await Promise.all([response(403, { error: "no" }), response(403, null), response(401, { code: "local_only" }), response(200, answer())].map(elsewhere)), [false, false, false, false])

// The templates compile, and what they name is there.
const warnings = [], warn = console.warn
console.warn = (...text) => warnings.push(text.join(" "))
for (const component of [Spread, RouteCard, RoutesView, RoutesPage]) assert.equal(typeof compile(component.template, { decodeEntities: text => text }), "function")
console.warn = warn
assert.deepEqual(warnings.filter(text => !/development build/.test(text)), [])
assert.match(RoutesPage.template, /^<div v-if="away" class="gx-view">.*<p class="gx-routes__away">Usual routes only open with a direct connection to the comma, like on the same Wi-Fi\.<\/p><\/div>\s*<template v-else>/s)
assert.match(RoutesPage.template, /<RoutesView @name="name" v-else/)

const read = path => readFileSync(new URL(path, import.meta.url), "utf8"), source = read("../web/js/usual-routes.js")
for (const loud of [/new Audio|\.play\(/, /Notification/, /vibrate/, /\balert\(/, /confirm\(/, /role="alert"/, /gx-badge/, /latitude|longitude|maplibre|map\.js/i, /should|warning/i, /localStorage|sessionStorage|indexedDB|caches\./]) assert.doesNotMatch(source, loud)
for (const part of ["'/truck/routes'", "RoutesPage, "]) assert.ok(read("../web/js/app.js").includes(part), part)
assert.ok(read("../web/js/truck.js").includes('"/truck/routes"'))
assert.ok(read("../web/index.html").includes("./css/usual-routes.css"))
const styles = ["usual-routes", "truck-pages", "trips", "trailers"].map(name => { try { return read(`../web/css/${name}.css`) } catch { return "" } }).join("")
assert.deepEqual([...new Set([...source.matchAll(/gx-(?:routes|facts)(?:__[a-z]+)?/g)].map(match => match[0]))].filter(name => !styles.includes("." + name) && name !== "gx-routes" && name !== "gx-facts"), [])
