import { defineStore } from 'pinia'
import { ref } from 'vue'

import { useApi } from '../composables/useApi.js'

// Both halves, never one. Saturation alone is a lane
// doing its job; a long-running task alone may be the only thing on a lane
// with slots to spare. Only together do they mean "nothing else on this lane
// can start", which is the thing worth interrupting someone about.
//
// The operator asked for this to TRIGGER growth. It reports instead: a long
// task does not finish sooner because the lane gained a slot, so autoscaling
// on it would spend memory to change nothing. Exported rather than left in
// the card so the AND is pinned by a test — a warning that fires on half the
// condition is a warning people learn to ignore.
export const LANE_STUCK_MINUTES = 15

export function laneStuckFor(lane) {
  const mins = lane?.oldest_running_minutes
  if (mins === null || mins === undefined || mins < LANE_STUCK_MINUTES) return null
  // Unknown is not busy: a lane nothing answered for has no live reading to
  // call saturated, and `pool` of 0 or null is not a full pool.
  if (!lane.live?.present || !lane.live.pool) return null
  if (lane.live.active < lane.live.pool) return null
  if (mins < 120) return `${mins} minutes`
  return `${Math.floor(mins / 60)} hours`
}

export const useSystemActivityStore = defineStore('systemActivity', () => {
  const api = useApi()

  // Live polled state.
  const queues = ref(null)       // { queues: {name: depth|null}, fetched_at }
  const workers = ref(null)      // { workers: {hostname: {...}}, fetched_at }
  const recentRuns = ref([])   // last-60s rows (for Overview summary)
  const failures = ref(null)     // { recent, count_by_type, since }

  // Worker lanes: the configured slots joined to the live
  // pool. Lives here rather than in its own store because it is the same
  // domain the queues and workers above describe — a second store polling
  // /api/system/* would be two things to keep in step.
  const lanes = ref(null)        // { lanes: [...], fetched_at }

  // Paginated runs (Activity tab "All recent activity" pane).
  const runs = ref([])
  const runsCursor = ref(null)
  const runsHasMore = ref(false)
  const runsFilter = ref({ queue: null, status: null, task: null, limit: 50 })

  const loading = ref({
    queues: false, workers: false, runs: false, failures: false, lanes: false,
  })
  const lastError = ref(null)

  async function loadQueues() {
    loading.value.queues = true
    lastError.value = null
    try {
      queues.value = await api.get('/api/system/activity/queues')
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value.queues = false
    }
  }

  async function loadWorkers() {
    loading.value.workers = true
    lastError.value = null
    try {
      workers.value = await api.get('/api/system/activity/workers')
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value.workers = false
    }
  }

  async function loadLanes() {
    loading.value.lanes = true
    lastError.value = null
    try {
      lanes.value = await api.get('/api/system/workers')
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value.lanes = false
    }
  }

  // Change one lane, and PATCH the row from the reply.
  //
  // It refetched until 2026-09-23, on the reasoning that the server's whole
  // table beats a local guess. The cost of that was the operator's:
  //
  //   "something about changing the cap number is blocking to the website...
  //    it shouldn't be" / "the change should be queued so that it isn't
  //    blocking of the webui or the system itself. we shouldn't have to wait
  //    for the validation live."
  //
  // GET /api/system/workers costs a celery inspect — an eleven-second budget
  // — so every press of `+` disabled the stepper until a broker round trip
  // the press did not need had finished. The endpoint now answers as soon as
  // the cap is stored and tells the lane separately.
  //
  // Only the three fields the reply actually decides are copied. The live
  // columns (pool, active, pending) are measurements this reply does not
  // carry and must not invent — the 15s poller brings them, a beat behind,
  // which is what they are anyway.
  //
  // Deliberately NOT swallowing the error: a refused value (400) carries the
  // sentence explaining why, and the card shows it. Returning null on failure
  // would leave the operator with a control that silently did nothing.
  async function setLane(name, fields) {
    const reply = await api.post(`/api/system/workers/${name}`, { body: fields })
    const row = lanes.value?.lanes?.find((l) => l.name === name)
    if (row && reply) {
      if (reply.slots_cap !== undefined) row.slots_cap = reply.slots_cap
      if (reply.ceiling !== undefined) row.ceiling = reply.ceiling
      if (reply.enabled !== undefined) row.enabled = reply.enabled
    }
    return reply
  }

  async function loadRecentRuns() {
    // Used by the Overview summary card: pull last 60s of runs to compute
    // per-queue ok/err counts. One call covers all queues; UI groups.
    try {
      const body = await api.get('/api/system/activity/runs', {
        params: { limit: 200 },
      })
      recentRuns.value = body.runs || []
    } catch (e) {
      lastError.value = e.message
    }
  }

  async function loadRuns({ reset = false } = {}) {
    loading.value.runs = true
    lastError.value = null
    try {
      const params = { limit: runsFilter.value.limit }
      if (runsFilter.value.queue) params.queue = runsFilter.value.queue
      if (runsFilter.value.status) params.status = runsFilter.value.status
      if (runsFilter.value.task) params.task = runsFilter.value.task
      if (!reset && runsCursor.value) params.before_id = runsCursor.value
      const body = await api.get('/api/system/activity/runs', { params })
      runs.value = reset ? body.runs : [...runs.value, ...body.runs]
      runsCursor.value = body.next_cursor
      runsHasMore.value = body.next_cursor !== null
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value.runs = false
    }
  }

  async function loadFailures() {
    loading.value.failures = true
    lastError.value = null
    try {
      failures.value = await api.get('/api/system/activity/failures')
    } catch (e) {
      lastError.value = e.message
    } finally {
      loading.value.failures = false
    }
  }

  function setFilter(filter) {
    runsFilter.value = { ...runsFilter.value, ...filter }
  }

  // One-call rollup for the always-on TopNav pipeline indicator:
  // { scheduler, queues, queued_total, running, failing }.
  const summary = ref(null)
  async function loadSummary() {
    try {
      summary.value = await api.get('/api/system/activity/summary')
    } catch (e) {
      lastError.value = e.message
    }
    return summary.value
  }

  return {
    queues, workers, recentRuns, failures, summary, lanes,
    runs, runsCursor, runsHasMore, runsFilter,
    loading, lastError,
    loadQueues, loadWorkers, loadRecentRuns, loadLanes, setLane,
    loadRuns, loadFailures, loadSummary, setFilter,
  }
})
