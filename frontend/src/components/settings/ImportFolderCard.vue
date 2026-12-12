<template>
  <v-card>
    <v-card-title>Import folder</v-card-title>
    <v-card-subtitle>Where new art arrives. Curator reads its files and never changes them.</v-card-subtitle>
    <v-card-text v-if="store.settings">
      <v-text-field
        v-model="path" label="Folder (path inside the container)"
        density="compact" hide-details="auto"
        :error-messages="pathError"
        @blur="savePath" @keyup.enter="savePath"
      />
      <!-- The folder's layout, in one line: what the top folder name means. -->
      <div class="fc-caption mt-1">
        A top folder names the artist; <code>collections/&lt;name&gt;/</code> fills that collection instead
      </div>

      <div class="mt-4">
        <SettingToggleRow
          v-model="watched" icon="mdi-eye-outline" label="Watch this folder"
          :loading="busy" @change="saveWatched"
        />
        <div class="fc-caption">Every 5 minutes; each file waits for its sidecar</div>
      </div>

      <!-- An imported file's entry in the import folder is spare: the library
           has its own link or copy. This takes it out a set number of days
           after its import; a file still waiting or failed stays. -->
      <div class="mt-4">
        <SettingToggleRow
          v-model="cleanupOn" icon="mdi-broom" label="Remove imported files"
          :loading="busy" @change="saveCleanupOn"
        />
        <div class="d-flex align-center flex-wrap" style="gap: 12px;">
          <SettingNumberField
            v-model="cleanupDays" label="Days after import" :min="1" :max="365"
            max-width="160px" @change="saveCleanupDays"
          />
          <span class="fc-caption">Daily; files waiting or failed stay</span>
        </div>
      </div>

      <v-list v-if="state" density="compact" class="fc-facts">
        <v-list-item :prepend-icon="state.exists ? 'mdi-folder-check' : 'mdi-folder-alert'">
          <v-list-item-title v-if="state.exists">Folder found</v-list-item-title>
          <v-list-item-title v-else class="text-error">
            No folder at this path inside the container
          </v-list-item-title>
        </v-list-item>

        <v-list-item v-if="state.exists" :prepend-icon="linkIcon">
          <v-list-item-title>{{ linkTitle }}</v-list-item-title>
          <v-list-item-subtitle v-if="state.can_link === false">
            Mount one folder at /media holding content and import
          </v-list-item-subtitle>
        </v-list-item>

        <v-list-item v-if="state.last_pickup" prepend-icon="mdi-tray-arrow-down">
          <v-list-item-title>Last pickup ({{ pickupBy }})</v-list-item-title>
          <v-list-item-subtitle>{{ pickupSummary }}</v-list-item-subtitle>
          <template #append>
            <span class="fc-value">{{ formatRelative(state.last_pickup.started_at) }}</span>
          </template>
        </v-list-item>
        <v-list-item v-else prepend-icon="mdi-tray">
          <v-list-item-title>Nothing imported from this folder yet</v-list-item-title>
        </v-list-item>

        <v-list-item v-if="state.watched && state.last_check" prepend-icon="mdi-timer-sand">
          <v-list-item-title>Last checked</v-list-item-title>
          <template #append>
            <span class="fc-value" :class="{ 'text-error': state.last_check.status !== 'success' }">
              {{ formatRelative(state.last_check.at) }}
              <template v-if="state.last_check.status !== 'success'">· {{ state.last_check.status }}</template>
            </span>
          </template>
        </v-list-item>

        <v-list-item prepend-icon="mdi-progress-clock">
          <v-list-item-title>Waiting to import</v-list-item-title>
          <template #append><span class="fc-value">{{ state.waiting }}</span></template>
        </v-list-item>

        <v-list-item prepend-icon="mdi-alert-circle-outline">
          <v-list-item-title>Failed</v-list-item-title>
          <template #append>
            <v-btn
              v-if="state.failed" size="small" variant="text" rounded="pill"
              :loading="retrying" @click="retryFailed"
            >
              Retry
            </v-btn>
            <span class="fc-value">{{ state.failed }}</span>
          </template>
        </v-list-item>

        <v-list-item v-if="state.cleanup?.last_at" prepend-icon="mdi-broom">
          <v-list-item-title>Last clean-up</v-list-item-title>
          <v-list-item-subtitle>{{ state.cleanup.last_removed ?? 0 }} file(s) removed</v-list-item-subtitle>
          <template #append>
            <span class="fc-value">{{ formatRelative(state.cleanup.last_at) }}</span>
          </template>
        </v-list-item>

        <v-list-item
          prepend-icon="mdi-file-search-outline"
          :disabled="!state.exists || previewing || applying" @click="preview"
        >
          <v-list-item-title>Preview the clean-up</v-list-item-title>
          <v-list-item-subtitle>Count what would be removed today, without removing it</v-list-item-subtitle>
          <template #append>
            <v-progress-circular v-if="previewing || applying" indeterminate size="18" width="2" />
            <v-icon v-else>mdi-chevron-right</v-icon>
          </template>
        </v-list-item>

        <v-list-item prepend-icon="mdi-folder-sync" :disabled="!state.exists || scanning" @click="scanNow">
          <v-list-item-title>Scan now</v-list-item-title>
          <v-list-item-subtitle>Import what is new without waiting for the next check</v-list-item-subtitle>
          <template #append>
            <v-progress-circular v-if="scanning" indeterminate size="18" width="2" />
            <v-icon v-else>mdi-chevron-right</v-icon>
          </template>
        </v-list-item>

        <v-list-item prepend-icon="mdi-file-restore-outline" :disabled="!state.exists || rereading" @click="rereadSkipped">
          <v-list-item-title>Re-read skipped files</v-list-item-title>
          <v-list-item-subtitle>Import again the files left in the folder as copies or rejects</v-list-item-subtitle>
          <template #append>
            <v-progress-circular v-if="rereading" indeterminate size="18" width="2" />
            <v-icon v-else>mdi-chevron-right</v-icon>
          </template>
        </v-list-item>
      </v-list>

      <v-alert
        v-if="cleanup" :type="applied ? 'success' : 'info'" variant="tonal"
        density="comfortable" class="mt-2"
      >
        <template v-if="applied">
          Removed {{ cleanup.files }} file(s) and {{ cleanup.records }} post record(s)
          from the import folder<span v-if="cleanup.folders">, and
          {{ cleanup.folders }} empty folder(s)</span>.
        </template>
        <template v-else-if="cleanupCount">
          {{ cleanup.files }} file(s) and {{ cleanup.records }} post record(s) were
          imported more than {{ cleanup.days }} day(s) ago and would be removed.
        </template>
        <template v-else>
          Nothing to remove: no file was imported more than {{ cleanup.days }} day(s) ago.
        </template>
        <div class="mt-1 text-caption">
          Staying: {{ cleanup.recent }} imported more recently, {{ cleanup.waiting }}
          waiting or failed, {{ cleanup.changed }} changed since their import<span
            v-if="cleanup.in_use">, {{ cleanup.in_use }} the library uses</span>.
        </div>
        <div v-if="!applied && cleanupCount" class="mt-2">
          <v-btn
            color="primary" size="small" rounded="pill" :loading="applying"
            @click="confirmOpen = true"
          >
            Remove now
          </v-btn>
        </div>
      </v-alert>

      <QueueStatusBar queue="import" queue-label="Import" />
    </v-card-text>

    <v-dialog v-model="confirmOpen" max-width="440">
      <v-card>
        <v-card-title>Remove {{ cleanupCount }} imported file(s)?</v-card-title>
        <v-card-text class="text-body-2">
          They leave the import folder only. The library keeps its own copy of
          each, and whatever put them in the folder keeps its own as well.
        </v-card-text>
        <v-card-actions>
          <v-spacer />
          <v-btn variant="text" @click="confirmOpen = false">Cancel</v-btn>
          <v-btn color="primary" @click="removeNow">Remove</v-btn>
        </v-card-actions>
      </v-card>
    </v-dialog>
  </v-card>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import { useApi } from '../../composables/useApi.js'
import { useMaintenanceTask } from '../../composables/useMaintenanceTask.js'
import { useImportStore } from '../../stores/import.js'
import { formatRelative } from '../../utils/date.js'
import { toast } from '../../utils/toast.js'
import SettingNumberField from '../common/SettingNumberField.vue'
import SettingToggleRow from '../common/SettingToggleRow.vue'
import QueueStatusBar from './QueueStatusBar.vue'

const api = useApi()
const store = useImportStore()
const busy = ref(false)

const path = ref('')
const watched = ref(false)
const pathError = ref('')
const state = ref(null)
const scanning = ref(false)
const rereading = ref(false)
const retrying = ref(false)
const cleanupOn = ref(false)
const cleanupDays = ref(7)
const confirmOpen = ref(false)

// One stat per file the folder has imported, so minutes on network storage:
// 900 polls × 2 s = 30 min, the task's own soft limit.
const {
  previewing, applying, summary: cleanup, applied, preview, apply,
} = useMaintenanceTask({
  endpoint: '/api/admin/maintenance/import-folder-cleanup',
  storageKey: 'fc:import-folder-cleanup',
  appliedToast: 'Imported files removed from the import folder',
  maxPolls: 900,
})
const cleanupCount = computed(() => (cleanup.value?.files ?? 0) + (cleanup.value?.records ?? 0))

watch(() => store.settings, (s) => {
  if (!s) return
  path.value = s.import_scan_path
  watched.value = s.import_watch_enabled
  cleanupOn.value = s.import_cleanup_enabled
  cleanupDays.value = s.import_cleanup_days
}, { immediate: true })

async function loadState () {
  try {
    state.value = await api.get('/api/import/folder')
  } catch (e) {
    state.value = null
  }
}

async function savePath () {
  const value = path.value.trim()
  if (value === store.settings.import_scan_path) return
  if (!value.startsWith('/')) {
    pathError.value = 'An absolute path inside the container, such as /media/import'
    return
  }
  pathError.value = ''
  try {
    await store.patchSettings({ import_scan_path: value })
  } catch (e) {
    path.value = store.settings.import_scan_path
    return
  }
  await loadState()
}

async function saveWatched (on) {
  busy.value = true
  try {
    // The store toasts its own failure; this reverts the optimistic switch.
    await store.patchSettings({ import_watch_enabled: on })
  } catch (e) {
    watched.value = !on
  } finally {
    busy.value = false
  }
  await loadState()
}

async function saveCleanupOn (on) {
  busy.value = true
  try {
    await store.patchSettings({ import_cleanup_enabled: on })
  } catch (e) {
    cleanupOn.value = !on
  } finally {
    busy.value = false
  }
  await loadState()
}

async function saveCleanupDays () {
  const days = Math.round(Number(cleanupDays.value))
  if (!days || days === store.settings.import_cleanup_days) {
    cleanupDays.value = store.settings.import_cleanup_days
    return
  }
  try {
    await store.patchSettings({ import_cleanup_days: days })
  } catch (e) {
    cleanupDays.value = store.settings.import_cleanup_days
  }
}

async function removeNow () {
  confirmOpen.value = false
  await apply()
  await loadState()
}

async function scanNow () {
  scanning.value = true
  try {
    await api.post('/api/import/trigger', { body: { mode: 'quick' } })
    toast({ text: 'Scanning the import folder…', type: 'success' })
    setTimeout(loadState, 3000)
  } catch (e) {
    toast({ text: `Scan failed to start: ${e.message}`, type: 'error' })
  } finally {
    scanning.value = false
  }
}

async function rereadSkipped () {
  rereading.value = true
  try {
    await api.post('/api/import/trigger', { body: { mode: 'reread' } })
    toast({ text: 'Re-reading the skipped files…', type: 'success' })
    setTimeout(loadState, 3000)
  } catch (e) {
    toast({ text: `Re-read failed to start: ${e.message}`, type: 'error' })
  } finally {
    rereading.value = false
  }
}

async function retryFailed () {
  retrying.value = true
  try {
    const r = await api.post('/api/import/retry-failed')
    toast({ text: `Retrying ${r.retried} file(s)`, type: 'success' })
    await loadState()
  } catch (e) {
    toast({ text: `Retry failed: ${e.message}`, type: 'error' })
  } finally {
    retrying.value = false
  }
}

const linkIcon = computed(() => ({
  true: 'mdi-link-variant',
  false: 'mdi-content-copy',
}[String(state.value?.can_link)] ?? 'mdi-help-circle-outline'))

const linkTitle = computed(() => {
  if (state.value?.can_link === true) return 'Imports are hard links: no extra space on disk'
  if (state.value?.can_link === false) return 'Imports are copies: each file uses its space twice'
  return 'Hard links: not known until a file arrives'
})

const pickupBy = computed(() => {
  const p = state.value?.last_pickup
  if (p?.scan_mode === 'reread') return 're-read skipped'
  return { watch: 'watched', manual: 'scan now' }[p?.triggered_by] ?? p?.triggered_by
})

const pickupSummary = computed(() => {
  const p = state.value?.last_pickup
  if (!p) return ''
  const parts = [`${p.total_files} file(s)`, `${p.imported} imported`]
  if (p.attachments) parts.push(`${p.attachments} attachment(s)`)
  if (p.posts) parts.push(`${p.posts} post record(s)`)
  if (p.refreshed) parts.push(`${p.refreshed} updated`)
  if (p.skipped) parts.push(`${p.skipped} skipped`)
  if (p.failed) parts.push(`${p.failed} failed`)
  if (p.linked || p.copied) parts.push(`${p.linked} linked, ${p.copied} copied`)
  return parts.join(' · ')
})

let timer = null
onMounted(() => {
  if (!store.settings) store.loadSettings()
  loadState()
  timer = setInterval(() => { if (!document.hidden) loadState() }, 15000)
})
onUnmounted(() => { if (timer) { clearInterval(timer); timer = null } })
</script>

<style scoped>
.fc-facts { background: transparent; }
.fc-caption {
  font-size: 12px;
  color: rgb(var(--v-theme-on-surface-variant));
}
.fc-value {
  font-variant-numeric: tabular-nums;
  color: rgb(var(--v-theme-on-surface-variant));
}
</style>
