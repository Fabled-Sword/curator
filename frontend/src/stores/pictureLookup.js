import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'

// Find a picture you already have: a picture from outside, dropped on the
// gallery or picked, is sent to /api/gallery/lookup and the answer shown in
// FindPictureDialog. Nothing of it is kept on the server.
export const usePictureLookupStore = defineStore('pictureLookup', () => {
  const api = useApi()
  const open = ref(false)
  const fileName = ref('')
  const preview = ref(null)
  const result = ref(null)
  const loading = ref(false)
  const error = ref(null)

  function reset () {
    if (preview.value) URL.revokeObjectURL(preview.value)
    preview.value = null
    fileName.value = ''
    result.value = null
    error.value = null
  }

  // Open the dialog empty, for its file picker.
  function start () {
    reset()
    open.value = true
  }

  async function find (file) {
    reset()
    open.value = true
    fileName.value = file.name || 'picture'
    if (file.type?.startsWith('image/')) preview.value = URL.createObjectURL(file)
    loading.value = true
    try {
      const form = new FormData()
      form.append('file', file)
      result.value = await api.post('/api/gallery/lookup', { body: form })
    } catch (e) {
      error.value = e.status === 413
        ? 'That file is over 16 MB, too large to look up.'
        : e.message
    } finally {
      loading.value = false
    }
  }

  return { open, fileName, preview, result, loading, error, start, find, reset }
})

// The one-line answer the dialog leads with.
export function lookupVerdict (result) {
  if (!result) return ''
  if (result.exact.length) return 'You have this picture.'
  if (result.near.length) return 'You have a copy of this picture in another size or quality.'
  if (!result.file.is_picture) return "That file isn't a picture, and no file in the library is identical to it."
  return 'This picture isn’t in your library.'
}

// How close a near copy is, from the bits its perceptual hash differs in.
export function nearness (distance) {
  if (distance <= 4) return 'almost identical'
  if (distance <= 12) return 'very close'
  return 'close'
}
