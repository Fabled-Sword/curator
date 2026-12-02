import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'

// One character's page (/api/characters/:id): its references, the artists
// who draw it, its fandom and counts. `notThis` takes the character off a
// reference's picture; the reference leaves the page at once.
export const useCharacterPageStore = defineStore('characterPage', () => {
  const api = useApi()
  const character = ref(null)
  const loading = ref(false)
  const notFound = ref(false)
  const error = ref(null)

  async function load (tagId) {
    loading.value = true
    notFound.value = false
    error.value = null
    character.value = null
    try {
      character.value = await api.get(`/api/characters/${tagId}`)
    } catch (e) {
      if (e.status === 404) notFound.value = true
      else error.value = e.message
    } finally {
      loading.value = false
    }
  }

  async function notThis (imageId) {
    const c = character.value
    await api.post(`/api/characters/${c.id}/not-this/${imageId}`)
    // The picture no longer carries the character, so it is neither a
    // reference nor one of the people-tagged pictures.
    c.references = c.references.filter((r) => r.image_id !== imageId)
    c.counts = { ...c.counts, total: c.counts.total - 1, by_people: c.counts.by_people - 1 }
  }

  return { character, loading, notFound, error, load, notThis }
})
