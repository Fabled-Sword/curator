import { defineStore } from 'pinia'
import { useApi } from '../composables/useApi.js'

// An artist's sources are the platform pages their posts came from. The
// artist page moves one, with its posts and pictures, to another artist.
export const useSourcesStore = defineStore('sources', () => {
  const api = useApi()

  async function autocompleteArtist(query, limit = 20) {
    if (!query || !query.trim()) return []
    return await api.get('/api/artists/autocomplete', { params: { q: query, limit } })
  }

  // Files don't move (an artist's folder name never changes); the source, its
  // posts and pictures are re-attributed, and an artist left empty is deleted.
  async function reassign(id, targetArtistId) {
    return await api.post(`/api/sources/${id}/reassign`, {
      body: { target_artist_id: targetArtistId },
    })
  }

  return { autocompleteArtist, reassign }
})
