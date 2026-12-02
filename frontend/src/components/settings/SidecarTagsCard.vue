<template>
  <MaintenanceTile
    icon="mdi-tag-arrow-down-outline"
    title="Sidecar tags"
    blurb="Offer the tags a picture came with as suggestions."
  >
    <div v-if="store.settings">
      <div class="fc-sidecar-row">
        <SettingToggleRow
          v-model="local.sidecar_post_tags_enabled"
          icon="mdi-post-outline" label="Post tags"
          :icon-color="local.sidecar_post_tags_enabled ? 'accent' : null"
          @change="(v) => onToggle('sidecar_post_tags_enabled', v)"
        />
        <div class="text-caption fc-muted">The tags the creator gave the post.</div>
      </div>
      <div class="fc-sidecar-row">
        <SettingToggleRow
          v-model="local.sidecar_hydrus_tags_enabled"
          icon="mdi-folder-arrow-down-outline" label="Hydrus tags"
          :icon-color="local.sidecar_hydrus_tags_enabled ? 'accent' : null"
          @change="(v) => onToggle('sidecar_hydrus_tags_enabled', v)"
        />
        <div class="text-caption fc-muted">From a Hydrus export's .txt or .json beside each file.</div>
      </div>
    </div>
    <div v-else><v-skeleton-loader type="paragraph" /></div>
  </MaintenanceTile>
</template>

<script setup>
// Sidecar tags are only ever suggested: each shows in a picture's Suggestions
// rail labelled with where it came from, and nothing is applied until it is
// accepted. A tag that names no existing tag is offered as a new one.
import { onMounted, reactive, watch } from 'vue'
import { useMLStore } from '../../stores/ml.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import SettingToggleRow from '../common/SettingToggleRow.vue'
import { useSettingSave } from '../../composables/useSettingSave.js'

const store = useMLStore()
const { save } = useSettingSave(store.patchSettings)
const local = reactive({})
watch(() => store.settings, (s) => { if (s) Object.assign(local, s) }, { immediate: true })

const NAMES = {
  sidecar_post_tags_enabled: 'Post tags',
  sidecar_hydrus_tags_enabled: 'Hydrus tags',
}

async function onToggle(field, value) {
  const ok = await save({ [field]: value }, {
    successMessage: `${NAMES[field]} ${value ? 'are now suggested' : 'are no longer suggested'}`,
    errorPrefix: 'Could not update',
  })
  if (!ok) local[field] = !value
}

onMounted(async () => {
  if (store.settings) return
  try { await store.loadSettings() } catch { /* the skeleton stays; other cards report it */ }
})
</script>

<style scoped>
.fc-sidecar-row + .fc-sidecar-row { margin-top: 12px; }
.fc-sidecar-row .text-caption { margin-left: 28px; }
</style>
