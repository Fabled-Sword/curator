<template>
  <MaintenanceTile
    icon="mdi-text-search"
    title="Search by description"
    blurb="Find pictures by typing what they show, from the gallery's filter bar."
  >
    <div v-if="store.settings">
      <SettingToggleRow
        v-model="local.describe_search_enabled"
        icon="mdi-text-search" label="Offer search by description"
        :icon-color="local.describe_search_enabled ? 'accent' : null"
        @change="onToggle"
      />
      <div class="text-caption fc-muted fc-describe__hint">
        Offered first when you type in the gallery's filter bar.
      </div>

      <div v-if="local.describe_search_enabled" class="fc-describe__status" aria-live="polite">
        <div class="fc-section-h mb-2">Model</div>
        <div v-if="statusError" class="fc-weak text-body-2">
          Could not read the model's status: {{ statusError }}
          <v-btn variant="text" size="small" @click="refresh">Try again</v-btn>
        </div>
        <v-skeleton-loader v-else-if="!status" type="text" />
        <template v-else>
          <div class="text-body-2 mb-2">{{ status.model }}</div>
          <div v-if="!status.supported" class="fc-weak text-body-2">
            Needs a SigLIP 2 embedding model.
          </div>
          <div v-else-if="status.ready" class="fc-good text-body-2">
            <v-icon size="small" class="mr-1">mdi-check-circle-outline</v-icon>
            Installed
          </div>
          <div v-else-if="status.fetching">
            <div class="text-body-2 mb-2">Downloading from Hugging Face…</div>
            <v-progress-linear indeterminate rounded color="accent" />
          </div>
          <div v-else class="fc-describe__row">
            <span class="text-body-2">
              Not installed · {{ needsWeights ? 'several GB' : 'a small download' }}
            </span>
            <v-btn
              color="accent" variant="flat" size="small" rounded="pill"
              prepend-icon="mdi-download" :loading="starting" @click="download"
            >Download</v-btn>
          </div>
        </template>
      </div>
    </div>
    <div v-else><v-skeleton-loader type="paragraph" /></div>
  </MaintenanceTile>
</template>

<script setup>
// Search by description turns typed words into a ranked gallery search. The
// switch hides or shows the offer in the gallery's filter bar; the model files
// it needs are a download the operator starts here, never a silent one.
import { computed, onMounted, onUnmounted, reactive, ref, watch } from 'vue'
import { useApi } from '../../composables/useApi.js'
import { useSettingSave } from '../../composables/useSettingSave.js'
import { useGalleryStore } from '../../stores/gallery.js'
import { useMLStore } from '../../stores/ml.js'
import { toast } from '../../utils/toast.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import SettingToggleRow from '../common/SettingToggleRow.vue'

const store = useMLStore()
const gallery = useGalleryStore()
const api = useApi()
const { save } = useSettingSave(store.patchSettings)
const local = reactive({})
watch(() => store.settings, (s) => { if (s) Object.assign(local, s) }, { immediate: true })

const status = ref(null)
const statusError = ref(null)
const starting = ref(false)
const needsWeights = computed(() => (status.value?.missing || []).some((f) => f.startsWith('model.')))

async function refresh () {
  try {
    status.value = await api.get('/api/gallery/describe/status')
    statusError.value = null
  } catch (e) {
    statusError.value = e.message
  }
}

async function onToggle (value) {
  const ok = await save({ describe_search_enabled: value }, {
    successMessage: value ? 'Search by description is on' : 'Search by description is off',
    errorPrefix: 'Could not update',
  })
  if (!ok) {
    local.describe_search_enabled = !value
    return
  }
  // The gallery's filter bar reads the switch from its store.
  gallery.describeEnabled = value
  if (value) refresh()
}

async function download () {
  starting.value = true
  try {
    status.value = await api.post('/api/gallery/describe/setup')
  } catch (e) {
    toast({ text: `Could not start the download: ${e.message}`, type: 'error' })
  } finally {
    starting.value = false
  }
}

// While the download runs, check every 5 s until it finishes.
let poll = null
watch(() => status.value?.fetching, (fetching) => {
  if (fetching && !poll) poll = setInterval(refresh, 5000)
  if (!fetching && poll) { clearInterval(poll); poll = null }
})
onUnmounted(() => { if (poll) clearInterval(poll) })

onMounted(async () => {
  refresh()
  if (store.settings) return
  try { await store.loadSettings() } catch { /* the skeleton stays; other cards report it */ }
})
</script>

<style scoped>
.fc-describe__hint { margin: 4px 0 0 28px; }
.fc-describe__status { margin-top: 16px; }
.fc-describe__row {
  display: flex; align-items: center; justify-content: space-between; gap: 12px;
}
</style>
