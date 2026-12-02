// Sends a visitor who isn't signed in to the sign-in page, or, while no
// account exists yet, to the page that makes the first one.
//
// Installed from main.js rather than router.js, so the router stays usable
// without Pinia (the router's own tests navigate with none).

import { frontDoorFor } from './router.js'
import { useAuthStore } from './stores/auth.js'

// Where a navigation to `to` should go, given who is signed in. `true` lets
// it through. Pure, so the rules are testable without a router.
//
// A route's `meta.needs` names the capability its page is for (Settings:
// admin). An account without it goes to `meta.otherwise(to)` when the route
// has one (a series' reader instead of its management page), else the front
// door. `/` opens the account's own front door: the gallery for editors and
// admins, Home for everyone else (router.js frontDoorFor).
const GUIDE_EXEMPT = new Set(['welcome', 'settings'])

export function decide (to, { account, setup }) {
  // A share link's page is for anyone holding the link, signed in or not.
  if (to.meta?.open) return true
  const isPublic = !!to.meta?.public
  if (account) {
    const home = frontDoorFor(account)
    if (isPublic) return home
    if (to.redirectedFrom?.path === '/' && to.path !== home) return home
    const needs = to.meta?.needs
    if (needs && !(account.capabilities || []).includes(needs)) {
      return to.meta.otherwise ? to.meta.otherwise(to) : home
    }
    // Until an admin finishes or skips the guided setup, it comes first;
    // Settings stays open, since every step of it lives there too.
    if (setup?.guide_pending && !GUIDE_EXEMPT.has(to.name)) return { name: 'welcome' }
    return true
  }
  if (setup?.needed) return to.name === 'setup' ? true : { name: 'setup' }
  // Signing in, and opening an invite link, need no account.
  if (to.name === 'signin' || to.name === 'join') return true
  const next = to.fullPath && to.fullPath !== '/' && !isPublic ? { next: to.fullPath } : {}
  return { name: 'signin', query: next }
}

export function installAuthGuard (router) {
  router.beforeEach(async (to) => {
    const auth = useAuthStore()
    if (!auth.loaded) await auth.load()
    return decide(to, { account: auth.account, setup: auth.setup })
  })
}
