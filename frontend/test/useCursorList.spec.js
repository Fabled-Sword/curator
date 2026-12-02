import { describe, it, expect, afterEach, vi } from 'vitest'
import { ref } from 'vue'
import { useCursorList } from '../src/composables/useCursorList.js'
import { stubFetch } from './support/stubFetch.js'

describe('useCursorList', () => {
  afterEach(() => { vi.restoreAllMocks() })

  it('pages until next_cursor is null, sending the cursor and the set filters', async () => {
    const urls = []
    stubFetch((url) => {
      urls.push(String(url))
      return String(url).includes('cursor=')
        ? { status: 200, body: { cards: [{ id: 2 }], next_cursor: null } }
        : { status: 200, body: { cards: [{ id: 1 }], next_cursor: 'c1' } }
    })
    const q = ref('alice')
    const list = useCursorList('/api/x', { params: () => ({ q: q.value, kind: null }) })
    await list.loadMore()
    await list.loadMore()
    await list.loadMore()           // exhausted: no third request
    expect(list.items.value.map((i) => i.id)).toEqual([1, 2])
    expect(list.hasMore.value).toBe(false)
    expect(urls).toHaveLength(2)
    expect(urls[0]).toContain('q=alice')
    expect(urls[0]).not.toContain('kind=')
    expect(urls[1]).toContain('cursor=c1')
  })

  it('does not report empty before the first page has come back', async () => {
    stubFetch(() => ({ status: 200, body: { cards: [], next_cursor: null } }))
    const list = useCursorList('/api/x')
    expect(list.isEmpty.value).toBe(false)
    await list.loadMore()
    expect(list.isEmpty.value).toBe(true)
  })

  it('a reset discards the answer to the request it replaced', async () => {
    let release
    const first = new Promise((resolve) => { release = resolve })
    let calls = 0
    globalThis.fetch = vi.fn(async () => {
      calls += 1
      const body = calls === 1
        ? (await first, { cards: [{ id: 'stale' }], next_cursor: null })
        : { cards: [{ id: 'fresh' }], next_cursor: null }
      return { ok: true, status: 200, statusText: '200', text: async () => JSON.stringify(body) }
    })
    const list = useCursorList('/api/x')
    const pending = list.loadMore()
    await list.reset()
    release()
    await pending
    expect(list.items.value.map((i) => i.id)).toEqual(['fresh'])
  })

  it('a second load while one is running waits for it instead of racing it', async () => {
    let release
    const gate = new Promise((resolve) => { release = resolve })
    const urls = []
    globalThis.fetch = vi.fn(async (url) => {
      urls.push(String(url))
      if (urls.length === 1) await gate
      const body = String(url).includes('cursor=')
        ? { cards: [{ id: 2 }], next_cursor: null }
        : { cards: [{ id: 1 }], next_cursor: 'c1' }
      return { ok: true, status: 200, statusText: '200', text: async () => JSON.stringify(body) }
    })
    const list = useCursorList('/api/x')
    const a = list.loadMore()
    const b = list.loadMore()   // the scroll sentinel firing again mid-load
    release()
    await Promise.all([a, b])
    expect(urls).toHaveLength(1)
    expect(list.items.value.map((i) => i.id)).toEqual([1])
    await list.loadMore()
    expect(urls[1]).toContain('cursor=c1')
    expect(list.items.value.map((i) => i.id)).toEqual([1, 2])
  })
})
