import assert from "node:assert/strict"
import { RecordingActions, keptNote } from "../web/js/recording-actions.js"

const drive = "0000002a--0123456789", answer = drives => ({ schemaVersion: 1, drives })
// Only a drive that has kept clips gets the sentence, and only a right answer counts.
assert.equal(keptNote(answer({ [drive]: 2, other: 5 }), drive), "This drive's 2 kept clips of marked moments stay until you delete them one by one in the trip log.")
assert.equal(keptNote(answer({ [drive]: 1 }), drive), "This drive's kept clip of a marked moment stays until you delete it in the trip log.")
assert.equal(keptNote(answer({ [drive]: 1, other: 5 }), null), "Your 6 kept clips of marked moments stay until you delete them one by one in the trip log.")
for (const [data, one] of [[answer({}), drive], [answer({}), null], [answer({ other: 5 }), drive], [answer({ [drive]: 0 }), drive], [answer({ [drive]: "2" }), drive], [answer({ [drive]: 1.5 }), drive],
  [answer({ other: "x" }), null], [answer({}), "constructor"], [null, drive], [{}, drive], [{ schemaVersion: 1 }, drive], [{ ...answer({ [drive]: 2 }), schemaVersion: 2 }, drive]]) assert.equal(keptNote(data, one), "", JSON.stringify(data))

const asked = []
let reply = async () => ({ ok: true, json: async () => answer({ [drive]: 2, other: 1 }) })
globalThis.fetch = async (url, options) => { asked.push([url, options.method]); return reply() }
const mount = props => Object.assign({ recording: { routeId: drive, displayName: "Home" }, all: false, unauthorized: () => assert.fail(), $emit() {}, ...RecordingActions.data(), ...props }, RecordingActions.methods)
const view = mount()
await view.edit("rename")
assert.deepEqual([asked, view.kept, view.name], [[], "", "Home"])  // renaming has nothing to do with it
await view.edit("delete")
assert.deepEqual([asked, view.action, view.kept.slice(0, 26)], [[["./api/truck/clip/kept", undefined]], "delete", "This drive's 2 kept clips "])
const all = mount({ all: true, recording: { displayName: "local driving recordings" } })
await all.edit("delete")
assert.equal(all.kept.slice(0, 17), "Your 3 kept clips")
// Without an answer the drive can be deleted as ever, and nothing is claimed.
for (const trouble of [async () => { throw new TypeError("offline") }, async () => ({ ok: false, status: 503, json: async () => ({ error: "x" }) })]) {
  reply = trouble
  const other = mount({ kept: "old" })
  await other.edit("delete")
  assert.deepEqual([other.action, other.kept, other.error, other.busy], ["delete", "", "", false])
}
// An answer that comes after the dialog was closed changes nothing.
let late
reply = () => new Promise(resolve => { late = () => resolve({ ok: true, json: async () => answer({ [drive]: 2 }) }) })
const closed = mount({ kept: "of another drive" }), waiting = closed.edit("delete")
assert.equal(closed.kept, "")  // nothing old is shown while it asks
closed.action = ""
late()
await waiting
assert.equal(closed.kept, "")
assert.match(RecordingActions.template, /This cannot be undone\.<\/p>\s*<p v-if="action === 'delete' && kept">\{\{ kept \}\}<\/p>/)
delete globalThis.fetch
