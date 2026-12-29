export const brushPath = 'M14 4l6 3-9 10-5-4z M6 13c-4 2-1 5-4 7 6 1 9-1 9-3'
const modes = [
  ['brush', '画笔', brushPath],
  ['eraser', '橡皮擦', 'M3 14l9-11 9 8-9 10H9z M8 9l9 8'],
] as const
type BrushMode = typeof modes[number][0]

export function BrushControls({ mode, choose, size, resize, lessonStep }: {
  mode: BrushMode
  choose: (mode: BrushMode) => void
  size: number
  resize: (size: number) => void
  lessonStep?: number
}) {
  return <>
    <div className="brush-modes" role="group" aria-label="蒙版工具">
      {modes.map(([key, name, path]) => {
        const guide = lessonStep === 2 && key === 'eraser'
        return <button key={key} type="button" className={guide ? 'secondary lesson-focus' : 'secondary'}
          disabled={lessonStep !== undefined && !guide} aria-pressed={mode === key} onClick={() => choose(key)}>
          <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
            strokeLinecap="round" strokeLinejoin="round"><path d={path} /></svg>
          {name}
          {guide && <span className="lesson-arrow" aria-hidden="true">← 点击橡皮擦</span>}
        </button>
      })}
    </div>
    <label>画笔大小 <input type="range" min="4" max="220" value={size}
      onChange={event => resize(Number(event.target.value))} /> {size}px</label>
  </>
}
