<template>
  <MaintenanceTile
    icon="mdi-database-export"
    title="Backups"
    blurb="Database and library backups, schedules and restore."
  >
      <p v-if="offsite" class="fc-muted text-body-2 mb-4">
        Database dumps stream to the <strong>{{ offsite.bucket }}</strong> bucket
        at {{ offsite.endpoint }}, with no copy kept on this server; the bucket's
        own retention thins old dumps. Images and attachments go to the same
        bucket's <code>media/</code> folder, below.
      </p>
      <p v-else class="fc-muted text-body-2 mb-4">
        Database dumps are written to <code>/config/backups/</code> on this
        server; tag one to keep it past Keep last. Images and attachments are
        backed up only to an off-site destination: set one up above to back up
        the whole library, database included, off this server.
      </p>

      <v-alert
        v-if="store.lastError"
        type="warning" variant="tonal" density="compact" class="mb-3"
      >
        {{ store.lastError }}
      </v-alert>

      <!-- Whether the backups are keeping up: the same verdict as the Backups
           row on the System tab and the dot beside the brand. -->
      <v-alert
        v-if="backupPart && backupPart.state !== 'ok'"
        type="warning" variant="tonal" density="compact" class="mb-3"
      >{{ backupPart.detail }}.</v-alert>
      <div
        v-else-if="backupPart" class="d-flex align-center text-body-2 mb-3"
        style="font-variant-numeric: tabular-nums;"
      >
        <v-icon size="small" color="success" class="mr-2">mdi-check-circle</v-icon>
        {{ backupPart.detail }}<template v-if="newestDump?.size_bytes">,
          {{ humanBytes(newestDump.size_bytes) }}</template>.
      </div>

      <!-- Database section -->
      <h3 class="fc-section-title">Database</h3>
      <div class="fc-settings-row mb-3">
        <v-switch
          :model-value="settings.backup_db_nightly_enabled"
          color="accent" density="compact" hide-details
          label="Nightly"
          @update:model-value="onSettingChange('backup_db_nightly_enabled', $event)"
        />
        <v-text-field
          :model-value="settings.backup_db_nightly_hour_utc"
          label="Hour (UTC)" type="number" min="0" max="23"
          density="compact" hide-details style="max-width: 110px;"
          @update:model-value="onSettingChange('backup_db_nightly_hour_utc', Number($event))"
        />
        <v-text-field
          :model-value="settings.backup_db_keep_last_n"
          label="Keep last" type="number" min="1" max="365"
          density="compact" hide-details style="max-width: 110px;"
          @update:model-value="onSettingChange('backup_db_keep_last_n', Number($event))"
        />
      </div>
      <p v-if="offsite" class="fc-muted text-caption mb-3">
        Nightly sends the database, then any new images and attachments. Keep
        last applies to this list and to any dumps still on this server.
      </p>
      <v-btn
        color="accent" variant="flat" rounded="pill"
        prepend-icon="mdi-database-arrow-up" class="mb-3"
        :loading="dbTriggering"
        @click="onTrigger('db')"
      >Run DB backup now</v-btn>

      <BackupRunsTable
        :runs="store.dbRuns"
        @restore="onRestore"
        @delete="onDelete"
        @tag="onTag"
        @test="(r) => testSection?.start({ runId: r.id })"
      />

      <v-divider class="my-4" />

      <BackupTestSection ref="testSection" :bucket="offsite?.bucket || ''" @started="pollOnce" />

      <v-divider class="my-4" />

      <!-- Off-site: images and attachments as one file per fingerprint -->
      <template v-if="offsite">
        <h3 class="fc-section-title">Images and attachments</h3>
        <p class="fc-muted text-body-2 mb-2">
          Each file goes to the bucket's <code>media/</code> folder once, named by
          its fingerprint, and the bucket checks it against the fingerprint taken
          at import. Only files not sent yet go in each run. With Nightly on, they
          follow the database dump every night.
        </p>
        <div v-if="coverage" class="mb-3">
          <div class="text-body-2 mb-1" style="font-variant-numeric: tabular-nums;">
            {{ coverage.files_sent.toLocaleString() }} of
            {{ coverage.files_total.toLocaleString() }} files in the bucket
            ({{ humanBytes(coverage.bytes_sent) }} of {{ humanBytes(coverage.bytes_total) }})
          </div>
          <v-progress-linear
            :model-value="coveragePct" color="accent" height="6" rounded
          />
        </div>
        <v-btn
          color="accent" variant="flat" rounded="pill"
          prepend-icon="mdi-cloud-upload-outline" class="mb-3"
          :loading="mediaTriggering" :disabled="mediaRunning"
          @click="onTrigger('media')"
        >Send new files now</v-btn>
        <span v-if="mediaRunning" class="text-caption fc-muted ml-2">
          A run is going: {{ runningSent.toLocaleString() }} files
          ({{ humanBytes(runningMedia.size_bytes || 0) }}) sent so far.
        </span>
        <p class="fc-muted text-caption mb-2" style="font-variant-numeric: tabular-nums;">
          {{ lastCheckLine }}
        </p>
        <BackupRunsTable :runs="store.mediaRuns" />

        <v-divider class="my-4" />

        <!-- Off-site: restoring this install from the bucket -->
        <h3 class="fc-section-title">Restore from the bucket</h3>
        <p class="fc-muted text-body-2 mb-2">
          Replace this install's database with one of the bucket's dumps, then
          fetch every image and attachment back to where it belongs, each
          checked against its fingerprint as it arrives. The database being
          replaced is saved to the bucket first, so a restore can be undone.
          Account logins aren't in the backup: sign in to each again afterwards.
        </p>
        <p class="fc-muted text-body-2 mb-2">
          To repair a library that lost files, fetch only what's missing from
          disk; the database stays as it is.
        </p>
        <div class="fc-settings-row mb-3">
          <v-btn
            color="warning" variant="tonal" rounded="pill"
            prepend-icon="mdi-database-arrow-down"
            :disabled="anyGoing" :loading="dumpsLoading"
            @click="openDumps"
          >Choose a dump…</v-btn>
          <v-btn
            variant="tonal" rounded="pill"
            prepend-icon="mdi-cloud-download-outline"
            :disabled="anyGoing" :loading="fetchTriggering"
            @click="onFetchMissing"
          >Fetch missing files</v-btn>
        </div>
        <v-alert
          v-if="restoreDispatched || runningRestore"
          type="info" variant="tonal" density="compact" class="mb-3"
        >
          <template v-if="runningRestore?.manifest?.phase === 'files'">
            Fetching files: {{ restoreLine(runningRestore.manifest) }}.
          </template>
          <template v-else>
            Restoring the database. While it loads, this page may stop answering
            for a few minutes; it comes back on its own.
          </template>
        </v-alert>
        <BackupRunsTable :runs="store.restoreRuns" empty-text="No restores yet." />

        <DumpPickerDialog
          v-model="dumpsOpen" action="restore"
          :bucket="offsite.bucket" :dumps="dumps" :error="dumpsError"
          @pick="onPickDump"
        />
      </template>

    <BackupConfirmModal
      v-model="confirmOpen"
      :action="confirmAction"
      :kind="confirmKind"
      :run-id="confirmRunId"
      :description="confirmDescription"
      :expected-token-override="confirmToken"
      @confirm="onConfirmSubmit"
    />
  </MaintenanceTile>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'

import { useBackupStore } from '../../stores/backup.js'
import { useSystemHealthStore } from '../../stores/systemHealth.js'
import BackupConfirmModal from '../modal/DestructiveConfirmModal.vue'
import MaintenanceTile from '../common/MaintenanceTile.vue'
import { humanBytes } from '../../utils/bytes.js'
import { formatDumpTime, formatRelative } from '../../utils/date.js'
import BackupRunsTable from './BackupRunsTable.vue'
import BackupTestSection from './BackupTestSection.vue'
import DumpPickerDialog from './DumpPickerDialog.vue'

const store = useBackupStore()
const healthStore = useSystemHealthStore()

// The server's verdict on the backups; absent when none are set up.
const backupPart = computed(() => healthStore.parts.find((p) => p.key === 'backup'))
const newestDump = computed(() => store.dbRuns.find((r) => r.status === 'ok'))

// The weekly check of the bucket against what was sent.
const lastCheckLine = computed(() => {
  const r = store.reconcileRuns.find((x) => x.status !== 'running')
  if (!r) return 'The bucket is checked against what was sent once a week; no check has run yet.'
  const when = formatRelative(r.finished_at || r.started_at)
  if (r.status === 'error') return `The last bucket check (${when}) failed: ${r.error}`
  const n = (k) => (r.manifest?.[k] || 0).toLocaleString()
  const missing = r.manifest?.dropped
    ? `${n('dropped')} missing, sent again by the next run`
    : 'none missing'
  return `Bucket checked ${when}: ${n('listed')} files there, ${missing}.`
})

const settings = computed(() => store.settings || {
  backup_db_nightly_enabled: false,
  backup_db_nightly_hour_utc: 3,
  backup_db_keep_last_n: 14,
})

// The off-site destination, once it is fully set up: database dumps go there.
const offsite = computed(() => (
  store.destination?.configured ? store.destination : null
))

const coverage = computed(() => store.mediaCoverage)
const coveragePct = computed(() => {
  const c = coverage.value
  return c && c.files_total ? (100 * c.files_sent) / c.files_total : 0
})
const runningMedia = computed(() => store.mediaRuns.find((r) => r.status === 'running'))
const mediaRunning = computed(() => Boolean(runningMedia.value))
const runningSent = computed(() => runningMedia.value?.manifest?.sent || 0)

const mediaTriggering = ref(false)
const dbTriggering = ref(false)
const confirmOpen = ref(false)
const confirmAction = ref('restore')
const confirmKind = ref('db')
const confirmRunId = ref(0)
const confirmDescription = ref('')
const confirmToken = ref('')

// Restoring from the bucket.
const runningRestore = computed(() => store.restoreRuns.find((r) => r.status === 'restoring'))
const anyGoing = computed(() => Boolean(
  runningRestore.value || mediaRunning.value
  || store.dbRuns.some((r) => r.status === 'running'),
))
const restoreDispatched = ref(false)
const dumpsOpen = ref(false)
const dumpsLoading = ref(false)
const dumpsError = ref('')
const dumps = ref([])
const pickedDump = ref(null)
const fetchTriggering = ref(false)
const testSection = ref(null)
// The notice that a restore was asked for stays up until its run is over.
watch(runningRestore, (now, before) => {
  if (before && !now) restoreDispatched.value = false
})

function restoreLine(m) {
  const n = (k) => (m?.[k] || 0).toLocaleString()
  return `${n('restored')} restored, ${n('copied')} copied from a duplicate, `
    + `${n('present')} already there, ${n('missing')} not in the bucket, ${n('failed')} failed`
}

async function openDumps() {
  dumpsLoading.value = true
  dumpsError.value = ''
  try {
    dumps.value = await store.listOffsiteDumps()
  } catch (e) {
    dumps.value = []
    dumpsError.value = e.message
  } finally {
    dumpsLoading.value = false
    dumpsOpen.value = true
  }
}

function onPickDump(d) {
  pickedDump.value = d
  dumpsOpen.value = false
  confirmAction.value = 'restore'
  confirmKind.value = 'offsite'
  confirmRunId.value = ''
  confirmToken.value = d.confirm
  confirmDescription.value = (
    `Replaces this install's database with the dump taken ${formatDumpTime(d.ts)}, `
    + 'then fetches the library\'s files from the bucket.'
  )
  confirmOpen.value = true
}

async function onFetchMissing() {
  fetchTriggering.value = true
  try {
    await store.fetchMissingFiles()
    pollOnce()
  } catch {
    // store.lastError is shown above.
  } finally {
    fetchTriggering.value = false
  }
}

let pollId = null
let polls = 0
// Coverage counts every library file, so it refreshes every sixth poll
// (30 s) rather than with the run lists.
const COVERAGE_EVERY = 6
function pollOnce() {
  if (document.hidden) return
  store.loadRuns('db')
  store.loadRuns('test')
  if (offsite.value) {
    store.loadRuns('media')
    store.loadRuns('restore')
    if (polls++ % COVERAGE_EVERY === 0) {
      store.loadMediaCoverage()
      store.loadRuns('reconcile')
    }
  }
}

onMounted(() => {
  store.loadSettings()
  healthStore.refresh()
  if (!store.destination) store.loadDestination().catch(() => {})
  pollOnce()
  pollId = setInterval(pollOnce, 5000)
})
onUnmounted(() => {
  if (pollId) { clearInterval(pollId); pollId = null }
})

async function onTrigger(kind) {
  const triggeringRef = { db: dbTriggering, media: mediaTriggering }[kind]
  triggeringRef.value = true
  try {
    await store.triggerBackup(kind)
    pollOnce()
    healthStore.refresh()
  } finally {
    triggeringRef.value = false
  }
}

async function onSettingChange(field, value) {
  await store.patchSettings({ [field]: value })
}

function _openConfirm(action, run) {
  confirmAction.value = action
  confirmKind.value = run.kind
  confirmRunId.value = run.id
  confirmToken.value = ''
  confirmDescription.value = (
    action === 'restore'
      ? `Source artifact: ${run.sql_path}`
      : 'Removes the BackupRun row and unlinks the artifact files.'
  )
  confirmOpen.value = true
}

function onRestore(run) { _openConfirm('restore', run) }
function onDelete(run) { _openConfirm('delete', run) }

async function onTag(run) {
  const next = prompt(
    `Tag for backup #${run.id} (blank to clear):`,
    run.tag || '',
  )
  if (next === null) return
  await store.setTag(run.id, next.trim() || null)
  pollOnce()
}

async function onConfirmSubmit(token) {
  try {
    if (confirmKind.value === 'offsite') {
      await store.restoreFromOffsite(pickedDump.value.key, token)
      restoreDispatched.value = true
    } else if (confirmAction.value === 'restore') {
      await store.restore(confirmRunId.value, token)
    } else {
      await store.deleteRun(confirmRunId.value, token)
    }
    pollOnce()
  } catch {
    // store.lastError already updated; surfaced in v-alert above.
  }
}
</script>

<style scoped>
.fc-backup-card { border-radius: 8px; }
.fc-section-title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 16px; font-weight: 500;
  color: rgb(var(--v-theme-on-surface));
  margin-bottom: 8px;
}
.fc-settings-row {
  display: flex; gap: 12px; align-items: center; flex-wrap: wrap;
}
</style>
