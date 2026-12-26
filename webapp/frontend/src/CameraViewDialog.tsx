import { useEffect, useRef, useState, type PointerEvent } from 'react'
import { retryLocalImage, thumbnailUrl, type CameraView } from './workspaceApi'

const step = 15
const ticks = Array.from({ length: 13 }, (_, i) => (i - 6) * step)
const centerX = 240, centerY = 166, radiusX = 196, radiusY = 98

function point(angle: number) {
  const radians = angle * Math.PI / 180
  return { x: centerX + radiusX * Math.sin(radians), y: centerY + radiusY * Math.cos(radians) }
}

export function CameraViewDialog({ assetId, disabled, onClose, onApply }: {
  assetId: string
  disabled: boolean
  onClose: () => void
  onApply: (view: CameraView) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [subject, setSubject] = useState('')
  const [degrees, setDegrees] = useState('0')
  const validAngle = /^-?\d+$/.test(degrees) && Math.abs(Number(degrees)) <= 90
  const angle = validAngle ? Number(degrees) : 0
  function setAngle(value: number) {
    setDegrees(String(Math.max(-90, Math.min(90, value))))
  }
  const handle = point(angle)
  const label = angle === 0 ? '原视角 0°' : `${angle < 0 ? '向左' : '向右'} ${Math.abs(angle)}°`

  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => element?.close()
  }, [])

  function move(event: PointerEvent<SVGSVGElement>) {
    const matrix = event.currentTarget.getScreenCTM()
    if (!matrix) return
    const cursor = new DOMPoint(event.clientX, event.clientY).matrixTransform(matrix.inverse())
    const x = (cursor.x - centerX) / radiusX
    const y = Math.max(0, (cursor.y - centerY) / radiusY)
    if (Math.hypot(x, y) < .15) return
    const degrees = Math.atan2(x, y) * 180 / Math.PI
    setAngle(Math.round(degrees / step) * step)
  }

  return <dialog ref={dialog} className="camera-view-dialog" aria-label="改变视角"
    onCancel={event => { event.preventDefault(); onClose() }}>
    <header><h2>改变视角</h2><button type="button" className="secondary" onClick={onClose}>关闭</button></header>
    <p>拖动手柄或点击弧线调整水平机位，每档 15°。</p>
    <div className="camera-scene">
      <svg viewBox="0 0 480 316" className="camera-orbit" role="slider" tabIndex={0}
        aria-label="水平视角" aria-valuemin={-90} aria-valuemax={90} aria-valuenow={angle} aria-valuetext={label}
        onKeyDown={event => {
          const positions: Record<string, number> = { ArrowLeft: angle - step, ArrowRight: angle + step, Home: -90, End: 90 }
          if (!Object.hasOwn(positions, event.key)) return
          event.preventDefault()
          setAngle(positions[event.key])
        }}
        onPointerDown={event => {
          if (event.button !== 0 || !event.isPrimary) return
          event.currentTarget.setPointerCapture(event.pointerId)
          move(event)
        }}
        onPointerMove={event => {
          if (event.currentTarget.hasPointerCapture(event.pointerId)) move(event)
        }}>
        <defs>
          <pattern id="camera-grid" width="56" height="28" patternUnits="userSpaceOnUse">
            <path d="M0 14L28 0 56 14 28 28Z" fill="none" stroke="#263144" strokeWidth=".8" />
          </pattern>
        </defs>
        <path d="M0 150L240 30 480 150V316H0Z" fill="url(#camera-grid)" />
        <path d="M44 166A196 98 0 0 1 436 166" fill="none" stroke="#425066" strokeDasharray="4 6" />
        <path d="M44 166A196 98 0 0 0 436 166" fill="none" stroke="#684d2d" strokeWidth="6" strokeLinecap="round" />
        {angle !== 0 && <path d={`M240 264A196 98 0 0 ${angle > 0 ? 0 : 1} ${handle.x} ${handle.y}`}
          fill="none" stroke="currentColor" strokeWidth="5" />}
        {ticks.map(value => {
          const tick = point(value)
          return <circle key={value} cx={tick.x} cy={tick.y} r={value % 45 === 0 ? 5 : 3} fill="#ffe3a0" />
        })}
        <line x1={centerX} y1={centerY} x2={handle.x} y2={handle.y} stroke="currentColor" strokeDasharray="5 4" strokeWidth="2" />
        <g transform={`translate(${handle.x} ${handle.y})`} className="camera-handle">
          <circle r="24" fill="currentColor" opacity=".2" />
          <circle r="15" fill="currentColor" stroke="#fff1ca" strokeWidth="2" />
          <path d="M0 -9L8 7 0 4 -8 7Z" fill="#231b10"
            transform={`rotate(${Math.atan2(centerX - handle.x, handle.y - centerY) * 180 / Math.PI})`} />
        </g>
        <g fill="#c4ceda" textAnchor="middle" fontSize="15">
          <text x="46" y="130">左 90°</text><text x="434" y="130">右 90°</text><text x="240" y="305">0°</text>
        </g>
      </svg>
      <img src={thumbnailUrl(assetId)} alt="当前画布原图" onError={retryLocalImage} draggable={false} />
    </div>
    <div className="camera-fields">
      <label>图中拍摄主体
        <input value={subject} maxLength={200} placeholder="例如左侧餐柜，留空为房间整体"
          onChange={event => setSubject(event.target.value)} />
      </label>
      <label>角度（°）
        <input value={degrees} type="number" min="-90" max="90" step="1" aria-describedby="camera-angle-help"
          onFocus={event => event.target.select()} onChange={event => setDegrees(event.target.value)} />
      </label>
    </div>
    <small id="camera-angle-help" className={validAngle ? '' : 'error'}>可输入 −90 到 90 的整数，负数向左，正数向右。</small>
    <footer>
      <div className="camera-steps">
        <button className="secondary" aria-label="向左调整15度" disabled={angle <= -90} onClick={() => setAngle(angle - step)}>−</button>
        <output aria-live="polite">{label}</output>
        <button className="secondary" aria-label="向右调整15度" disabled={angle >= 90} onClick={() => setAngle(angle + step)}>+</button>
      </div>
      <button className="generate" disabled={disabled || angle === 0}
        onClick={() => onApply({ direction: angle < 0 ? '左侧' : '右侧', angle: Math.abs(angle), subject: subject.trim() })}>应用视角并生成</button>
    </footer>
  </dialog>
}
