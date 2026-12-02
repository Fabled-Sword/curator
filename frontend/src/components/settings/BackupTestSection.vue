<template>
  <div>
    <h3 class="fc-section-title">Test a backup</h3>
    <p class="fc-muted text-body-2 mb-2">
      Load a database dump into a separate, temporary database, check that every
      table came back with the rows it held when the dump was taken, and bring it
      up to this version. The temporary database is then deleted. This install's
      database and library aren't touched.
      <template v-if="store.databaseBytes">
        It needs about {{ humanBytes(store.databaseBytes) }} free on the
        database's disk while it runs.
      </template>
    </p>
    <div class="fc-settings-row mb-3">
      <v-btn
        color="accent" variant="tonal" rounded="pill"
        prepend-icon="mdi-database-check-outline"
        :disabled="blocked || (!bucket && !newestLocal)" :loading="starting"
        @click="startNewest"
      >Test the newest dump</v-btn>
      <v-btn
        v-if="bucket"
        variant="text" rounded="pill"
        :disabled="blocked" :loading="dumpsLoading"
        @click="openDumps"
      >Choose a dump…</v-btn>
    </div>

    <v-alert
      v-if="running || dispatched"
      type="info" variant="tonal" density="compact" class="mb-3"
    >
      Testing the dump<template v-if="running?.manifest?.dump?.ts">
        taken {{ formatDumpTime(running.manifest.dump.ts) }}</template>:
      {{ phaseText }}.
    </v-alert>

    <!-- The newest finished test: its verdict, and every table on request. -->
    <div v-if="last" class="mb-3">
      <div class="d-flex align-start text-body-2">
        <v-icon
          size="small" class="mr-2 mt-1"
          :color="last.status === 'ok' ? 'success' : 'error'"
        >{{ last.status === 'ok' ? 'mdi-check-circle' : 'mdi-close-circle' }}</v-icon>
        <div>
          <strong>Last test</strong>
          ({{ formatRelative(last.finished_at) }}<template v-if="last.manifest?.dump?.ts">,
            dump taken {{ formatDumpTime(last.manifest.dump.ts) }}</template>):
          {{ last.manifest?.summary || last.error }}
          <div v-if="upgradeLine" class="text-caption fc-muted">{{ upgradeLine }}</div>
        </div>
      </div>
      <v-btn
        v-if="tables.length"
        size="x-small" variant="text" class="mt-1"
        :append-icon="showTables ? 'mdi-chevron-up' : 'mdi-chevron-down'"
        @click="showTables = !showTables"
      >{{ showTables ? 'Hide' : 'Show' }} each table</v-btn>
      <v-table v-if="showTables" density="compact" class="fc-test-tables mt-1">
        <thead>
          <tr>
            <th>Table</th>
            <th class="text-right">In the dump</th>
            <th class="text-right">Restored</th>
            <th class="text-right">Live now</th>
          </tr>
        </thead>
        <tbody>
          <tr
            v-for="t in tables" :key="t.table"
            :class="{ 'text-error': mismatched.has(t.table) }"
          >
            <td><code>{{ t.table }}</code></td>
            <td class="text-right">{{ num(t.dump) }}</td>
            <td class="text-right">{{ num(t.restored) }}</td>
            <td class="text-right fc-muted">{{ num(t.live) }}</td>
          </tr>
        </tbody>
      </v-table>
    </div>

    <BackupRunsTable :runs="store.testRuns" :actions="false" empty-text="No tests yet." />

    <DumpPickerDialog
      v-if="bucket"
      v-model="dumpsOpen" action="test"
      :bucket="bucket" :dumps="dumps" :error="dumpsError"
      @pick="onPick"
    />
  </div>
</template>

<script setup>
import { computed, ref, watch } from 'vue'

import { useBackupStore } from '../../stores/backup.js'
import { humanBytes } from '../../utils/bytes.js'
import { formatDumpTime, formatRelative } from '../../utils/date.js'
import BackupRunsTable from './BackupRunsTable.vue'
import DumpPickerDialog from './DumpPickerDialog.vue'

const props = defineProps({
  // The off-site bucket's name when one is set up; otherwise the dumps on
  // this server are tested.
  bucket: { type: String, default: '' },
})
const emit = defineEmits(['started'])

const store = useBackupStore()

const running = computed(() => store.testRuns.find((r) => r.status === 'running'))
const last = computed(() => store.testRuns.find((r) => r.status !== 'running'))
const restoring = computed(() => store.restoreRuns.some((r) => r.status === 'restoring'))
const blocked = computed(() => Boolean(running.value || restoring.value))
const newestLocal = computed(() => store.dbRuns.find((r) => r.status === 'ok' && !r.offsite))

const PHASES = {
  fetching: 'downloading it from the bucket',
  loading: 'loading it into a temporary database',
  comparing: 'counting every table',
  upgrading: 'bringing it up to this version',
}
const phaseText = computed(() => PHASES[running.value?.manifest?.phase] || 'starting')

const tables = computed(() => last.value?.manifest?.tables || [])
const mismatched = computed(() => new Set(last.value?.manifest?.mismatched || []))
const showTables = ref(false)
const upgradeLine = computed(() => {
  const m = last.value?.manifest
  if (!m?.alembic_now) return ''
  return m.alembic_dump === m.alembic_now
    ? 'Its schema is already this version\'s.'
    : `Its schema was brought up from ${m.alembic_dump || 'none'} to ${m.alembic_now}.`
})

function num(n) {
  return n == null ? '—' : n.toLocaleString()
}

// "Testing…" shows from the click until the run appears.
const dispatched = ref(false)
watch(running, (now) => { if (now) dispatched.value = false })

const starting = ref(false)
async function start(what) {
  starting.value = true
  try {
    await store.testDump(what)
    dispatched.value = true
    emit('started')
  } catch {
    // store.lastError is shown on the card.
  } finally {
    starting.value = false
  }
}
function startNewest() {
  start(props.bucket ? {} : { runId: newestLocal.value.id })
}

const dumpsOpen = ref(false)
const dumpsLoading = ref(false)
const dumpsError = ref('')
const dumps = ref([])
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
function onPick(d) {
  dumpsOpen.value = false
  start({ key: d.key })
}

defineExpose({ start })
</script>

<style scoped>
.fc-section-title {
  font-family: 'Fraunces', Georgia, serif;
  font-size: 16px; font-weight: 500;
  color: rgb(var(--v-theme-on-surface));
  margin-bottom: 8px;
}
.fc-settings-row {
  display: flex; gap: 12px; align-items: center; flex-wrap: wrap;
}
.fc-test-tables { background: transparent; font-variant-numeric: tabular-nums; }
</style>
