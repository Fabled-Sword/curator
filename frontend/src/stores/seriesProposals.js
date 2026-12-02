import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { useApi } from '../composables/useApi.js'
import { useAsyncAction } from '../composables/useAsyncAction.js'
import { toast } from '../utils/toast.js'

// Backs the "New series" list on Series → Suggestions: series Curator found
// in an artist's post titles. Each proposal carries its posts in reading
// order; the operator can rename it, leave posts out, reorder them, and make
// it a series, or dismiss it so it is not proposed again.
export const useSeriesProposalsStore = defineStore('seriesProposals', () => {
  const api = useApi()
  const proposals = ref([])
  const autojoin = ref(true)
  const { loading, error, run } = useAsyncAction({ errorAs: 'message' })

  const artists = computed(() => {
    const seen = new Map()
    for (const p of proposals.value) {
      const a = seen.get(p.artist_id) || { id: p.artist_id, name: p.artist_name, count: 0 }
      a.count += 1
      seen.set(p.artist_id, a)
    }
    return [...seen.values()].sort((a, b) => b.count - a.count || a.name.localeCompare(b.name))
  })

  async function load() {
    await run(async () => {
      const body = await api.get('/api/series/proposals')
      proposals.value = body.proposals || []
    })
  }

  async function loadSettings() {
    const s = await api.get('/api/settings/import')
    autojoin.value = s.series_autojoin_enabled
  }

  async function setAutojoin(v) {
    autojoin.value = v
    await api.patch('/api/settings/import', { body: { series_autojoin_enabled: v } })
  }

  function drop(id) {
    proposals.value = proposals.value.filter(p => p.id !== id)
  }

  async function accept(id, { name, postIds }) {
    try {
      const out = await api.post(`/api/series/proposals/${id}/accept`, {
        body: { name, post_ids: postIds }
      })
      drop(id)
      toast({ text: `Made “${out.name}” — ${out.pages} pages`, type: 'success' })
      return out
    } catch (e) {
      toast({ text: `Could not make the series: ${e.message}`, type: 'error' })
      return null
    }
  }

  async function dismiss(id) {
    try {
      await api.post(`/api/series/proposals/${id}/dismiss`, {})
      drop(id)
    } catch (e) {
      toast({ text: `Dismiss failed: ${e.message}`, type: 'error' })
    }
  }

  async function dismissArtist(artistId) {
    try {
      const out = await api.post(`/api/series/proposals/dismiss-artist/${artistId}`, {})
      proposals.value = proposals.value.filter(p => p.artist_id !== artistId)
      toast({ text: `Dismissed ${out.dismissed} proposals`, type: 'info' })
    } catch (e) {
      toast({ text: `Dismiss failed: ${e.message}`, type: 'error' })
    }
  }

  async function scan() {
    await api.post('/api/series/proposals/scan', {})
  }

  return {
    proposals, artists, autojoin, loading, error,
    load, loadSettings, setAutojoin, accept, dismiss, dismissArtist, scan
  }
})
