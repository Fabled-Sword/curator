import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'
import { useAsyncAction } from '../composables/useAsyncAction.js'
import { toast } from '../utils/toast.js'

// Backs Browse → Unnamed characters: groups of untagged pictures whose figures
// look like one character. Each group arrives with its next batch to review
// (at most `batchSize` pictures). Naming tags only the pictures of that batch
// the operator kept; the group then comes back with its next batch, already
// named, until none are left.
export const useCharacterProposalsStore = defineStore('characterProposals', () => {
  const api = useApi()
  const proposals = ref([])
  const total = ref(0)
  const batchSize = ref(30)
  const hasMore = ref(false)
  const { loading, error, run } = useAsyncAction({ errorAs: 'message' })
  const PAGE = 10

  async function fetchPage(offset) {
    const body = await api.get('/api/characters/proposals', { params: { offset, limit: PAGE } })
    total.value = body.total
    batchSize.value = body.batch_size
    return body.proposals || []
  }

  async function load() {
    await run(async () => {
      const rows = await fetchPage(0)
      proposals.value = rows
      hasMore.value = rows.length === PAGE
    })
  }

  async function loadMore() {
    if (loading.value || !hasMore.value) return
    await run(async () => {
      // Offset counts open groups on the server, which naming or dismissing
      // removes; the ones already shown are skipped by id.
      const rows = await fetchPage(proposals.value.length)
      const seen = new Set(proposals.value.map(p => p.id))
      proposals.value = [...proposals.value, ...rows.filter(p => !seen.has(p.id))]
      hasMore.value = rows.length === PAGE
    })
  }

  // Replace a group with its next batch, or drop it once nothing is left.
  async function refreshOne(id) {
    let next = null
    try {
      next = await api.get(`/api/characters/proposals/${id}`)
    } catch {
      next = null
    }
    if (!next) { drop(id); return }
    proposals.value = proposals.value.map(p => (p.id === id ? next : p))
  }

  async function name(id, { tagId, name, fandomId, imageIds, leftOut }) {
    try {
      const out = await api.post(`/api/characters/proposals/${id}/name`, {
        body: {
          tag_id: tagId ?? null, name: name ?? null, fandom_id: fandomId ?? null,
          image_ids: imageIds, left_out: leftOut,
        }
      })
      const rest = out.remaining ? ` · ${out.remaining} more to review` : ''
      toast({ text: `Tagged ${out.tagged} as ${out.tag.name}${rest}`, type: 'success' })
      if (out.status === 'pending') await refreshOne(id)
      else drop(id)
      return out
    } catch (e) {
      toast({ text: `Could not name the group: ${e.message}`, type: 'error' })
      return null
    }
  }

  function drop(id) {
    proposals.value = proposals.value.filter(p => p.id !== id)
    total.value = Math.max(0, total.value - 1)
  }

  async function dismiss(id) {
    try {
      await api.post(`/api/characters/proposals/${id}/dismiss`, {})
      drop(id)
    } catch (e) {
      toast({ text: `Couldn't close the group: ${e.message}`, type: 'error' })
    }
  }

  return { proposals, total, batchSize, hasMore, loading, error, load, loadMore, name, dismiss }
})
