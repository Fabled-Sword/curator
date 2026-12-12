// Saved searches: gallery filters kept under a name (api/saved-searches).
//
// Each one stores the gallery's URL query for its filter — what
// filterToQuery(filter) writes — so opening one is navigating the gallery to
// that query, and the current filter is a saved search when its query is the
// same set of keys and values (sameQuery).

import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { useApi } from '../composables/useApi.js'

export const MAX_SAVED_NAME = 80

export const useSavedSearchesStore = defineStore('savedSearches', () => {
  const api = useApi()
  const items = ref([])
  const loaded = ref(false)

  const pinned = computed(() => items.value.filter((s) => s.pinned))

  async function load () {
    items.value = await api.get('/api/saved-searches')
    loaded.value = true
  }

  function _replace (row) {
    items.value = items.value.map((s) => (s.id === row.id ? row : s))
  }

  async function save (name, query, pinnedFlag = true) {
    const row = await api.post('/api/saved-searches', { body: { name, query, pinned: pinnedFlag } })
    items.value = [...items.value, row]
    return row
  }

  async function update (id, patch) {
    const row = await api.patch(`/api/saved-searches/${id}`, { body: patch })
    _replace(row)
    return row
  }

  async function remove (id) {
    await api.delete(`/api/saved-searches/${id}`)
    items.value = items.value.filter((s) => s.id !== id)
  }

  // Move one saved search a step earlier (-1) or later (+1) in the list,
  // which is also the order of the pinned chips.
  async function move (id, delta) {
    const list = [...items.value]
    const at = list.findIndex((s) => s.id === id)
    const to = at + delta
    if (at < 0 || to < 0 || to >= list.length) return
    ;[list[at], list[to]] = [list[to], list[at]]
    const before = items.value
    items.value = list
    try {
      await api.post('/api/saved-searches/order', { body: { ids: list.map((s) => s.id) } })
    } catch (e) {
      items.value = before
      throw e
    }
  }

  // Opening a saved search restarts its count of new pictures.
  async function opened (id) {
    await api.post(`/api/saved-searches/${id}/opened`)
    items.value = items.value.map((s) => (s.id === id && s.new != null ? { ...s, new: 0 } : s))
  }

  function find (query) {
    return items.value.find((s) => sameQuery(s.query, query)) || null
  }

  return { items, loaded, pinned, load, save, update, remove, move, opened, find }
})

// Two gallery queries are the same search when they hold the same keys with
// the same values, whatever order the keys were written in.
export function sameQuery (a, b) {
  const norm = (q) => JSON.stringify(
    Object.keys(q || {}).sort().map((k) => [k, Array.isArray(q[k]) ? q[k] : [q[k]]]),
  )
  return norm(a) === norm(b)
}

// A starting name for saving the current filter, from what its chips show:
// the artist, the tags, a description, the media kind.
export function suggestName (filter, labels = {}, artistLabel = null, collectionName = null) {
  const parts = []
  if (collectionName) parts.push(collectionName)
  if (artistLabel) parts.push(artistLabel)
  for (const id of filter.tag_ids || []) parts.push(labels[id] || `tag ${id}`)
  for (const group of filter.tag_or || []) {
    parts.push(group.map((id) => labels[id] || `tag ${id}`).join(' or '))
  }
  for (const id of filter.tag_exclude || []) parts.push(`not ${labels[id] || `tag ${id}`}`)
  if (filter.describe) parts.push(`“${filter.describe}”`)
  if (filter.words) parts.push(`words “${filter.words}”`)
  if (filter.media_type === 'video') parts.push('videos')
  if (filter.untagged) parts.push('untagged')
  const name = parts.join(' · ')
  return name.length > MAX_SAVED_NAME ? `${name.slice(0, MAX_SAVED_NAME - 1)}…` : name
}
