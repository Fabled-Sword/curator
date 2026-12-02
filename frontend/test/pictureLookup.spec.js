import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { lookupVerdict, nearness, usePictureLookupStore } from '../src/stores/pictureLookup.js'
import { stubFetch } from './support/stubFetch.js'

const ANSWER = {
  file: { width: 10, height: 10, is_picture: true },
  exact: [], near: [], looks_like: [], looks_like_unavailable: null
}

describe('picture lookup store', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    globalThis.URL.createObjectURL = vi.fn(() => 'blob:preview')
    globalThis.URL.revokeObjectURL = vi.fn()
  })
  afterEach(() => vi.restoreAllMocks())

  it('find() sends the file as multipart and keeps the answer', async () => {
    const s = usePictureLookupStore()
    const sent = []
    stubFetch((url, init) => {
      sent.push([url, init.method, init.body.get('file').name])
      return { status: 200, body: { ...ANSWER, exact: [{ id: 3 }] } }
    })
    await s.find(new File(['x'], 'mine.png', { type: 'image/png' }))
    expect(sent).toEqual([['/api/gallery/lookup', 'POST', 'mine.png']])
    expect(s.open).toBe(true)
    expect(s.preview).toBe('blob:preview')
    expect(s.result.exact).toEqual([{ id: 3 }])
    expect(s.loading).toBe(false)
  })

  it('find() says when a file is too large', async () => {
    const s = usePictureLookupStore()
    stubFetch(() => ({ status: 413, body: null }))
    await s.find(new File(['x'], 'huge.png', { type: 'image/png' }))
    expect(s.error).toMatch(/16 MB/)
    expect(s.result).toBe(null)
  })

  it('start() opens the dialog empty', () => {
    const s = usePictureLookupStore()
    s.start()
    expect(s.open).toBe(true)
    expect(s.result).toBe(null)
    expect(s.fileName).toBe('')
  })
})

describe('lookup verdict', () => {
  it('leads with the strongest answer', () => {
    expect(lookupVerdict({ ...ANSWER, exact: [{ id: 1 }], near: [{ id: 2 }] })).toBe('You have this picture.')
    expect(lookupVerdict({ ...ANSWER, near: [{ id: 2 }] })).toMatch(/another size/)
    expect(lookupVerdict(ANSWER)).toMatch(/isn.t in your library/)
    expect(lookupVerdict({ ...ANSWER, file: { is_picture: false } })).toMatch(/isn't a picture/)
  })
  it('names how close a near copy is', () => {
    expect(nearness(2)).toBe('almost identical')
    expect(nearness(10)).toBe('very close')
    expect(nearness(20)).toBe('close')
  })
})
