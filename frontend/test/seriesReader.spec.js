import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import {
  useSeriesReaderStore,
  chaptersRead,
  currentPageFromScroll,
  progressPct,
  clampPage,
  lastSeq,
  readerItems,
  resumeSeq
} from '../src/stores/seriesReader.js'
import { stubFetch } from './support/stubFetch.js'

const M = [
  { page_number: 1, top: 0, height: 100 },
  { page_number: 2, top: 100, height: 100 },
  { page_number: 3, top: 200, height: 100 }
]

describe('seriesReader pure helpers', () => {
  it('currentPageFromScroll: top of doc → page 1', () => {
    expect(currentPageFromScroll(M, 0, 90)).toBe(1)   // target 30
  })
  it('currentPageFromScroll: boundary crosses into page 2', () => {
    expect(currentPageFromScroll(M, 80, 90)).toBe(2)  // target 110
  })
  it('currentPageFromScroll: scrolled past last → last page', () => {
    expect(currentPageFromScroll(M, 5000, 300)).toBe(3)
  })
  it('currentPageFromScroll: empty metrics → 1', () => {
    expect(currentPageFromScroll([], 0, 90)).toBe(1)
  })
  it('progressPct: 0 at top, ~50 mid, clamped 100, zero-guard', () => {
    expect(progressPct(0, 1000, 500)).toBe(0)
    expect(progressPct(250, 1000, 500)).toBe(50)
    expect(progressPct(9999, 1000, 500)).toBe(100)
    expect(progressPct(0, 100, 100)).toBe(0)   // denom 0 → 0
  })
  it('clampPage: below→1, above→total, valid passthrough, NaN→1', () => {
    expect(clampPage(0, 5)).toBe(1)
    expect(clampPage(99, 5)).toBe(5)
    expect(clampPage(3, 5)).toBe(3)
    expect(clampPage(NaN, 5)).toBe(1)
    expect(clampPage(2, 0)).toBe(1)
  })
})

describe('seriesReader store', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.restoreAllMocks())

  it('load() stores series + pages', async () => {
    const s = useSeriesReaderStore()
    stubFetch(() => ({
      status: 200,
      body: {
        series: { id: 7, name: 'V' },
        pages: [{ image_id: 1, page_number: 1, thumbnail_url: 't', image_url: 'i' }]
      }
    }))
    await s.load(7)
    expect(s.series).toEqual({ id: 7, name: 'V' })
    expect(s.pages[0].image_url).toBe('i')
    expect(s.error).toBe(null)
  })

  it('load() on 404 sets error, no throw', async () => {
    const s = useSeriesReaderStore()
    stubFetch(() => ({ status: 404, body: { error: 'not a series' } }))
    await s.load(9)
    expect(s.error).toBe('not a series')
    expect(s.pages).toEqual([])
  })
})

// Pages as the store shapes them: seq is the reader's page number, and a
// chapter heading sits on the page it begins at.
const PAGES = [
  { key: 'page-10', image_id: 10, seq: 1, isChapterStart: false },
  { key: 'page-11', image_id: 11, seq: 2, isChapterStart: true },
  { key: 'page-12', image_id: 12, seq: 3, isChapterStart: false },
  { key: 'page-13', image_id: 13, seq: 5, isChapterStart: true },
  { key: 'page-14', image_id: 14, seq: 6, isChapterStart: false }
]

describe('reading place helpers', () => {
  it('resumeSeq opens on the page showing the saved picture', () => {
    expect(resumeSeq(PAGES, 13)).toBe(5)
  })
  it('resumeSeq opens on page 1 with no place, or a picture no longer here', () => {
    expect(resumeSeq(PAGES, null)).toBe(1)
    expect(resumeSeq(PAGES, 99)).toBe(1)
  })
  it('chaptersRead marks a chapter read once the place reaches its last page', () => {
    expect(chaptersRead(PAGES, 11)).toEqual({ 'page-11': false, 'page-13': false })
    expect(chaptersRead(PAGES, 12)).toEqual({ 'page-11': true, 'page-13': false })
    expect(chaptersRead(PAGES, 14)).toEqual({ 'page-11': true, 'page-13': true })
  })
  it('chaptersRead marks nothing read without a place', () => {
    expect(chaptersRead(PAGES, null)).toEqual({ 'page-11': false, 'page-13': false })
  })
})

// A series as a viewer gets it: page 2 is locked inside an open chapter,
// and the second chapter (pages 4-5) is all locked.
const BODY = {
  pages: [
    { locked: false, position: 1, image_id: 10, page_number: 1, image_url: 'a' },
    { locked: true, position: 2, page_number: 2, blur_url: '/api/series/7/locked/2' },
    { locked: false, position: 3, image_id: 12, page_number: 3, image_url: 'c' },
    { locked: true, position: 4, page_number: 4, blur_url: '/api/series/7/locked/4' },
    { locked: true, position: 5, page_number: 5, blur_url: '/api/series/7/locked/5' },
    { locked: false, position: 6, image_id: 15, page_number: 6, image_url: 'f' }
  ],
  dividers: [
    { id: 1, anchor_position: 1, title: 'Open', page_count: 3, locked: false },
    { id: 2, anchor_position: 4, title: 'Coming', page_count: 2, locked: true },
    { id: 3, anchor_position: 6, title: null, stated_part: 3, page_count: 1, locked: false }
  ]
}

describe('readerItems: locked pages and locked chapters', () => {
  const items = readerItems(BODY)

  it('keeps a single locked page in its place, with its blurred copy', () => {
    expect(items.map(i => i.key)).toEqual([
      'page-10', 'locked-2', 'page-12', 'chapter-2', 'page-15'
    ])
    expect(items[1]).toMatchObject({ locked: true, seq: 2, blur_url: '/api/series/7/locked/2' })
    expect(items[1].image_id).toBeUndefined()
  })

  it('folds a chapter of only locked pages into one card', () => {
    expect(items[3]).toMatchObject({
      lockedChapter: true, locked: true, pageCount: 2, seq: 4,
      chapterLabel: 'Coming', isChapterStart: true,
      blur_url: '/api/series/7/locked/4'
    })
  })

  it('heads each chapter with its title, or its part number', () => {
    expect(items.filter(i => i.isChapterStart).map(i => i.chapterLabel))
      .toEqual(['Open', 'Coming', 'Part 3'])
  })

  it('jumps no further than the last page number', () => {
    expect(lastSeq(items)).toBe(6)
    expect(lastSeq([])).toBe(0)
  })

  it('reads a series with no locked pages as before', () => {
    const plain = readerItems({
      pages: [{ image_id: 1, page_number: 1 }, { image_id: 2, page_number: 2 }]
    })
    expect(plain.map(i => [i.key, i.seq, i.locked])).toEqual([
      ['page-1', 1, false], ['page-2', 2, false]
    ])
  })
})

describe('seriesReader store: the saved place', () => {
  beforeEach(() => setActivePinia(createPinia()))
  afterEach(() => vi.restoreAllMocks())

  it('loadPlace reads the account\'s place in the series', async () => {
    const s = useSeriesReaderStore()
    stubFetch((url) => {
      expect(url).toContain('/api/series/7/progress')
      return { status: 200, body: { page: 2, image_id: 11, page_count: 5 } }
    })
    expect(await s.loadPlace(7)).toBe(11)
    expect(s.placeImageId).toBe(11)
  })

  it('loadPlace answers null when the place can\'t be read', async () => {
    const s = useSeriesReaderStore()
    stubFetch(() => ({ status: 500, body: { error: 'boom' } }))
    expect(await s.loadPlace(7)).toBe(null)
  })

  it('savePlace sends the picture the reader is on', async () => {
    const s = useSeriesReaderStore()
    const seen = []
    stubFetch((url, init) => {
      seen.push([url, init.method, JSON.parse(init.body)])
      return { status: 200, body: { page: 3, page_count: 5 } }
    })
    await s.savePlace(7, 12)
    expect(seen).toEqual([['/api/series/7/progress', 'PUT', { image_id: 12 }]])
    expect(s.placeImageId).toBe(12)
  })
})
