import { forwardRef, useCallback, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState,
  type PointerEvent as ReactPointerEvent } from 'react'
import { fitView, zoomAt, type View } from './canvasView'
import { bounds, CanvasEditor, clamp, contains, corners, moveAnnotation, rectangle, resizeAnnotation,
  type Annotation, type EditorState, type Point, type Shape } from './editor'
import { retryLocalImage, thumbnailUrl, type Asset, type Region } from './workspaceApi'
import { CanvasPreviews } from './CanvasPreviews'
import { boxHandles, hitSide, newBox, project, transformBox, type Box, type Side } from './box'
import { BoxPanel } from './BoxPanel'
import { RoomCalibration } from './RoomCalibration'
import { calibration, moveOnFloor, place, type Room } from './room'

export type Tool = 'select' | 'brush' | 'eraser' | 'annotate' | 'box'
export interface EditorHandle {
  undo: () => void; redo: () => void; clearMask: () => void; exportMask: (region?: Region) => Promise<File | null>
  addRegions: (regions: Region[]) => void; deleteSelected: () => void
  loadAnnotations: (items: Annotation[]) => void
}
interface Props {
  practice?: {
    room?: Room
    acceptFloor?: (p: Point) => boolean
    image: string
    alt?: string
    onStroke?: (mask: HTMLCanvasElement) => void
    overlay: (vertices: Point[], scale: number) => React.ReactNode
    drawing: boolean
    acceptRect: (item: Annotation) => boolean
    acceptPoint: (point: Point, index: number, scale: number) => boolean
    acceptFinish: (count: number) => boolean
    onReady: () => void
  }
  onVertexCount: (count: number) => void
  asset: Asset | null; onOpen: () => void; onDropFile: (file: File) => void
  tool: Tool; shape: Shape; brushSize: number; onEditorChange: (state: EditorState) => void
  onAnnotationsChange: (assetId: string, items: Annotation[]) => void
  onError: (message: string) => void; regions: Region[]; selectedRegion?: number; onRegion?: (index: number) => void
  uploadReference: (file: File) => Promise<string | null>
}
const ANNOTATION_DRAG_THRESHOLD = 5 // CSS pixels, independent of image zoom
type Drag = { id: number; kind: 'pan'; x: number; y: number } |
  { id: number; kind: 'stroke'; last: Point } |
  { id: number; kind: 'draw'; start: Point } |
  { id: number; kind: 'annotation'; index: number; start: Point; original: Annotation; handle: number; press?: Point }

export const CanvasViewport = forwardRef<EditorHandle, Props>(function CanvasViewport(
  { asset, onOpen, onDropFile, tool, shape, brushSize, onEditorChange, onAnnotationsChange, onError, regions, selectedRegion, onRegion, uploadReference, onVertexCount, practice }, ref,
) {
  const stage = useRef<HTMLDivElement>(null)
  const brushCursor = useRef<HTMLSpanElement>(null)
  const maskCanvas = useRef<HTMLCanvasElement>(null)
  const editor = useRef<CanvasEditor | null>(null)
  const viewRef = useRef<View>({ scale: 1, x: 0, y: 0, fit: true })
  const [view, setView] = useState(viewRef.current)
  const [panning, setPanning] = useState(false)
  const [annotations, setAnnotations] = useState<Annotation[]>([])
  const [selected, setSelected] = useState(-1)
  const [side, setSide] = useState<Side>('正面')
  const [calibrating, setCalibrating] = useState(false)
  const [confirmedRoom, setConfirmedRoom] = useState<Room>()
  const room = (annotations.find(item => item.shape === 'box') as Box | undefined)?.room ?? practice?.room ?? confirmedRoom
  function confirmRoom(value: Room) {
    setConfirmedRoom(value)
    setCalibrating(false)
    const camera = calibration(value)!
    if (annotations.some(item => item.shape === 'box')) {
      editor.current?.setAnnotations(annotations.map(item => {
        if (item.shape !== 'box') return item
        const box = item as Box
        const center = (box.xmin + box.xmax) / 2
        const [x, z] = box.room ? [center, box.distance!] : camera.floor([center, box.ymax])
        return place({ ...box, room: value, horizon: camera.vp[1] }, x, z)
      }))
    }
  }
  const [polygon, setPolygon] = useState<Point[]>([])
  const [cursor, setCursor] = useState<Point | null>(null)
  useEffect(() => onVertexCount(polygon.length), [polygon.length, onVertexCount])
  const [preview, setPreview] = useState<Annotation | null>(null)
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const referenceInput = useRef<HTMLInputElement>(null)
  const space = useRef(false)
  const drag = useRef<Drag | null>(null)
  const polygonRef = useRef<Point[]>([])
  const loadingAnnotations = useRef(false)
  const callbacks = useRef({ onEditorChange, onAnnotationsChange, onError })
  callbacks.current = { onEditorChange, onAnnotationsChange, onError }
  const apply = useCallback((next: View) => { viewRef.current = next; setView(next) }, [])
  const fit = useCallback(() => {
    if (asset && stage.current) apply(fitView(stage.current.getBoundingClientRect(), asset))
  }, [asset, apply])
  useLayoutEffect(() => {
    const previousDrag = drag.current
    drag.current = null; space.current = false; setPanning(false)
    if (previousDrag && stage.current?.hasPointerCapture(previousDrag.id)) stage.current.releasePointerCapture(previousDrag.id)
    setSelected(-1); setPreview(null); updatePolygon([])
    setAnnotations([]); setConfirmedRoom(undefined); setCalibrating(false); fit()
    if (!asset || !maskCanvas.current) return
    let previousAnnotations = '[]'
    const instance = new CanvasEditor(maskCanvas.current, asset.width, asset.height, state => {
      setAnnotations(state.annotations)
      callbacks.current.onEditorChange(state)
      const serialized = JSON.stringify(state.annotations)
      if (serialized !== previousAnnotations && !loadingAnnotations.current) {
        callbacks.current.onAnnotationsChange(asset.id, state.annotations)
      }
      previousAnnotations = serialized
    })
    editor.current = instance
    callbacks.current.onEditorChange(instance.state())
    const observer = new ResizeObserver(() => { if (viewRef.current.fit) fit() })
    if (stage.current) observer.observe(stage.current)
    return () => { observer.disconnect(); instance.dispose(); editor.current = null }
  }, [asset, fit])

  function deleteSelected() {
    if (selected < 0) return
    editor.current?.setAnnotations(annotations.filter((_, i) => i !== selected)); setSelected(-1); setPreview(null)
  }
  useImperativeHandle(ref, () => ({
    undo: () => {
      if (polygonRef.current.length) return undoVertex()
      editor.current?.undo(); setSelected(-1); setPreview(null)
    },
    redo: () => { editor.current?.redo(); setSelected(-1); setPreview(null) },
    clearMask: () => editor.current?.clearMask(),
    exportMask: async region => editor.current?.exportMask(region) ?? null,
    addRegions: items => editor.current?.addRegions(items),
    loadAnnotations: items => {
      loadingAnnotations.current = true
      try { editor.current?.loadAnnotations(items) } finally { loadingAnnotations.current = false }
    },
    deleteSelected,
  }))
  // Replacing a reference image must not reset text still being edited.
  const savedName = annotations[selected]?.name ?? ''
  const savedDescription = annotations[selected]?.description ?? ''
  useEffect(() => {
    setName(savedName); setDescription(savedDescription)
  }, [selected, savedName, savedDescription])
  function updatePolygon(points: Point[]) {
    polygonRef.current = points
    setPolygon(points)
    if (!points.length) setCursor(null)
  }
  function undoVertex() { updatePolygon(polygonRef.current.slice(0, -1)) }
  function nearStart(p: Point, points: Point[]) {
    return points.length >= 3 && asset && Math.hypot(
      (p[0] - points[0][0]) * asset.width, (p[1] - points[0][1]) * asset.height,
    ) * view.scale <= 12
  }
  function finishPolygon() {
    const points = polygonRef.current
    if (practice && !practice.acceptFinish(points.length)) return
    if (points.length >= 3 && annotations.length < 20) {
      const item: Annotation = { ...bounds(points), points, shape: 'polygon', name: '', description: '' }
      editor.current?.setAnnotations([...annotations, item]); if (!practice) setSelected(annotations.length)
    }
    updatePolygon([])
  }
  useEffect(() => {
    const element = stage.current
    if (!element || !asset) return
    function wheel(event: WheelEvent) {
      event.preventDefault()
      const rect = element!.getBoundingClientRect()
      const point = { x: event.clientX - rect.left - rect.width / 2, y: event.clientY - rect.top - rect.height / 2 }
      if (event.deltaY) apply(zoomAt(viewRef.current, viewRef.current.scale * (event.deltaY < 0 ? 1.15 : 1 / 1.15), point))
    }
    function keydown(event: KeyboardEvent) {
      if (!element!.getClientRects().length || (!practice && document.querySelector('[aria-modal="true"]'))) return
      const target = event.target as HTMLElement | null
      if (target?.closest('input, textarea, select, [contenteditable]')) return
      if (event.code === 'Space' && !target?.closest('button, a, summary')) { event.preventDefault(); space.current = true }
      if (event.key === 'Escape') {
        if (practice && polygonRef.current.length) event.preventDefault()
        updatePolygon([]); setPreview(null); setSelected(-1)
      }
      if (polygonRef.current.length) {
        const shortcut = event.ctrlKey || event.metaKey
        if (event.key === 'Backspace' || (shortcut && ['z', 'y'].includes(event.key.toLowerCase()))) {
          event.preventDefault()
          if (!event.repeat && (event.key === 'Backspace' || (!event.shiftKey && event.key.toLowerCase() === 'z'))) undoVertex()
          return
        }
      }
      if (practice) return
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'z') {
        event.preventDefault(); event.shiftKey ? editor.current?.redo() : editor.current?.undo(); setSelected(-1)
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'y') {
        event.preventDefault(); editor.current?.redo(); setSelected(-1)
      }
      if ((event.key === 'Delete' || event.key === 'Backspace') && selected >= 0) {
        event.preventDefault(); deleteSelected()
      }
    }
    function release() { space.current = false; setPanning(false) }
    function keyup(event: KeyboardEvent) { if (event.code === 'Space') release() }
    element.addEventListener('wheel', wheel, { passive: false })
    window.addEventListener('keydown', keydown); window.addEventListener('keyup', keyup); window.addEventListener('blur', release)
    return () => {
      element.removeEventListener('wheel', wheel)
      window.removeEventListener('keydown', keydown); window.removeEventListener('keyup', keyup); window.removeEventListener('blur', release)
    }
  })
  useEffect(() => { updatePolygon([]); setPreview(null); if (tool !== 'annotate') setSelected(-1) }, [tool, shape])
  useEffect(() => {
    if (tool === 'box' && !room) setCalibrating(true)
    if (tool !== 'box') setCalibrating(false)
  }, [tool, !!room, asset?.id])
  function position(event: { clientX: number; clientY: number }): Point {
    const rect = stage.current!.getBoundingClientRect(), v = viewRef.current
    return [(event.clientX - rect.left - rect.width / 2 - v.x) / v.scale / asset!.width + .5,
      (event.clientY - rect.top - rect.height / 2 - v.y) / v.scale / asset!.height + .5]
  }
  const bounded = (p: Point): Point => [clamp(p[0]), clamp(p[1])]
  function capture(event: ReactPointerEvent<HTMLDivElement>, next: Drag) {
    if (next.kind === 'annotation') next.press = [event.clientX, event.clientY]
    event.preventDefault(); drag.current = next; event.currentTarget.setPointerCapture(event.pointerId)
  }
  function down(event: ReactPointerEvent<HTMLDivElement>) {
    if (!asset || !editor.current) return
    event.currentTarget.focus({ preventScroll: true })
    const id = event.pointerId
    if (event.button === 1 || (event.button === 0 && space.current) || (event.pointerType === 'touch' && tool === 'select')) {
      capture(event, { id, kind: 'pan', x: event.clientX, y: event.clientY }); setPanning(true); return
    }
    if (event.button !== 0) return
    if (practice && !practice.drawing) return
    const p = position(event), inside = p.every(n => n >= 0 && n <= 1)
    if ((tool === 'brush' || tool === 'eraser') && inside) {
      editor.current.begin()
      try { editor.current.stroke(p, p, brushSize, tool === 'eraser') }
      catch { onError('无法创建此尺寸的蒙版。'); return }
      capture(event, { id, kind: 'stroke', last: p }); return
    }
    if (tool !== 'select' && tool !== 'annotate' && tool !== 'box') return
    if (tool === 'box' && !room) { setCalibrating(true); return }
    const tolerance = 9 / viewRef.current.scale
    const near = (q: Point) => Math.hypot((p[0] - q[0]) * asset.width, (p[1] - q[1]) * asset.height) <= tolerance
    // Once drawing starts, vertices take priority over dragging existing annotations.
    const points = polygonRef.current
    if (tool === 'annotate' && shape === 'polygon' && points.length) {
      if (nearStart(p, points)) return finishPolygon()
      if (inside && points.length < 32 && !near(points[points.length - 1])) {
        if (practice && !practice.acceptPoint(p, points.length, view.scale)) return
        updatePolygon([...points, p])
        setCursor(p)
      }
      return
    }
    if (practice && tool === 'annotate' && inside) {
      if (shape === 'polygon') {
        if (practice.acceptPoint(p, 0, view.scale)) updatePolygon([p])
      } else capture(event, { id, kind: 'draw', start: bounded(p) })
      return
    }
    const current = annotations[selected]
    if (current && !practice) {
      const handles = current.shape === 'box' ? boxHandles(current as Box, asset.width, asset.height) :
        current.shape === 'polygon' ? current.points : corners(current)
      const handle = handles.findIndex(near)
      if (handle >= 0) {
        capture(event, { id, kind: 'annotation', index: selected, start: p, original: current, handle }); return
      }
    }
    let hit = -1
    for (let i = annotations.length - 1; i >= 0; i--) {
      const item = annotations[i]
      if (item.shape === 'box') {
        if (tool === 'annotate') continue
        const face = hitSide(item as Box, asset.width, asset.height, p)
        if (!face) continue
        setSide(face); hit = i; break
      }
      if (tool !== 'box' && contains(item, p)) { hit = i; break }
    }
    if (hit >= 0) {
      setSelected(hit)
      capture(event, { id, kind: 'annotation', index: hit, start: p, original: annotations[hit], handle: -1 }); return
    }
    if (practice && tool === 'box' && (annotations.length || !practice.acceptFloor?.(p))) return
    setSelected(-1)
    if (tool === 'box' && inside && room) {
      const [x,z] = calibration(room)!.floor(p)
      if (z < -.001 || x < 0 || x > 1 || z > 1.6) { onError('请点击校准后的地面放置立方体。'); return }
      onError('')
      if (annotations.length >= 20) { onError('每张图片最多可放置 20 个标注或立方体。'); return }
      const box = newBox(p, room)
      editor.current.setAnnotations([...annotations, box])
      setSide('正面'); setSelected(annotations.length)
      return
    }
    // In selection mode, dragging the image or empty canvas pans the view.
    // Annotation handles and shapes retain priority above.
    if (tool === 'select') {
      capture(event, { id, kind: 'pan', x: event.clientX, y: event.clientY }); setPanning(true); return
    }
    if (tool !== 'annotate' || !inside || annotations.length >= 20) return
    if (shape === 'polygon') {
      updatePolygon([p])
      return
    }
    capture(event, { id, kind: 'draw', start: bounded(p) })
  }
  // Keep pointer movement outside React state and off the exported mask.
  function positionBrush(event: ReactPointerEvent<HTMLDivElement>) {
    const ring = brushCursor.current
    if (!ring) return
    if (event.pointerType === 'touch') { ring.hidden = true; return }
    const rect = event.currentTarget.getBoundingClientRect()
    ring.style.transform = `translate(${event.clientX - rect.left}px, ${event.clientY - rect.top}px) translate(-50%, -50%)`
    ring.hidden = false
  }
  function move(event: ReactPointerEvent<HTMLDivElement>) {
    positionBrush(event)
    const d = drag.current
    if (!d && asset && polygonRef.current.length && event.pointerType !== 'touch') setCursor(position(event))
    if (!d || d.id !== event.pointerId || !asset) return
    if (d.kind === 'pan') {
      const v = viewRef.current
      apply({ ...v, x: v.x + event.clientX - d.x, y: v.y + event.clientY - d.y, fit: false })
      drag.current = { ...d, x: event.clientX, y: event.clientY }; return
    }
    if (d.kind === 'annotation' && d.press) {
      if (Math.hypot(event.clientX - d.press[0], event.clientY - d.press[1]) < ANNOTATION_DRAG_THRESHOLD) return
      // After activation, allow fine adjustments even back near the press point.
      delete d.press
    }
    const p = bounded(position(event))
    if (d.kind === 'stroke') {
      try { editor.current?.stroke(d.last, p, brushSize, tool === 'eraser') }
      catch { onError('蒙版绘制失败。') }
      d.last = p
    } else if (d.kind === 'draw') setPreview(rectangle(d.start, p, shape))
    else {
      let next: Annotation
      if (d.original.shape === 'box' && (d.original as Box).room) {
        const box = d.original as Box
        if (d.handle < 0) next = moveOnFloor(box, p[0] - d.start[0], p[1] - d.start[1])
        else {
          const changed = transformBox(box, d.handle, d.start, p)
          next = place(changed, (changed.xmin + changed.xmax)/2, box.distance!)
        }
      } else if (d.handle < 0) next = moveAnnotation(d.original, p[0] - d.start[0], p[1] - d.start[1])
      else if (d.original.shape === 'box') next = transformBox(d.original as Box, d.handle, d.start, p)
      else if (d.original.shape === 'polygon') {
        const points = d.original.points.map((q, i) => i === d.handle ? p : q)
        next = { ...d.original, ...bounds(points), points }
      } else next = resizeAnnotation(d.original, d.handle, p)
      setPreview(next)
    }
  }
  function up(event: ReactPointerEvent<HTMLDivElement>) {
    const d = drag.current
    if (!d || d.id !== event.pointerId) return
    drag.current = null; setPanning(false)
    if (d.kind === 'stroke') {
      editor.current?.finish()
      if (maskCanvas.current) practice?.onStroke?.(maskCanvas.current)
    }
    else if (d.kind === 'draw' && preview && asset &&
      (preview.xmax - preview.xmin) * asset.width * viewRef.current.scale >= 5 &&
      (preview.ymax - preview.ymin) * asset.height * viewRef.current.scale >= 5) {
      if (!practice || practice.acceptRect(preview)) {
        editor.current?.setAnnotations([...annotations, preview])
        if (!practice) setSelected(annotations.length)
      }
    } else if (d.kind === 'annotation' && preview && preview.xmax > preview.xmin && preview.ymax > preview.ymin &&
      JSON.stringify(preview) !== JSON.stringify(d.original)) {
      const next = annotations.slice(); next[d.index] = preview; editor.current?.setAnnotations(next)
    }
    setPreview(null)
  }
  function saveLabel() {
    if (!annotations[selected]) return
    const next = annotations.slice(); next[selected] = { ...next[selected], name: name.trim(), description: description.trim() }
    if (JSON.stringify(next[selected]) !== JSON.stringify(annotations[selected])) editor.current?.setAnnotations(next)
  }
  const transform = `translate(-50%, -50%) translate(${view.x}px, ${view.y}px) scale(${view.scale})`
  const layerStyle = asset ? { width: asset.width, height: asset.height, transform } : undefined
  const display = annotations.map((a, i) => preview && (drag.current?.kind === 'annotation' && drag.current.index === i ||
    preview.shape === 'box' && selected === i) ? preview : a)
  const selectedBox = display[selected]?.shape === 'box' ? display[selected] as Box : null
  function updateBox(box: Box, commit: boolean) {
    if (box.room) box = place(box, (box.xmin + box.xmax)/2, box.distance!)
    if (!commit) { setPreview(box); return }
    setPreview(null)
    if (JSON.stringify(box) === JSON.stringify(annotations[selected])) return
    const next = annotations.slice()
    next[selected] = box
    editor.current?.setAnnotations(next)
  }
  const drawing = preview && drag.current?.kind === 'draw' ? [...display, preview] : display
  const sx = asset?.width ?? 1, sy = asset?.height ?? 1
  const closing = cursor && nearStart(cursor, polygon)
  const tip = closing ? polygon[0] : cursor && polygon.length < 32 ? bounded(cursor) : null
  const last = polygon[polygon.length - 1]
  return <div className="canvas-area" onDragOver={event => event.preventDefault()}
    onDrop={event => { event.preventDefault(); if (event.dataTransfer.files[0]) onDropFile(event.dataTransfer.files[0]) }}>
    <div ref={stage} className={`canvas-stage ${panning ? 'panning' : ''} tool-${tool}`} tabIndex={0}
      aria-label="图片画布" onPointerDown={down} onPointerMove={move} onPointerUp={up} onPointerCancel={up}
      onPointerEnter={positionBrush}
      onPointerLeave={() => { setCursor(null); if (brushCursor.current) brushCursor.current.hidden = true }}
      onLostPointerCapture={up} onContextMenu={event => { if (tool === 'annotate' && shape === 'polygon') { event.preventDefault(); finishPolygon() } }}
      onDoubleClick={() => { if (tool === 'annotate' && shape === 'polygon') finishPolygon(); else fit() }}>
    {practice ? <img className="canvas-image" src={practice.image} style={layerStyle} draggable={false}
      alt={practice.alt ?? '练习用卧室毛坯图'} onLoad={practice.onReady} onError={() => onError('教学图片加载失败，请退出后重试。')} />
      : <CanvasPreviews asset={asset} style={layerStyle} />}
      {asset ? <>
        <canvas ref={maskCanvas} className="canvas-layer mask-layer" style={layerStyle} aria-hidden="true" />
        <svg className="canvas-layer annotation-layer" style={layerStyle} viewBox={`0 0 ${sx} ${sy}`} aria-hidden="true">
          <svg style={{ width: sx, height: sy, overflow: 'hidden' }}>
            {display.map((item, index) => item.shape === 'box' && project(item as Box, sx, sy).map(face =>
              <polygon key={index + face.side} data-face={face.side}
                points={face.points.map(([x, y]) => `${x*sx},${y*sy}`).join(' ')}
                fill={selected === index && side === face.side ? '#f6d589' : `rgb(${face.shade} ${face.shade} ${face.shade})`}
                stroke={selected === index ? '#e3a723' : '#494e55'} strokeWidth={1.5 / view.scale} />))}
          </svg>
          {!practice && selectedBox && boxHandles(selectedBox, sx, sy).map(([x, y], i) =>
            <g key={i} data-box-handle={i} transform={`translate(${x*sx} ${y*sy}) scale(${1/view.scale})`}>
              <circle r="10" fill="#f5c451" stroke="#151921" />
              <text textAnchor="middle" y="5" fill="#151921" fontSize="15">{i ? '↻' : '↗'}</text>
            </g>)}
          {drawing.map((a, i) => {
            if (a.shape === 'box') return null
            const x = a.xmin * sx, y = a.ymin * sy, w = (a.xmax - a.xmin) * sx, h = (a.ymax - a.ymin) * sy
            const color = selected === i ? '#f5c451' : '#ffe600'
            const style = { stroke: color, strokeWidth: 2 / view.scale, fill: '#ffe60018' }
            return <g key={i}>
              {a.shape === 'ellipse' ? <ellipse cx={x + w / 2} cy={y + h / 2} rx={w / 2} ry={h / 2} {...style} /> :
                a.shape === 'polygon' ? <polygon points={a.points.map(([px, py]) => `${px * sx},${py * sy}`).join(' ')} {...style} /> :
                  <rect x={x} y={y} width={w} height={h} {...style} />}
              <text x={x + 4 / view.scale} y={y + 14 / view.scale} fill={color} fontSize={12 / view.scale}>{i + 1} {a.name}</text>
              {selected === i && (a.shape === 'polygon' ? a.points : corners(a)).map(([px, py], n) =>
                <circle key={n} cx={px * sx} cy={py * sy} r={5 / view.scale} fill="#f5c451" stroke="#171c22" strokeWidth={1 / view.scale} />)}
            </g>
          })}
          {practice?.overlay(polygon, view.scale)}
          {!!polygon.length && <g className="polygon-draft" stroke="#f5c451" strokeWidth={2 / view.scale}>
            <polyline points={polygon.map(([x, y]) => `${x * sx},${y * sy}`).join(' ')}
              fill={polygon.length >= 3 ? '#f5c45124' : 'none'} />
            {tip && <line x1={last[0] * sx} y1={last[1] * sy} x2={tip[0] * sx} y2={tip[1] * sy}
              strokeDasharray={`${6 / view.scale} ${4 / view.scale}`} />}
            {closing && <circle className="close-ring" cx={polygon[0][0] * sx} cy={polygon[0][1] * sy}
              r={12 / view.scale} fill="#f5c45155" />}
            {polygon.map(([x, y], i) => <circle key={i} cx={x * sx} cy={y * sy}
              r={(i === 0 ? closing ? 7 : 5 : 4) / view.scale} fill={i === 0 ? '#fff0bd' : '#f5c451'}
              stroke="#171c22" strokeWidth={1.5 / view.scale} />)}
          </g>}
        </svg>
        {onRegion && regions.map((r,i) => {
          const x = ((r.xmin+r.xmax)/2-.5)*sx*view.scale+view.x
          const y = ((r.ymin+r.ymax)/2-.5)*sy*view.scale+view.y
          return <button type="button" key={i} className="object-pin" aria-pressed={selectedRegion===i}
            style={{left: 'calc(50% + '+x+'px)', top: 'calc(50% + '+y+'px)'}}
            onPointerDown={e=>e.stopPropagation()} onDoubleClick={e=>e.stopPropagation()}
            onClick={()=>onRegion(i)}>
            <span className={x>0?'pin-name flip':'pin-name'}>{r.name}</span>
          </button>
        })}
        {(tool === 'brush' || tool === 'eraser') &&
          <span ref={brushCursor} className="brush-cursor" hidden aria-hidden="true"
            style={{ width: brushSize * view.scale, height: brushSize * view.scale }} />}
      </> : <div className="canvas-empty"><h1>AI效果图创作工作台</h1><p>在下方输入提示词即可文生图</p>
        <p>打开图片或拖入图片开始编辑</p><button className="secondary" onClick={onOpen}>打开图片</button></div>}
    </div>
    {asset && <button className="zoom-pill" onClick={fit} title="适应画布">{Math.round(view.scale * 100)}% · 适应</button>}
    {!practice && asset && tool === 'box' && !selectedBox && <div className="tool-options">
      <button className="secondary" onClick={() => setCalibrating(true)}>{room ? '重新校准透视' : '校准透视'}</button>
      {room && <small>点击地面添加，拖动柜体移动</small>}
    </div>}
    {asset && calibrating && <RoomCalibration asset={asset} previous={room} confirm={confirmRoom} cancel={() => setCalibrating(false)} />}
    {!practice && selectedBox && <BoxPanel key={selected} box={selectedBox} index={selected} side={side} select={setSide}
      width={sx} height={sy} change={updateBox} remove={deleteSelected} close={() => setSelected(-1)}
      upload={file => {
        const instance = editor.current
        void uploadReference(file).then(id => {
          if (!id || !instance || instance !== editor.current) return
          const next = instance.state().annotations
          if (JSON.stringify(next[selected]) !== JSON.stringify(selectedBox)) {
            callbacks.current.onError('上传期间立方体已变化，请重新选择参考图。')
            return
          }
          const design = selectedBox.faces[side] ?? { name: '', description: '' }
          const updated: Box = { ...selectedBox, faces: { ...selectedBox.faces, [side]: { ...design, reference_asset_id: id } } }
          next[selected] = updated
          instance.setAnnotations(next)
        })
      }} />}
    {!practice && (tool === 'annotate' || tool === 'select') && annotations[selected] &&
      annotations[selected].shape !== 'box' && <div className="annotation-editor">
      <strong>标注 {selected + 1}</strong>
      <input aria-label="标注名称" placeholder="物品名称" maxLength={80} value={name} onChange={e => setName(e.target.value)} />
      <textarea aria-label="标注描述" placeholder="位置与物品要求" maxLength={1000} value={description} onChange={e => setDescription(e.target.value)} />
      {annotations[selected].reference_asset_id && <img className="annotation-reference-preview"
        src={thumbnailUrl(annotations[selected].reference_asset_id!)} alt="此标注参考图" onError={retryLocalImage} />}
      <input ref={referenceInput} hidden type="file" accept="image/png,image/jpeg,image/webp" onChange={event => {
        const file = event.target.files?.[0]; event.target.value = ''
        const index = selected, original = annotations[index], instance = editor.current
        if (file && original) void uploadReference(file).then(id => {
          if (!id || !instance || instance !== editor.current) return
          const next = instance.state().annotations
          if (JSON.stringify(next[index]) !== JSON.stringify(original)) {
            callbacks.current.onError('标注在上传期间发生变化，请为该标注重新选择参考图。')
            return
          }
          next[index] = { ...original, reference_asset_id: id }
          instance.setAnnotations(next)
        })
      }} />
      <button type="button" className="secondary" onClick={() => referenceInput.current?.click()}>
        {annotations[selected].reference_asset_id ? '更换此标注参考图' : '上传此标注参考图'}</button>
      {annotations[selected].reference_asset_id && <button type="button" className="secondary" onClick={() => {
        const next = annotations.slice(); next[selected] = { ...next[selected], reference_asset_id: null }
        editor.current?.setAnnotations(next)
      }}>移除此参考图</button>}
      <div className="actions"><button onClick={saveLabel}>保存</button><button className="secondary" onClick={deleteSelected}>删除</button></div>
    </div>}
  </div>
})
