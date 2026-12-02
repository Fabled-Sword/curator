// A picture shown cropped to one region of it (a figure, a face, a head): the
// tile takes the region's shape, within limits, and the thumbnail is scaled
// and shifted so the region fills the tile. A picture without a usable region
// (no crop, or no size to work the shape out from) shows whole.
//
// `p` is {width, height, crop: {x, y, w, h} | null}, the crop being the
// region's normalized box (0–1, top-left plus size).

export function cropOf (p) {
  return p.crop && p.width && p.height ? p.crop : null
}

// The tile's style: its aspect ratio, the region's own between 0.4 and 1.6
// so a sliver of a region doesn't make a sliver of a tile.
export function tileStyle (p) {
  const c = cropOf(p)
  const aspect = c ? (c.w * p.width) / (c.h * p.height) : 0.75
  return { aspectRatio: String(Math.min(1.6, Math.max(0.4, aspect))) }
}

// The thumbnail's style inside the tile: as wide as the tile over the region's
// share of the picture, moved so the region's corner meets the tile's.
export function imgStyle (p) {
  const c = cropOf(p)
  if (!c) return {}
  return {
    width: `${100 / c.w}%`,
    transform: `translate(${-c.x * 100}%, ${-c.y * 100}%)`
  }
}
