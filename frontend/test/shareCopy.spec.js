// Save for sharing builds its URLs here; the routes are in api/gallery.py.

import { describe, expect, it } from 'vitest'

import { MAX_SHARE_ZIP, shareCopyUrl, shareZipUrl } from '../src/utils/shareCopy.js'

describe('share copy URLs', () => {
  it('points one picture at its share route', () => {
    expect(shareCopyUrl(42)).toBe('/api/gallery/image/42/share')
  })

  it('lists a selection in the zip URL in selection order', () => {
    expect(shareZipUrl([9, 3, 5])).toBe('/api/gallery/share.zip?ids=9,3,5')
  })

  it('matches the server cap of 100 pictures per zip', () => {
    expect(MAX_SHARE_ZIP).toBe(100)
  })
})
