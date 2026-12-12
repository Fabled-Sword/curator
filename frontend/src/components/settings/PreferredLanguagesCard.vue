<template>
  <v-card>
    <v-card-title>Preferred languages</v-card-title>
    <v-card-subtitle>A picture posted in several languages shows your first one on top</v-card-subtitle>
    <v-card-text>
      <v-alert v-if="store.settingsError && !store.settings" type="error" variant="tonal" density="compact">
        Could not load the language settings
      </v-alert>
      <template v-else-if="store.settings">
        <ol v-if="langs.length" class="fc-langs" aria-label="Preferred languages, first is preferred most">
          <li v-for="(code, i) in langs" :key="code" class="fc-langs__row">
            <span class="fc-langs__n">{{ i + 1 }}</span>
            <span class="fc-langs__name">{{ languageName(code) }}</span>
            <span class="fc-langs__code">{{ code }}</span>
            <v-btn
              icon="mdi-arrow-up" size="x-small" variant="text" :disabled="busy || i === 0"
              :aria-label="`Move ${languageName(code)} up`" @click="move(i, -1)"
            />
            <v-btn
              icon="mdi-arrow-down" size="x-small" variant="text"
              :disabled="busy || i === langs.length - 1"
              :aria-label="`Move ${languageName(code)} down`" @click="move(i, 1)"
            />
            <v-btn
              icon="mdi-close" size="x-small" variant="text" :disabled="busy"
              :aria-label="`Remove ${languageName(code)}`" @click="remove(i)"
            />
          </li>
        </ol>
        <div v-else class="text-caption fc-muted mb-2">
          None set: the copy posted first stays on top.
        </div>
        <v-select
          v-if="langs.length < MAX"
          v-model="adding" :items="choices" item-title="name" item-value="code"
          label="Add a language" density="compact" hide-details
          style="max-width: 260px;" class="mt-2" :disabled="busy"
          @update:model-value="add"
        />
        <div class="text-caption fc-muted mt-2">
          A page's language comes from the text read in it, with post translation on.
        </div>
      </template>
      <v-progress-linear v-else indeterminate />
    </v-card-text>
  </v-card>
</template>

<script setup>
// The languages the operator reads, most preferred first. When the same
// picture was posted in several languages (a comic page and its translation),
// the stacked gallery puts the copy in the first of them on top. Saved on each
// change; the server re-runs the fold that picks each stack's lead.
import { computed, onMounted, ref, watch } from 'vue'

import { useImportStore } from '../../stores/import.js'
import { languageName } from '../../utils/languages.js'

const MAX = 10
// Offered in the picker. The server accepts any two- or three-letter code;
// these are the languages comic pages here are most often posted in.
const COMMON = ['en', 'ja', 'zh', 'ko', 'es', 'pt', 'fr', 'de', 'it', 'ru', 'pl', 'vi', 'th', 'id']

const store = useImportStore()
const langs = ref([])
const adding = ref(null)
const busy = ref(false)

watch(() => store.settings, (s) => {
  if (s) langs.value = [...(s.preferred_languages || [])]
}, { immediate: true })

const choices = computed(() => COMMON
  .filter(c => !langs.value.includes(c))
  .map(code => ({ code, name: languageName(code) }))
  .sort((a, b) => a.name.localeCompare(b.name)))

async function save (next) {
  const before = langs.value
  langs.value = next
  busy.value = true
  try {
    await store.patchSettings({ preferred_languages: next })
  } catch {
    // The store toasts the failure; this puts the old order back.
    langs.value = before
  } finally {
    busy.value = false
  }
}

function add (code) {
  if (!code) return
  adding.value = null
  if (!langs.value.includes(code)) save([...langs.value, code])
}

function move (i, step) {
  const next = [...langs.value]
  const [code] = next.splice(i, 1)
  next.splice(i + step, 0, code)
  save(next)
}

function remove (i) {
  save(langs.value.filter((_, k) => k !== i))
}

onMounted(() => {
  if (!store.settings) store.loadSettings()
})
</script>

<style scoped>
.fc-langs { list-style: none; padding: 0; margin: 0; }
.fc-langs__row {
  display: flex; align-items: center; gap: 4px; padding: 2px 0;
  border-bottom: 1px solid rgb(var(--v-theme-surface-light));
}
.fc-langs__n {
  width: 20px; font-size: 12px; font-family: 'JetBrains Mono', monospace;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-langs__name { flex: 1; }
.fc-langs__code {
  font-size: 12px; font-family: 'JetBrains Mono', monospace; margin-right: 8px;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
