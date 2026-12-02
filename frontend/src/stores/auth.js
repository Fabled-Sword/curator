import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { useApi } from '../composables/useApi.js'

// Who is signed in, and whether the first account still has to be made.
//
// `setup` comes from /api/auth/me: `needed` while no account exists, `open`
// while it can still be made (the setup window after a start), `closes_at`
// and `window_minutes` for saying so, and for an admin `guide_pending` until
// the guided setup is finished or skipped.
// The roles as people read them (backend/app/models/user_account.py ROLES).
export const ROLE_LABELS = { admin: 'Admin', editor: 'Editor', viewer: 'Viewer' }

export const useAuthStore = defineStore('auth', () => {
  const api = useApi()
  const account = ref(null)
  const setup = ref(null)
  const loaded = ref(false)

  // What the signed-in account may do: view, share, tag, curate, delete,
  // admin (backend/app/capabilities.py). Controls an account can't use are
  // hidden with `can()`. Until the account is known it answers yes: the
  // router guard loads the account before any page renders, and the server
  // refuses whatever the account isn't allowed, whatever the page shows.
  const capabilities = computed(() => new Set(account.value?.capabilities || []))
  function can (capability) {
    if (!loaded.value) return true
    return capabilities.value.has(capability)
  }

  async function load () {
    try {
      const body = await api.get('/api/auth/me')
      account.value = body.account
      setup.value = body.setup
    } catch {
      // Unreachable server: treat as signed out, so the sign-in page shows
      // and its own request reports the problem.
      account.value = null
      setup.value = null
    }
    loaded.value = true
  }

  async function signIn (username, password) {
    const body = await api.post('/api/auth/login', { body: { username, password } })
    account.value = body.account
    return body.account
  }

  async function register (username, password) {
    const body = await api.post('/api/auth/register', { body: { username, password } })
    account.value = body.account
    // Reload rather than guess: the answer now says whether the guided setup
    // waits for this admin.
    await load()
    return body.account
  }

  // Make the account an invite link is for (its role comes from the invite)
  // and sign in as it.
  async function join (invite, username, password) {
    const body = await api.post('/api/auth/register', { body: { username, password, invite } })
    account.value = body.account
    return body.account
  }

  // Change your own password; every other place you're signed in is signed out.
  async function changePassword (current, password) {
    await api.post('/api/auth/password', { body: { current, password } })
  }

  // The admin finished or skipped the guided setup (views/WelcomeView.vue).
  async function finishGuide () {
    await api.post('/api/auth/setup-guide/done')
    setup.value = { ...(setup.value || {}), guide_pending: false }
  }

  async function signOut () {
    try {
      await api.post('/api/auth/logout')
    } finally {
      account.value = null
    }
  }

  return {
    account, setup, loaded, capabilities, can,
    load, signIn, register, join, changePassword, finishGuide, signOut,
  }
})
