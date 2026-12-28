export type Shape = 'rect' | 'ellipse' | 'polygon' | 'box'
export type Point = [number, number]
export interface Annotation {
  xmin: number; ymin: number; xmax: number; ymax: number
  name: string; description: string; shape: Shape; points: Point[]
  reference_asset_id?: string | null
}
export interface EditorState {
  canUndo: boolean; canRedo: boolean; hasMask: boolean; revision: number; annotations: Annotation[]; warning: string
}
export const emptyEditor: EditorState = {
  canUndo: false, canRedo: false, hasMask: false, revision: 0, annotations: [], warning: '',
}
export const clamp = (value: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, value))
export function bounds(points: Point[]) {
  return { xmin: Math.min(...points.map(p => p[0])), ymin: Math.min(...points.map(p => p[1])),
    xmax: Math.max(...points.map(p => p[0])), ymax: Math.max(...points.map(p => p[1])) }
}
export function rectangle(a: Point, b: Point, shape: Shape): Annotation {
  return { ...bounds([a, b]), shape, points: [], name: '', description: '' }
}
export function moveAnnotation(a: Annotation, dx: number, dy: number): Annotation {
  dx = clamp(dx, -a.xmin, 1 - a.xmax); dy = clamp(dy, -a.ymin, 1 - a.ymax)
  return { ...a, xmin: a.xmin + dx, xmax: a.xmax + dx, ymin: a.ymin + dy, ymax: a.ymax + dy,
    points: a.points.map(([x, y]) => [x + dx, y + dy]) }
}
export function resizeAnnotation(a: Annotation, corner: number, p: Point): Annotation {
  const left = corner === 0 || corner === 3, top = corner === 0 || corner === 1
  const xmin = left ? clamp(p[0], 0, a.xmax - .0001) : a.xmin
  const xmax = !left ? clamp(p[0], a.xmin + .0001, 1) : a.xmax
  const ymin = top ? clamp(p[1], 0, a.ymax - .0001) : a.ymin
  const ymax = !top ? clamp(p[1], a.ymin + .0001, 1) : a.ymax
  return { ...a, xmin, xmax, ymin, ymax, points: a.points.map(([x, y]) => [
    xmin + (x - a.xmin) / (a.xmax - a.xmin) * (xmax - xmin),
    ymin + (y - a.ymin) / (a.ymax - a.ymin) * (ymax - ymin),
  ]) }
}
export function corners(a: Annotation): Point[] {
  return [[a.xmin, a.ymin], [a.xmax, a.ymin], [a.xmax, a.ymax], [a.xmin, a.ymax]]
}
export function contains(a: Annotation, [x, y]: Point): boolean {
  if (x < a.xmin || x > a.xmax || y < a.ymin || y > a.ymax) return false
  if (a.shape === 'ellipse') {
    const dx = (x - (a.xmin + a.xmax) / 2) / ((a.xmax - a.xmin) / 2)
    const dy = (y - (a.ymin + a.ymax) / 2) / ((a.ymax - a.ymin) / 2)
    return dx * dx + dy * dy <= 1
  }
  if (a.shape === 'polygon') {
    let inside = false
    for (let i = 0, j = a.points.length - 1; i < a.points.length; j = i++) {
      const [xi, yi] = a.points[i], [xj, yj] = a.points[j]
      if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) inside = !inside
    }
    return inside
  }
  return true
}

const TILE = 128, BUDGET = 64 * 1024 * 1024, MAX_STEPS = 40
type Tile = { x: number; y: number; before: ImageData; after: ImageData }
type Entry = { type: 'mask'; tiles: Tile[]; bytes: number } |
  { type: 'annotations'; before: Annotation[]; after: Annotation[]; bytes: number }
const clone = (a: Annotation[]) => structuredClone(a)

export class CanvasEditor {
  private ctx: CanvasRenderingContext2D | null = null
  private occupied = new Set<string>()
  private undoStack: Entry[] = []
  private redoStack: Entry[] = []
  private bytes = 0
  private before = new Map<string, { x: number; y: number; data: ImageData }>()
  private touched = new Set<string>()
  private overflow = false
  private revision = 0
  private annotations: Annotation[] = []
  private warning = ''
  constructor(private canvas: HTMLCanvasElement, private width: number, private height: number,
    private changed: (state: EditorState) => void) {}

  private context() {
    if (!this.ctx) {
      this.canvas.width = this.width; this.canvas.height = this.height
      this.ctx = this.canvas.getContext('2d', { willReadFrequently: true })
      if (!this.ctx) throw new Error('浏览器无法创建此尺寸的蒙版。')
    }
    return this.ctx
  }
  state(): EditorState {
    return { canUndo: !!this.undoStack.length, canRedo: !!this.redoStack.length, hasMask: !!this.occupied.size,
      revision: this.revision, annotations: clone(this.annotations), warning: this.warning }
  }
  private notify() { this.revision++; this.changed(this.state()) }
  private push(entry: Entry) {
    this.redoStack = []
    this.undoStack.push(entry); this.bytes += entry.bytes
    while (this.undoStack.length > MAX_STEPS || this.bytes > BUDGET) this.bytes -= this.undoStack.shift()!.bytes
  }
  begin() { this.before.clear(); this.touched.clear(); this.overflow = false; this.warning = '' }
  private tileRect(key: string) {
    const [tx, ty] = key.split(',').map(Number), x = tx * TILE, y = ty * TILE
    return { x, y, w: Math.min(TILE, this.width - x), h: Math.min(TILE, this.height - y) }
  }
  private touch(x1: number, y1: number, x2: number, y2: number) {
    const ctx = this.context()
    for (let ty = Math.max(0, Math.floor(y1 / TILE)); ty <= Math.min(Math.ceil(this.height / TILE) - 1, Math.floor(y2 / TILE)); ty++) {
      for (let tx = Math.max(0, Math.floor(x1 / TILE)); tx <= Math.min(Math.ceil(this.width / TILE) - 1, Math.floor(x2 / TILE)); tx++) {
        const key = `${tx},${ty}`
        if (this.touched.has(key)) continue
        this.touched.add(key)
        if (this.overflow) continue
        if (this.touched.size * TILE * TILE * 8 > BUDGET) {
          this.overflow = true; this.before.clear(); continue
        }
        const r = this.tileRect(key)
        this.before.set(key, { x: r.x, y: r.y, data: ctx.getImageData(r.x, r.y, r.w, r.h) })
      }
    }
  }
  stroke(a: Point, b: Point, size: number, erase: boolean) {
    const x1 = a[0] * this.width, y1 = a[1] * this.height
    const x2 = b[0] * this.width, y2 = b[1] * this.height, r = size / 2 + 2
    this.touch(Math.min(x1, x2) - r, Math.min(y1, y2) - r, Math.max(x1, x2) + r, Math.max(y1, y2) + r)
    const ctx = this.context()
    ctx.save(); ctx.globalCompositeOperation = erase ? 'destination-out' : 'source-over'
    ctx.strokeStyle = '#ff2a2a'; ctx.fillStyle = '#ff2a2a'; ctx.lineWidth = size; ctx.lineCap = 'round'; ctx.lineJoin = 'round'
    ctx.beginPath()
    if (x1 === x2 && y1 === y2) { ctx.arc(x1, y1, size / 2, 0, Math.PI * 2); ctx.fill() }
    else { ctx.moveTo(x1, y1); ctx.lineTo(x2, y2); ctx.stroke() }
    ctx.restore()
  }
  private updateOccupied(key: string) {
    const r = this.tileRect(key), data = this.context().getImageData(r.x, r.y, r.w, r.h).data
    let nonempty = false
    for (let i = 3; i < data.length; i += 4) if (data[i]) { nonempty = true; break }
    if (nonempty) this.occupied.add(key); else this.occupied.delete(key)
  }
  finish() {
    const ctx = this.context(), tiles: Tile[] = []
    for (const key of this.touched) {
      this.updateOccupied(key)
      const old = this.before.get(key)
      if (old && !this.overflow) {
        const r = this.tileRect(key)
        tiles.push({ x: r.x, y: r.y, before: old.data, after: ctx.getImageData(r.x, r.y, r.w, r.h) })
      }
    }
    if (this.overflow) {
      this.undoStack = []; this.redoStack = []; this.bytes = 0
      this.warning = '本次蒙版操作超过撤销内存上限，撤销历史已清空。'
    } else if (tiles.length) this.push({ type: 'mask', tiles,
      bytes: tiles.reduce((n, tile) => n + tile.before.data.byteLength + tile.after.data.byteLength, 0) })
    this.before.clear(); this.touched.clear(); this.notify()
  }
  clearMask() {
    if (!this.occupied.size) return
    this.begin()
    for (const key of this.occupied) {
      const r = this.tileRect(key); this.touch(r.x, r.y, r.x + r.w - 1, r.y + r.h - 1)
    }
    this.context().clearRect(0, 0, this.width, this.height); this.finish()
  }
  addRegions(regions: { xmin: number; ymin: number; xmax: number; ymax: number }[]) {
    if (!regions.length) return
    this.begin()
    for (const a of regions) {
      const x = Math.floor(a.xmin * this.width), y = Math.floor(a.ymin * this.height)
      const right = Math.ceil(a.xmax * this.width), bottom = Math.ceil(a.ymax * this.height)
      this.touch(x, y, right, bottom)
      const ctx = this.context(); ctx.fillStyle = '#ff2a2a'; ctx.fillRect(x, y, right - x, bottom - y)
    }
    this.finish()
  }
  loadAnnotations(items: Annotation[]) {
    this.annotations = clone(items)
    this.notify()
  }
  setAnnotations(next: Annotation[]) {
    if (next.length > 20) return
    const before = clone(this.annotations), after = clone(next)
    this.annotations = after; this.warning = ''
    this.push({ type: 'annotations', before, after, bytes: JSON.stringify([before, after]).length * 2 })
    this.notify()
  }
  private restore(entry: Entry, direction: 'before' | 'after') {
    if (entry.type === 'annotations') this.annotations = clone(entry[direction])
    else {
      const ctx = this.context()
      for (const tile of entry.tiles) {
        ctx.putImageData(tile[direction], tile.x, tile.y)
        this.updateOccupied(`${Math.floor(tile.x / TILE)},${Math.floor(tile.y / TILE)}`)
      }
    }
    this.warning = ''; this.notify()
  }
  undo() {
    const entry = this.undoStack.pop()
    if (!entry) return
    this.redoStack.push(entry); this.bytes -= entry.bytes; this.restore(entry, 'before')
  }
  redo() {
    const entry = this.redoStack.pop()
    if (!entry) return
    this.undoStack.push(entry); this.bytes += entry.bytes; this.restore(entry, 'after')
  }
  async exportMask(region?: { xmin: number; ymin: number; xmax: number; ymax: number }): Promise<File | null> {
    if (!region && !this.occupied.size) return null
    // Keep analysis edits separate from the user's painted mask and undo history.
    let source = this.canvas
    if (region) {
      source = document.createElement('canvas')
      source.width = this.width
      source.height = this.height
      const ctx = source.getContext('2d')
      if (!ctx) throw new Error('无法创建分析蒙版')
      const x = Math.floor(region.xmin*this.width), y = Math.floor(region.ymin*this.height)
      ctx.fillStyle = '#ff2a2a'
      ctx.fillRect(x,y,Math.ceil(region.xmax*this.width)-x,Math.ceil(region.ymax*this.height)-y)
    }
    const blob = await new Promise<Blob>((resolve, reject) =>
      source.toBlob(value => value ? resolve(value) : reject(new Error('蒙版编码失败')), 'image/png'))
    return new File([blob], 'mask.png', { type: 'image/png' })
  }
  dispose() { this.canvas.width = 1; this.canvas.height = 1; this.ctx = null }
}
