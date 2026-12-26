import { clamp, type Point } from './editor'
import type { Box } from './box'

// Rear wall clockwise from top left, followed by left and right floor guides.
export type Room = [Point, Point, Point, Point, Point, Point]
export const initialRoom: Room = [[.22,.2],[.78,.2],[.78,.76],[.22,.76],[.05,.92],[.95,.92]]

export function ray(a: Point, b: Point, t: number): Point {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t]
}

export function calibration(room: Room) {
  const [a,b,c,d,l,r] = room
  if (d[0] - l[0] < .01 || r[0] - c[0] < .01 || l[1] - d[1] < .01 || r[1] - c[1] < .01 ||
      b[0]-a[0] < .08 || c[0]-d[0] < .08 || d[1]-a[1] < .08 || c[1]-b[1] < .08) return null
  const left = (l[1]-d[1]) / (l[0]-d[0])
  const right = (r[1]-c[1]) / (r[0]-c[0])
  const vx = (c[1]-d[1]+left*d[0]-right*c[0]) / (left-right)
  const vy = d[1]+left*(vx-d[0])
  const vp: Point = [vx,vy]
  // Solve the unit-square-to-wall homography in homogeneous coordinates.
  const dx = a[0]-b[0]+c[0]-d[0], dy = a[1]-b[1]+c[1]-d[1]
  const det = (b[0]-c[0])*(d[1]-c[1])-(d[0]-c[0])*(b[1]-c[1])
  if (Math.abs(det) < .005) return null
  const g = (dx*(d[1]-c[1])-dy*(d[0]-c[0])) / det
  const h = (dy*(b[0]-c[0])-dx*(b[1]-c[1])) / det
  const minWeight = Math.min(1, 1+g, 1+h, 1+g+h)
  if (minWeight < .25) return null
  for (let i=0; i<4; i++) {
    const p = room[i], q = room[(i+1)%4]
    if ((q[0]-p[0])*(vy-p[1])-(q[1]-p[1])*(vx-p[0]) < .002) return null
  }
  const u = [(1+g)*b[0]-a[0], (1+g)*b[1]-a[1]]
  const v = [(1+h)*d[0]-a[0], (1+h)*d[1]-a[1]]
  const depthScale = minWeight * .45
  function project(x: number, y: number, z: number): Point {
    const depth = z * depthScale
    const weight = 1+g*x+h*y-depth
    return [(a[0]+u[0]*x+v[0]*y-depth*vx)/weight, (a[1]+u[1]*x+v[1]*y-depth*vy)/weight]
  }
  // Intersect the image ray with the floor (wall-local y = 1).
  function floor([px,py]: Point): Point {
    const ax = u[0]-px*g, ay = u[1]-py*g
    const bx = px-vx, by = py-vy
    const cx = px*(1+h)-a[0]-v[0], cy = py*(1+h)-a[1]-v[1]
    const determinant = ax*by-ay*bx
    if (determinant <= .00001) return [clamp((px-d[0])/(c[0]-d[0])),-1]
    return [(cx*by-cy*bx)/determinant, (ax*cy-ay*cx)/determinant/depthScale]
  }
  return { vp, project, floor }
}

export function place(box: Box, x: number, z: number): Box {
  const angle = box.yaw * Math.PI / 180
  const c = Math.abs(Math.cos(angle)), s = Math.abs(Math.sin(angle))
  const w = box.xmax-box.xmin
  const halfWidth = Math.max(w, w*c+box.depth*s)/2
  const halfDepth = (box.depth*c+w*s)/2
  const center = halfWidth >= .5 ? .5 : clamp(x, halfWidth, 1-halfWidth)
  const height = box.ymax-box.ymin
  return { ...box, xmin: Math.max(0,center-w/2), xmax: Math.min(1,center+w/2),
    ymin: 1-height, ymax: 1, distance: clamp(z,halfDepth,1.6-halfDepth) }
}

export function floorAnchor(box: Box): Point {
  return calibration(box.room!)!.project((box.xmin+box.xmax)/2, 1, box.distance!)
}

export function moveOnFloor(box: Box, dx: number, dy: number): Box {
  const [x,y] = floorAnchor(box)
  const [horizontal, depth] = calibration(box.room!)!.floor([x+dx, y+dy])
  return place(box, horizontal, depth)
}

export function roomVertices(box: Box, room: Room): Point[] {
  const camera = calibration(room)!
  const angle = box.yaw * Math.PI / 180
  const c = Math.cos(angle), s = Math.sin(angle)
  const half = (box.xmax-box.xmin)/2
  const center = box.xmin + half
  const points: Point[] = []
  for (const z of [box.depth/2, -box.depth/2]) {
    for (const [x,y] of [[-half,box.ymin],[half,box.ymin],[half,1],[-half,1]]) {
      points.push(camera.project(center + x*c + z*s, y, box.distance! + z*c - x*s))
    }
  }
  return points
}
