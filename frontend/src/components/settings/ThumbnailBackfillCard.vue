<template>
  <MaintenanceTile
    icon="mdi-image-refresh"
    title="Thumbnail backfill"
    blurb="Regenerate missing or broken thumbnails."
    :open="applying"
  >
      <p class="text-body-2 mb-3">
        Scan the library for images with no thumbnail, or whose thumbnail file
        is missing or corrupt on disk. Repair candidates are re-enqueued for
        thumbnail generation. Safe to re-run.
      </p>
      <v-btn color="primary" rounded="pill" :loading="applying" @click="apply">
        <v-icon start>mdi-image-refresh</v-icon> Run backfill now
      </v-btn>
      <span v-if="summary" class="ml-3 text-caption">
        Scanned <strong>{{ summary.scanned }}</strong> · enqueued
        <strong>{{ summary.enqueued }}</strong>
        <span v-if="summary.regenerated > 0">
          ({{ summary.regenerated }} regenerated)
        </span>
        · {{ summary.ok }} ok
      </span>
      <QueueStatusBar queue="thumbnail" queue-label="Thumbnail" />
  </MaintenanceTile>
</template>

<script setup>
import { useMaintenanceTask } from '../../composables/useMaintenanceTask.js'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import QueueStatusBar from './QueueStatusBar.vue'

// The scan reads every thumbnail file, so it runs as a task: 900 polls × 2s
// covers its worst case, and leaving the page doesn't lose the result.
const { applying, summary, apply } = useMaintenanceTask({
  endpoint: '/api/thumbnails/backfill',
  storageKey: 'fc.maint.thumbnailBackfill',
  appliedToast: 'Thumbnail backfill finished',
  maxPolls: 900,
})
</script>
