<template>
  <MaintenanceTile
    icon="mdi-folder-zip-outline"
    title="Re-extract archives"
    blurb="Import the images inside archive attachments that were never extracted."
    :open="busy"
  >
      <p class="text-body-2 mb-3">
        Goes through every stored zip, rar and 7z, including ones imported from
        a folder without a post, and imports the images inside. Archives already
        extracted are passed over, and game or app builds stay whole. Safe to
        run again.
      </p>
      <v-btn color="primary" rounded="pill" :loading="busy" @click="run">
        <v-icon start>mdi-folder-zip-outline</v-icon> Re-extract archives now
      </v-btn>
      <span v-if="queued" class="ml-3 text-caption text-success">Queued ✓</span>
      <QueueStatusBar queue="maintenance_long" queue-label="Long maintenance" />
  </MaintenanceTile>
</template>

<script setup>
import { ref } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { toast } from '../../utils/toast.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import QueueStatusBar from './QueueStatusBar.vue'

const api = useApi()
const busy = ref(false)
const queued = ref(false)

async function run () {
  busy.value = true
  queued.value = false
  try {
    await api.post('/api/admin/maintenance/reextract-archives')
    queued.value = true
    toast({ text: 'Archive re-extract queued', type: 'success' })
  } catch (e) {
    toast({ text: e?.body?.detail || e?.message || 'Failed to queue', type: 'error' })
  } finally {
    busy.value = false
  }
}
</script>
