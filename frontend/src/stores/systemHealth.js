import { defineStore } from 'pinia'
import { computed, ref } from 'vue'

import { useApi } from '../composables/useApi.js'

// Whole-stack health: is every part of Fabled Curator running?
//
// Distinct from `system.js`, which polls /api/health — a no-DB liveness check
// that only proves the web container is serving. That endpoint answers "can I
// reach the API"; this one answers "is anything broken", which is the question
// a green dot beside the brand was already being read as answering.
//
// Also distinct from `systemActivity.js`, which is about what the pipeline is
// DOING — queue depths, running tasks, failures. Running and alive are
// different questions and they fail independently: a perfectly idle stack with
// a dead worker looks identical to a healthy one on the activity surfaces.
export const useSystemHealthStore = defineStore('systemHealth', () => {
  const api = useApi()

  const overall = ref(null)      // null until the first answer: unknown ≠ ok
  const parts = ref([])
  const checkedAt = ref(null)
  const thresholds = ref(null)   // server-owned, so the UI keeps no second copy
  const lastError = ref(null)

  async function refresh() {
    try {
      const body = await api.get('/api/system/health')
      overall.value = body.overall
      parts.value = body.parts || []
      checkedAt.value = body.checked_at
      thresholds.value = body.thresholds || null
      lastError.value = null
    } catch (e) {
      // The endpoint is built never to fail because a dependency failed, so a
      // throw here means the API itself is unreachable — which is its own kind
      // of unhealthy and must not be shown as "ok".
      lastError.value = e.message
      overall.value = 'unknown'
    }
    return overall.value
  }

  // The parts worth naming in a tooltip — everything that is not ok, worst
  // first. The endpoint already sorts that way.
  const problems = computed(() => parts.value.filter(p => p.state !== 'ok'))

  return { overall, parts, checkedAt, thresholds, lastError, problems, refresh }
})
