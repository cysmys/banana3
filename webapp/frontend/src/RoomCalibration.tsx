import { useRef, useState, type PointerEvent } from 'react'
import { clamp, type Point } from './editor'
import { calibration, initialRoom, ray, type Room } from './room'
import { assetUrl, retryLocalImage, type Asset } from './workspaceApi'

const names = ['后墙左上', '后墙右上', '后墙右下', '后墙左下', '左侧墙地交线', '右侧墙地交线']

export function RoomCalibration({ asset, previous, confirm, cancel, lesson }: {
  lesson?: { image: string; target: Room; start: Room }
  asset: Asset; previous?: Room; confirm: (room: Room) => void; cancel: () => void
}) {
  const [room, setRoom] = useState<Room>(previous ?? lesson?.start ?? initialRoom)
  const nextPoint = lesson ? room.findIndex((p,i) => p !== lesson.target[i]) : -1
  const drag = useRef<number | null>(null)
  const [a,b,c,d] = room
  const camera = calibration(room)
  const vp: Point = camera?.vp ?? [.5,.5]
  const width = 1000, height = width * asset.height / asset.width
  const coords = (...points: Point[]) => points.map(([x,y]) => `${x*width},${y*height}`).join(' ')
  const [tl,tr,br,bl] = [a,b,c,d].map(point => ray(vp,point,40))
  function move(event: PointerEvent<SVGSVGElement>) {
    const i = drag.current
    if (i === null) return
    const rect = event.currentTarget.getBoundingClientRect()
    const next = room.slice() as Room
    next[i] = [clamp((event.clientX-rect.left)/rect.width), clamp((event.clientY-rect.top)/rect.height)]
    const goal = lesson?.target[i]
    if (goal && Math.hypot((next[i][0]-goal[0])*rect.width, (next[i][1]-goal[1])*rect.height) < 22) next[i] = goal
    setRoom(next)
  }
  return <div className="records-backdrop">
    <section role="dialog" aria-modal="true" aria-label="房间透视校准" className="room-dialog">
      <header><strong>房间透视校准</strong><button className="secondary" onClick={cancel}>取消</button></header>
      {lesson ? <p className="calibration-tip">{nextPoint < 0 ? '六个点已对齐。检查地面网格，再点击「确认透视校准」。' :
        `拖动第 ${nextPoint+1} 点到闪动的圆圈 · ${names[nextPoint]}（${room.filter((p,i) => p === lesson.target[i]).length}/6）`}</p> :
        <p>拖动 1–4 对齐后墙四角，再将 5、6 分别放在左右墙面与地面的交线上。检查网格是否沿着房间向前延伸。</p>}
      <div className="room-photo" style={{ aspectRatio: asset.width / asset.height,
        width: `min(100%, ${64 * asset.width / asset.height}dvh)` }}>
        <img alt="待校准原图" src={lesson?.image ?? assetUrl(asset.id)} onError={lesson ? undefined : retryLocalImage} draggable={false} />
        <svg viewBox={`0 0 ${width} ${height}`} onPointerMove={move}
          onPointerUp={() => { drag.current = null }} onPointerCancel={() => { drag.current = null }}>
          <g stroke="#ffd067" strokeWidth="2" fillOpacity=".20">
            <polygon points={coords(a,b,c,d)} fill="#94baf1"/>
            <polygon points={coords(a,b,tr,tl)} fill="#ad91f8"/>
            <polygon points={coords(d,c,br,bl)} fill="#35e2bb"/>
            <polygon points={coords(a,d,bl,tl)} fill="#479de1"/>
            <polygon points={coords(b,c,br,tr)} fill="#479de1"/>
          </g>
          {camera && <g stroke="#b8fdea" opacity=".85" fill="none">
            {[.2,.4,.6,.8].map(x => <polyline key={x} points={coords(camera.project(x,1,0), ray(vp,camera.project(x,1,0),40))} />)}
            {[.15,.3,.45,.6,.75,1,1.25,1.5].map(z =>
              <polyline key={z} points={coords(camera.project(0,1,z),camera.project(1,1,z))} />)}
            <path strokeDasharray="6 5" d={`M0 ${vp[1]*height}H1000`} />
            <circle cx={vp[0]*width} cy={vp[1]*height} r="6" fill="#fff"/>
          </g>}
          <g fill="white" fontSize="16" textAnchor="middle" stroke="#111" strokeWidth="3" paintOrder="stroke">
            <text x={(a[0]+b[0])*500} y={(a[1]+b[1])*height/4}>顶面</text>
            <text x={(a[0]+b[0])*500} y={(a[1]+b[1])*height/2+28}>后墙</text>
            <text x={(c[0]+d[0])*500} y={(c[1]+d[1])*height/2+28}>地面</text>
          </g>
          {lesson && nextPoint >= 0 && <g pointerEvents="none">
            <polyline points={coords(room[nextPoint],lesson.target[nextPoint])} className="lesson-path" />
            <circle className="box-goal" cx={lesson.target[nextPoint][0]*width} cy={lesson.target[nextPoint][1]*height} r="20" />
          </g>}
          {room.map(([x,y],i) => <g key={i} transform={`translate(${x*width} ${y*height})`}
            data-corner={i} style={{ cursor: 'grab' }} onPointerDown={event => {
              event.preventDefault()
              drag.current = i
              event.currentTarget.setPointerCapture(event.pointerId)
            }}>
            <title>{names[i]}</title>
            <circle r="15" fill={lesson ? room[i] === lesson.target[i] ? '#48ebc6' : '#ffd067' : i < 4 ? '#ffd067' : '#48ebc6'} stroke="#151921" strokeWidth="2"/>
            <text textAnchor="middle" y="5" fontSize="15" fontWeight="bold">{i+1}</text>
          </g>)}
        </svg>
      </div>
      {!camera && <p role="alert" className="error">请按顺时针标出后墙四角，将 5、6 向两侧下方拉开，让交线延长后汇聚在后墙内。</p>}
      <footer><button className="secondary" onClick={() => setRoom(lesson?.start ?? initialRoom)}>重置校准点</button>
        <button disabled={!camera || nextPoint >= 0} onClick={() => confirm(room)}>确认透视校准</button></footer>
    </section>
  </div>
}
