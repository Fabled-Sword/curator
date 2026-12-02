// @vitest-environment happy-dom
import { describe, expect, it } from 'vitest'

import {
  ROW_HEIGHT_MAX, ROW_HEIGHT_MIN, clampHeight, tileRatio, useGalleryLayout
} from '../src/composables/useGalleryLayout.js'
import GalleryItem from '../src/components/gallery/GalleryItem.vue'
import { freshPinia, mountComponent } from './support/mountComponent.js'

describe('tileRatio', () => {
  it('is the picture’s own width over height', () => {
    expect(tileRatio({ width: 1200, height: 800 })).toBe(1.5)
    expect(tileRatio({ width: 800, height: 1200 })).toBeCloseTo(0.667, 3)
  })

  it('crops a tall strip or a wide banner to the bounds', () => {
    expect(tileRatio({ width: 800, height: 12000 })).toBe(0.5)
    expect(tileRatio({ width: 6000, height: 500 })).toBe(2.5)
  })

  it('is square when the size is not known', () => {
    expect(tileRatio({ width: null, height: 500 })).toBe(1)
    expect(tileRatio({ width: 0, height: 0 })).toBe(1)
    expect(tileRatio(undefined)).toBe(1)
  })
})

describe('clampHeight', () => {
  it('keeps the row height within the slider’s range', () => {
    expect(clampHeight(10)).toBe(ROW_HEIGHT_MIN)
    expect(clampHeight(9999)).toBe(ROW_HEIGHT_MAX)
    expect(clampHeight('260')).toBe(260)
    expect(clampHeight('wide')).toBe(240)
  })
})

describe('GalleryItem shape', () => {
  const image = {
    id: 9, sha256: 'b'.repeat(64), mime: 'image/png',
    width: 600, height: 1200, thumbnail_url: '/t.png', artist: null,
  }

  it('takes its picture’s shape in rows and a square in the square grid', async () => {
    const { layout } = useGalleryLayout()
    layout.value = 'rows'
    const w = mountComponent(GalleryItem, { props: { image }, pinia: freshPinia() })
    expect(w.attributes('style')).toContain('--fc-ar: 0.5')
    layout.value = 'square'
    await w.vm.$nextTick()
    expect(w.attributes('style')).toContain('--fc-ar: 1')
  })
})
