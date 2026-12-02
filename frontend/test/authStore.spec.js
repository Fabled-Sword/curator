import { createPinia, setActivePinia } from 'pinia'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { useAuthStore } from '../src/stores/auth.js'
import { stubFetch } from './support/stubFetch.js'

describe('auth store: can()', () => {
  beforeEach(() => { setActivePinia(createPinia()) })
  afterEach(() => { vi.restoreAllMocks() })

  it("answers from the signed-in account's capabilities", async () => {
    stubFetch(() => ({
      status: 200,
      body: { account: { username: 'mira', capabilities: ['share', 'view'] }, setup: null },
    }))
    const auth = useAuthStore()
    await auth.load()
    expect(auth.can('view')).toBe(true)
    expect(auth.can('tag')).toBe(false)
    expect(auth.can('admin')).toBe(false)
  })

  it('answers no for everything once signed out', async () => {
    stubFetch(() => ({ status: 200, body: { account: null, setup: { needed: false } } }))
    const auth = useAuthStore()
    await auth.load()
    expect(auth.can('view')).toBe(false)
  })

  it('answers yes before the account is known, leaving refusals to the server', () => {
    expect(useAuthStore().can('delete')).toBe(true)
  })
})
