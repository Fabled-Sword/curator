<template>
  <v-card>
    <v-card-title>Series</v-card-title>
    <v-card-subtitle>Each series can choose otherwise on its editing screen</v-card-subtitle>
    <v-card-text>
      <v-alert v-if="store.settingsError && !store.settings" type="error" variant="tonal" density="compact">
        Could not load the series settings
      </v-alert>
      <SettingToggleRow
        v-else-if="store.settings"
        v-model="showLocked" icon="mdi-lock"
        label="Show pages readers can't open yet, blurred"
        @change="save"
      />
      <v-progress-linear v-else indeterminate />
    </v-card-text>
  </v-card>
</template>

<script setup>
import { onMounted, ref, watch } from 'vue'

import { useImportStore } from '../../stores/import.js'
import SettingToggleRow from '../common/SettingToggleRow.vue'

const store = useImportStore()
const showLocked = ref(true)

watch(() => store.settings, (s) => {
  if (s) showLocked.value = s.series_show_locked_pages
}, { immediate: true })

async function save (value) {
  try {
    // The store toasts its own failure; this puts the old value back.
    await store.patchSettings({ series_show_locked_pages: value })
  } catch (e) {
    showLocked.value = store.settings.series_show_locked_pages
  }
}

onMounted(() => {
  if (!store.settings) store.loadSettings()
})
</script>
