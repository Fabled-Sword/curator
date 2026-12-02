<template>
  <v-card>
    <v-card-title>Sharing</v-card-title>
    <v-card-subtitle>Save for sharing: a readable name, no metadata, under this size</v-card-subtitle>
    <v-card-text>
      <v-alert v-if="store.settingsError && !store.settings" type="error" variant="tonal" density="compact">
        Could not load the sharing settings
      </v-alert>
      <div v-else-if="store.settings" class="d-flex align-center flex-wrap" style="gap: 12px;">
        <SettingNumberField
          v-model="maxMb" label="Largest copy (MB)" :min="1" :max="500"
          max-width="180px" @change="save"
        />
        <span class="fc-caption">Discord allows 10 MB without Nitro</span>
      </div>
      <v-progress-linear v-else indeterminate />
    </v-card-text>
  </v-card>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'

import { useImportStore } from '../../stores/import.js'
import SettingNumberField from '../common/SettingNumberField.vue'

const store = useImportStore()
const maxMb = ref(10)

watch(() => store.settings, (s) => {
  if (s) maxMb.value = s.share_max_mb
}, { immediate: true })

async function save () {
  const value = Number(maxMb.value)
  if (value === store.settings.share_max_mb) return
  try {
    // The store toasts its own failure; this puts the old value back.
    await store.patchSettings({ share_max_mb: value })
  } catch (e) {
    maxMb.value = store.settings.share_max_mb
  }
}

onMounted(() => {
  if (!store.settings) store.loadSettings()
})
</script>

<style scoped>
.fc-caption {
  font-size: 12px;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
