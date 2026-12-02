import { defineStore } from 'pinia'
import { ref } from 'vue'

import { useApi } from '../composables/useApi.js'

export const useBackupStore = defineStore('backup', () => {
  const api = useApi()

  const dbRuns = ref([])
  const mediaRuns = ref([])
  const restoreRuns = ref([])
  // The weekly check of the bucket against what was sent.
  const reconcileRuns = ref([])
  // Test restores: a dump loaded into a temporary database and checked.
  const testRuns = ref([])
  const settings = ref(null)
  const loading = ref({
    dbRuns: false, mediaRuns: false, restoreRuns: false,
    reconcileRuns: false, testRuns: false, settings: false,
  })
  const lastError = ref(null)
  const RUNS = {
    db: dbRuns, media: mediaRuns, restore: restoreRuns,
    reconcile: reconcileRuns, test: testRuns,
  }

  async function loadRuns(kind) {
    const targetRef = RUNS[kind]
    const loadingKey = `${kind}Runs`
    loading.value[loadingKey] = true
    lastError.value = null
    try {
      const body = await api.get('/api/system/backup/runs', {
        params: { kind, limit: 50 },
      })
      targetRef.value = body.runs || []
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value[loadingKey] = false
    }
  }

  async function triggerBackup(kind, tag = null) {
    lastError.value = null
    try {
      await api.post(`/api/system/backup/${kind}`, {
        body: tag ? { tag } : {},
      })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  async function restore(runId, confirm) {
    lastError.value = null
    try {
      await api.post(`/api/system/backup/runs/${runId}/restore`, {
        body: { confirm },
      })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  async function deleteRun(runId, confirm) {
    lastError.value = null
    try {
      await api.delete(`/api/system/backup/runs/${runId}`, {
        body: { confirm },
      })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  async function setTag(runId, tag) {
    lastError.value = null
    try {
      await api.patch(`/api/system/backup/runs/${runId}`, {
        body: { tag },
      })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  async function loadSettings() {
    loading.value.settings = true
    lastError.value = null
    try {
      settings.value = await api.get('/api/system/backup/settings')
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value.settings = false
    }
  }

  async function patchSettings(patch) {
    lastError.value = null
    try {
      settings.value = await api.patch('/api/system/backup/settings', {
        body: patch,
      })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  // Off-site destination (an S3 bucket). The secret key goes up but never
  // comes back: the server answers `secret_set` instead.
  const destination = ref(null)

  async function loadDestination() {
    destination.value = await api.get('/api/system/backup/destination')
    return destination.value
  }

  async function saveDestination(fields) {
    destination.value = await api.patch('/api/system/backup/destination', { body: fields })
    return destination.value
  }

  async function removeDestination() {
    destination.value = await api.delete('/api/system/backup/destination')
    return destination.value
  }

  // Resolves to {ok, message}; an unreachable bucket is a result, not a throw.
  async function testDestination(fields) {
    return api.post('/api/system/backup/destination/test', { body: fields })
  }

  // How much of the library is in the off-site bucket:
  // {configured, files_total, files_sent, bytes_total, bytes_sent}.
  const mediaCoverage = ref(null)

  async function loadMediaCoverage() {
    try {
      mediaCoverage.value = await api.get('/api/system/backup/media')
    } catch (e) {
      lastError.value = e.message
    }
  }

  // Restoring from the bucket. Dumps arrive newest first, each with the
  // `confirm` text a restore of it asks for, and `counted` when its row
  // counts were recorded beside it.
  // How big the live database is: a test restore needs about that much free
  // space on the database's disk while it runs.
  const databaseBytes = ref(null)

  async function listOffsiteDumps() {
    const body = await api.get('/api/system/backup/offsite/dumps')
    databaseBytes.value = body.database_bytes ?? null
    return body.dumps || []
  }

  // Test a dump without touching this install: from the bucket by key (the
  // newest when null), or one kept on this server by its run id.
  async function testDump({ key = null, runId = null } = {}) {
    lastError.value = null
    try {
      if (runId != null) {
        await api.post(`/api/system/backup/runs/${runId}/test`, { body: {} })
      } else {
        await api.post('/api/system/backup/offsite/test', { body: key ? { key } : {} })
      }
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  async function restoreFromOffsite(key, confirm) {
    lastError.value = null
    try {
      await api.post('/api/system/backup/offsite/restore', { body: { key, confirm } })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  async function fetchMissingFiles() {
    lastError.value = null
    try {
      await api.post('/api/system/backup/offsite/fetch-files', { body: {} })
    } catch (e) {
      lastError.value = e.message
      throw e
    }
  }

  return {
    dbRuns, mediaRuns, restoreRuns, reconcileRuns, testRuns,
    mediaCoverage, loadMediaCoverage,
    listOffsiteDumps, databaseBytes, restoreFromOffsite, fetchMissingFiles, testDump,
    settings, loading, lastError,
    loadRuns, triggerBackup, restore, deleteRun, setTag,
    loadSettings, patchSettings,
    destination, loadDestination, saveDestination, removeDestination, testDestination,
  }
})
