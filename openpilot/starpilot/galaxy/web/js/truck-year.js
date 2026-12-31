import { displayLocale } from "./localization.js"
import { days, fits, known, money, number, onDay, page } from "./truck-pages.js"

// Your year: one calendar year with the truck in big numbers. Only for looking, and nothing here moves by itself.
// The odometer's miles are all miles. Everything else is from the drives the comma recorded, and the page says so.
const maybe = shape => ({ maybe: shape })
const best = maybe({ value: "number", day: "day" }), moment = maybe({ day: "day", time: "time" })
const drive = maybe({ day: "day", miles: "number", mpg: "number", feet: "number?", tow: "flag", cleaning: "flag" })
const NUMBERS = maybe({ miles: "number", recorded: "number", drives: "number", odometer: maybe({ start: "number", end: "number" }), drivingSeconds: "number", idleSeconds: "number", idleGallons: "number",
  calendar: [{ day: "day", miles: "number" }], gaps: [{ from: "day?", to: "day?", after: "day", before: "day", miles: "number?" }], longest: { day: "day", miles: "number", drives: "number" },
  weekdays: maybe(["number"]), early: moment, late: moment, pull: { horsepower: best, torque: best, boost: best },
  fuel: { gallons: "number?", mpg: "number?", cost: "number?", fills: "number", filled: "number", best: drive, worst: drive }, height: maybe({ high: best, climb: "number", miles: "number" }),
  heat: { coolant: best, transmission: best, cold: best, warm: best }, openpilot: maybe({ miles: "number", percent: "number", longest: best, cruise: "number" }),
  tow: maybe({ miles: "number", days: "number" }), marks: "number", cleanings: "number" })
const YEAR = maybe({ year: "number", ongoing: "flag", years: [{ year: "number", ready: "flag" }], needed: { days: "number", miles: "number" }, first: "day?", last: "day?", days: "number", recorded: "number", numbers: NUMBERS })
export function validYear(data) {
  const body = data?.year, own = body?.numbers
  return data?.schemaVersion === 1 && fits(data, { state: "text", pending: "number", since: "day?", until: "day?", year: YEAR }) && (data.since === null) === (body === null) &&
    (!body || body.years.some(item => item.year === body.year && item.ready === (own !== null))) &&
    (!own || known(body.first) && own.calendar.length > 0 && (own.weekdays === null || own.weekdays.length === 7))
}

// ---- Words
const short = day => onDay(day).replaceAll(" ", "\u00a0")  // a date stays in one line
const written = (day, options) => new Intl.DateTimeFormat(displayLocale(), { ...options, timeZone: "UTC" }).format(new Date(`${day}T00:00:00Z`))
export const weekday = day => written(day, { weekday: "long", month: "long", day: "numeric" })
export const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
export const clock = time => { const [hour, minute] = time.split(":"); return `${Number(hour) % 12 || 12}:${minute} ${Number(hour) < 12 ? "AM" : "PM"}` }
export const hours = seconds => `${number(Math.round(seconds / 3600))} h`
export const RATED = { horsepower: 370, torque: 850 }  // what the engine is built for
// Good to a thousand feet or two over a year.
export const climb = feet => feet < 9500 ? Math.round(feet / 100) * 100 : Math.round(feet / 1000) * 1000
export const hundreds = feet => number(Math.round(feet / 100) * 100)
// The only two comparisons. By road from New York to Los Angeles it's about 2,800 miles, and Mount Everest is 29,032 feet high.
const COAST = 2800, EVEREST = 29032
export function far(miles) {
  const times = miles / COAST
  return times < .9 ? "" : times < 1.1 ? "About the drive from New York to Los Angeles." : `${number(times, 1).replace(".0", "")} times the drive from New York to Los Angeles.`
}
export function tall(feet) {
  const times = climb(feet) / EVEREST, share = Math.round(times * 20) * 5
  return share < 10 ? "" : share < 95 ? `${share}% of the way up Mount Everest, from sea level.` : times < 1.1 ? "About Mount Everest, from sea level." : `${number(times, 1).replace(".0", "")} times Mount Everest, from sea level.`
}
export const because = drive => [drive.feet !== null ? `${hundreds(Math.abs(drive.feet))} ft ${drive.feet < 0 ? "down" : "up"}hill` : "", drive.tow ? "with tow/haul" : "", drive.cleaning ? "cleaning its exhaust filter" : ""].filter(Boolean).join(", ")

// ---- The calendar
const LEVELS = [15, 30, 60]
export const level = miles => 1 + LEVELS.filter(limit => miles >= limit).length
const next = day => new Date(Date.parse(`${day}T00:00:00Z`) + 864e5).toISOString().slice(0, 10)
export function months(body) {
  const own = new Map(body.numbers.calendar.map(item => [item.day, level(item.miles)])), gaps = body.numbers.gaps.filter(gap => gap.from)
  const missing = day => gaps.some(gap => day >= gap.from && day <= gap.to)
  const until = [body.last, ...gaps.map(gap => gap.to)].sort().at(-1), result = []
  // Before the first drive and after the last one nobody knows, so there are no days.
  for (let day = [body.first, ...gaps.map(gap => gap.from)].sort()[0]; day <= until;) {
    const month = day.slice(0, 7), item = { month, name: written(day, { month: "short" }), before: new Date(`${month}-01T00:00:00Z`).getUTCDay() + Number(day.slice(8)) - 1, days: [] }
    for (; day.slice(0, 7) === month && day <= until; day = next(day)) item.days.push({ day, level: own.get(day) ?? 0, missing: !own.has(day) && missing(day) })
    result.push(item)
  }
  return result
}
export const notRecorded = gaps => gaps.filter(gap => known(gap.miles)).sort((one, other) => other.miles - one.miles).slice(0, 3).sort((one, other) => one.after < other.after ? -1 : 1)
  .map(gap => `${number(gap.miles)} mi between ${onDay(gap.after)} and ${onDay(gap.before)}`)

// ---- The picture: drawn by the phone, sent nowhere
export const PICTURE = { width: 1080, height: 1920 }
export function tiles(body) {
  const own = body.numbers, { pull, height, heat, fuel, openpilot } = own
  return [
    [number(body.days), body.days === 1 ? "day on the road" : "days on the road"],
    [`${number(own.longest.miles)} mi`, `longest day, ${onDay(own.longest.day)}`],
    pull.horsepower && [`${number(pull.horsepower.value)} hp`, "strongest pull"],
    pull.torque && [`${number(pull.torque.value)} lb-ft`, "most torque"],
    height && [`${number(climb(height.climb))} ft`, "climbed"],
    height?.high && [`${hundreds(height.high.value)} ft`, "highest place"],
    known(fuel.gallons) && [`${number(fuel.gallons)} gal`, known(fuel.mpg) ? `of diesel, ${number(fuel.mpg, 1)} mpg` : "of diesel"],
    heat.cold && heat.warm && [`${number(heat.cold.value)} to ${number(heat.warm.value)} °F`, "outside"],
    openpilot && [`${number(openpilot.miles)} mi`, "steered by openpilot"],
    own.tow ? [`${number(own.tow.miles)} mi`, "with tow/haul"] : [hours(own.drivingSeconds), "driving"],
  ].filter(Boolean)
}
export function draw(ctx, body, font = "sans-serif") {
  const own = body.numbers, { width, height } = PICTURE, left = 90, wide = width - 2 * left
  const write = (text, x, y, size, color, weight = 400, most = wide) => {
    do ctx.font = `${weight} ${size}px ${font}`; while (ctx.measureText(text).width > most && (size -= 2) > 20)
    ctx.fillStyle = color; ctx.fillText(text, x, y)
  }
  // A day without a recording is only an outline, so it never looks like a driven one.
  const box = (x, y, size, color, open) => { ctx.beginPath(); ctx.roundRect(x, y, size, size, 4); if (open) { ctx.strokeStyle = color; ctx.lineWidth = 2; ctx.stroke() } else { ctx.fillStyle = color; ctx.fill() } }
  const back = ctx.createLinearGradient(0, 0, width, height)
  back.addColorStop(0, "#2b1c55"); back.addColorStop(.45, "#151028"); back.addColorStop(1, "#0d0b18")
  ctx.fillStyle = back; ctx.fillRect(0, 0, width, height)
  ctx.textAlign = "left"; ctx.textBaseline = "alphabetic"
  write(`${body.year} with my truck`, left, 170, 54, "#c9b6ff", 600)
  write(number(own.miles), left - 6, 390, 230, "#ffffff", 800)
  write(`miles, ${days(body.first, body.last)}`, left, 484, 46, "#d9d6e6")
  // The months in rows of six.
  const list = months(body), size = 17, step = 20, column = wide / 6
  list.forEach((month, index) => {
    const x = left + index % 6 * column, y = 590 + Math.floor(index / 6) * 190
    write(month.name, x, y, 30, "#a9a4bf", 400, column - 10)
    month.days.forEach((day, number_) => { const at = month.before + number_
      box(x + at % 7 * step + day.missing, y + 18 + Math.floor(at / 7) * step + day.missing, size - 2 * day.missing,
        day.level ? `rgba(166, 126, 255, ${[.38, .58, .8, 1][day.level - 1]})` : `rgba(255, 255, 255, ${day.missing ? .2 : .07})`, day.missing) })
  })
  const top = 590 + Math.ceil(list.length / 6) * 190 + 90, shown = tiles(body), rows = Math.ceil(shown.length / 2), row = Math.min(190, (height - 130 - top) / rows)
  shown.forEach(([value, label], index) => {
    const x = left + index % 2 * (wide / 2 + 20), y = top + Math.floor(index / 2) * row
    write(value, x, y, 76, "#ffffff", 700, wide / 2 - 20); write(label, x, y + 46, 34, "#a9a4bf", 400, wide / 2 - 20)
  })
  if (own.recorded < own.miles - 1) write(`Everything but the ${number(own.miles)} miles is from the ${number(own.recorded)} my comma recorded.`, left, height - 70, 28, "#8d88a3")
}

export const YearView = {
  name: "YearView",
  props: { data: { type: Object, required: true } },
  emits: ["go"],
  data: () => ({ picture: "", note: "", busy: false }),
  beforeUnmount() { if (this.picture) URL.revokeObjectURL(this.picture) },
  computed: {
    page() { return this.data.year },
    own() { return this.page.numbers },
    months() { return months(this.page) },
    gaps() { return notRecorded(this.own.gaps) },
    share() { return `${Math.max(1, Math.min(100, this.own.recorded / this.own.miles * 100))}%` },
    partly() { return this.own.recorded < this.own.miles - 1 },
    week() { const most = Math.max(...this.own.weekdays); return this.own.weekdays.map((miles, day) => ({ name: WEEKDAYS[day], miles, height: `${Math.max(2, miles / most * 100)}%`, top: miles === most })) },
    favorite() { return written(`2026-02-0${1 + this.week.findIndex(day => day.top)}`, { weekday: "long" }) },
    more() {
      const { own } = this
      return [["Driving", hours(own.drivingSeconds), `in ${number(own.drives)} drives`], ["Idling", hours(own.idleSeconds), `${number(own.idleGallons, 1)} gal`],
        own.tow && ["Tow/haul", `${number(own.tow.miles)} mi`, `on ${own.tow.days} ${own.tow.days === 1 ? "day" : "days"}`],
        own.early && ["Earliest start", clock(own.early.time), short(own.early.day)], own.late && ["Latest start", clock(own.late.time), short(own.late.day)],
        own.marks && ["Moments you marked", number(own.marks), ""], own.cleanings && ["Exhaust filter cleaned", `${own.cleanings} ${own.cleanings === 1 ? "time" : "times"}`, "by the truck itself"]].filter(Boolean)
    },
  },
  methods: { known, number, money, short, weekday, far, tall, climb, hundreds, because, RATED: () => RATED,
    async save() {
      if (this.busy) return
      this.busy = true
      try {
        const canvas = Object.assign(document.createElement("canvas"), PICTURE)
        draw(canvas.getContext("2d"), this.page, getComputedStyle(document.body).fontFamily)
        const blob = await new Promise(done => canvas.toBlob(done, "image/png"))
        const made = URL.createObjectURL(blob)  // without a picture this throws, and the one before stays
        if (this.picture) URL.revokeObjectURL(this.picture)
        this.picture = made
        const link = Object.assign(document.createElement("a"), { href: this.picture, download: `my-truck-${this.page.year}.png` })
        document.body.append(link); link.click(); link.remove()
        this.note = "Look in your phone's downloads. If it isn't there, hold the picture to save it."
      } catch { this.note = "This browser can't make the picture." } finally { this.busy = false }
    } },
  template: `
    <div class="gx-facts gx-trips gx-year">
      <div v-if="page.years.length > 1" class="gx-tabs gx-year__years" role="group" aria-label="Which year"><button v-for="item in page.years" :key="item.year" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="item.year === page.year ? 'true' : 'false'" @click="$emit('go', '/truck/year/' + item.year)">{{ item.year }}</button></div>
      <section v-if="!own" class="gx-card is-wide"><h3>Too little yet</h3><small>{{ page.year }} shows up here by itself after {{ page.needed.days }} days on the road and {{ page.needed.miles }} miles.{{ page.days ? ' So far: ' + page.days + (page.days === 1 ? ' day' : ' days') + ' and ' + number(page.recorded) + ' miles.' : '' }}</small></section>
      <template v-else>
      <section class="gx-card gx-year__hero is-wide"><p class="gx-year__year">{{ page.year }}</p><p class="gx-year__huge"><strong>{{ number(own.miles) }}</strong> miles</p>
        <p>{{ far(own.miles) }}</p>
        <template v-if="partly"><div class="gx-facts__bar"><i :style="{ width: share }"></i></div><p><strong>{{ number(own.recorded) }}</strong> of them with the comma. Everything below is from those.</p></template>
        <small v-if="own.odometer">Odometer: {{ number(own.odometer.start) }} to {{ number(own.odometer.end) }}</small></section>
      <section class="gx-card is-wide"><p class="gx-year__big"><strong>{{ number(page.days) }}</strong> {{ page.days === 1 ? 'day' : 'days' }} on the road</p>
        <div class="gx-year__months" role="img" :aria-label="'Calendar of the ' + page.days + ' days driven'"><div v-for="month in months" :key="month.month"><span>{{ month.name }}</span><p><i v-for="blank in month.before" :key="'before ' + blank" class="is-blank"></i><i v-for="day in month.days" :key="day.day" :class="day.level ? 'is-' + day.level : day.missing ? 'is-missing' : null"></i></p></div></div>
        <p class="gx-facts__key"><span class="gx-year__scale">0<i></i><i class="is-1"></i><i class="is-2"></i><i class="is-3"></i><i class="is-4"></i>60+ miles</span><span v-if="gaps.length"><i class="is-missing"></i>not recorded</span></p>
        <small v-if="gaps.length">Driven without the comma: {{ gaps.join(', ') }}.</small>
        <p>Longest day: <strong>{{ number(own.longest.miles) }} miles</strong> on {{ weekday(own.longest.day) }}, in {{ own.longest.drives }} {{ own.longest.drives === 1 ? 'drive' : 'drives' }}.</p></section>
      <section v-if="own.pull.horsepower" class="gx-card"><h3>Strongest pull</h3><p class="gx-year__big"><strong>{{ number(own.pull.horsepower.value) }}</strong> hp</p><p>of the {{ RATED().horsepower }} it's rated for, on {{ short(own.pull.horsepower.day) }}</p>
        <div class="gx-year__pair"><p v-if="own.pull.torque"><strong>{{ number(own.pull.torque.value) }}</strong> lb-ft<small>of {{ RATED().torque }}, {{ short(own.pull.torque.day) }}</small></p><p v-if="own.pull.boost"><strong>{{ number(own.pull.boost.value) }}</strong> psi<small>of boost, {{ short(own.pull.boost.day) }}</small></p></div></section>
      <section v-if="own.height" class="gx-card"><h3>Uphill</h3><p class="gx-year__big"><strong>{{ number(climb(own.height.climb)) }}</strong> ft</p><p>climbed, all hills together. {{ tall(own.height.climb) }}</p>
        <div v-if="own.height.high" class="gx-year__pair"><p><strong>{{ hundreds(own.height.high.value) }}</strong> ft<small>highest place, {{ short(own.height.high.day) }}</small></p></div></section>
      <section v-if="known(own.fuel.gallons)" class="gx-card"><h3>Diesel</h3><p class="gx-year__big"><strong>{{ number(own.fuel.gallons) }}</strong> gallons</p><p>{{ known(own.fuel.mpg) ? number(own.fuel.mpg, 1) + ' mpg' : '' }}{{ known(own.fuel.cost) ? ', ' + money(own.fuel.cost) : '' }}{{ own.fuel.fills ? ', ' + own.fuel.fills + (own.fuel.fills === 1 ? ' fill-up' : ' fill-ups') : '' }}</p>
        <div v-if="own.fuel.best && own.fuel.worst" class="gx-year__pair"><p v-for="item in [['best drive', own.fuel.best], ['thirstiest', own.fuel.worst]]" :key="item[0]"><strong>{{ number(item[1].mpg, 1) }}</strong> mpg<small>{{ item[0] }}, {{ short(item[1].day) }}<br v-if="because(item[1])">{{ because(item[1]) }}</small></p></div></section>
      <section v-if="own.heat.cold && own.heat.warm" class="gx-card"><h3>Cold and hot</h3><div class="gx-year__pair is-first"><p><strong>{{ own.heat.cold.value }}</strong> °F<small>coldest outside, {{ short(own.heat.cold.day) }}</small></p><p><strong>{{ own.heat.warm.value }}</strong> °F<small>warmest, {{ short(own.heat.warm.day) }}</small></p>
        <p v-if="own.heat.coolant"><strong>{{ own.heat.coolant.value }}</strong> °F<small>hottest coolant, {{ short(own.heat.coolant.day) }}</small></p><p v-if="own.heat.transmission"><strong>{{ own.heat.transmission.value }}</strong> °F<small>hottest transmission, {{ short(own.heat.transmission.day) }}</small></p></div></section>
      <section v-if="own.openpilot" class="gx-card"><h3>openpilot</h3><p class="gx-year__big"><strong>{{ number(own.openpilot.miles) }}</strong> miles</p><p>steered, {{ own.openpilot.percent }}% of the recorded miles</p>
        <div class="gx-year__pair"><p v-if="own.openpilot.longest"><strong>{{ number(own.openpilot.longest.value, 1) }}</strong> mi<small>longest in one go, {{ short(own.openpilot.longest.day) }}</small></p><p v-if="own.openpilot.cruise >= 1"><strong>{{ number(own.openpilot.cruise) }}</strong> mi<small>on cruise</small></p></div></section>
      <section v-if="own.weekdays" class="gx-card"><h3>Most miles on {{ favorite }}s</h3><div class="gx-year__week" role="img" :aria-label="week.map(day => day.name + ' ' + number(day.miles) + ' miles').join(', ')"><p v-for="day in week" :key="day.name"><small>{{ number(day.miles) }}</small><i :class="{ 'is-top': day.top }" :style="{ height: 'calc((100% - 42px) * ' + parseFloat(day.height) / 100 + ')' }"></i><span>{{ day.name }}</span></p></div></section>
      <section class="gx-card is-wide"><h3>And also</h3><div class="gx-year__list"><p v-for="item in more" :key="item[0]"><span>{{ item[0] }}<small v-if="item[2]">{{ item[2] }}</small></span><strong>{{ item[1] }}</strong></p></div></section>
      <section class="gx-card is-wide gx-year__save"><button type="button" class="gx-btn gx-btn--tonal" :disabled="busy" @click="save"><i class="bi bi-image" aria-hidden="true"></i> Save as picture</button><small>{{ note || 'Made on your phone. Nothing is sent anywhere.' }}</small><img v-if="picture" :src="picture" :alt="page.year + ' with my truck'" /></section>
      </template>
    </div>`,
}

export const YearPage = page({ name: "year", title: "Your year in numbers", view: YearView, check: validYear, props: { year: { type: String, default: "" } },
  more: props => props.year ? { year: props.year } : {}, heading: body => ["Your year in numbers", body.first ? days(body.first, body.last) : String(body.year)] })
