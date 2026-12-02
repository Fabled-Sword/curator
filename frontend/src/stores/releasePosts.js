// Posts an editor writes and releases to viewers (backend api/release_posts.py).
// The list is one page at a time, newest first: an editor's own posts by
// status, or, for a viewer, the posts released to it. One post is read or
// edited through `get` and the calls below; each returns the post as the
// server answers it after the change.

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { useApi } from '../composables/useApi.js'

export const useReleasePostsStore = defineStore('releasePosts', () => {
  const api = useApi()
  const items = ref([])
  const status = ref(null)
  const nextOffset = ref(0)
  const loading = ref(false)
  const loaded = ref(false)
  const error = ref('')

  async function load (wanted = status.value) {
    status.value = wanted
    items.value = []
    nextOffset.value = 0
    loaded.value = false
    await loadMore()
  }

  async function loadMore () {
    if (loading.value || nextOffset.value == null) return
    loading.value = true
    error.value = ''
    const asked = status.value
    try {
      const params = { offset: nextOffset.value }
      if (asked) params.status = asked
      const body = await api.get('/api/posts', { params })
      if (asked !== status.value) return
      items.value = [...items.value, ...body.posts]
      nextOffset.value = body.next_offset
      loaded.value = true
    } catch (e) {
      error.value = e.message
    } finally {
      loading.value = false
    }
  }

  const get = (id) => api.get(`/api/posts/${id}`)
  const create = (fields) => api.post('/api/posts', { body: fields })
  const update = (id, fields) => api.patch(`/api/posts/${id}`, { body: fields })
  const remove = (id) => api.delete(`/api/posts/${id}`)
  const setImages = (id, imageIds) => api.put(`/api/posts/${id}/images`, { body: { image_ids: imageIds } })
  const addImages = (id, imageIds) => api.post(`/api/posts/${id}/images`, { body: { image_ids: imageIds } })
  const setReleases = (id, releases) => api.put(`/api/posts/${id}/releases`, { body: { releases } })
  const preview = (body) => api.post('/api/posts/preview', { body: { body } })

  return {
    items, status, nextOffset, loading, loaded, error,
    load, loadMore, get, create, update, remove, setImages, addImages, setReleases, preview,
  }
})

// "Released Dec 1, 2026", "Scheduled for Dec 15, 2026" or "Draft".
export function postStatusLine (post, formatDate) {
  if (post.status === 'draft' || (!post.status && !post.released_at)) return 'Draft'
  if (post.status === 'scheduled') return `Scheduled for ${formatDate(post.released_at)}`
  return post.released_at ? `Released ${formatDate(post.released_at)}` : 'Released'
}
