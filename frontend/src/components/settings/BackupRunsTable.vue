<template>
  <v-table density="compact" class="fc-backup-table">
    <thead>
      <tr>
        <th>When</th>
        <th>Status</th>
        <th>Saved to</th>
        <th class="text-right">Duration</th>
        <th class="text-right">Size</th>
        <th>Tag</th>
        <th class="text-right">Actions</th>
      </tr>
    </thead>
    <tbody>
      <template v-for="r in runs" :key="r.id">
      <tr>
        <td class="fc-tabular" :title="r.started_at">
          {{ formatRelative(r.started_at) }}
        </td>
        <td>
          <v-icon size="small" :color="statusColor(r.status)">
            {{ statusIcon(r.status) }}
          </v-icon>
          {{ r.status }}
          <div
            v-if="r.error" class="fc-run-error text-caption text-error" :title="r.error"
          >{{ r.error }}</div>
          <v-btn
            v-if="failures(r).length"
            size="x-small" variant="text" color="error" class="px-1"
            :append-icon="open[r.id] ? 'mdi-chevron-up' : 'mdi-chevron-down'"
            @click="open[r.id] = !open[r.id]"
          >{{ failedLabel(r) }}</v-btn>
        </td>
        <td :title="r.offsite ? `${r.offsite.endpoint} · ${r.offsite.key}` : ''">
          <template v-if="r.offsite">
            <v-icon size="small" class="mr-1">mdi-cloud-check-outline</v-icon>{{ r.offsite.bucket }}
          </template>
          <span v-else class="fc-muted">This server</span>
        </td>
        <td class="text-right fc-tabular">{{ formatDuration(r) }}</td>
        <td class="text-right fc-tabular">{{ formatBytes(r.size_bytes) }}</td>
        <td>
          <v-chip
            v-if="r.tag" size="x-small" color="accent" variant="tonal"
          >{{ r.tag }}</v-chip>
          <span v-else class="fc-muted">—</span>
        </td>
        <td class="text-right">
          <span v-if="r.offsite || !actions" class="fc-muted">—</span>
          <KebabMenu v-else :label="`Actions for backup ${r.id}`">
            <v-list-item
              :title="r.tag ? 'Untag' : 'Tag…'"
              @click="$emit('tag', r)"
            />
            <v-list-item
              title="Restore…" :disabled="r.status !== 'ok'"
              @click="$emit('restore', r)"
            />
            <v-list-item
              v-if="r.kind === 'db'"
              title="Test restore" :disabled="r.status !== 'ok'"
              @click="$emit('test', r)"
            />
            <v-list-item
              title="Delete…"
              @click="$emit('delete', r)"
            />
          </KebabMenu>
        </td>
      </tr>
      <!-- The files a run couldn't send or fetch, each with what went wrong.
           The run keeps the first few; the count covers them all. -->
      <tr v-if="open[r.id]" class="fc-failures">
        <td colspan="7">
          <ul class="fc-failures__list text-caption">
            <li v-for="(f, i) in failures(r)" :key="i">
              <code :title="f.path">{{ f.path }}</code>
              <span class="text-error"> — {{ f.error }}</span>
            </li>
          </ul>
          <div v-if="moreFailed(r)" class="text-caption fc-muted">
            and {{ moreFailed(r).toLocaleString() }} more.
          </div>
        </td>
      </tr>
      </template>
      <tr v-if="!runs.length">
        <td colspan="7" class="text-center fc-muted py-4">{{ emptyText }}</td>
      </tr>
    </tbody>
  </v-table>
</template>

<script setup>
import { reactive } from 'vue'

import { formatRelative as fmtRelative } from '../../utils/date.js'
import KebabMenu from '../common/KebabMenu.vue'

defineProps({
  runs: { type: Array, default: () => [] },
  emptyText: { type: String, default: 'No backups yet.' },
  // False for runs that are records, not backups (tests): no Tag, Restore
  // or Delete menu.
  actions: { type: Boolean, default: true },
})
defineEmits(['restore', 'delete', 'tag', 'test'])

// Which runs have their failed-file list open.
const open = reactive({})

function failures(r) {
  return r.manifest?.failures || []
}
function failedCount(r) {
  return r.manifest?.failed || failures(r).length
}
function moreFailed(r) {
  return Math.max(0, failedCount(r) - failures(r).length)
}
function failedLabel(r) {
  const n = failedCount(r)
  return `${n.toLocaleString()} file${n === 1 ? '' : 's'} failed`
}

function statusIcon(s) {
  return {
    ok: 'mdi-check-circle', error: 'mdi-close-circle',
    running: 'mdi-timer-sand', restoring: 'mdi-restore-clock',
    restored: 'mdi-restore', pending: 'mdi-clock-outline',
  }[s] || 'mdi-help-circle'
}
function statusColor(s) {
  return {
    ok: 'success', error: 'error',
    running: 'accent', restoring: 'info',
    restored: 'info', pending: 'on-surface-variant',
  }[s] || 'on-surface-variant'
}
function formatDuration(r) {
  if (r.duration_seconds == null) return '—'
  const s = r.duration_seconds
  if (s < 60) return `${s}s`
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`
  const h = Math.floor(s / 3600); const m = Math.floor((s % 3600) / 60)
  return `${h}h ${m}m`
}
function formatBytes(b) {
  if (b == null) return '—'
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB']
  let i = 0; let v = b
  while (v >= 1024 && i < units.length - 1) { v /= 1024; i++ }
  return `${v.toFixed(i === 0 ? 0 : 1)} ${units[i]}`
}
function formatRelative(iso) {
  return fmtRelative(iso, { nullText: '—' })
}
</script>

<style scoped>
.fc-backup-table { background: transparent; }
.fc-tabular { font-variant-numeric: tabular-nums; }
.fc-failures td { border-top: 0 !important; }
.fc-failures__list { margin: 0 0 6px; padding-left: 18px; }
.fc-failures__list code {
  display: inline-block; max-width: 420px; overflow: hidden;
  text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom;
}
.fc-run-error {
  max-width: 320px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
}
</style>
