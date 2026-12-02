// How the gallery lays out its tiles, remembered per browser.
//
// "rows" keeps each picture's own shape: every row is one height and each
// tile is as wide as its picture is at that height (a justified layout). The
// grid does it in CSS alone — a tile's flex-grow and flex-basis are both its
// aspect ratio, so the tiles of a row stretch by the same factor and stay one
// height — so it needs no measuring and no relayout as pages load.
// "square" is the even grid of square crops.
//
// "stacked" folds each post's pictures into one tile with a count; opening
// the tile shows the post. "suggestions" shows each tile's suggested tags,
// one click to accept; the Untagged view shows them whatever this says.

import { ref, watch } from 'vue'

const KEY = 'fc.gallery.layout'
export const ROW_HEIGHT_MIN = 120
export const ROW_HEIGHT_MAX = 420
const DEFAULTS = { layout: 'rows', rowHeight: 240, stacked: true, suggestions: false }

// A very tall strip or a wide banner at its true shape would be a sliver or a
// whole row; past these bounds the tile is cropped to the bound instead.
const RATIO_MIN = 0.5
const RATIO_MAX = 2.5

function read() {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) || '{}')
    return {
      layout: saved.layout === 'square' ? 'square' : 'rows',
      rowHeight: clampHeight(saved.rowHeight ?? DEFAULTS.rowHeight),
      stacked: saved.stacked !== false,
      suggestions: saved.suggestions === true
    }
  } catch {
    return { ...DEFAULTS }
  }
}

export function clampHeight(v) {
  const n = Number(v)
  if (!Number.isFinite(n)) return DEFAULTS.rowHeight
  return Math.min(ROW_HEIGHT_MAX, Math.max(ROW_HEIGHT_MIN, Math.round(n)))
}

// The tile's width over its height: the picture's own, within the bounds,
// or 1 when its size is not known.
export function tileRatio(image) {
  const w = Number(image?.width)
  const h = Number(image?.height)
  if (!w || !h) return 1
  return Math.min(RATIO_MAX, Math.max(RATIO_MIN, w / h))
}

const saved = read()
const layout = ref(saved.layout)
const rowHeight = ref(saved.rowHeight)
const stacked = ref(saved.stacked)
const suggestions = ref(saved.suggestions)

watch([layout, rowHeight, stacked, suggestions], ([l, h, s, g]) => {
  try {
    localStorage.setItem(KEY, JSON.stringify({
      layout: l, rowHeight: h, stacked: s, suggestions: g
    }))
  } catch { /* private window: the choice lasts this visit only */ }
})

export function useGalleryLayout() {
  return { layout, rowHeight, stacked, suggestions }
}
