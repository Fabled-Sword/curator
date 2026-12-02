// Zoom and pan for one picture in a canvas.
//
// - Click toggles between the fitted view and a zoomed one. A long strip (or a
//   wide panorama) zooms to fill the canvas across its short side, so a comic
//   strip opens at reading width; anything else zooms to 2x. The clicked point
//   stays under the cursor.
// - A drag pans, and the click that ends a drag does not toggle the zoom.
// - The wheel scrolls the zoomed picture (shift+wheel goes sideways); with
//   ctrl held, which is also what a trackpad pinch sends, it zooms at the
//   cursor.
// - zoomBy/setScale drive the toolbar's buttons and slider.
//
// `measure()` returns the canvas size, the picture's fitted (unzoomed) size
// and its natural width: { cw, ch, iw, ih, nw }, or null before it has laid
// out. The picture is centred in the canvas and scaled about its centre, so a
// translate of (x, y) at scale s puts picture point p at centre + (x, y) + s*p.

import { reactive } from 'vue'

export const MIN_SCALE = 1
const CLICK_SCALE = 2
// A picture that would have to grow more than this to fill the canvas is a
// strip or a panorama: its click zoom fills the canvas instead of doubling.
const LONG_FILL = 2
const MAX_FLOOR = 4      // the most you can zoom a small picture
const MAX_CEIL = 32
const STEP = 1.25        // one press of + or -
const DRAG_PX = 4        // movement before a press counts as a drag
const PINCH_SENSITIVITY = 0.01
const LINE_PX = 40       // a wheel "line" (deltaMode 1)

export function usePanZoom(measure = () => null) {
  const state = reactive({
    scale: 1,
    x: 0,
    y: 0,
    panning: false,
    // Off while dragging or scrolling, so the picture follows the hand
    // instead of easing behind it.
    smooth: true,
  })

  let press = null       // { x, y, panX, panY, id } while a button is down
  let dragged = false    // the press that is ending moved: swallow its click

  function geometry() {
    const g = measure()
    return g && g.iw > 0 && g.ih > 0 && g.cw > 0 && g.ch > 0 ? g : null
  }

  // The scale at which the picture covers the canvas both ways.
  function fillScale(g = geometry()) {
    return g ? Math.max(g.cw / g.iw, g.ch / g.ih) : CLICK_SCALE
  }

  function maxScale(g = geometry()) {
    if (!g) return MAX_FLOOR
    const actualPixels = g.nw ? g.nw / g.iw : 0
    return Math.min(MAX_CEIL, Math.max(MAX_FLOOR, fillScale(g), actualPixels * 2))
  }

  function clickScale(g = geometry()) {
    const fill = fillScale(g)
    return Math.min(maxScale(g), fill > LONG_FILL ? fill : CLICK_SCALE)
  }

  // Keep the picture over the canvas: no panning past its edges, and a side
  // that is smaller than the canvas stays centred.
  function clamp() {
    const g = geometry()
    if (!g) return
    const mx = Math.max(0, (g.iw * state.scale - g.cw) / 2)
    const my = Math.max(0, (g.ih * state.scale - g.ch) / 2)
    state.x = Math.min(mx, Math.max(-mx, state.x))
    state.y = Math.min(my, Math.max(-my, state.y))
  }

  function reset() {
    state.smooth = true
    state.scale = 1
    state.x = 0
    state.y = 0
  }

  // Zoom to `scale` keeping the point (px, py), measured from the canvas
  // centre, where it is on screen.
  function zoomAt(scale, px = 0, py = 0) {
    const next = Math.min(maxScale(), Math.max(MIN_SCALE, scale))
    if (next === MIN_SCALE) { state.scale = next; state.x = 0; state.y = 0; return }
    const k = next / state.scale
    state.x = px - (px - state.x) * k
    state.y = py - (py - state.y) * k
    state.scale = next
    clamp()
  }

  function setScale(scale) {
    state.smooth = true
    zoomAt(scale)
  }

  function zoomBy(steps) {
    setScale(state.scale * STEP ** steps)
  }

  function fromCentre(ev) {
    const r = ev.currentTarget?.getBoundingClientRect?.()
    if (!r) return [0, 0]
    return [ev.clientX - r.left - r.width / 2, ev.clientY - r.top - r.height / 2]
  }

  function toggleZoom(ev) {
    if (state.scale > MIN_SCALE) { reset(); return }
    state.smooth = true
    zoomAt(clickScale(), ...(ev ? fromCentre(ev) : [0, 0]))
  }

  function onWheel(ev) {
    ev.preventDefault()
    state.smooth = false
    if (ev.ctrlKey) {
      const [px, py] = fromCentre(ev)
      zoomAt(state.scale * Math.exp(-ev.deltaY * PINCH_SENSITIVITY), px, py)
      return
    }
    if (state.scale === MIN_SCALE) return
    const unit = ev.deltaMode === 1 ? LINE_PX
      : ev.deltaMode === 2 ? (geometry()?.ch || 800) : 1
    let dx = ev.deltaX * unit
    let dy = ev.deltaY * unit
    if (ev.shiftKey && !dx) { dx = dy; dy = 0 }
    state.x -= dx
    state.y -= dy
    clamp()
  }

  function onPointerDown(ev) {
    if (ev.button !== 0) return
    dragged = false
    press = { x: ev.clientX, y: ev.clientY, panX: state.x, panY: state.y, id: ev.pointerId }
    if (state.scale === MIN_SCALE) return
    state.panning = true
    state.smooth = false
    try { ev.currentTarget.setPointerCapture(ev.pointerId) } catch {}
  }

  function onPointerMove(ev) {
    if (!press) return
    const dx = ev.clientX - press.x
    const dy = ev.clientY - press.y
    if (!dragged && Math.hypot(dx, dy) > DRAG_PX) dragged = true
    if (!state.panning) return
    state.x = press.panX + dx
    state.y = press.panY + dy
    clamp()
  }

  function onPointerUp(ev) {
    press = null
    if (!state.panning) return
    state.panning = false
    try { ev.currentTarget.releasePointerCapture(ev.pointerId) } catch {}
  }

  // True once for the click that ends a drag, so the canvas can ignore it.
  function endedDrag() {
    const was = dragged
    dragged = false
    return was
  }

  return {
    state,
    handlers: {
      onWheel,
      onPointerDown,
      onPointerMove,
      onPointerUp,
      onPointerCancel: onPointerUp,
      onClick: toggleZoom,
    },
    endedDrag,
    zoomBy,
    setScale,
    maxScale,
    clamp,
    reset,
  }
}
