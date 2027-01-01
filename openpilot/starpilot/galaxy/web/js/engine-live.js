// The Dashboard's page Engine: what the gauge in the OBD port asks the engine, live. Seven numbers, each with its place between the least and the most this truck has shown.
// The gray band is what was usual at the same power (engine_live.py). Nothing changes color, whatever a number does: this is only for looking.
const known = value => value !== null && value !== undefined
// to: the most in 93 recorded drives. Only the transmission goes over it, to 248 psi for a moment in reverse; then the mark stays at the end. The exhaust was 519 °F at the most:
// some room is left above that.
// wide: takes two places where there are several beside each other, so that seven leave no hole.
export const TILES = [
  { id: "boost", name: "Boost", unit: "psi", from: 0, to: 33 },
  { id: "turbo", name: "Turbo speed", unit: "k rpm", from: 0, to: 120 },
  { id: "exhaust", name: "Exhaust pressure", unit: "psi", from: 0, to: 60 },
  { id: "exhaustF", name: "Exhaust temp", unit: "°F", note: "behind the turbo", from: 50, to: 600 }, // not the one before it: that isn't on the truck's network
  { id: "rail", name: "Fuel rail", unit: "k psi", from: 5_000, to: 30_000, times: .001, digits: 1, wide: true },
  { id: "line", name: "Trans pressure", unit: "psi", from: 50, to: 175 },
  { id: "transmissionF", name: "Trans temp", unit: "°F", from: 50, to: 200 },
]
const number = value => value === null || Number.isFinite(value)
export const validEngineLive = value => value === null || Boolean(value) && [true, false, null].includes(value.heard) && number(value.power) && Boolean(value.values) && number(value.values.asked) && Boolean(value.usual) &&
  TILES.every(({ id }) => number(value.values[id]) && (value.usual[id] === null || Array.isArray(value.usual[id]) && value.usual[id].length === 2 && value.usual[id].every(Number.isFinite) && value.usual[id][0] <= value.usual[id][1]))

export function tiles(engine) {
  return TILES.map(({ id, name, unit, note = "", from, to, times = 1, digits = 0, wide = false }) => {
    const value = engine?.values[id] ?? null, usual = known(value) ? engine.usual[id] : null
    const place = item => Math.min(100, Math.max(0, (item - from) / (to - from) * 100)), text = item => (item * times).toFixed(digits)
    return { id, name, unit, wide, text: known(value) ? text(value) : "—", at: known(value) ? place(value) : null, band: usual && { from: place(usual[0]), to: place(usual[1]) },
      more: id === "rail" && known(value) && known(engine.values.asked) ? `asked ${text(engine.values.asked)}` : note }
  })
}

export const EngineLive = {
  name: "EngineLive",
  // note: why the numbers aren't live
  props: { engine: { type: Object, default: null }, note: { type: String, default: "" } },
  emits: ["seen"], // only then the comma listens for the gauge
  computed: {
    tiles() { return tiles(this.engine) },
    silent() { return !this.note && this.engine?.heard === false },
    line() {
      if (this.note) return this.note
      if (!this.engine?.heard) return "Listening for the gauge"
      return known(this.engine.power) ? `Gray: usual at ${this.engine.power} hp` : "Gray: usual"
    },
  },
  mounted() { this.$emit("seen", true) },
  beforeUnmount() { this.$emit("seen", false) },
  template: `
    <section v-if="silent" class="dash-panel le-none"><strong>No values from the gauge</strong><p>They only come while it is plugged into the OBD port.</p></section>
    <template v-else>
      <div class="le-tiles">
        <section v-for="item in tiles" :key="item.id" class="dash-panel le-tile" :class="{ 'is-wide': item.wide }">
          <p class="le-name"><strong>{{ item.name }}</strong><span>{{ item.unit }}</span> <span v-if="item.more">{{ item.more }}</span></p>
          <p class="le-number">{{ item.text }}</p>
          <div class="le-bar" aria-hidden="true"><b v-if="item.band" :style="{ left: item.band.from + '%', width: item.band.to - item.band.from + '%' }"></b><i v-if="item.at !== null" :style="{ left: item.at + '%' }"></i></div>
        </section>
      </div>
      <p class="le-line">{{ line }}</p>
    </template>`,
}
