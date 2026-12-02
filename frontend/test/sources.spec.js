import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useSourcesStore } from '../src/stores/sources.js'
import { stubFetch } from './support/stubFetch.js'

describe('sources store', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.restoreAllMocks())

  it('autocompleteArtist hits /api/artists/autocomplete', async () => {
    const s = useSourcesStore()
    const urls = []
    stubFetch((url) => { urls.push(url); return { status: 200, body: [] } })
    await s.autocompleteArtist('al')
    expect(urls[0]).toContain('/api/artists/autocomplete')
    expect(urls[0]).toContain('q=al')
  })

  it('reassign posts the target artist to /api/sources/<id>/reassign', async () => {
    const s = useSourcesStore()
    const calls = []
    stubFetch((url, init) => {
      calls.push({ url, init })
      return { status: 200, body: { id: 7, artist_id: 3, platform: 'patreon' } }
    })
    const res = await s.reassign(7, 3)
    expect(calls[0].url).toContain('/api/sources/7/reassign')
    expect(JSON.parse(calls[0].init.body)).toEqual({ target_artist_id: 3 })
    expect(res.artist_id).toBe(3)
  })
})
