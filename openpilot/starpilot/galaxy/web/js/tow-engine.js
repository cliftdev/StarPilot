import { known, number, short } from "./truck-pages.js"

// The engine's values with tow/haul on and off, at the same steady speed, for the Towing log. Only for looking.
const MOMENT = Object.fromEntries(["boost", "turbo", "exhaust", "exhaustF", "rail", "vanes", "line", "rpm", "horsepower", "gallonsPerHour"].map(key => [key, "number?"]))
const SIDE = { seconds: "number", drives: "number", ...MOMENT }
export const TOW_ENGINE = { speeds: [{ from: "number", to: "number", on: SIDE, off: SIDE }], enough: "number" }
export const ROWS = [["Power", "hp", "horsepower", 0], ["Fuel", "gal an hour", "gallonsPerHour", 1], ["Boost", "psi", "boost", 1], ["Turbo", "rpm", "turbo", 0, 1000], ["Exhaust before the turbo", "psi", "exhaust", 1],
  ["Exhaust behind the turbo", "°F", "exhaustF", 0], ["Injection", "psi", "rail", 0], ["Turbo vanes closed", "%", "vanes", 0], ["Transmission pressure", "psi", "line", 0], ["Engine speed", "rpm", "rpm", 0]]
// Turbo and injection in whole hundreds: finer than that they aren't alike from drive to drive.
const size = (value, digits, times = 1, whole = false) => !known(value) ? null : times > 1 || whole ? Math.round(value * times / 100) * 100 : Number(value.toFixed(digits))
export function rows({ on, off }) {
  return ROWS.map(([name, unit, key, digits, times]) => {
    const [one, other] = [on, off].map(side => size(side[key], digits, times, key === "rail")), more = known(one) && known(other) ? Number((one - other).toFixed(digits)) : null
    return { name, unit, on: number(one, digits), off: number(other, digits), more: !known(more) ? "" : more === 0 ? "same" : `${more > 0 ? "+" : "−"}${number(Math.abs(more), digits)}` }
  }).filter(row => row.on !== "—" || row.off !== "—")
}
// Both sides need some time. It opens at the fastest speed that has a minute of each.
export const ready = ({ speeds, enough }) => speeds.filter(item => item.on.seconds >= enough && item.off.seconds >= enough)
export const TowEngine = {
  name: "TowEngine",
  props: { engine: { type: Object, required: true } },
  data: () => ({ picked: null }),
  computed: {
    speeds() { return ready(this.engine) },
    shown() { return this.speeds.find(item => item.from === this.picked) ?? this.speeds.findLast(item => Math.min(item.on.seconds, item.off.seconds) >= 60) ?? this.speeds.at(-1) },
    rows() { return rows(this.shown) },
    any() { return this.engine.speeds.some(item => item.off.seconds) },
  },
  // truck-pages.js loads this file before itself: nothing of it can be used before the page is drawn
  methods: { short: seconds => short(seconds), drives: count => `${number(count)} ${count === 1 ? "drive" : "drives"}` },
  template: `
    <section v-if="any" class="gx-card gx-facts__table gx-tow-engine"><h3>Engine with tow/haul on and off</h3>
      <small v-if="!shown">Too few miles with tow/haul on so far. It fills up by itself.</small>
      <template v-else><div class="gx-tabs" role="group" aria-label="Speed in mph"><button v-for="item in speeds" :key="item.from" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="item === shown" @click="picked = item.from">{{ item.from }}–{{ item.to }}</button></div>
      <table><thead><tr><th>steady at {{ shown.from }} to {{ shown.to }} mph</th><th>on</th><th>off</th><th class="is-more"></th></tr></thead>
        <tbody><tr v-for="row in rows" :key="row.name"><th>{{ row.name }}<small>{{ row.unit }}</small></th><td><strong>{{ row.on }}</strong></td><td>{{ row.off }}</td><td class="is-more">{{ row.more }}</td></tr></tbody></table>
      <small>On: {{ short(shown.on.seconds) }}{{ shown.on.seconds >= 100 ? ' min' : '' }} in {{ drives(shown.on.drives) }}. Off: {{ short(shown.off.seconds) }}{{ shown.off.seconds >= 100 && shown.off.seconds < 6000 ? ' min' : '' }} in {{ drives(shown.off.drives) }} without any tow/haul.{{ shown.on.seconds < 600 ? ' With so little of it wind and the road still move these numbers.' : '' }} Only on a road that is about level, with a warm engine and never while the filter cleans itself. The truck doesn't say whether a trailer is on.</small></template></section>`,
}
