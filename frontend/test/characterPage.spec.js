import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { useCharacterPageStore } from '../src/stores/characterPage.js'
import { cropOf, imgStyle, tileStyle } from '../src/utils/figureCrop.js'
import { stubFetch } from './support/stubFetch.js'

const ALICE = {
  id: 5, name: 'Alice', fandom: null,
  counts: { total: 4, by_people: 3, by_matcher: 1 },
  artists: [], more_artists: 0, unattributed: 0,
  references: [
    { id: 1, kind: 'figure', image_id: 10, width: 400, height: 800, crop: null },
    { id: 2, kind: 'head', image_id: 11, width: 400, height: 800, crop: null }
  ]
}

describe('character page store', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.restoreAllMocks())

  it('load() reads the character', async () => {
    const s = useCharacterPageStore()
    stubFetch(() => ({ status: 200, body: ALICE }))
    await s.load(5)
    expect(s.character.name).toBe('Alice')
    expect(s.notFound).toBe(false)
  })

  it('load() marks a missing character as not found', async () => {
    const s = useCharacterPageStore()
    stubFetch(() => ({ status: 404, body: { error: 'character not found' } }))
    await s.load(5)
    expect(s.notFound).toBe(true)
    expect(s.character).toBe(null)
  })

  it('notThis() asks the server and drops the reference from the page', async () => {
    const s = useCharacterPageStore()
    stubFetch(() => ({ status: 200, body: structuredClone(ALICE) }))
    await s.load(5)
    const calls = []
    stubFetch((url, init) => { calls.push([url, init.method]); return { status: 200, body: { ok: true } } })
    await s.notThis(10)
    expect(calls).toEqual([['/api/characters/5/not-this/10', 'POST']])
    expect(s.character.references.map((r) => r.image_id)).toEqual([11])
    expect(s.character.counts).toEqual({ total: 3, by_people: 2, by_matcher: 1 })
  })
})

describe('figure crop', () => {
  const p = { width: 400, height: 800, crop: { x: 0.25, y: 0.1, w: 0.5, h: 0.25 } }

  it('takes the region\'s shape for the tile', () => {
    // 0.5 × 400 wide by 0.25 × 800 tall is square.
    expect(tileStyle(p)).toEqual({ aspectRatio: '1' })
  })
  it('scales and shifts the thumbnail so the region fills the tile', () => {
    expect(imgStyle(p)).toEqual({ width: '200%', transform: 'translate(-25%, -10%)' })
  })
  it('shows a picture whole without a crop or a size', () => {
    expect(cropOf({ ...p, crop: null })).toBe(null)
    expect(cropOf({ ...p, width: null })).toBe(null)
    expect(imgStyle({ ...p, crop: null })).toEqual({})
  })
})
