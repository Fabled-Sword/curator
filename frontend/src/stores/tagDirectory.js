import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'
import { useCursorList } from '../composables/useCursorList.js'

export const useTagDirectoryStore = defineStore('tagDirectory', () => {
  const api = useApi()
  const kind = ref(null)
  const q = ref('')
  const list = useCursorList('/api/tags/directory', {
    params: () => ({ kind: kind.value, q: q.value }),
  })
  const cards = list.items

  function setKind(k) { kind.value = k; list.reset() }
  function setQuery(text) { q.value = text; list.reset() }

  async function rename(id, name) {
    try {
      const body = await api.patch(`/api/tags/${id}`, { body: { name } })
      const card = cards.value.find((c) => c.id === id)
      if (card) card.name = body.name
      return { tag: body }
    } catch (e) {
      if (e.status === 409 && e.body && e.body.target) {
        const card = cards.value.find((c) => c.id === id)
        return {
          collision: {
            sourceId: id,
            sourceName: card ? card.name : '',
            target: e.body.target,
            sourceImageCount: e.body.source_image_count,
            willAlias: e.body.will_alias
          }
        }
      }
      throw e
    }
  }

  async function merge(sourceId, targetId) {
    const result = await api.post(`/api/tags/${sourceId}/merge`, {
      body: { target_id: targetId }
    })
    const idx = cards.value.findIndex((c) => c.id === sourceId)
    if (idx !== -1) cards.value.splice(idx, 1)
    return result
  }

  return {
    cards, loading: list.loading, error: list.error, kind, q,
    hasMore: list.hasMore, isEmpty: list.isEmpty,
    loadMore: list.loadMore, reset: list.reset, setKind, setQuery, rename, merge
  }
})
