import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { usePlatformsStore } from '../src/stores/platforms.js'
import { stubFetch } from './support/stubFetch.js'

describe('platforms store', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.restoreAllMocks())

  it('loadAll fetches /api/platforms and populates list+byKey', async () => {
    const s = usePlatformsStore()
    stubFetch(() => ({
      status: 200,
      body: { platforms: {
        patreon: { key: 'patreon', name: 'Patreon', auth_type: 'cookies' },
        discord: { key: 'discord', name: 'Discord', auth_type: 'token' },
      }},
    }))
    await s.loadAll()
    expect(s.list.map(p => p.key).sort()).toEqual(['discord', 'patreon'])
    expect(s.byKey.get('patreon').auth_type).toBe('cookies')
  })

  it('loadAll is cached on subsequent calls', async () => {
    const s = usePlatformsStore()
    let n = 0
    stubFetch(() => { n++; return { status: 200, body: { platforms: {} } } })
    await s.loadAll()
    await s.loadAll()
    expect(n).toBe(1)
  })
})
