import { defineStore } from 'pinia'
import { ref } from 'vue'

import { useApi } from '../composables/useApi.js'

// Settings › People: the accounts, the groups they are in, and the invites
// still waiting to be used (backend/app/api/people.py). Admin only.
export const usePeopleStore = defineStore('people', () => {
  const api = useApi()
  const accounts = ref([])
  const invites = ref([])
  // [{id, name, member_ids}], by name. A group is who art can be released to.
  const groups = ref([])
  // How long an invite may last, in days, as the server allows.
  const inviteDays = ref([1, 7, 30])
  const loaded = ref(false)
  const error = ref('')
  // How many reverse proxies Curator trusts, and what the page's own request
  // shows: {trusted_proxy_hops, max_proxy_hops, this_request: {proxies,
  // address, https}}. Null until read.
  const proxies = ref(null)

  async function load () {
    error.value = ''
    try {
      const body = await api.get('/api/people')
      accounts.value = body.accounts
      invites.value = body.invites
      inviteDays.value = body.invite_days
      groups.value = body.groups
    } catch (e) {
      error.value = e?.body?.detail || e?.message || 'Could not load the people.'
    } finally {
      loaded.value = true
    }
  }

  // `changes`: any of {role, can_tag, disabled}. Throws with the server's
  // reason (the last admin, disabling yourself) for the caller to show.
  async function update (id, changes) {
    const body = await api.patch(`/api/people/${id}`, { body: changes })
    accounts.value = accounts.value.map((a) => (a.id === id ? body.account : a))
    return body.account
  }

  async function resetPassword (id, password) {
    await api.post(`/api/people/${id}/password`, { body: { password } })
  }

  // The new invite's token, the one time it is readable. `groupIds`: the
  // groups the new account joins.
  async function createInvite (role, days, groupIds = []) {
    const body = await api.post('/api/people/invites', {
      body: { role, days, group_ids: groupIds },
    })
    invites.value = [...invites.value, body.invite]
    return body.token
  }

  async function revokeInvite (id) {
    await api.delete(`/api/people/invites/${id}`)
    invites.value = invites.value.filter((i) => i.id !== id)
  }

  function putGroup (group) {
    const others = groups.value.filter((g) => g.id !== group.id)
    groups.value = [...others, group].sort((a, b) => a.name.localeCompare(b.name))
    return group
  }

  // Each throws with the server's reason (an empty or taken name) for the
  // caller to show.
  async function createGroup (name) {
    return putGroup((await api.post('/api/people/groups', { body: { name } })).group)
  }

  async function renameGroup (id, name) {
    return putGroup((await api.patch(`/api/people/groups/${id}`, { body: { name } })).group)
  }

  async function setGroupMembers (id, userIds) {
    const body = await api.put(`/api/people/groups/${id}/members`, { body: { user_ids: userIds } })
    return putGroup(body.group)
  }

  async function deleteGroup (id) {
    await api.delete(`/api/people/groups/${id}`)
    groups.value = groups.value.filter((g) => g.id !== id)
  }

  async function loadProxies () {
    proxies.value = await api.get('/api/people/sign-in')
  }

  // `patch`: {trusted_proxy_hops}. Throws on a refused value.
  async function patchProxies (patch) {
    proxies.value = await api.patch('/api/people/sign-in', { body: patch })
  }

  return {
    accounts, invites, groups, inviteDays, loaded, error, proxies,
    load, update, resetPassword, createInvite, revokeInvite,
    createGroup, renameGroup, setGroupMembers, deleteGroup,
    loadProxies, patchProxies,
  }
})
