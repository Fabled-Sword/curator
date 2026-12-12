<template>
  <MaintenanceTile
    icon="mdi-text-recognition"
    title="Read the text in pictures"
    blurb="The GPU agent reads the words in every picture: speech bubbles, captions and signs."
  >
    <div v-if="store.settings">
      <SettingToggleRow
        v-model="local.text_reading_enabled"
        icon="mdi-text-recognition" label="Read the text in pictures"
        :icon-color="local.text_reading_enabled ? 'accent' : null"
        @change="onToggle"
      />
      <div class="text-caption fc-muted fc-text-reading__hint">
        Downloads the reader from ModelScope on first use (180 MB); about 6 GB of GPU memory while reading
      </div>

      <template v-if="local.text_reading_enabled">
        <SettingToggleRow
          v-model="local.text_reading_japanese_enabled"
          icon="mdi-ideogram-cjk" label="Re-read Japanese pages with manga-ocr"
          :icon-color="local.text_reading_japanese_enabled ? 'accent' : null"
          class="mt-3"
          @change="onToggleJapanese"
        />
        <div class="text-caption fc-muted fc-text-reading__hint">
          For pages named Japanese; downloads manga-ocr from Hugging Face on first use (450 MB)
        </div>
      </template>

      <SettingToggleRow
        v-model="local.text_reading_interpreter_enabled"
        icon="mdi-translate" label="Also read with the translation service"
        :icon-color="local.text_reading_interpreter_enabled ? 'accent' : null"
        class="mt-3"
        @change="onToggleInterpreter"
      />
      <div class="text-caption fc-muted fc-text-reading__hint">
        On its CPU, no GPU memory; kept beside the agent's reading to compare
      </div>

      <div
        v-if="local.text_reading_enabled || local.text_reading_interpreter_enabled || hasProgress"
        class="fc-text-reading__status" aria-live="polite"
      >
        <div class="fc-section-h mb-2">Progress</div>
        <div v-if="statusError" class="fc-weak text-body-2">
          Could not read the progress: {{ statusError }}
          <v-btn variant="text" size="small" @click="refresh">Try again</v-btn>
        </div>
        <v-skeleton-loader v-else-if="!status" type="text" />
        <template v-else>
          <div class="fc-stats">
            <div class="fc-stat">
              <div class="fc-stat__n">{{ status.read.toLocaleString() }}</div>
              <div class="fc-stat__l">read</div>
            </div>
            <div class="fc-stat">
              <div class="fc-stat__n">{{ status.with_words.toLocaleString() }}</div>
              <div class="fc-stat__l">with words</div>
            </div>
            <div class="fc-stat">
              <div class="fc-stat__n">{{ waiting.toLocaleString() }}</div>
              <div class="fc-stat__l">waiting</div>
            </div>
            <div class="fc-stat">
              <div class="fc-stat__n" :class="{ 'fc-weak': status.error > 0 }">
                {{ status.error.toLocaleString() }}
              </div>
              <div class="fc-stat__l">failed</div>
            </div>
          </div>
          <v-progress-linear
            v-if="total > 0" :model-value="percent" rounded color="accent" class="mt-3"
          />
          <div v-if="waiting > 0" class="text-caption fc-muted mt-2">
            The agent reads them when it is running and has no picture work waiting.
          </div>
          <div v-if="status.error > 0" class="text-caption fc-muted mt-1">
            Failed pictures and their reasons are listed under Failed processing below.
          </div>

          <div class="fc-section-h mt-4 mb-2">Languages</div>
          <div v-if="!status.interpreter" class="text-caption fc-muted">
            The translation service names each picture's language. Turn on post
            translation under Features → Posts to have it do so.
          </div>
          <template v-else>
            <div v-if="status.languages.length" class="fc-chips">
              <span v-for="l in status.languages" :key="l.language" class="fc-chip">
                {{ languageName(l.language) }} <strong>{{ l.pictures.toLocaleString() }}</strong>
              </span>
            </div>
            <div v-else-if="!status.language_waiting" class="text-caption fc-muted">
              No language named yet.
            </div>
            <div v-if="status.language_waiting" class="text-caption fc-muted mt-2">
              {{ status.language_waiting.toLocaleString() }} read pictures waiting for
              the translation service, checked each hour.
            </div>

            <template v-if="needs">
              <div class="fc-section-h mt-4 mb-2">Translation</div>
              <div v-if="!needs.preferred.length" class="text-caption fc-muted">
                Choose the languages you read under Features → Preferred languages.
              </div>
              <template v-else>
                <div class="text-body-2">
                  {{ needs.needed.toLocaleString() }} pages have no copy in a language you read
                </div>
                <div v-if="needs.needed_by_language.length" class="fc-chips mt-1">
                  <span v-for="l in needs.needed_by_language" :key="l.language" class="fc-chip">
                    {{ languageName(l.language) }} <strong>{{ l.pages.toLocaleString() }}</strong>
                  </span>
                </div>
                <div class="text-caption fc-muted mt-1">
                  {{ needs.covered.toLocaleString() }} are in, or have a copy in, a language you read
                </div>
                <div v-if="needs.unsure" class="text-caption fc-muted">
                  {{ needs.unsure.toLocaleString() }} have too few words to tell
                </div>
                <div v-if="needs.from_title" class="text-caption fc-muted">
                  {{ needs.from_title.toLocaleString() }} take their language from their post's title
                </div>
              </template>
            </template>
          </template>

          <template v-if="local.text_reading_interpreter_enabled || interpreterTotal > 0">
            <div class="fc-section-h mt-4 mb-2">Translation service reading</div>
            <div v-if="!status.interpreter_address" class="text-caption fc-muted">
              Set the translation service's address under Features → Posts to have it read.
            </div>
            <template v-else>
              <div class="text-body-2">
                {{ status.interpreter_reader.read.toLocaleString() }} read
                ({{ status.interpreter_reader.with_words.toLocaleString() }} with words),
                {{ status.interpreter_reader.waiting.toLocaleString() }} waiting<template
                  v-if="status.interpreter_reader.failed"
                >, {{ status.interpreter_reader.failed.toLocaleString() }} not read</template>.
              </div>
              <v-progress-linear
                v-if="interpreterTotal > 0" :model-value="interpreterPercent"
                rounded color="accent" class="mt-2"
              />
              <div v-if="status.interpreter_reader.waiting" class="text-caption fc-muted mt-1">
                One picture at a time, about two seconds each; it carries on by itself.
              </div>
            </template>
          </template>

          <template v-if="local.text_reading_japanese_enabled || japaneseTotal > 0">
            <div class="fc-section-h mt-4 mb-2">Japanese re-read</div>
            <div class="text-body-2">
              {{ status.japanese.done.toLocaleString() }} re-read,
              {{ status.japanese.pending.toLocaleString() }} waiting<template
                v-if="status.japanese.error"
              >, {{ status.japanese.error.toLocaleString() }} failed</template>.
            </div>
            <div class="text-caption fc-muted mt-1">
              Pages named Japanese are queued each hour.
            </div>
          </template>
        </template>
      </div>
    </div>
    <div v-else><v-skeleton-loader type="paragraph" /></div>
  </MaintenanceTile>
</template>

<script setup>
// Reading the text in pictures is opt-in: the switch queues the library for
// the GPU agent, whose first text job downloads the reader's models. Progress
// comes from the server's count of text jobs and stored text.
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useApi } from '../../composables/useApi.js'
import { useSettingSave } from '../../composables/useSettingSave.js'
import { useMLStore } from '../../stores/ml.js'
import { languageName } from '../../utils/languages.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import SettingToggleRow from '../common/SettingToggleRow.vue'

const store = useMLStore()
const api = useApi()
const { save } = useSettingSave(store.patchSettings)
const local = reactive({})
watch(() => store.settings, (s) => { if (s) Object.assign(local, s) }, { immediate: true })

const status = ref(null)
const statusError = ref(null)

const waiting = computed(() => (status.value ? status.value.pending + status.value.leased : 0))
const total = computed(() => (status.value ? status.value.read + waiting.value + status.value.error : 0))
const percent = computed(() => (total.value ? (100 * status.value.read) / total.value : 0))
const hasProgress = computed(() => total.value > 0 || (status.value?.interpreter_reader?.read || 0) > 0)
const interpreterTotal = computed(() => {
  const r = status.value?.interpreter_reader
  return r ? r.read + r.failed + r.waiting : 0
})
const interpreterPercent = computed(() => {
  const r = status.value?.interpreter_reader
  return interpreterTotal.value ? (100 * (r.read + r.failed)) / interpreterTotal.value : 0
})
const japaneseTotal = computed(() => {
  const j = status.value?.japanese
  return j ? j.done + j.pending + j.error : 0
})

async function refresh () {
  try {
    status.value = await api.get('/api/gpu/text/status')
    statusError.value = null
  } catch (e) {
    statusError.value = e.message
  }
}

// Which read pages would need a translation (no copy in a language you
// read). Counted over the whole library, so it is asked for when the card
// opens and when the reading or language queue empties, not on every poll.
const needs = ref(null)
async function refreshNeeds () {
  try {
    needs.value = await api.get('/api/gpu/text/translation_needs')
  } catch {
    needs.value = null
  }
}

async function onToggle (value) {
  const ok = await save({ text_reading_enabled: value }, {
    successMessage: value
      ? 'Reading the text in pictures is on: the library is queued for the GPU agent'
      : 'Reading the text in pictures is off',
    errorPrefix: 'Could not update',
  })
  if (!ok) {
    local.text_reading_enabled = !value
    return
  }
  // The queue fills in the background; look again shortly.
  setTimeout(refresh, 2000)
}

async function onToggleJapanese (value) {
  const ok = await save({ text_reading_japanese_enabled: value }, {
    successMessage: value
      ? 'Japanese pages will be re-read with manga-ocr'
      : 'Japanese pages are no longer re-read',
    errorPrefix: 'Could not update',
  })
  if (!ok) {
    local.text_reading_japanese_enabled = !value
    return
  }
  setTimeout(refresh, 2000)
}

async function onToggleInterpreter (value) {
  const ok = await save({ text_reading_interpreter_enabled: value }, {
    successMessage: value
      ? 'The translation service is reading the pictures, one at a time'
      : 'The translation service no longer reads pictures',
    errorPrefix: 'Could not update',
  })
  if (!ok) {
    local.text_reading_interpreter_enabled = !value
    return
  }
  setTimeout(refresh, 2000)
}

// While pictures are waiting for the agent, or for the translation service
// when it is set up, check every 10 s.
const busy = computed(() => waiting.value
  + (status.value?.japanese?.pending || 0)
  + (local.text_reading_interpreter_enabled ? (status.value?.interpreter_reader?.waiting || 0) : 0)
  + (status.value?.interpreter ? status.value.language_waiting : 0))
let poll = null
watch(busy, (n) => {
  if (n > 0 && !poll) poll = setInterval(refresh, 10000)
  if (n === 0 && poll) { clearInterval(poll); poll = null; refreshNeeds() }
})
onUnmounted(() => { if (poll) clearInterval(poll) })

onMounted(async () => {
  refresh()
  refreshNeeds()
  if (store.settings) return
  try { await store.loadSettings() } catch { /* the skeleton stays; other cards report it */ }
})
</script>

<style scoped>
.fc-text-reading__hint { margin: 4px 0 0 28px; }
.fc-text-reading__status { margin-top: 16px; }
</style>
