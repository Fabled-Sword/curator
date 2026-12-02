import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useCursorList } from '../composables/useCursorList.js'

export const useArtistDirectoryStore = defineStore('artistDirectory', () => {
  const q = ref('')
  const platform = ref(null)
  const list = useCursorList('/api/artists/directory', {
    params: () => ({ q: q.value, platform: platform.value }),
  })

  function setQuery(text) { q.value = text; list.reset() }
  function setPlatform(p) { platform.value = p; list.reset() }

  return {
    cards: list.items, loading: list.loading, error: list.error,
    hasMore: list.hasMore, isEmpty: list.isEmpty,
    loadMore: list.loadMore, reset: list.reset,
    q, platform, setQuery, setPlatform,
  }
})
