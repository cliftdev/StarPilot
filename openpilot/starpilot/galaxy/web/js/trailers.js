import { GxState } from "./state.js"
import { TowWeight, WEIGHT, sound } from "./tow-weight.js"
import { NameField } from "./trailer-pick.js"
import { tripName } from "./trips.js"
import { days, degrees, known, money, number, page, short, valid } from "./truck-pages.js"

// One trailer, and two of them next to each other and the truck alone. Only for looking, and for renaming or removing one.
// Fuel is only compared at the same steady speeds, always with the range it most likely is in, and not at all with a few miles.
const USUAL = { coolantMaxF: "number?", oilMaxF: "number?", transmissionMaxF: "number?", horsepowerMax: "number?" }
const SIDE = { count: "number", miles: "number", mpg: "number?", gallons: "number?", cost: "number?", cents: "number?", usual: USUAL, averageMph: "number?", brakingPer10: "number?" }
const TRAILERS = {
  needed: { miles: "number", others: "number", both: "number" }, alone: SIDE,
  trailers: [{ ...SIDE, id: "number", name: "text", seconds: "number?", brakingSeconds: "number?", coolantMaxF: "number?", oilMaxF: "number?", transmissionMaxF: "number?", boostMaxPsi: "number?",
    horsepowerMax: "number?", torqueMaxLbFt: "number?", first: "day?", last: "day?", steadyMiles: "number", otherMiles: "number", more: "number?", low: "number?", high: "number?",
    speeds: [{ from: "number", to: "number", miles: "number", mpg: "number?", alone: "number?" }], weight: WEIGHT }],
  drives: [{ id: "text", trailer: "number", day: "day", time: "time?", miles: "number", mpg: "number?", cost: "number?" }],
}
export const validTrailers = valid("trailers", TRAILERS, data => data.trailers.trailers.every(item => [item.more, item.low, item.high].every(known) || [item.more, item.low, item.high].every(value => value === null)) && data.trailers.trailers.every(item => sound(item.weight)))

const signed = value => value > 0 ? `+${value}` : String(value).replace("-", "−")
const range = item => `${signed(item.low)} to ${signed(item.high)}%`
export const moreTitle = item => !known(item.more) ? "Fuel against the truck alone: too early" : item.low <= 0 && item.high >= 0 ? "About as much fuel as the truck alone" :
  `About ${Math.abs(item.more)}% ${item.more > 0 ? "more" : "less"} fuel than the truck alone`
export const missing = (item, needed) => item.steadyMiles < needed.miles ? `A first number needs ${needed.miles} miles at a steady speed. So far there are ${number(item.steadyMiles, 1)}.` :
  `One way can be all uphill. So a first number needs ${needed.others} steady miles besides the longest drive. So far there are ${number(item.otherMiles, 1)}.`
// Two trailers are only called different when their ranges don't touch, with enough miles each.
export function verdict(a, b, needed) {
  const few = [a, b].filter(item => item.steadyMiles < needed.both || !known(item.more))
  if (few.length) return ["Which one takes more fuel? Too early to say", `Each one needs ${needed.both} miles at a steady speed. ${few.map(item => `${item.name} has ${number(item.steadyMiles)}`).join(", ")}.`]
  if (a.low <= b.high && b.low <= a.high) return ["No clear difference in fuel", "What each one takes against the truck alone overlaps too much to tell them apart."]
  const [more, less] = a.more > b.more ? [a, b] : [b, a]
  const times = (100 + more.more) / (100 + less.more), off = Math.hypot(...[more, less].map(item => (item.high - item.low) / 2 / (100 + item.more)))
  const [about, low, high] = [times, Math.max(1, times * (1 - off)), times * (1 + off)].map(value => Math.round((value - 1) * 100))
  return [`${more.name} takes more fuel than ${less.name}`, `About ${about}% more at the same steady speeds, most likely ${low} to ${high}%.`]
}

export const TrailerView = {
  name: "TrailerView",
  components: { GxState, NameField, TowWeight },
  props: { data: { type: Object, required: true }, trailer: { type: String, required: true }, direct: { type: Boolean, default: false }, note: { type: String, default: "" } },
  emits: ["drive", "trailer", "go"],
  data: () => ({ renaming: false, removed: false }),
  computed: {
    page() { return this.data.trailers },
    one() { return this.page.trailers.find(item => String(item.id) === this.trailer) ?? null },
    drives() { return this.page.drives.filter(drive => String(drive.trailer) === this.trailer) },
    speeds() { const both = this.one.speeds.filter(item => known(item.alone) && item.miles > 0); return both.some(item => known(item.mpg)) ? both : [] },
    fastest() { return Math.max(1, ...this.speeds.flatMap(item => [item.alone ?? 0, item.mpg ?? 0])) },
    // The bar goes from the lowest to the highest ten that hold the whole range and zero.
    scale() { return { low: Math.min(0, Math.floor(this.one.low / 20) * 20), high: Math.max(20, Math.ceil(this.one.high / 20) * 20) } },
    ticks() { const { low, high } = this.scale, step = (high - low) > 120 ? 40 : 20, out = []; for (let at = low; at <= high; at += step) out.push(at); return out },
    warm() { return [["Coolant", "coolantMaxF"], ["Engine oil", "oilMaxF"], ["Transmission", "transmissionMaxF"]] },
  },
  methods: { known, number, money, short, degrees, signed, range, moreTitle, missing, tripName, at(value) { return (value - this.scale.low) / (this.scale.high - this.scale.low) * 100 + "%" },
    rename(name) { this.renaming = false; this.$emit("trailer", { action: "rename", trailer: this.one.id, name }) },
    remove() { this.removed = true; this.$emit("trailer", { action: "remove", trailer: this.one.id }) },
    restore() { this.$emit("trailer", { action: "restore", trailer: Number(this.trailer) }) } },
  template: `<div class="gx-facts gx-trips gx-trailers">
    <section v-if="!one" class="gx-card"><h3>{{ removed ? 'Removed' : 'This trailer was removed' }}</h3><small>Its drives are in the towing log as before, only without a trailer.</small>
      <div class="gx-trailers__buttons"><button v-if="removed" type="button" class="gx-btn" @click="restore">Undo</button><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('go', '/truck/towing')">Towing log</button></div><small v-if="note" role="status">{{ note }}</small></section>
    <template v-else>
      <GxState v-if="!one.count" title="No drives yet">Tap its name under "Behind the truck now", or on a past day in the towing log.</GxState>
      <section v-else class="gx-card"><p class="gx-facts__hero"><strong>{{ number(one.miles) }}</strong> {{ one.miles === 1 ? 'mile' : 'miles' }}</p>
        <div class="gx-facts__stats"><p><strong>{{ number(one.mpg, 1) }}</strong><small>mpg<br>{{ number(page.alone.mpg, 1) }} alone</small></p><p><strong>{{ known(one.cost) ? money(one.cost) : number(one.gallons, 1) }}</strong><small>{{ known(one.cost) ? number(one.cents) + ' ¢ a mile' : 'gallons' }}<template v-if="known(one.cost)"><br>{{ number(one.gallons, 1) }} gal</template></small></p><p><strong>{{ number(one.horsepowerMax) }}</strong><small>hp most<br>{{ number(one.torqueMaxLbFt) }} lb-ft</small></p><p><strong>{{ short(one.brakingSeconds) }}</strong><small>exhaust<br>brake</small></p></div></section>
      <section v-if="one.weight" class="gx-card"><TowWeight :weight="one.weight" /></section>
      <section v-if="one.count" class="gx-card"><h3>{{ moreTitle(one) }}</h3>
        <template v-if="known(one.more)"><div class="gx-trailers__range" role="img" :aria-label="'Most likely ' + range(one)"><div><i :style="{ left: at(one.low), right: 'calc(100% - ' + at(one.high) + ')' }"></i><b :style="{ left: at(one.more) }"></b></div><p><span v-for="tick in ticks" :key="tick" :style="{ left: at(tick) }">{{ signed(tick) }}%</span></p></div>
          <small>At the same steady speeds. With {{ number(one.steadyMiles) }} such miles most likely {{ range(one) }}. More drives make it more exact. Hills, wind and load aren't known.</small></template>
        <small v-else>{{ missing(one, page.needed) }}</small>
        <template v-if="speeds.length"><h4>MPG by speed</h4><p class="gx-facts__key"><span><i class="is-off"></i>truck alone</span><span><i class="is-on"></i>{{ one.name }}</span></p>
          <div class="gx-facts__speed"><div v-for="item in speeds" :key="item.from"><span>{{ item.from }}–{{ item.to }}</span><div><p><i class="is-off" :style="{ width: item.alone / fastest * 82 + '%' }"></i><b>{{ number(item.alone, 1) }}</b></p><p><i v-if="known(item.mpg)" class="is-on" :style="{ width: item.mpg / fastest * 82 + '%' }"></i><b v-if="known(item.mpg)">{{ number(item.mpg, 1) }}</b><small v-else>too few miles</small></p></div></div></div>
          <small>Drives in which the exhaust filter cleaned itself aren't compared: that takes about a fifth more fuel.</small></template></section>
      <section v-if="one.count" class="gx-card gx-facts__table"><h3>Highest temperatures, °F</h3><table><thead><tr><th></th><th>usual<br>drive</th><th>highest<br>so far</th><th>truck alone,<br>usual drive</th></tr></thead><tbody>
        <tr v-for="item in warm" :key="item[1]"><th>{{ item[0] }}</th><td><strong>{{ degrees(one.usual[item[1]]) }}</strong></td><td>{{ degrees(one[item[1]]) }}</td><td class="is-quiet">{{ degrees(page.alone.usual[item[1]]) }}</td></tr></tbody></table></section>
      <section v-if="drives.length" class="gx-card gx-facts__drives"><h3>{{ one.count > drives.length ? 'The newest ' + drives.length + ' of ' + one.count + ' drives' : 'Drives' }}</h3><button v-for="drive in drives" :key="drive.id" type="button" @click="$emit('drive', drive.id)"><span><strong>{{ tripName(drive).day }}</strong><small>{{ tripName(drive).time }}</small></span><span>{{ number(drive.miles, 1) }} mi<small>{{ known(drive.cost) ? money(drive.cost) : '' }}</small></span><strong>{{ number(drive.mpg, 1) }}<em>mpg</em></strong></button></section>
      <section v-if="!direct" class="gx-card"><small>Trailers can only be changed with a direct connection to the comma, like on the same Wi-Fi.</small></section>
      <section v-else class="gx-card"><NameField v-if="renaming" :start="one.name" label="Name of the trailer" @save="rename" @cancel="renaming = false" />
        <div v-else class="gx-trailers__buttons"><button type="button" class="gx-btn gx-btn--tonal" @click="renaming = true">Rename</button><button type="button" class="gx-btn gx-btn--tonal" @click="remove">Remove</button></div>
        <small role="status">{{ note || 'Removing changes no numbers: its drives stay in the towing log.' }}</small></section>
    </template></div>`,
}

export const SideBySideView = {
  name: "SideBySideView",
  components: { GxState },
  props: { data: { type: Object, required: true } },
  emits: ["go"],
  data: () => ({ picked: [] }),
  computed: {
    page() { return this.data.trailers },
    used() { return this.page.trailers.filter(item => item.count) },
    // Without a choice the two that were driven most. A tap on a third one takes the place of the one chosen first.
    pair() {
      const picked = this.picked.map(id => this.used.find(item => item.id === id)).filter(Boolean)
      const rest = this.used.filter(item => !picked.includes(item)).sort((a, b) => b.miles - a.miles)
      const pair = [...rest.slice(0, Math.max(0, 2 - picked.length)), ...picked].slice(-2)
      return this.used.filter(item => pair.includes(item))
    },
    said() { return verdict(...this.pair, this.page.needed) },
    rows() {
      const all = [...this.pair, this.page.alone], row = (label, unit, pick, small = () => "") => ({ label, unit, values: all.map(pick), small: all.map(small) }), alone = this.page.alone
      return [
        row("Miles", "", item => number(item.miles)), row("Drives", "", item => number(item.count)), row("MPG", "", item => number(item.mpg, 1)),
        row("Fuel at the same speeds", "", item => item === alone ? "0%" : known(item.more) ? `${signed(item.more)}%` : "—", item => item === alone ? "" : known(item.more) ? `${signed(item.low)} to ${signed(item.high)}` : "too few"),
        row("Cost", "¢ a mile", item => number(item.cents)), row("Average speed", "mph", item => number(item.averageMph)),
        row("Coolant, highest", "°F, usual drive", item => degrees(item.usual.coolantMaxF)), row("Engine oil, highest", "°F, usual drive", item => degrees(item.usual.oilMaxF)),
        row("Transmission, highest", "°F, usual drive", item => degrees(item.usual.transmissionMaxF)), row("Most power", "hp, usual drive", item => number(item.usual.horsepowerMax)),
        row("Exhaust brake", "s in 10 miles", item => number(item.brakingPer10)),
      ]
    },
  },
  methods: { choose(item) { this.picked = [...(this.picked.length ? this.picked : this.pair.map(one => one.id)).filter(id => id !== item.id).slice(-1), item.id] } },
  template: `<div class="gx-facts gx-trips gx-trailers"><GxState v-if="used.length < 2" title="Not yet">Two trailers with drives are needed.</GxState>
    <template v-else><section v-if="used.length > 2" class="gx-card"><div class="gx-tabs" role="group" aria-label="Which two"><button v-for="item in used" :key="item.id" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="pair.includes(item)" @click="choose(item)">{{ item.name }}</button></div></section>
      <section class="gx-card"><h3>{{ said[0] }}</h3><small>{{ said[1] }}</small></section>
      <section class="gx-card gx-facts__table gx-trailers__both"><table><thead><tr><th></th><th v-for="item in pair" :key="item.id">{{ item.name }}</th><th>truck<br>alone</th></tr></thead><tbody><tr v-for="row in rows" :key="row.label"><th>{{ row.label }}<small v-if="row.unit">{{ row.unit }}</small></th><td v-for="(value, index) in row.values" :key="index" :class="{ 'is-quiet': index === 2 }"><strong>{{ value }}</strong><small v-if="row.small[index]">{{ row.small[index] }}</small></td></tr></tbody></table>
        <small>Usual drive: the middle one of all drives of a mile or more.</small></section></template></div>`,
}

const counted = one => !one.count ? "" : `${one.count} ${one.count === 1 ? "drive" : "drives"}, ${days(one.first, one.last)}`
export const TrailerPage = page({ name: "trailers", title: "Trailer", view: TrailerView, check: validTrailers, props: { trailer: { type: String, required: true }, direct: { type: Boolean, default: false } },
  bind: page => ({ trailer: page.trailer, direct: page.direct, note: page.saved }),
  heading: (body, { trailer }) => { const one = body.trailers.find(item => String(item.id) === trailer); return one ? [one.name, counted(one)] : ["Trailer", ""] } })
export const SideBySidePage = page({ name: "trailers", title: "Side by side", view: SideBySideView, check: validTrailers, heading: () => ["Side by side", "and the truck alone"] })
