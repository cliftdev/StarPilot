import { displayLocale } from "./localization.js"
import { known, number, page, valid } from "./truck-pages.js"
import { scale } from "./trips.js"

// Trends: what can wear, over months and years, every line on the same stretch of time with the work from the Service log in it. Only for looking.
// A change is only a line of text: no color, no other order, no sound. How much would show at all stands beside everything that hasn't changed.
const maybe = shape => ({ maybe: shape })
const SPAN = { from: "day", until: "day", drives: "number" }
const LINE = { id: "text", drives: "number", step: "text", state: "text", newest: "day?", perDegree: "number?", usual: maybe(["number"]), anew: maybe({ day: "day", name: "text", miles: "number?" }), known: "day?",
  compared: maybe({ before: "number", now: "number", change: "number", takes: "number?", shows: "number?", verdict: "text", weather: "flag", warmer: "number", first: SPAN, last: SPAN }) }
const DAY_TEXT = /^\d{4}-\d\d-\d\d$/, finite = Number.isFinite
const dot = item => Array.isArray(item) && item.length === 4 && DAY_TEXT.test(item[0]) && (item[1] === null || finite(item[1])) && finite(item[2]) && finite(item[3])
const pair = item => item === null || Array.isArray(item) && item.length === 3 && finite(item[0]) && finite(item[1]) && typeof item[2] === "boolean"
export const validTrends = valid("trends", {
  from: "day", until: "day", drives: "number", step: "text", miles: maybe(["number"]), work: [{ day: "day", name: "text", miles: "number?" }], lines: [LINE],
  racing: maybe({ times: "number", shifts: "number", newest: "day?" }), rotated: "day?", limits: { outside: "number", oil: "number", stand: "number", around: "number" },
}, ({ trends }) => trends.lines.every(line => NAMES[line.id] && Array.isArray(line.dots) && line.dots.length <= 1000 && line.dots.every(dot) && (line.dots.length === 0) === (line.usual === null) && (line.state === "compared") === (line.compared !== null) &&
  Array.isArray(line.around) && line.around.length === trends.work.length && line.around.every(pair)))

// ---- Words. of: shown in percent of what it was at first. up: only told when it is more. more and less: which way it went.
// entry: what starts the line anew in the Service log, as in trends.py.
export const NAMES = {
  oil: { name: "Oil pressure", entry: "Oil pressure", unit: "%", of: true, digits: 1, more: "higher", less: "lower",
    what: ({ oil }, than) => `At 1,600 to 1,800 rpm, as if the oil always had ${oil} °F and you always drove as fast. The truck's number has no unit that is proven, so this is in percent of ${than}. Worn bearings or a tired pump would make it less.` },
  coolant: { name: "Coolant", entry: "Thermostat", unit: "°F", digits: 1, more: "warmer", less: "cooler", what: ({ outside }) => `Usual while driving without tow/haul, as if it always were ${outside} °F outside. A radiator that clogs, a weak water pump or a thermostat that sticks would show.` },
  warmup: { name: "Fuel to warm up", entry: "Fuel to warm up", unit: "gal", digits: 3, more: "more", less: "less", what: () => "Until the engine has 160 °F, as if every start had been as cold. A thermostat that stays open would make it more. Driving faster while it is cold does too, a little." },
  economy: { name: "Mpg at speed", entry: "Mpg at speed", unit: "mpg", digits: 1, more: "more", less: "less", what: () => "Steady at 65 to 85 mph, as if the road were level, without tow/haul and while the filter isn't cleaned. Wind is what scatters most here. Tires, brakes that drag and injectors would show." },
  turbo: { name: "Turbo speed", entry: "Turbo speed", unit: "rpm", times: 1000, digits: 0, more: "faster", less: "slower", what: () => "For 20 psi of boost, as if the air always had 77 °F. A worn or dirty wheel, or air that leaks out behind it, would make it faster." },
  cooler: { name: "Charge cooler", entry: "Charge cooler", unit: "%", digits: 1, more: "better", less: "worse", what: () => "How much of the turbo's heat it takes out. Dirt between its fins would make it less." },
  rail: { name: "Injection", entry: "Injection", unit: "psi under", digits: 0, more: "further under", less: "closer", what: () => "How far the fuel rail stays under what the engine asks for when it pulls hard. A fuel filter that clogs or a tired pump would make it more." },
  filter: { name: "Exhaust filter, empty", entry: "Exhaust filter", unit: "psi", digits: 2, more: "higher", less: "lower", what: () => "What it takes to push 20 lb of air a minute through it right after a cleaning. Ash stays in it for good and would make it more." },
  cleanings: { name: "Between cleanings", entry: "Exhaust filter", unit: "mi", digits: 0, more: "further", less: "shorter", what: () => "How far the truck drives from one cleaning of the exhaust filter to the next. More soot or less room in the filter would make it shorter." },
  line: { name: "Transmission pressure", entry: "Transmission", unit: "psi", digits: 0, more: "higher", less: "lower", what: () => "The oil pressure that holds its clutches while the engine pulls with 400 lb-ft or more." },
  converter: { name: "Converter slip", entry: "Converter", unit: "rpm", digits: 1, more: "more", less: "less", what: () => "How much faster the engine turns than the transmission, locked and pulling. A worn clutch in it would slip more." },
  shifting: { name: "Shift time", entry: "Transmission", unit: "s", digits: 2, more: "longer", less: "shorter", what: () => "From the moment the transmission decides until the next gear begins to take over. Only shifting up and warm, each shift against the usual one of its kind and pull. Worn clutches or a leak inside would make it longer. It adjusts itself, so it can hide the first wear." },
  battery: { name: "Battery before charging", entry: "Battery", unit: "V", digits: 1, more: "higher", less: "lower", what: ({ stand }) => `The lowest value in the first seconds, with the heater for the air on, as if the truck always had stood for ${stand} hours. An old battery would fall lower.` },
  wheels: { name: "Wheel shake", entry: "Tires balanced", unit: "%", of: true, up: true, digits: 0, more: "more", less: "less",
    what: (_, than) => `How much the truck shakes once for each turn of its wheels at 64 to 80 mph, as if you always drove 76, in percent of ${than}. It wanders by 10 to 20% for weeks with nothing done to the truck. One wheel that shakes twice as much makes it about a third more, and less than that doesn't show. It can't say which wheel it is. Death wobble can't be seen here.` },
  shaft: { name: "Driveshaft shake", entry: "Driveshaft", unit: "%", of: true, up: true, digits: 0, more: "more", less: "less",
    what: (_, than) => `The same for each turn of the driveshaft, in percent of ${than}. It wanders by 10 to 20% for weeks with nothing done to the truck. A shaft that is out of balance or bent would make it more. A worn U-joint can shake twice a turn. That can't be seen here, so this line says nothing about the joints.` },
}
const DAY = 86400000, at = day => Date.parse(day + "T00:00:00Z") / DAY
const named = (day, form) => new Intl.DateTimeFormat(displayLocale(), { ...form, timeZone: "UTC" }).format(new Date(at(day) * DAY))
// Within a year a day is enough, over years the month with its year.
export const when = (day, years) => named(day, years ? { month: "short", year: "numeric" } : { month: "short", day: "numeric" })
export const long = trends => at(trends.until) - at(trends.from) > 300
const base = line => line.compared?.before ?? (line.usual ? (line.usual[0] + line.usual[1]) / 2 : null)
// A value as it is written, and a difference of two.
export const shown = (line, value) => { const { of, times = 1, digits } = NAMES[line.id]; return !known(value) ? "—" : of ? number(value / base(line) * 100, digits) : times > 1 ? number(Math.round(value * times / 100) * 100) : number(value, digits) }
// up: never written as less than it is, for a promise.
export const apart = (line, value, up = false) => {
  const { of, times = 1, digits, unit } = NAMES[line.id], short = unit.replace(" under", "")
  if (!known(value)) return "—"
  const one = times > 1 ? 100 : 10 ** -digits, size = Math.abs(of ? value / base(line) * 100 : value) * times / one
  return `${number(Math.max(1, up ? Math.ceil(size - 1e-6) : Math.round(size)) * one, times > 1 ? 0 : digits)}${short === "%" ? "%" : " " + short}`
}
const stretch = ({ from, until }, years) => when(from, years) === when(until, years) ? when(from, years) : `${when(from, years)} to ${when(until, years)}`
const WEEKS = trends => Math.max(1, Math.round((at(trends.until) - at(trends.from)) / 7))
const inYears = weeks => { const years = Math.round(weeks / 5.218) / 10; return `${number(years, Number.isInteger(years) ? 0 : 1)} years` }
export const age = trends => WEEKS(trends) < 14 ? `${WEEKS(trends)} weeks` : WEEKS(trends) < 104 ? `${Math.round(WEEKS(trends) / 4.348)} months` : inYears(WEEKS(trends))
const first = trends => { const days = at(trends.until) - at(trends.from); return days < 200 ? "in the first weeks" : days < 1080 ? "in the first months" : "in the first year" }
// What a line is, with what its percents are of.
export const what = (line, trends) => NAMES[line.id].what(trends.limits, !line.compared ? "the middle so far" : line.anew ? `what it was right after ${when(line.anew.day, long(trends))}` : "the first months")
// What stands under the name.
export function told(line, trends) {
  const { compared, drives, id, state, anew } = line, { more, less, up } = NAMES[id], years = long(trends)
  const count = `${number(drives)} ${id === "cleanings" ? drives === 1 ? "time" : "times" : drives === 1 ? "drive" : "drives"}`
  if (state === "silent") return `no value since ${when(line.newest, years)}`
  if (anew && !compared) return `begun anew ${when(anew.day, years)}, ${count}`
  if (!drives) return "nothing yet"
  if (known(line.known)) return `compared from ${when(line.known, years)} on`
  if (!compared) return state === "few" ? "too few lately to compare" : `not enough yet, ${count}`
  if (compared.verdict !== "same") return `${apart(line, compared.change)} ${compared.verdict === "more" ? more : less} than ${anew ? `right after ${when(anew.day, years)}` : first(trends)}`
  return known(compared.shows) ? `${up ? "no rise" : "no change"}, ${apart(line, compared.shows, true)} would show` : "the weather hides any change so far"
}
export function title(trends) {
  const judged = trends.lines.filter(line => line.compared), changed = judged.filter(line => line.compared.verdict !== "same")
  if (!judged.length) return trends.lines.some(line => line.state === "silent") ? "Nothing to compare" : "Too early to compare"
  return changed.length ? `Changed: ${changed.map(line => NAMES[line.id].name.toLowerCase()).join(", ")}` : "No change that shows"
}
// How to read it: with little time only large changes can show, and only what lasts.
export const honest = trends => WEEKS(trends) < 52 ? `${age(trends)} are little: only larger changes would show, once they have lasted a while. The weather can hide some for months. It gets finer by itself.`
  : `The last three months against ${WEEKS(trends) < 154 ? "the first ones" : "the first year"}, with the weather taken out. What lasts that long would show.`
// Everything about one line, in sentences.
export function about(line, trends) {
  const { compared, state, anew } = line, years = long(trends), { unit, entry, up } = NAMES[line.id], more = up ? " more" : ""
  // What it counts from, and what moves it without beginning it anew
  const from = [anew ? `It counts from ${when(anew.day, years)} on: “${anew.name}” in the Service log.` : `An entry “${entry}” in the Service log would start this line anew.`]
  if (line.id === "wheels") from.push(known(trends.rotated) ? `Tires last rotated ${when(trends.rotated, at(trends.until) - at(trends.rotated) > 300)}: that puts other wheels near the comma and can move this line.` : "No tire rotation is in the Service log. One can move this line.")
  if (state === "silent") return ["No drive since then has this value, so nothing can be said about today.", ...from].join(" ")
  if (known(line.known)) return [`A change is told from ${when(line.known, years)} on, after nine months: until then nobody knows how far it wanders by itself.`, ...from].join(" ")
  if (!compared) return [line.id === "cleanings" ? "It takes at least three in the first and in the last months." : "It takes at least five drives in two weeks, both in the first and in the last months.", ...from].join(" ")
  const parts = [`${stretch(compared.last, years)}: ${shown(line, compared.now)}${unit === "%" ? "" : " "}${unit}. ${stretch(compared.first, years)}: ${shown(line, compared.before)}${unit === "%" ? "" : " "}${unit}. ${number(compared.last.drives)} and ${number(compared.first.drives)} drives.`]
  if (compared.verdict === "same" && known(compared.takes)) parts.push(`Less than ${apart(line, compared.takes)}${more} can be chance${compared.weather ? ` or the weather, it was ${Math.abs(compared.warmer)} °F ${compared.warmer < 0 ? "colder" : "warmer"}` : ""}.`)
  if (compared.verdict === "same" && known(compared.shows)) parts.push(`${apart(line, compared.shows, true)}${more} in all drives since ${when(compared.last.from, years)} would show.`)
  if (known(line.perDegree)) parts.push("It follows the weather, that is taken out.")
  return [...parts, ...from].join(" ")
}

// Between two gears the engine has nothing to push. What it does then belongs to the time of the shift.
export const raced = ({ racing }, years) => !racing?.shifts ? "" : `The engine raced between two gears ${racing.times === 1 ? "once" : `${number(racing.times)} times`} in ${number(racing.shifts)} upshifts, by 200 rpm or more.${racing.newest ? ` The last time: ${when(racing.newest, years)}.` : ""}`

// ---- One strip: a dot for each week, month or quarter. Gray band: what one dot can be off by chance. All strips have the same stretch of time.
const WIDTH = 330
export const place = (trends, by) => {
  const [low, high] = by === "miles" && trends.miles ? trends.miles : [at(trends.from), at(trends.until)], wide = Math.max(high - low, by === "miles" ? 100 : 7)
  return value => 6 + (value - low) / wide * (WIDTH - 12)
}
export const spot = (item, by) => by === "miles" ? item.miles ?? null : at(item.day)
export function strip(line, trends, by, height) {
  if (!line.dots.length) return null
  const x = place(trends, by), middle = (line.usual[0] + line.usual[1]) / 2, half = (line.usual[1] - line.usual[0]) / 2
  const most = Math.max(half * 1.6, ...line.dots.map(item => Math.abs(item[2] - middle))) || 1, y = value => height / 2 - (value - middle) / most * (height / 2 - 4)
  const wide = { week: 7, month: 30.5, quarter: 91.5 }[line.step], dots = line.dots.map(([day, miles, value, drives]) => ({ at: by === "miles" ? miles : at(day), day: at(day), value, drives })).filter(item => known(item.at))
  // A gap of more than a dot stays one: nobody knows what was there.
  const path = dots.map((item, index) => `${index && item.day - dots[index - 1].day < wide * 2.5 ? "L" : "M"}${x(item.at).toFixed(1)} ${y(item.value).toFixed(1)}`).join("")
  // What was before a repair isn't compared, so the band begins with it.
  const from = line.anew && spot(line.anew, by), left = known(from) ? Math.max(0, x(from)) : 0
  return { dots: dots.map(item => ({ x: x(item.at), y: y(item.value), few: item.drives < 3 })), path, size: dots.length > 20 ? 2.2 : 3.2, last: line.state === "silent" ? -1 : dots.length - 1,
    band: { x: left, width: WIDTH - left, y: y(line.usual[1]), height: y(line.usual[0]) - y(line.usual[1]) } }
}
// Without new values the last one isn't shown as if it were today's.
const newest = line => line.state === "silent" ? null : line.dots.at(-1)?.[2] ?? null
export const Strip = {
  props: { line: { type: Object, required: true }, trends: { type: Object, required: true }, by: { type: String, required: true }, chosen: { type: Number, default: null }, height: { type: Number, default: 40 } },
  computed: {
    drawn() { return strip(this.line, this.trends, this.by, this.height) },
    work() { const x = place(this.trends, this.by); return this.trends.work.map((item, index) => ({ at: spot(item, this.by), index })).filter(item => known(item.at)).map(item => ({ x: x(item.at), index: item.index })) },
  },
  template: `<svg class="gx-trends__strip" :viewBox="'0 0 330 ' + height" aria-hidden="true">
    <template v-if="drawn"><rect :x="drawn.band.x" :width="drawn.band.width" :y="drawn.band.y" :height="drawn.band.height" class="is-usual-band" />
    <line v-for="item in work" :key="'work ' + item.index" :x1="item.x" :x2="item.x" y1="0" :y2="height" :class="item.index === chosen ? 'is-chosen' : 'is-work'" />
    <path :d="drawn.path" /><circle v-for="(dot, index) in drawn.dots" :key="index" :cx="dot.x" :cy="dot.y" :r="index === drawn.last ? drawn.size + 1 : dot.few ? drawn.size - 1 : drawn.size" :class="index === drawn.last ? 'is-last' : dot.few ? 'is-few' : 'is-dot'" /></template></svg>`,
}
// The days or miles under the strips.
export function axis(trends, by) {
  const x = place(trends, by)
  if (by === "miles" && trends.miles) return scale(trends.miles, 100).ticks.filter(value => value >= trends.miles[0] && value <= trends.miles[1]).map(value => ({ x: x(value), name: `${number(value / 1000, value % 1000 ? 1 : 0)}k` }))
  const begin = at(trends.from), end = at(trends.until), every = end - begin > 1100 ? 12 : end - begin > 500 ? 6 : end - begin > 200 ? 3 : 1, out = []
  for (const day = new Date(begin * DAY); day.getTime() / DAY <= end; day.setUTCDate(day.getUTCDate() + 1)) {
    if (day.getUTCDate() === 1 && day.getUTCMonth() % every === 0) out.push({ x: x(day.getTime() / DAY), name: named(day.toISOString().slice(0, 10), every >= 6 ? { month: "short", year: "numeric" } : { month: "short" }) })
  }
  return out.length > 1 ? out : [{ x: 6, name: when(trends.from), anchor: "start" }, { x: WIDTH - 6, name: when(trends.until), anchor: "end" }]
}

export const TrendsView = {
  name: "TrendsView",
  components: { Strip },
  props: { data: { type: Object, required: true } },
  emits: ["go"],
  data: () => ({ by: "date", open: null, chosen: null }),
  created() { this.names = NAMES },
  computed: {
    page() { return this.data.trends },
    heading() { return this.chosen === null ? title(this.page) : this.page.work[this.chosen].name },
    ticks() { return axis(this.page, this.by) },
    years() { return long(this.page) },
    // The newest first, as in the Service log
    work() { return this.page.work.map((item, index) => ({ ...item, index })).reverse() },
    marks() { const x = place(this.page, this.by); return this.page.work.map((item, index) => ({ at: spot(item, this.by), index })).filter(item => known(item.at)).map(item => ({ x: x(item.at), index: item.index })) },
  },
  methods: { known, number, shown, newest, told, about, what, when, honest, age, raced,
    pick(index) { this.chosen = this.chosen === index ? null : index },
    // Before and after the work that was tapped
    pair(line) { return line.around[this.chosen] },
    after(line) {
      const found = this.pair(line)
      if (!found) return `too few drives within ${this.page.limits.around} days of it`
      const [before, now, clear] = found, { more, less, of } = this.names[line.id]
      // In percent: of what it was just before, and not of the first months
      return clear ? `${apart(line, (now - before) * (of ? base(line) / before : 1))} ${now > before ? more : less} after it` : "no more than chance"
    } },
  template: `
    <div class="gx-facts gx-trips gx-trends">
      <section class="gx-card"><header class="gx-facts__head"><h3>{{ heading }}</h3><span>{{ chosen === null ? age(page) : when(page.work[chosen].day, years) }}</span></header>
        <small v-if="chosen === null">{{ honest(page) }}</small><small v-else>Up to {{ page.limits.around }} days before it and after it, side by side.</small>
        <div class="gx-tabs" role="group" aria-label="Along the line"><button v-for="item in [['date', 'By date'], ['miles', 'By miles']]" :key="item[0]" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="by === item[0]" @click="by = item[0]">{{ item[1] }}</button></div>
        <template v-for="line in page.lines" :key="line.id"><button type="button" class="gx-trends__line" :aria-expanded="open === line.id ? 'true' : 'false'" @click="open = open === line.id ? null : line.id">
            <span><strong>{{ names[line.id].name }}</strong><small>{{ chosen === null ? told(line, page) : after(line) }}</small></span>
            <span v-if="chosen === null || !pair(line)" class="is-value"><strong>{{ shown(line, newest(line)) }}</strong><small>{{ known(newest(line)) ? names[line.id].unit : '' }}</small></span>
            <span v-else class="is-value"><strong>{{ shown(line, pair(line)[0]) }} <i>→</i> {{ shown(line, pair(line)[1]) }}</strong><small>{{ names[line.id].unit }}</small></span>
            <Strip :line="line" :trends="page" :by="by" :chosen="chosen" /></button>
          <div v-if="open === line.id" class="gx-trends__more"><small>{{ what(line, page) }}</small><small role="status">{{ about(line, page) }}</small><small v-if="line.id === 'shifting' && raced(page, years)">{{ raced(page, years) }}</small></div></template>
        <svg class="gx-trends__strip gx-trends__axis" viewBox="0 0 330 16" aria-hidden="true"><text v-for="tick in ticks" :key="tick.x" :x="tick.x" y="12" :text-anchor="tick.anchor ?? (tick.x < 20 ? 'start' : tick.x > 305 ? 'end' : 'middle')">{{ tick.name }}</text></svg>
        <small>Each dot is the middle of a {{ page.step }}. Inside the band a dot can lie by chance. Tap a line for more.</small></section>
      <section class="gx-card"><h3>Work on the truck</h3>
        <small v-if="!work.length">Nothing in the Service log for these {{ age(page) }}. An oil change or a repair stands in every line as a dashed mark, and a tap on it shows all values before and after.</small>
        <template v-else><small>Dashed in every line. Tap one to see all values before and after it.</small>
          <div class="gx-trends__work"><button v-for="item in work" :key="item.index" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="chosen === item.index" @click="pick(item.index)">{{ item.name }}<small>{{ when(item.day, false) }}{{ years ? ', ' + item.day.slice(0, 4) : '' }}</small><small v-if="known(item.miles)">{{ number(item.miles) }} mi</small></button></div></template></section>
      <section class="gx-card"><h3>Where this comes from</h3><small>{{ number(page.drives) }} drives of this truck, compared only with its own earlier ones. What was worn before them can't be seen. Only moments that are alike count, and what the weather does to a value is taken out as soon as the drives prove it. Until then it counts as chance. Tires, the oil's life and DEF are on Truck health, and each drive by itself is on Engine.</small></section>
    </div>`,
}

// The page begins where drives follow each other, which can be later than the very first one that the other pages name.
export const TrendsPage = page({ name: "trends", title: "Trends", view: TrendsView, check: validTrends, heading: trends => ["Trends", `since ${when(trends.from, long(trends))}`] })
