import { shortDay } from "./trips.js"

// What a trailer weighs, worked out from the engine's push. Only for looking: it always says how far off it can be, and it knows nothing of what may be towed.
// One load explains all drives: trailer, or light, the most it can be when the scatter hides it. Else low to high, and last: the last tow by itself.
const OWN = { trailer: "number?", within: "number?", light: "number?" }
export const WEIGHT = { maybe: { ...OWN, seconds: "number", needed: "number", miles: "number", drives: "number", together: "number?", alone: "number?", low: "number?", high: "number?",
  last: { maybe: { ...OWN, day: "day", tow: "flag" } } } }
const known = value => value !== null && value !== undefined, number = value => Math.round(value).toLocaleString("en-US")
const said = own => [own.trailer, own.light, own.low].filter(known).length
// A weight never comes without how far off it can be, and only with what it was taken from. A range has no single number beside it.
export const sound = weight => weight === null || said(weight) === (known(weight.within) ? 1 : 0) && known(weight.low) === known(weight.high) && (!known(weight.low) || weight.low >= 0 && weight.low <= weight.high) &&
  known(weight.together) === (known(weight.trailer) || known(weight.light)) && (!known(weight.within) || known(weight.alone)) && known(weight.last) === known(weight.low) &&
  (!known(weight.last) || said(weight.last) === (known(weight.last.within) ? 1 : 0))

const tenths = seconds => (Math.floor(seconds / 6) / 10).toFixed(1)
export const tooLittle = ({ seconds, needed, miles }) => seconds < needed ?
  `A first number needs about ${miles} miles with tow/haul on. So far ${tenths(seconds)} of ${number(needed / 60)} minutes could be used.` :
  "A first number also needs some longer drives of the truck alone."
export const lastSaid = last => !known(last.within) ? "too short to say" : known(last.trailer) ? `about ${number(last.trailer)} lb, give or take ${number(last.within)}` : `less than ${number(last.light)} lb, or none`

export const TowWeight = {
  name: "TowWeight",
  // whose: the day and the trailer, when it isn't the trailer's own page
  props: { weight: { type: Object, required: true }, title: { type: String, default: "" }, whose: { type: String, default: "" } },
  methods: { known, number, tooLittle, lastSaid, onDay: day => shortDay({ day }) },
  template: `
    <div class="gx-trailers__weight"><h3>{{ title || (known(weight.trailer) ? 'Weighs about' : 'Weight') }}</h3><p v-if="whose" class="gx-trailers__whose">{{ whose }}</p>
      <small v-if="!known(weight.within)">Too early to say. {{ tooLittle(weight) }}</small>
      <template v-else-if="known(weight.low)"><p class="gx-facts__hero is-range"><strong>{{ weight.low ? number(weight.low) : 'None' }}</strong> to <strong>{{ number(weight.high) }}</strong> lb, <span>by load</span></p>
        <p class="gx-facts__line"><strong>{{ weight.last.tow ? 'Last tow' : 'Last drive' }}, {{ onDay(weight.last.day) }}:</strong> {{ lastSaid(weight.last) }}</p>
        <div class="gx-facts__stats"><p><strong>{{ number(weight.drives) }}</strong><small>drives</small></p><p><strong>{{ number(weight.alone) }}</strong><small>lb truck alone,<br>usual drive</small></p><p><strong>{{ number(weight.seconds / 60) }}</strong><small>minutes that<br>could be used</small></p></div>
        <small>The drives are farther apart than chance, so most likely the load changed. Each can be off by up to {{ number(weight.within) }} lb.</small></template>
      <template v-else><p class="gx-facts__hero"><template v-if="known(weight.trailer)"><strong>{{ number(weight.trailer) }}</strong> lb, <span>give or take {{ number(weight.within) }}</span></template><template v-else>Less than <strong>{{ number(weight.light) }}</strong> lb, <span>or none</span></template></p>
        <div class="gx-facts__stats"><p><strong>{{ number(weight.together) }}</strong><small>lb together</small></p><p><strong>{{ number(weight.alone) }}</strong><small>lb truck alone,<br>usual drive</small></p><p><strong>{{ number(weight.seconds / 60) }}</strong><small>minutes that<br>could be used</small></p></div>
        <small v-if="weight.drives > 1">{{ number(weight.drives) }} drives together: the average, if the load changed in between.</small></template>
      <small v-if="known(weight.within)">From how hard the engine pushes and how the truck answers, never checked on a scale. What is loaded into the truck counts too.</small></div>`,
}
