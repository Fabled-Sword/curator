<template>
  <!-- Files a download wrote into an artist's folder but never imported: a run
       that stopped between writing and importing leaves them there, and the
       walk that marked them seen never returns. Preview lists them per artist;
       Import queues them as an import batch that attaches each file where it
       lies. -->
  <MaintenanceTile
    icon="mdi-folder-download"
    title="Import files the library is missing"
    blurb="Find art in the artists' folders that was downloaded but never imported, and import it where it is."
    :open="applying || previewing"
  >
    <p class="text-body-2 mb-3">
      A download writes its files into the artist's folder, then imports them.
      A run that stops in between leaves complete files that no image points
      at, and later downloads skip them as already seen. This walks every
      artist's folder for images, videos and archives the library has
      <strong>no record of</strong>. <strong>Preview</strong> first;
      <strong>Import</strong> runs them through the normal import where they
      lie. A file that turns out to be a copy of something already in the
      library, or that the import filters reject, is removed from disk. Files
      changed in the last day are left alone, so a download still running is
      never caught mid-write.
    </p>

    <div class="d-flex align-center flex-wrap" style="gap: 12px;">
      <v-btn
        color="primary" variant="tonal" rounded="pill"
        :loading="previewing" :disabled="applying" @click="preview"
      >
        <v-icon start>mdi-magnify</v-icon> Preview
      </v-btn>
      <v-btn
        color="primary" rounded="pill"
        :loading="applying"
        :disabled="previewing || !canApply"
        @click="confirmOpen = true"
      >
        <v-icon start>mdi-folder-download</v-icon> Import
      </v-btn>
    </div>

    <v-alert
      v-if="summary" :type="summaryType" variant="tonal" class="mt-4"
      density="comfortable"
    >
      <span v-if="applied && summary.batch_id">
        Queued {{ summary.files }} file(s) ({{ humanBytes(summary.bytes) }}) for
        import. Progress shows in the import queue below and on Activity.
      </span>
      <span v-else-if="hasWork">
        {{ summary.files }} file(s), {{ humanBytes(summary.bytes) }}, are on
        disk but not in the library<span v-if="summary.archives">, including
        {{ summary.archives }} archive(s)</span>.
        Click <strong>Import</strong> to bring them in.
      </span>
      <span v-else>Nothing to import: every file in the artists' folders is in the library.</span>

      <div v-if="passedOver" class="mt-1 text-caption">
        Left alone: {{ summary.recent }} changed in the last day,
        {{ summary.not_media }} that aren't images, videos or archives, and
        {{ summary.no_artist }} in folders that match no artist.
      </div>
    </v-alert>

    <v-table v-if="hasWork && !applied" density="compact" class="mt-3">
      <thead>
        <tr>
          <th>Artist</th>
          <th class="text-right">Files</th>
          <th class="text-right">Size</th>
          <th>For example</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="a in summary.artists" :key="a.slug">
          <td>{{ a.slug }}</td>
          <td class="text-right">{{ a.files }}</td>
          <td class="text-right">{{ humanBytes(a.bytes) }}</td>
          <td class="text-caption text-medium-emphasis fc-sample">{{ a.samples[0] }}</td>
        </tr>
      </tbody>
    </v-table>

    <QueueStatusBar queue="import" queue-label="Import" />

    <v-dialog v-model="confirmOpen" max-width="440">
      <v-card>
        <v-card-title>Import {{ summary?.files ?? 0 }} file(s)?</v-card-title>
        <v-card-text class="text-body-2">
          This imports <strong>{{ summary?.files ?? 0 }}</strong> file(s)
          ({{ humanBytes(summary?.bytes) }}) where they lie. Any that turn out
          to be copies of art already in the library, or that the import
          filters reject, are removed from disk.
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="confirmOpen = false">Cancel</v-btn>
          <v-btn color="primary" @click="apply">Import</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </MaintenanceTile>
</template>

<script setup>
import { computed, ref } from 'vue'

import { useMaintenanceTask } from '../../composables/useMaintenanceTask.js'
import { humanBytes } from '../../utils/bytes.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import QueueStatusBar from './QueueStatusBar.vue'

const confirmOpen = ref(false)

// The walk stats every file in the artists' folders, so on a large library on
// network storage it can take many minutes. 900 polls × 2s = 30 min, the
// task's own soft limit.
const { previewing, applying, summary, applied, preview, apply: applyTask } = useMaintenanceTask({
  endpoint: '/api/admin/maintenance/import-unimported',
  storageKey: 'fc.maint.importUnimported',
  appliedToast: 'Files queued for import',
  maxPolls: 900,
})

const hasWork = computed(() => !!summary.value && summary.value.files > 0)
const canApply = computed(() => hasWork.value && !applied.value)
const passedOver = computed(() => {
  const s = summary.value
  return !!s && (s.recent > 0 || s.not_media > 0 || s.no_artist > 0)
})
const summaryType = computed(() => {
  if (applied.value) return 'success'
  return hasWork.value ? 'info' : 'success'
})

function apply () {
  confirmOpen.value = false
  applyTask()
}
</script>

<style scoped>
.fc-sample {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
</style>
