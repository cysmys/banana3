import type { Shape } from './editor'

export function ShapePicker({ shape, setShape }: { shape?: Shape; setShape: (id: Shape) => void }) {
  return (
    <div className="shape-picker" role="group" aria-label="标注形状">
      {([['rect', '矩形'], ['polygon', '多边形'], ['ellipse', '椭圆']] as const).map(([id, label]) =>
        <button key={id} type="button" aria-pressed={shape === id} onClick={() => setShape(id)}>
          <svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round">
            {id === 'rect' ? <rect x="2" y="5" width="20" height="14" rx="1" /> :
              id === 'polygon' ? <path d="M3 9 13 2 22 10 17 21 5 18Z" /> :
              <ellipse cx="12" cy="12" rx="10" ry="7" />}
          </svg>{label}
        </button>)}
    </div>
  )
}
