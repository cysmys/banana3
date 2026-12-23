export interface View { scale: number; x: number; y: number; fit: boolean }
export interface Size { width: number; height: number }
export const MIN_ZOOM = 0.05
export const MAX_ZOOM = 20

export function fitView(viewport: Size, image: Size): View {
  if (!viewport.width || !viewport.height || !image.width || !image.height) return { scale: 1, x: 0, y: 0, fit: true }
  const scale = Math.min(viewport.width / image.width, viewport.height / image.height, 1)
  return { scale: Math.max(0.001, scale), x: 0, y: 0, fit: true }
}

// x/y are offsets from the viewport center, in CSS pixels.
export function zoomAt(view: View, nextScale: number, point: { x: number; y: number }): View {
  const scale = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, nextScale))
  const ratio = scale / view.scale
  return { scale, x: point.x - (point.x - view.x) * ratio,
    y: point.y - (point.y - view.y) * ratio, fit: false }
}
