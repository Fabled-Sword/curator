import { defineStore } from 'pinia'
import { ref } from 'vue'
import { useApi } from '../composables/useApi.js'
import { useAsyncAction } from '../composables/useAsyncAction.js'

// The "viewport-center-in-third" rule, pure for unit tests.
// metrics: [{page_number, top, height}] in page order.
export function currentPageFromScroll(metrics, scrollTop, viewportH) {
  if (!metrics.length) return 1
  const target = scrollTop + viewportH / 3
  let cur = metrics[0].page_number
  for (const m of metrics) {
    if (target >= m.top) cur = m.page_number
  }
  return cur
}

export function progressPct(scrollTop, scrollHeight, clientHeight) {
  const denom = scrollHeight - clientHeight
  if (denom <= 0) return 0
  const pct = (scrollTop / denom) * 100
  return Math.min(100, Math.max(0, pct))
}

export function clampPage(n, total) {
  if (!total || total < 1) return 1
  if (!Number.isFinite(n) || n < 1) return 1
  if (n > total) return total
  return Math.floor(n)
}

// The page to open on for a saved place: the page showing the saved picture,
// or page 1 when there is no place or its picture isn't in this reading.
// Pages are found by picture, not number, because the numbers a reader sees
// can skip pages hidden from it.
export function resumeSeq(pages, imageId) {
  if (imageId == null) return 1
  const page = pages.find((p) => p.image_id === imageId)
  return page ? page.seq : 1
}

// Which chapters are read, given the picture the reader is on: {key of the
// chapter's first item: true|false}. A chapter is read once the place is on
// or past its last page, the page before the next chapter starts (or the
// last page of the series). Pages before the first chapter heading aren't in
// one.
export function chaptersRead(pages, placeImageId) {
  const at = placeImageId == null ? -1 : pages.findIndex((p) => p.image_id === placeImageId)
  const starts = []
  pages.forEach((p, i) => { if (p.isChapterStart) starts.push(i) })
  const out = {}
  starts.forEach((start, k) => {
    const last = k + 1 < starts.length ? starts[k + 1] - 1 : pages.length - 1
    out[pages[start].key] = at >= 0 && at >= last
  })
  return out
}

function chapterLabel(d) {
  return d.title || (d.stated_part != null ? `Part ${d.stated_part}` : 'Chapter')
}

// What the reader draws, in order, from GET /api/series/<id>/pages. A page
// it can open is a page; a page it hasn't been given yet is a locked page
// (its blurred copy, nothing that names the picture); a chapter of only
// locked pages is one locked-chapter card, not a run of blurred pages. A
// chapter heading sits on the item it begins at. `seq` is the page number
// the reader shows and jumps to; `key` identifies the item.
export function readerItems(body) {
  const pages = body.pages || []
  const startsAt = {}
  for (const d of body.dividers || []) {
    // Two headings on one page: the later one names it.
    startsAt[d.anchor_position] = d
  }
  const items = []
  let skipBefore = 0
  pages.forEach((p, i) => {
    const position = p.position ?? i + 1
    if (position < skipBefore) return
    const chapter = startsAt[position]
    if (chapter && chapter.locked) {
      items.push({
        key: `chapter-${chapter.id}`,
        seq: p.page_number,
        locked: true,
        lockedChapter: true,
        pageCount: chapter.page_count,
        blur_url: p.blur_url,
        isChapterStart: true,
        chapterLabel: chapterLabel(chapter)
      })
      skipBefore = position + chapter.page_count
      return
    }
    items.push({
      ...p,
      key: p.locked ? `locked-${position}` : `page-${p.image_id}`,
      seq: p.page_number,
      locked: !!p.locked,
      isChapterStart: !!chapter,
      chapterLabel: chapter ? chapterLabel(chapter) : 'Chapter'
    })
  })
  return items
}

// The highest page number the reader can jump to.
export function lastSeq(items) {
  return items.reduce((top, p) => (p.seq > top ? p.seq : top), 0)
}

export const useSeriesReaderStore = defineStore('seriesReader', () => {
  const api = useApi()

  const series = ref(null)
  const pages = ref([])
  // Pages in the series this reader is shown, and how many of those are
  // locked (not released to it yet).
  const pageCount = ref(0)
  const lockedCount = ref(0)
  const { loading, error, run } = useAsyncAction({ errorAs: 'message' })

  async function load(tagId) {
    series.value = null  // cleared upfront so they stay reset on error
    pages.value = []
    pageCount.value = 0
    lockedCount.value = 0
    await run(async () => {
      const body = await api.get(`/api/series/${tagId}/pages`)
      series.value = body.series
      // page_number is already the series-global reading order, so it
      // anchors scroll/jump directly (seq = page_number).
      pages.value = readerItems(body)
      pageCount.value = body.page_count ?? (body.pages || []).length
      lockedCount.value = body.locked_count ?? 0
    })
  }

  // The picture this account is on in the series (series_progress), saved as
  // the reader turns pages. Saving and reading it are conveniences: a failure
  // leaves the reader working and is not shown.
  const placeImageId = ref(null)

  async function loadPlace(tagId) {
    placeImageId.value = null
    try {
      const body = await api.get(`/api/series/${tagId}/progress`)
      placeImageId.value = body.image_id ?? null
    } catch { /* the series opens on page 1 */ }
    return placeImageId.value
  }

  async function savePlace(tagId, imageId) {
    placeImageId.value = imageId
    try {
      await api.put(`/api/series/${tagId}/progress`, { body: { image_id: imageId } })
    } catch { /* the next page turn saves again */ }
  }

  return {
    series, pages, pageCount, lockedCount, loading, error, load,
    placeImageId, loadPlace, savePlace
  }
})
