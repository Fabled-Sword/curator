// Collections store (stores/collections.js): the list stays in name order as
// collections are made and renamed, and adding pictures takes the new count
// and cover from the server's answer.

import { beforeEach, describe, expect, it } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { useCollectionsStore } from '../src/stores/collections.js'
import { stubFetch } from './support/stubFetch.js'

const row = (id, name, count = 0) => ({ id, name, slug: name.toLowerCase(), count, cover: null })

describe('collections store', () => {
  beforeEach(() => setActivePinia(createPinia()))

  it('keeps the list in name order, ignoring case', async () => {
    const s = useCollectionsStore()
    stubFetch((url, init) => {
      if (init?.method === 'POST') return { status: 201, body: row(3, 'banners') }
      if (init?.method === 'PATCH') return { status: 200, body: row(1, 'Zines') }
      return { status: 200, body: [row(1, 'Memes'), row(2, 'Refs')] }
    })
    await s.load()
    await s.create('banners')
    expect(s.items.map((c) => c.name)).toEqual(['banners', 'Memes', 'Refs'])
    await s.update(1, { name: 'Zines' })
    expect(s.items.map((c) => c.name)).toEqual(['banners', 'Refs', 'Zines'])
  })

  it('takes the count from the answer when pictures are added', async () => {
    const s = useCollectionsStore()
    const sent = []
    stubFetch((url, init) => {
      if (init?.method === 'POST') {
        sent.push(JSON.parse(init.body))
        return { status: 200, body: { added: 2, unknown: [], collection: row(1, 'Memes', 2) } }
      }
      return { status: 200, body: [row(1, 'Memes')] }
    })
    await s.load()
    await s.addImages(1, [10, 11])
    expect(sent).toEqual([{ image_ids: [10, 11] }])
    expect(s.byId[1].count).toBe(2)
  })

  it('keeps the error when the list fails to load', async () => {
    const s = useCollectionsStore()
    stubFetch(() => ({ status: 500, body: { error: 'down' } }))
    await s.load()
    expect(s.error).toBe('down')
    expect(s.loaded).toBe(false)
  })
})
