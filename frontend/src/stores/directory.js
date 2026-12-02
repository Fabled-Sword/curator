// The accounts and groups an editor can share or release to, by name
// (GET /api/people/directory). Ids and names only. Viewers can't read it:
// they share by typing a username, so one viewer can't list the others.

import { defineStore } from 'pinia'
import { ref } from 'vue'

import { useApi } from '../composables/useApi.js'

export const useDirectoryStore = defineStore('directory', () => {
  const api = useApi()
  const accounts = ref([])
  const groups = ref([])
  const loaded = ref(false)
  let pending = null

  async function ensureLoaded () {
    if (loaded.value) return
    pending ||= api.get('/api/people/directory').then((body) => {
      accounts.value = body.accounts
      groups.value = body.groups
      loaded.value = true
    }).finally(() => { pending = null })
    await pending
  }

  return { accounts, groups, loaded, ensureLoaded }
})
