import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'
import { toast } from '../utils/toast.js'

// Tag suggestions shown on the gallery's tiles, so pictures can be tagged
// from the grid without opening each one. Fetched for the tiles on screen, a
// chunk at a time, and kept until the gallery's result set changes.
const CHUNK = 25

export const useGallerySuggestionsStore = defineStore('gallerySuggestions', () => {
  const api = useApi()
  const byId = ref({})        // image id -> [{canonical_tag_id, display_name, ...}]
  let asked = new Set()
  let generation = 0

  function reset() {
    byId.value = {}
    asked = new Set()
    generation += 1
  }

  async function ensure(ids) {
    const want = ids.filter(id => !asked.has(id))
    if (!want.length) return
    for (const id of want) asked.add(id)
    const gen = generation
    for (let i = 0; i < want.length; i += CHUNK) {
      const chunk = want.slice(i, i + CHUNK)
      try {
        const body = await api.post('/api/suggestions/per-image', {
          body: { image_ids: chunk }
        })
        if (gen !== generation) return
        byId.value = { ...byId.value, ...body.suggestions }
      } catch {
        if (gen !== generation) return
        for (const id of chunk) asked.delete(id)  // let a later scroll retry
      }
    }
  }

  async function accept(imageId, suggestion) {
    try {
      await api.post(`/api/images/${imageId}/suggestions/accept`, {
        body: { tag_id: suggestion.canonical_tag_id }
      })
      const left = (byId.value[imageId] || [])
        .filter(s => s.canonical_tag_id !== suggestion.canonical_tag_id)
      byId.value = { ...byId.value, [imageId]: left }
      toast({ text: `Tagged: ${suggestion.display_name}`, type: 'success' })
    } catch (e) {
      toast({ text: `Tagging failed: ${e.message}`, type: 'error' })
    }
  }

  return { byId, reset, ensure, accept }
})
