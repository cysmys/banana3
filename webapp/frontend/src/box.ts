import { clamp, contains, type Annotation, type Point } from './editor'
import { calibration, floorAnchor, place, roomVertices, type Room } from './room'

const faces = {
  正面: [[0, 1, 2, 3], 215], 背面: [[5, 4, 7, 6], 193],
  左侧面: [[4, 0, 3, 7], 161], 右侧面: [[1, 5, 6, 2], 175],
  顶面: [[4, 5, 1, 0], 238], 底面: [[3, 2, 6, 7], 135],
} as const
export type Side = keyof typeof faces
export const sides = Object.keys(faces) as Side[]
export type Design = Pick<Annotation, 'name' | 'description' | 'reference_asset_id'>
export interface Box extends Annotation {
  shape: 'box'
  depth: number
  yaw: number
  horizon: number
  faces: Partial<Record<Side, Design>>
  room?: Room
  distance?: number
}

export function newBox(p: Point, room: Room): Box {
  const camera = calibration(room)!
  const [x,z] = camera.floor(p)
  return place({ shape: 'box', xmin: 0, xmax: .24, ymin: .30, ymax: 1,
    depth: .18, yaw: 0, horizon: camera.vp[1], room, faces: {}, points: [], name: '', description: '' }, x, z)
}

// Perspective projection in image pixels. Keep in sync with backend/layout.py.
export function project(box: Box, width: number, height: number) {
  const vertices = box.room ? roomVertices(box, box.room) : legacyVertices(box, width, height)
  return sides.flatMap(side => {
    const [indices, shade] = faces[side]
    const points = indices.map(i => vertices[i])
    const [[x, y], [a, b], [u, v]] = points
    return (a - x) * (v - y) > (b - y) * (u - x) ? [{ side, points, shade }] : []
  })
}

function legacyVertices(box: Box, width: number, height: number) {
  const radians = box.yaw * Math.PI / 180
  const c = Math.cos(radians), s = Math.sin(radians)
  const center = (box.xmin + box.xmax) * width / 2
  const half = (box.xmax - box.xmin) * width / 2
  const depth = box.depth * Math.min(width, height) / 2
  const focal = 1.45 * Math.max(width, height)
  const vertices: Point[] = []
  for (const z of [depth, -depth]) {
    for (const [x, y] of [[-half, box.ymin], [half, box.ymin], [half, box.ymax], [-half, box.ymax]]) {
      const scale = focal / (focal - z * c + x * s)
      vertices.push([.5 + (center - width / 2 + x * c + z * s) * scale / width,
        box.horizon + (y - box.horizon) * scale])
    }
  }
  return vertices
}

export function hitSide(box: Box, width: number, height: number, p: Point) {
  return project(box, width, height).find(({ points }) =>
    contains({ ...box, shape: 'polygon', xmin: 0, ymin: 0, xmax: 1, ymax: 1, points }, p))?.side
}

export function resizeBox(box: Box, width: number, height: number): Box {
  const xmin = clamp((box.xmin + box.xmax - width) / 2, 0, 1 - width)
  const ymax = Math.max(height, box.ymax)
  return { ...box, xmin, xmax: xmin + width, ymin: ymax - height, ymax }
}

export function boxHandles(box: Box, width: number, height: number): Point[] {
  const corners = project(box, width, height).flatMap(face => face.points)
  const right = Math.max(...corners.map(p => p[0]))
  const top = Math.min(...corners.map(p => p[1]))
  const bottom = Math.max(...corners.map(p => p[1]))
  return [[clamp(right), clamp(top)], [box.room ? clamp(floorAnchor(box)[0]) : (box.xmin + box.xmax) / 2, clamp(bottom)]]
}

export function transformBox(box: Box, handle: number, start: Point, p: Point): Box {
  if (handle === 1) {
    const yaw = clamp(Math.round(box.yaw + (p[0] - start[0]) * 360), -180, 180)
    return { ...box, yaw }
  }
  const width = box.xmax - box.xmin, height = box.ymax - box.ymin
  const factor = clamp(1 + (p[0] - start[0] + start[1] - p[1]) / (width / 2 + height),
    .01 / Math.min(width, height, box.depth), 1 / Math.max(width, height, box.depth))
  return { ...resizeBox(box, width * factor, height * factor), depth: clamp(box.depth * factor, .01, 1) }
}
