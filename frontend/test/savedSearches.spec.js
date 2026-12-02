// Saved searches store (stores/savedSearches.js): finding the saved search the
// current filter matches, moving one in the pinned order, and the starting
// name offered when saving.

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

import { cloneFilter, filterToQuery } from '../src/stores/gallery.js'
import {
  MAX_SAVED_NAME, sameQuery, suggestName, useSavedSearchesStore,
} from '../src/stores/savedSearches.js'
import { stubFetch } from './support/stubFetch.js'

const BLANK = {
  tag_ids: [], tag_or: [], tag_exclude: [], artist_id: null, media_type: null,
  sort: 'posted_new', platform: null, untagged: false, no_artist: false,
  include_hidden: false, date_from: null, date_to: null, similar_to: null, describe: null,
}

describe('sameQuery', () => {
  it('ignores key order', () => {
    expect(sameQuery({ tag_id: '1', media: 'video' }, { media: 'video', tag_id: '1' })).toBe(true)
  })

  it('tells different values and extra keys apart', () => {
    expect(sameQuery({ tag_id: '1' }, { tag_id: '2' })).toBe(false)
    expect(sameQuery({ tag_id: '1' }, { tag_id: '1', untagged: '1' })).toBe(false)
  })

  it('matches a saved query against the gallery filter it came from', () => {
    const f = cloneFilter({ ...BLANK, tag_ids: [3], tag_or: [[1, 2]], media_type: 'image' })
    const saved = JSON.parse(JSON.stringify(filterToQuery(f)))   // as stored and read back
    expect(sameQuery(saved, filterToQuery(f))).toBe(true)
  })
})

describe('suggestName', () => {
  it('names the filter by what its chips show', () => {
    const f = { ...BLANK, tag_ids: [1], tag_exclude: [2], media_type: 'video' }
    expect(suggestName(f, { 1: 'Rain', 2: 'Sketch' }, 'Ann')).toBe('Ann · Rain · not Sketch · videos')
    expect(suggestName({ ...BLANK, collection_id: 4 }, {}, null, 'Memes')).toBe('Memes')
  })

  it('keeps within the name limit', () => {
    const f = { ...BLANK, describe: 'x'.repeat(200) }
    expect(suggestName(f).length).toBe(MAX_SAVED_NAME)
  })
})

describe('saved searches store', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.restoreAllMocks())

  const ROWS = [
    { id: 1, name: 'A', query: { tag_id: '1' }, pinned: true, count: 3, new: 1 },
    { id: 2, name: 'B', query: { media: 'video' }, pinned: false, count: 9, new: 0 },
  ]

  it('finds the saved search for a query and lists the pinned ones', async () => {
    stubFetch(() => ({ status: 200, body: ROWS }))
    const s = useSavedSearchesStore()
    await s.load()
    expect(s.find({ media: 'video' })?.name).toBe('B')
    expect(s.find({ media: 'image' })).toBe(null)
    expect(s.pinned.map((r) => r.id)).toEqual([1])
  })

  it('moves one later and sends the new order', async () => {
    const sent = []
    stubFetch((url, init) => {
      if (url.endsWith('/order')) {
        sent.push(JSON.parse(init.body))
        return { status: 204, body: null }
      }
      return { status: 200, body: ROWS }
    })
    const s = useSavedSearchesStore()
    await s.load()
    await s.move(1, +1)
    expect(s.items.map((r) => r.id)).toEqual([2, 1])
    expect(sent).toEqual([{ ids: [2, 1] }])
  })

  it('puts the order back when the server refuses it', async () => {
    stubFetch((url) => (url.endsWith('/order')
      ? { status: 500, body: { error: 'down' } }
      : { status: 200, body: ROWS }))
    const s = useSavedSearchesStore()
    await s.load()
    await expect(s.move(1, +1)).rejects.toThrow()
    expect(s.items.map((r) => r.id)).toEqual([1, 2])
  })

  it('clears the new count when one is opened', async () => {
    stubFetch((url) => (url.endsWith('/opened')
      ? { status: 204, body: null }
      : { status: 200, body: ROWS }))
    const s = useSavedSearchesStore()
    await s.load()
    await s.opened(1)
    expect(s.items[0].new).toBe(0)
  })
})
