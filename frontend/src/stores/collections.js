// Collections: named groups of pictures with no creator (api/collections).
// The list is small (it is what the Browse tab and the "add to collection"
// pickers show), so the store holds all of it and updates rows in place.
// It holds the account's own collections and those shared with it; each row's
// `access` ("owner", "edit" or "view") says what the account may do with it.

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { useApi } from '../composables/useApi.js'

export const MAX_COLLECTION_NAME = 80

export const useCollectionsStore = defineStore('collections', () => {
  const api = useApi()
  const items = ref([])
  const loaded = ref(false)
  const loading = ref(false)
  const error = ref(null)

  const byId = computed(() => Object.fromEntries(items.value.map((c) => [c.id, c])))
  // The ones pictures can be put in: the account's own and those it may edit.
  const editable = computed(() => items.value.filter((c) => c.access !== 'view'))

  function _sorted (list) {
    return [...list].sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: 'base' }))
  }
  function _put (row) {
    const others = items.value.filter((c) => c.id !== row.id)
    items.value = _sorted([...others, row])
    return row
  }

  async function load () {
    loading.value = true
    error.value = null
    try {
      items.value = await api.get('/api/collections')
      loaded.value = true
    } catch (e) {
      error.value = e.message
    } finally {
      loading.value = false
    }
  }

  async function ensureLoaded () {
    if (!loaded.value && !loading.value) await load()
  }

  async function create (name, description = null) {
    return _put(await api.post('/api/collections', { body: { name, description } }))
  }

  async function update (id, patch) {
    return _put(await api.patch(`/api/collections/${id}`, { body: patch }))
  }

  async function remove (id) {
    await api.delete(`/api/collections/${id}`)
    items.value = items.value.filter((c) => c.id !== id)
  }

  // Add or take out pictures; the answer carries the collection's new count
  // and cover, which replace the row here.
  async function addImages (id, imageIds) {
    const res = await api.post(`/api/collections/${id}/images`, { body: { image_ids: imageIds } })
    if (res?.collection) _put(res.collection)
    return res
  }

  async function removeImages (id, imageIds) {
    const res = await api.post(`/api/collections/${id}/images/remove`, { body: { image_ids: imageIds } })
    if (res?.collection) _put(res.collection)
    return res
  }

  // Who may change the collection and who it is released to, for its owner:
  // {editors: [{user_id, username} | {group_id, name}],
  //  releases: [{user_id, username} | {group_id, name} | {everyone}, + available_from]}
  async function getSharing (id) {
    return api.get(`/api/collections/${id}/sharing`)
  }

  // Replace both lists; the answer carries the collection's new row.
  async function putSharing (id, body) {
    const res = await api.put(`/api/collections/${id}/sharing`, { body })
    if (res?.collection) _put(res.collection)
    return res
  }

  return {
    items, loaded, loading, error, byId, editable,
    load, ensureLoaded, create, update, remove, addImages, removeImages,
    getSharing, putSharing,
  }
})
