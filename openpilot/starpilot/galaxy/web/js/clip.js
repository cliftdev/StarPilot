// About twenty seconds of road video around a marked moment. Under it, on the video's own clock: what the truck and openpilot were doing.
// Quiet: no sound. The comma cuts the clip when somebody looks and lets nobody look while the truck moves. In Park it puts the clips of all marks
// away, so they stay when it deletes the drive. Such a clip looks like any other, and only it can be deleted here.
export const TEXTS = {
  loading: "Looking for the video…",
  gone: "The comma has no video of this moment any more. It deletes its oldest recordings by itself.",
  recording: "This minute is still being recorded. The video shows up here when it is finished.",
  unreadable: "The recording of this moment can't be read.",
  deleted: "You deleted this clip.",
  driving: "You can watch it when the truck is in park.",
  remote: "The video is only shown with a direct connection to the comma, like all its recordings.",
  offline: "No connection to the comma. Trying again…",
}
const AGAIN_MS = { recording: 10000, offline: 5000 }
const LOOK_MS = 15000, NUMBERS_MS = 50000
const JSON_POST = { method: "POST", headers: { "Content-Type": "application/json" } }
export const STEP = .1

const finite = value => typeof value === "number" && Number.isFinite(value), known = value => value !== null && value !== undefined
const NUMBERS = ["speedMph", "cruiseSetMph", "autoGas", "autoBrake", "youGas", "youBrake", "wheelDeg", "laneLeftIn", "laneRightIn", "aheadFt", "gapS", "closingMph"]
const flag = value => typeof value === "boolean"
const COLUMNS = { ...Object.fromEntries(NUMBERS.map(key => [key, finite])), steers: flag, hands: flag, cruise: value => ["active", "ready", "off"].includes(value),
  autoPedals: value => ["you", "cruise", "openpilot"].includes(value) }

export const validClip = data => data?.schemaVersion === 1 && (["gone", "recording", "unreadable", "driving"].includes(data.state) ||
  data.state === "deleted" && flag(data.undo) || data.state === "ready" && flag(data.kept) && finite(data.seconds) && data.seconds > 0 && data.seconds < 60 && finite(data.mark))
export const validNumbers = data => data?.schemaVersion === 1 && data.step === STEP && Array.isArray(data.steers) && data.steers.length > 0 && data.steers.length < 600 &&
  Object.entries(COLUMNS).every(([key, valid]) => Array.isArray(data[key]) && data[key].length === data.steers.length && data[key].every(value => value === null || valid(value)))

// Asks what there is, then for the numbers: those take the comma some seconds, and the video doesn't wait for them.
export class ClipLoader {
  constructor({ mark, publish, unauthorized = () => {}, fetcher = (...args) => fetch(...args), later = (fn, ms) => setTimeout(fn, ms), cancel = id => clearTimeout(id) }) {
    Object.assign(this, { mark, publish, unauthorized, fetcher, later, cancel })
    this.request = this.timer = null
  }
  url(part = "") { return `./api/truck/clip${part}?mark=${encodeURIComponent(this.mark)}` }
  stop() {
    this.request?.abort()
    this.cancel(this.timer)
    this.request = this.timer = null
  }
  async start() {
    this.stop()
    const request = this.request = new AbortController(), current = () => this.request === request
    const clip = await this.ask(this.url(), LOOK_MS, request, validClip)
    if (!current()) return
    if (clip.unauthorized) { this.stop(); return this.unauthorized() }
    const state = clip.data?.state ?? clip.state
    this.publish({ state, clip: state === "ready" ? clip.data : null, numbers: null, missing: false, undo: clip.data?.undo === true })
    if (AGAIN_MS[state]) this.timer = this.later(() => this.start(), AGAIN_MS[state])
    if (state !== "ready") return
    const numbers = await this.ask(this.url("/numbers"), NUMBERS_MS, request, validNumbers)
    if (current()) this.publish({ state, clip: clip.data, numbers: numbers.data ?? null, missing: !numbers.data })
  }
  // Takes a clip that was put away off the comma, or brings it back. Returns what went wrong, "" if nothing did.
  async change(action) {
    const answer = await this.ask("./api/truck/clip", LOOK_MS, new AbortController(), validClip, { ...JSON_POST, body: JSON.stringify({ mark: this.mark, action }) })
    if (answer.unauthorized) { this.unauthorized(); return "Sign in again." }
    return answer.data ? "" : answer.error ?? (answer.state === "offline" ? "No connection to the comma." : "That didn't work.")
  }
  async ask(url, patience, request, valid, options = {}) {
    const timer = this.later(() => request.abort(), patience)
    try {
      const response = await this.fetcher(url, { credentials: "same-origin", cache: "no-store", signal: request.signal, ...options })
      const data = await response.json().catch(() => null)
      if (response.status === 401 || ["setup_required", "access_unavailable"].includes(data?.code)) return { unauthorized: true }
      if (response.status === 403) return { state: "remote" }
      if (response.status === 404) return { state: "gone" }
      return response.ok && valid(data) ? { data } : { state: "unreadable", error: typeof data?.error === "string" ? data.error : undefined }
    } catch {
      return { state: "offline" }
    } finally {
      this.cancel(timer)
    }
  }
}

export function rowAt(numbers, at) {
  const index = Math.max(0, Math.floor(at / STEP + 1e-6))
  return Object.fromEntries(Object.keys(COLUMNS).map(key => [key, numbers[key][index] ?? null]))
}

// The same rules as on the Dashboard: a foot on the gas counts as the driver's, also with the cruise on.
export const steering = row => row.steers === null ? null : !row.steers ? "you" : row.hands ? "both" : "openpilot"
export const pedals = row => row.youGas > 1 ? "you" : row.cruise === null ? null : row.cruise === "active" ? row.autoPedals : "you"
export const NAMES = { openpilot: "openpilot", cruise: "truck's cruise", you: "you", both: "openpilot and you" }

const whole = value => String(Math.round(value))
function pedalNote(row) {
  const own = pedals(row) === "you", gas = own ? row.youGas : row.autoGas, brake = own ? row.youBrake : row.autoBrake
  return brake > 0 ? `brake ${brake}%` : gas > (own ? 1 : 0) ? `gas ${gas}%` : gas === null && brake === null ? "" : "no gas, no brake"
}
function wheelNote({ wheelDeg, laneLeftIn, laneRightIn }) {
  const wheel = wheelDeg === null ? "" : Math.abs(wheelDeg) < 1 ? "wheel straight" : `wheel ${whole(Math.abs(wheelDeg))}° ${wheelDeg > 0 ? "left" : "right"}`
  if (laneLeftIn === null || laneRightIn === null) return wheel
  const off = Math.round((laneLeftIn - laneRightIn) / 2)
  return [wheel, Math.abs(off) < 2 ? "centered in the lane" : `${Math.abs(off)} in ${off > 0 ? "right" : "left"} of center`].filter(Boolean).join(", ")
}
function aheadNote({ aheadFt, gapS, closingMph }) {
  if (aheadFt === null) return "none seen"
  const speed = closingMph === null ? null : Math.round(Math.abs(closingMph))
  return [gapS !== null && `${gapS.toFixed(1)} s`, speed !== null && (speed < 1 ? "same speed" : closingMph > 0 ? `closing ${speed} mph` : `${speed} mph faster`)].filter(Boolean).join(", ")
}
export function tiles(row) {
  return [
    { id: "speed", name: "Speed", value: row.speedMph === null ? "—" : whole(row.speedMph), unit: "mph",
      note: row.cruise === "active" ? row.cruiseSetMph === null ? "cruise on" : `cruise set to ${row.cruiseSetMph}` : row.cruise === null ? "" : row.cruise === "ready" ? "cruise ready" : "cruise off" },
    { id: "ahead", name: "Car ahead", value: row.aheadFt === null ? "—" : whole(row.aheadFt), unit: row.aheadFt === null ? "" : "ft", note: aheadNote(row) },
    { id: "steering", name: "Steering", who: steering(row), value: NAMES[steering(row)] ?? "—", note: wheelNote(row) },
    { id: "pedals", name: "Gas and brake", who: pedals(row), value: NAMES[pedals(row)] ?? "—", note: pedalNote(row) },
  ]
}

// Out of Park for certain. Before the truck's first answer nobody knows, and the comma decides.
export const moving = truck => Boolean(truck.values?.gear) && truck.values.gear !== "P"

export const WIDTH = 340
function runs(owners, x) {
  const found = []
  owners.forEach((key, index) => { if (found.at(-1)?.key === key) found.at(-1).length++; else found.push({ key, index, length: 1 }) })
  return found.filter(run => run.key !== null).map(run => ({ key: run.key, x: x(run.index * STEP), width: Math.min(WIDTH - x(run.index * STEP), x(run.length * STEP)) }))
}
function curve(values, x, y) {
  let path = "", drawn = false
  values.forEach((value, index) => { path += value === null ? "" : `${drawn ? "L" : "M"}${x(index * STEP).toFixed(1)} ${y(value).toFixed(1)}`; drawn = value !== null })
  return path
}
// The clip as a picture: x runs from 0 to WIDTH over the video's length.
export function picture(numbers, { seconds, mark }) {
  const x = at => at / seconds * WIDTH, rows = numbers.steers.map((_, index) => rowAt(numbers, index * STEP))
  const lanes = [["steering", "Steering", steering], ["pedals", "Gas and brake", pedals]].map(([id, name, who], index) => ({ id, name, y: 16 + index * 36, runs: runs(rows.map(who), x) }))
  const charts = []
  let top = 82
  const add = (id, name, series, low, high) => {
    const height = 36, y = value => top + 8 + height - (value - low) / (high - low) * height
    charts.push({ id, name, top, zero: low < 0 ? y(0) : null, lines: series.map(([key, values]) => ({ key, path: curve(values, x, y) })) })
    top += height + 24
  }
  const speeds = [...numbers.speedMph, ...numbers.cruiseSetMph].filter(known), own = numbers.speedMph.filter(known)
  if (own.length) {
    const middle = (Math.min(...speeds) + Math.max(...speeds)) / 2, half = Math.max(5, (Math.max(...speeds) - Math.min(...speeds)) / 2)
    const [least, most] = [Math.min(...own), Math.max(...own)].map(Math.round)
    add("speed", `Speed, ${least === most ? least : `${least} to ${most}`} mph`, [["set", numbers.cruiseSetMph], ["speed", numbers.speedMph]], middle - half, middle + half)
  }
  const turned = numbers.wheelDeg.filter(known)
  if (turned.length) {
    const left = Math.round(Math.max(0, ...turned)), right = Math.round(Math.max(0, ...turned.map(value => -value))), most = Math.max(5, left, right)
    add("wheel", `Steering wheel, up to ${left}° left (up) and ${right}° right`, [["wheel", numbers.wheelDeg]], -most, most)
  }
  const ahead = numbers.aheadFt.filter(known)
  if (ahead.length) {
    const [least, most] = [Math.min(...ahead), Math.max(...ahead)]
    add("ahead", `Car ahead, ${least === most ? least : `${least} to ${most}`} ft`, [["ahead", numbers.aheadFt]], 0, Math.max(50, most))
  }
  const ticks = [-10, -5, 5].map(at => ({ x: x(mark + at), text: `${at > 0 ? "+" : "−"}${Math.abs(at)} s` })).filter(tick => tick.x > 8 && tick.x < WIDTH - 8)
  return { lanes, charts, ticks, mark: Math.min(WIDTH - 1, Math.max(1, x(mark))), bottom: top - 8, height: top + 8 }
}

// Said only when something is missing: the drive began or ended there, or that minute is deleted or still being recorded.
// Now and then the last pictures of a drive are missing too, so a video can even end before the mark.
export function shortNote({ mark }, end) {
  const place = (seconds, more) => { const whole = Math.round(Math.abs(seconds)); return whole ? `${whole} s ${seconds < 0 ? "before" : "after"}${more}` : "at your mark" }
  const late = Math.round(mark) < 11, early = Math.round(end - mark) < 7
  return [late && `The video starts ${place(-mark, " your mark")}.`, early && `${late ? "It" : "The video"} ends ${place(end - mark, late ? "" : " your mark")}.`].filter(Boolean).join(" ")
}
export const clock = (at, mark) => { const off = Math.round(at - mark); return off ? `${Math.abs(off)} s ${off < 0 ? "before" : "after"} your mark` : "At your mark" }

const nothing = () => ({ state: "loading", clip: null, numbers: null, missing: false, undo: false, at: 0, broken: false, length: null })

export const MarkClip = {
  name: "MarkClip",
  // moving: the truck is known to be out of Park. The comma asks the truck itself too, and then gives no video.
  props: { mark: { type: String, required: true }, moving: { type: Boolean, default: false }, unauthorized: { type: Function, required: true } },
  data: () => ({ ...nothing(), busy: false, note: "" }),
  created() {
    this.loader = new ClipLoader({ mark: this.mark, publish: update => Object.assign(this, update), unauthorized: this.unauthorized })
    this.lanes = [["openpilot", "openpilot"], ["both", "openpilot and you"], ["cruise", "truck's cruise"], ["you", "you"]]
    this.width = WIDTH
  },
  mounted() {
    this.visibility = () => { if (document.hidden) this.$refs.video?.pause() }
    document.addEventListener("visibilitychange", this.visibility)
    if (!this.moving) this.loader.start()
  },
  beforeUnmount() {
    document.removeEventListener("visibilitychange", this.visibility)
    this.left = true
    this.loader.stop()
    this.release()
  },
  watch: {
    moving(moving) {
      if (moving) { this.loader.stop(); this.release() }
      Object.assign(this, nothing(), { note: "" })
      if (!moving) this.loader.start()
    },
  },
  computed: {
    text() { return this.moving ? TEXTS.driving : this.state === "ready" ? "" : TEXTS[this.state] },
    url() { return this.loader.url("/video") },
    picture() { return picture(this.numbers, this.clip) },
    legend() { const seen = new Set(this.picture.lanes.flatMap(lane => lane.runs.map(run => run.key))); return this.lanes.filter(([key]) => seen.has(key)) },
    tiles() { return tiles(rowAt(this.numbers, Math.round(this.at * 4) / 4)) },
    cursor() { return Math.min(WIDTH, this.at / this.clip.seconds * WIDTH) },
    short() { return shortNote(this.clip, this.length ?? this.clip.seconds) },
    when() { return clock(this.at, this.clip.mark) },
  },
  methods: {
    // A browser keeps loading a video that was only taken off the page.
    release() { const video = this.$refs.video; if (video) { video.pause(); video.removeAttribute("src"); video.load() } },
    // The numbers belong to the picture that is really on the screen, not to the second the player is heading for. Listening for it also
    // keeps Chrome from leaving an old picture standing when somebody moves while it plays: without, that was so 7 of 32 times.
    loaded(event) {
      const video = event.target
      if (Number.isFinite(video.duration)) this.length = video.duration  // it can end before its log says so: the power went
      if (!video.requestVideoFrameCallback) return
      const next = () => video.requestVideoFrameCallback((_, picture) => { if (this.$refs.video === video) { this.show(picture.mediaTime); next() } })
      next()
    },
    moved(event) { if (!event.target.requestVideoFrameCallback) this.show(event.target.currentTime) },
    show(second) { this.at = Math.round(second * 10) / 10 },
    touch(event) {
      if (event.type === "pointermove" && event.pointerType === "mouse" && !event.buttons) return
      const box = this.$refs.picture.getBoundingClientRect(), video = this.$refs.video, end = video ? this.length ?? this.clip.seconds : this.clip.seconds
      this.show(Math.min(end - STEP, Math.max(0, (event.clientX - box.left) / box.width * this.clip.seconds)))
      if (video) { video.pause(); video.currentTime = this.at }
    },
    failed() { this.broken = true },
    async change(action) {
      if (this.busy) return
      Object.assign(this, { busy: true, note: "" })
      const wrong = await this.loader.change(action)
      if (this.left) return
      Object.assign(this, { busy: false, note: wrong })
      if (wrong || this.moving) return
      this.release()
      Object.assign(this, nothing())
      this.loader.start()
    },
  },
  template: `
    <div class="gx-clip">
      <template v-if="text"><p role="status">{{ text }}</p>
        <div v-if="undo && !moving" class="gx-clip__kept"><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="change('restore')">Undo</button><small role="status">{{ note }}</small></div></template>
      <template v-else>
        <video v-if="!broken" ref="video" :src="url" controls playsinline muted autoplay preload="auto" aria-label="Road video around your mark"
          @loadedmetadata="loaded" @timeupdate="moved" @seeked="moved" @error="failed"></video>
        <p v-else role="status">The video can't be played.</p>
        <small v-if="short">{{ short }}</small>
        <template v-if="numbers">
          <dl class="gx-clip__now"><div v-for="tile in tiles" :key="tile.id"><dt>{{ tile.name }}</dt>
            <dd><i v-if="tile.who" :class="'is-' + tile.who"></i><strong>{{ tile.value }}</strong> {{ tile.unit }}<small>{{ tile.note }}</small></dd></div></dl>
          <div class="gx-clip__picture" @pointerdown="touch" @pointermove="touch">
            <svg ref="picture" :viewBox="'0 0 ' + width + ' ' + picture.height" role="img" aria-label="Who drove, speed, steering wheel and the car ahead over the video's length">
              <defs><linearGradient id="gx-clip-both" x2="0" y2="1"><stop offset="50%" /><stop offset="50%" /></linearGradient></defs>
              <g v-for="lane in picture.lanes" :key="lane.id"><text x="0" :y="lane.y - 5">{{ lane.name }}</text>
                <rect v-for="run in lane.runs" :key="run.x" :class="'is-' + run.key" :x="run.x" :y="lane.y" :width="run.width" height="14" /></g>
              <g v-for="chart in picture.charts" :key="chart.id"><text x="0" :y="chart.top">{{ chart.name }}</text>
                <line v-if="chart.zero !== null" class="is-zero" x1="0" :x2="width" :y1="chart.zero" :y2="chart.zero" />
                <path v-for="line in chart.lines" :key="line.key" :class="'is-' + line.key" :d="line.path" /></g>
              <line class="is-marked" :x1="picture.mark" :x2="picture.mark" y1="16" :y2="picture.bottom" />
              <text class="is-marked" :x="picture.mark" :y="picture.height - 2" text-anchor="middle">mark</text>
              <text v-for="tick in picture.ticks" :key="tick.text" :x="tick.x" :y="picture.height - 2" text-anchor="middle">{{ tick.text }}</text>
              <line class="is-cursor" :x1="cursor" :x2="cursor" y1="12" :y2="picture.bottom" />
            </svg></div>
          <p class="gx-clip__key"><span v-for="item in legend" :key="item[0]"><i :class="'is-' + item[0]"></i>{{ item[1] }}</span></p>
          <small>{{ when }}. Touch the curves to move.</small>
        </template>
        <small v-else role="status">{{ missing ? "The numbers of this moment can't be read." : 'Reading the numbers…' }}</small>
        <div v-if="clip.kept" class="gx-clip__kept"><small role="status">{{ note || 'Kept on the comma.' }}</small>
          <button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="change('delete')">Delete clip</button></div>
      </template>
    </div>`,
}
