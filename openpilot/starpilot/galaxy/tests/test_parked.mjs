import assert from "node:assert/strict"
import { readFileSync } from "node:fs"
import { ParkedPage, ParkedView, clock, nowText, noteText, parkingRow, span, sums, validParked, verdict } from "../web/js/parked.js"

const night = { at: 14, seconds: 35000, locked: false, open: [] }
const would = (changes = {}) => ({ at: 314, after: "open", by: "driver", minutes: 578, ...changes })
const parking = (changes = {}) => ({ id: "a-1", start: 1.8e9, seconds: 36000, whole: true, used: true, inside: false, rest: night, notes: [[8, "open", "driver"], [14, "close", "driver"]], more: 0, end: "key",
  would: [would()], leftUnlocked: true, ...changes })
const now = (changes = {}) => ({ locked: false, open: [], seconds: 120, forSeconds: 100, used: true, whole: true, wouldLockIn: 200, would: false, ...changes })
const answer = (changes = {}) => ({ schemaVersion: 1, state: "watching", now: now(), lockAfterSeconds: 300, parkings: [parking()], ...changes })

// Only a complete, plausible answer reaches the page.
for (const good of [answer(), answer({ now: null, state: "on", parkings: [] }), answer({ parkings: [parking({ start: null, rest: null, end: null, would: [], notes: [] })] })]) assert.equal(validParked(good), true)
for (const wrong of [null, {}, answer({ schemaVersion: 2 }), answer({ state: "locked" }), answer({ now: now({ locked: null }) }), answer({ now: now({ open: ["constructor"] }) }), answer({ now: now({ used: 1 }) }),
  answer({ now: now({ wouldLockIn: "5" }) }), answer({ parkings: {} }), answer({ parkings: [parking({ notes: [[1, "explode", ""]] })] }), answer({ parkings: [parking({ notes: [[1, "open", 5]] })] }),
  answer({ parkings: [parking({ would: [would({ after: "x" })] })] }), answer({ parkings: [parking({ start: "today" })] }), answer({ parkings: [parking({ end: "x" })] }),
  answer({ parkings: [parking({ rest: { ...night, open: ["roof"] } })] }), answer({ parkings: Array(61).fill(parking()) }), answer({ lockAfterSeconds: undefined })]) assert.equal(validParked(wrong), false, JSON.stringify(wrong)?.slice(0, 300))

// It never says that it locks, only that it would.
assert.deepEqual([now(), now({ locked: true }), now({ open: ["driver", "tailgate"] }), now({ wouldLockIn: null, would: true }), now({ wouldLockIn: null, used: false })].map(value => nowText({ now: value })).map(text => [text.lock, text.doors, text.rule]), [
  ["Unlocked", "All doors closed", "It would lock itself in 3 min."], ["Locked", "All doors closed", ""], ["Unlocked", "Driver door, Tailgate open", "It wouldn't lock with a door open."],
  ["Unlocked", "All doors closed", "By now it would have locked itself."], ["Unlocked", "All doors closed", "Nobody got out yet, so it wouldn't lock."]])
assert.equal(nowText({ now: null }), null)

assert.deepEqual([5, 59, 60, 3540, 3600, 5400, 36000, 200000].map(span), ["5 s", "59 s", "1 min", "59 min", "1 h", "1 h 30 min", "10 h", "2 days"])
const after = (kind, minutes, by = "key") => verdict({ after: kind, by, minutes })
assert.deepEqual([after(null, 500), after(null, 5), after("lock", 3), after("open", 9.9), after("unlock", 2), after("open", 10), after("key", 3), after("key", 600), after("gap", 50)].map(item => item.good),
  [true, null, true, false, false, true, null, null, true])
assert.deepEqual([after("gap", 5), after("lock", 3, "switch"), after("switch", 30), after("remote", 3), after("remote", 30)].map(item => item.good), [null, null, null, false, true])
assert.match(after("open", 2).text, /Too early\?/)
assert.match(after("key", 3).text, /Somebody was inside, or it was a remote start/)
assert.deepEqual([after("lock", 3).text, after("lock", 3, "itself").text], ["It was locked with the key 3 min later.", "The truck locked by itself 3 min later."])

// The title tells the longest rest, not the minute in which somebody came back.
const row = parkingRow(parking())
assert.deepEqual([row.title, row.forgotten, row.lines, row.notes.length, row.would.good, row.would.others], ["Left unlocked", true, ["Unlocked for 9 h 43 min"], 2, true, 0])
assert.match(row.would.at, /^It would have locked itself at \d/)
const locked = parkingRow(parking({ leftUnlocked: false, would: [], rest: { ...night, at: 20, locked: true }, notes: [[8, "open", "driver"], [14, "close", "driver"], [20, "remote", "21"], [20, "lock", "key"], [35020, "unlock", "key"], [35030, "lock", "app"]] }))
assert.deepEqual([locked.title, locked.would, locked.lines.length], ["Locked", null, 1])
assert.match(locked.lines[0], /^Locked with the key at \d/)
assert.deepEqual(parkingRow(parking({ rest: { ...night, locked: true } })).lines, ["Locked for 9 h 43 min"])  // it was locked before the key went off
assert.deepEqual([parking({ rest: null, seconds: 600 }), parking({ rest: null, used: false }), parking({ rest: { ...night, open: ["driver"] } }), parking({ start: null })].map(parkingRow).map(item => item.title), ["Short stop", "Nobody got out", "A door was left open", "Left unlocked"])
assert.deepEqual([{ end: null }, { whole: false }, { used: false, whole: false }, { seconds: 7200 }].map(changes => parkingRow(parking({ seconds: 600, rest: null, would: [], ...changes })).title), ["Not clear", "Not clear", "Not clear", "In and out"])
assert.equal(parkingRow(parking({ inside: true, leftUnlocked: false })).title, "Unlocked, maybe with somebody inside")
assert.match(parkingRow(parking({ end: null })).lines[1], /stopped watching/)
// The worst of several moments is shown, and it counts.
const several = parking({ would: [would(), would({ minutes: 2 }), would({ after: "key", minutes: 3 })] })
assert.deepEqual([parkingRow(several).would.good, parkingRow(several).would.others], [false, 2])
assert.equal(parkingRow(parking({ start: null })).would.at, "It would have locked itself 5 min after the key.")
assert.equal(noteText(null, [90, "lock", "nonsense"]).text, "Locked")
assert.match(clock(1.8e9, 3 * 86400), /[A-Z][a-z]{2}/)  // another day than the one on which it was parked
assert.doesNotMatch(clock(1.8e9, 60), /Mon|Tue|Wed|Thu|Fri|Sat|Sun/)
assert.deepEqual(sums([parking(), several, parking({ would: [would({ after: "key" })], leftUnlocked: false }), parking({ would: [], leftUnlocked: false })]), { count: 4, forgotten: 2, would: 3, early: 2 })

// Quiet, and nothing on it can send anything.
const source = readFileSync(new URL("../web/js/parked.js", import.meta.url), "utf8")
assert.doesNotMatch(source, /POST|method:|Audio|vibrate|Notification|haptic/)
assert.equal([...(ParkedView.template + ParkedPage.template).matchAll(/<button/g)].length, 1)
assert.match(ParkedView.template, /it can't lock the truck/)
