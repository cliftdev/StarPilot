// Choosing a trailer with one tap, or typing the name of a new one. The name is text on the page and goes to the comma in the request's body, never in an address.
export const NAME_LENGTH = 24
export const nameFits = value => { const length = [...value.trim()].length; return length > 0 && length <= NAME_LENGTH }

export const NameField = {
  name: "NameField",
  props: { start: { type: String, default: "" }, label: { type: String, required: true } },
  emits: ["save", "cancel"],
  data() { return { name: this.start } },
  computed: { ready() { return nameFits(this.name) && this.name.trim() !== this.start } },
  methods: { save() { if (this.ready) this.$emit("save", this.name.trim()) } },
  template: `<form class="gx-trailers__name" @submit.prevent="save"><input v-model="name" class="gx-field" type="text" maxlength="48" autocomplete="off" :aria-label="label" :placeholder="label"><button type="submit" class="gx-btn" :disabled="!ready">Save</button><button type="button" class="gx-btn gx-btn--tonal" @click="$emit('cancel')">Cancel</button></form>`,
}

export const TrailerPick = {
  name: "TrailerPick",
  components: { NameField },
  // value: the number of the trailer that is on, null for none, undefined when the drives differ
  props: { trailers: { type: Array, required: true }, value: { default: undefined }, label: { type: String, required: true } },
  emits: ["pick", "add"],
  data: () => ({ adding: false }),
  methods: { add(name) { this.adding = false; this.$emit("add", name) } },
  template: `<div class="gx-tabs" role="group" :aria-label="label"><button type="button" class="gx-btn gx-btn--tonal" :aria-pressed="value === null" @click="$emit('pick', null)">None</button><button v-for="item in trailers" :key="item.id" type="button" class="gx-btn gx-btn--tonal" :aria-pressed="value === item.id" @click="$emit('pick', item.id)">{{ item.name }}</button><button v-if="!adding" type="button" class="gx-btn gx-btn--tonal" @click="adding = true">+ New</button></div>
    <NameField v-if="adding" label="Name of the trailer" @save="add" @cancel="adding = false" />`,
}
