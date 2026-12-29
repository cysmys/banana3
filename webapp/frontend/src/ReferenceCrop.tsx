import { useLayoutEffect, useRef, useState } from 'react'
import type { ChooseCrop, Crop } from './photoUpload'
import './referenceCrop.css'

export type CropRequest = { source: Parameters<ChooseCrop>[0]; resolve: (area: Crop | null) => void }
type Drag = { id: number; corner: string; start: Crop; x: number; y: number }
const clamp = (n: number, min: number, max: number) => Math.max(min, Math.min(max, n))

export function ReferenceCrop({ source, resolve }: CropRequest) {
  const dialog = useRef<HTMLDialogElement>(null)
  const preview = useRef<HTMLCanvasElement>(null)
  const drag = useRef<Drag | null>(null)
  const { width, height } = source
  const full = { x: 0, y: 0, width, height }
  const [area, setArea] = useState(full)
  const selection = { left: area.x / width * 100 + '%', top: area.y / height * 100 + '%',
    width: area.width / width * 100 + '%', height: area.height / height * 100 + '%' }
  useLayoutEffect(() => {
    const canvas = preview.current!
    const scale = Math.min(1, 1600 / Math.max(source.width, source.height))
    canvas.width = Math.max(1, Math.round(source.width * scale))
    canvas.height = Math.max(1, Math.round(source.height * scale))
    canvas.getContext('2d')!.drawImage(source.image, 0, 0, canvas.width, canvas.height)
    const modal = dialog.current!
    modal.showModal()
    return () => modal.close()
  }, [source])

  return <dialog className="reference-crop" ref={dialog} aria-label="裁剪参考图"
    onKeyDown={e => e.stopPropagation()} onCancel={e => { e.preventDefault(); resolve(null) }}>
    <h2>裁剪参考图</h2>
    <p>拖动四角调整范围，拖动框内移动选区。确认后压缩上传，最长边不超过 800 像素。</p>
    <div className="crop-stage">
      <div className="crop-image" onPointerDown={e => {
        if (e.button !== 0 || drag.current) return
        const corner = (e.target as HTMLElement).dataset.corner ?? ''
        if (!corner && !(e.target as HTMLElement).closest('.crop-area')) return
        e.currentTarget.setPointerCapture(e.pointerId)
        drag.current = { id: e.pointerId, corner, start: area, x: e.clientX, y: e.clientY }
      }} onLostPointerCapture={() => { drag.current = null }} onPointerMove={e => {
        const d = drag.current
        if (!d || d.id !== e.pointerId) return
        const rect = e.currentTarget.getBoundingClientRect()
        const dx = Math.round((e.clientX - d.x) * width / rect.width)
        const dy = Math.round((e.clientY - d.y) * height / rect.height)
        const a = d.start
        if (!d.corner) {
          setArea({ ...a, x: clamp(a.x + dx, 0, width - a.width), y: clamp(a.y + dy, 0, height - a.height) })
          return
        }
        const minW = Math.min(a.width, Math.ceil(32 * width / rect.width))
        const minH = Math.min(a.height, Math.ceil(32 * height / rect.height))
        const right = a.x + a.width, bottom = a.y + a.height
        const x = d.corner.includes('w') ? clamp(a.x + dx, 0, right - minW) : a.x
        const y = d.corner.includes('n') ? clamp(a.y + dy, 0, bottom - minH) : a.y
        const r = d.corner.includes('e') ? clamp(right + dx, x + minW, width) : right
        const b = d.corner.includes('s') ? clamp(bottom + dy, y + minH, height) : bottom
        setArea({ x, y, width: r - x, height: b - y })
      }}>
        <canvas ref={preview} />
        <div className="crop-shade"><div style={selection} /></div>
        <div className="crop-area" style={selection}>
          {['nw','ne','sw','se'].map(c => <span key={c} data-corner={c} />)}
        </div>
      </div>
    </div>
    <footer>
      <small>选区 {area.width} × {area.height}</small>
      <button className="secondary" onClick={() => setArea(full)}>重置</button>
      <button className="secondary" onClick={() => resolve(null)}>取消</button>
      <button onClick={() => resolve(area)}>确认上传</button>
    </footer>
  </dialog>
}
