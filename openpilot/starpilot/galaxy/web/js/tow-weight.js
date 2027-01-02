// What a trailer weighs, worked out from the engine's push. Only for looking: it always says how far off it can be, and it knows nothing of what may be towed.
export const WEIGHT = { maybe: { seconds: "number", needed: "number", miles: "number", drives: "number", together: "number?", alone: "number?", trailer: "number?", within: "number?", light: "number?", low: "number?", high: "number?" } }
const known = value => value !== null && value !== undefined, number = value => Math.round(value).toLocaleString("en-US")
// A weight never comes without how far off it can be, and only with what it was taken from.
export const sound = weight => weight === null || (known(weight.trailer) || known(weight.light)) === known(weight.within) && !(known(weight.trailer) && known(weight.light)) &&
  (!known(weight.within) || known(weight.together) && known(weight.alone)) && known(weight.low) === known(weight.high)

const tenths = seconds => (Math.floor(seconds / 6) / 10).toFixed(1)
export const tooLittle = ({ seconds, needed, miles }) => seconds < needed ?
  `A first number needs about ${miles} miles with tow/haul on. So far ${tenths(seconds)} of ${number(needed / 60)} minutes could be used.` :
  "A first number also needs some longer drives of the truck alone."

export const TowWeight = {
  name: "TowWeight",
  props: { weight: { type: Object, required: true }, title: { type: String, default: "" } },
  methods: { known, number, tooLittle },
  template: `
    <div class="gx-trailers__weight"><h3>{{ title || (known(weight.trailer) ? 'Weighs about' : 'Weight') }}</h3>
      <small v-if="!known(weight.within)">Too early to say. {{ tooLittle(weight) }}</small>
      <template v-else><p class="gx-facts__hero"><template v-if="known(weight.trailer)"><strong>{{ number(weight.trailer) }}</strong> lb, <span>give or take {{ number(weight.within) }}</span></template><template v-else>Less than <strong>{{ number(weight.light) }}</strong> lb, or none</template></p>
        <div class="gx-facts__stats"><p><strong>{{ number(weight.together) }}</strong><small>lb together</small></p><p><strong>{{ number(weight.alone) }}</strong><small>lb truck alone,<br>usual drive</small></p><p><strong>{{ number(weight.seconds / 60) }}</strong><small>minutes that<br>could be used</small></p></div>
        <small v-if="known(weight.low)">Its drives were from {{ number(weight.low) }} to {{ number(weight.high) }} lb, more apart than chance: another load.</small>
        <small>From how hard the engine pushes and how the truck answers, never checked on a scale. What is loaded into the truck counts too.</small></template></div>`,
}
