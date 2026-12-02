<template>
  <!-- A list of who something is shared or released to, one row each, with a
       picker to add more. With `dated`, each row has a "from" date: empty
       opens it now, a later date schedules it (early access for a group, then
       everyone later). v-model is the rows (utils/releases.js rowFromServer). -->
  <div class="fc-audience">
    <v-list v-if="modelValue.length" density="compact" class="fc-audience__list">
      <v-list-item v-for="row in modelValue" :key="row.key" :title="row.name">
        <template #prepend>
          <v-icon size="small">{{ ICONS[row.kind] }}</v-icon>
        </template>
        <template #append>
          <input
            v-if="dated" type="date" class="fc-audience__date" :value="row.date" :min="today"
            :aria-label="`${row.name} sees it from`" :title="row.date ? 'Opens on this day' : 'Open now'"
            @change="setDate(row, $event.target.value)"
          >
          <v-btn
            icon="mdi-close" size="small" variant="text" :aria-label="`Remove ${row.name}`"
            @click="remove(row)"
          />
        </template>
      </v-list-item>
    </v-list>
    <p v-else class="fc-audience__none">{{ emptyText }}</p>
    <AudiencePicker
      :everyone="everyone" :exclude="modelValue.map((r) => r.key)" :placeholder="placeholder"
      @pick="add"
    />
  </div>
</template>

<script setup>
import { todayInput } from '../../utils/releases.js'
import AudiencePicker from './AudiencePicker.vue'

const props = defineProps({
  modelValue: { type: Array, required: true },
  dated: { type: Boolean, default: false },
  everyone: { type: Boolean, default: false },
  emptyText: { type: String, default: 'Nobody yet' },
  placeholder: { type: String, default: 'Add a person or group…' },
})
const emit = defineEmits(['update:modelValue'])

const ICONS = {
  account: 'mdi-account-outline',
  username: 'mdi-account-outline',
  group: 'mdi-account-group-outline',
  everyone: 'mdi-earth',
}
const today = todayInput()

function add (item) {
  const row = { key: item.key, kind: item.kind, id: item.id ?? null, name: item.name, date: '', iso: null }
  emit('update:modelValue', [...props.modelValue, row])
}

function remove (row) {
  emit('update:modelValue', props.modelValue.filter((r) => r.key !== row.key))
}

function setDate (row, value) {
  emit('update:modelValue', props.modelValue.map((r) => (r.key === row.key ? { ...r, date: value } : r)))
}
</script>

<style scoped>
.fc-audience { display: flex; flex-direction: column; gap: 8px; }
.fc-audience__list { padding: 0; }
.fc-audience__none {
  margin: 0;
  font-size: 0.85rem;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-audience__date {
  margin-right: 4px;
  padding: 2px 6px;
  border: 1px solid rgba(var(--v-border-color), var(--v-border-opacity));
  border-radius: 4px;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 0.85rem;
  color-scheme: light dark;
}
.fc-audience__date:focus-visible { outline: 2px solid rgb(var(--v-theme-accent)); outline-offset: 1px; }
</style>
