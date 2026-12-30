// "Mark": one press keeps this moment for the trip log. The Truck page uses it, and any other page can put <MarkButton /> anywhere:
// it fills the place the page gives it. Quiet: the answer is on the button alone, no sound, nothing on the comma's screen,
// nothing is sent to the truck.
export const TRY_MS = 2500, GIVE_UP_MS = 8000, SAVED_MS = 2000

const pressNumber = () => [...crypto.getRandomValues(new Uint8Array(8))].map(value => value.toString(16).padStart(2, "0")).join("")

export class Marker {
  constructor({ publish, fetcher = (...args) => fetch(...args), now = () => performance.now(), later = (fn, ms) => setTimeout(fn, ms),
    cancel = id => clearTimeout(id), number = pressNumber }) {
    Object.assign(this, { publish, fetcher, now, later, cancel, number })
    this.status = "ready"
    this.closed = false
  }
  show(status, note = "") { this.status = status; if (!this.closed) this.publish({ status, note }) }
  // While it saves, and for the moment it says so, another tap is the same press.
  async press() {
    if (!["ready", "failed"].includes(this.status)) return
    const press = this.number(), at = this.now()
    this.show("saving")
    for (;;) {
      const tried = this.now(), result = await this.send(press, Math.round(tried - at))
      if (result.saved) {
        this.show("saved")
        this.later(() => this.show("ready"), SAVED_MS)
        return
      }
      // Repeated with the same number and its age: it counts once, and at the time of the press.
      const wait = Math.max(300, 1000 - (this.now() - tried))
      if (result.final || this.now() - at + wait >= GIVE_UP_MS) return this.show("failed", result.note)
      await new Promise(resolve => this.later(resolve, wait))
    }
  }
  async send(press, agoMs) {
    const request = new AbortController(), timer = this.later(() => request.abort(), TRY_MS)
    try {
      const response = await this.fetcher("./api/truck/marks", { method: "POST", credentials: "same-origin", cache: "no-store", signal: request.signal,
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ press, agoMs }) })
      const body = await response.json().catch(() => null)
      if (response.ok && body?.saved === true) return { saved: true }
      if (response.status === 409) return { final: true, note: "Nothing is being recorded" }
      return { final: response.status < 500 && response.status !== 401, note: "Press again" }  // 401: the page is signing in again
    } catch {
      return { note: "No connection" }
    } finally {
      this.cancel(timer)
    }
  }
  close() { this.closed = true }  // the page is left; a press that is still being saved goes on
}

// Shown while the truck is on. It stays when the connection is lost: a press then says "Not saved" instead of being impossible.
// state: that of /api/truck/live. before: what this said the last time.
export const markable = (state, before) => state === "current" || before && ["waiting", "unavailable"].includes(state)

const LABELS = { ready: "Mark", saving: "Saving…", saved: "Marked", failed: "Not saved" }

export const MarkButton = {
  name: "MarkButton",
  data: () => ({ status: "ready", note: "" }),
  created() { this.marker = new Marker({ publish: state => Object.assign(this, state) }) },
  beforeUnmount() { this.marker.close() },
  computed: { label() { return LABELS[this.status] } },
  template: `<button type="button" class="gx-mark" :class="'is-' + status" @click="marker.press()"><span role="status"><strong>{{ label }}</strong><small v-if="note">{{ note }}</small></span></button>`,
}
