import { useRef, useState } from 'react'
import { BrushControls } from './BrushControls'
import { CanvasViewport, type EditorHandle } from './CanvasViewport'
import type { LessonToolbar } from './LessonHub'
import type { Asset } from './workspaceApi'

const original = new URL('./lesson/spotlight.webp', import.meta.url).href
const maskExample = new URL('./lesson/spotlight-mask.webp', import.meta.url).href
export const ceilingResult = new URL('./lesson/ceiling-light.webp', import.meta.url).href
const asset: Asset = { id: 'practice-light', kind: 'upload', width: 1526, height: 860, size_bytes: 1818274, created_at: 0 }
const prompt = '清除蒙版处射灯，改成吸顶灯'
const steps = [
  ['选择画笔', '这次只换掉卧室天花板中间的射灯。点击左侧高亮的画笔，开始标记要替换的区域。'],
  ['涂抹顶部射灯', '拖动左上角滑块调整画笔大小。按住鼠标左键，沿金色虚线从灯座涂到灯头。红色区域就是蒙版。'],
  ['选择橡皮擦', '射灯已经被蒙版覆盖。点击画布左上角画笔面板里的「橡皮擦」。两种工具共用一个大小滑块。'],
  ['修正蒙版范围', '如果涂到了不想修改的部分，可以用橡皮擦擦掉多余的红色蒙版，缩小修改范围。这里不用实际擦除，点击下一步即可。'],
  ['填写修改要求', '点击下方主提示词输入框，一键填入修改要求。只需说明蒙版里的物品要怎么改。'],
  ['只修改灯具', '这次只替换射灯，保留原房间的装修风格。直接点击「开始渲染」，查看吸顶灯示例效果。'],
]

// Sample the fixture itself, from its base to its tip, in the original photo's pixels.
function covered(mask: HTMLCanvasElement) {
  const alpha = mask.getContext('2d')!.getImageData(728, 31, 20, 42).data
  const bands = [0, 0, 0]
  for (let i = 0; i < 20 * 42; i++) {
    if (alpha[4*i+3] >= 128) bands[Math.floor(i / (20*14))]++
  }
  return bands.every(n => n >= 20*14*.5)
}

export function InpaintLesson({ toolbar, close, complete }: {
  toolbar: LessonToolbar; close: () => void; complete: () => void
}) {
  const editor = useRef<EditorHandle>(null)
  const [step, setStep] = useState(0)
  const [ready, setReady] = useState(false)
  const [brush, setBrush] = useState(56)
  const [message, setMessage] = useState('')
  const [text, setText] = useState('')
  const writing = step >= 4
  function go(n: number) { setMessage(''); setStep(n) }
  function fill(value: string) { setText(value); go(value.trim() ? 5 : 4) }
  return <>
    <header><strong>局部修改练习</strong><progress max={steps.length} value={step+1} /><span>{step+1} / {steps.length}</span>
      <button className="ghost" onClick={close}>退出练习</button></header>
    <div className="lesson-body light-lesson">
      <div className={'lesson-view' + (writing ? ' with-console' : '')}>
        <CanvasViewport ref={editor} asset={asset} tool={step === 1 ? 'brush' : step === 3 ? 'eraser' : 'select'}
          brushSize={brush} shape="rect" onVertexCount={() => {}} onEditorChange={() => {}}
          onAnnotationsChange={() => {}} onOpen={() => {}} onDropFile={() => {}} uploadReference={async () => null}
          onError={setMessage} regions={[]} practice={{
            image: original, alt: '局部修改练习原图', onReady: () => setReady(true), drawing: ready && step === 1,
            acceptRect: () => false, acceptPoint: () => false, acceptFinish: () => false,
            onStroke(mask) {
              if (covered(mask)) go(2)
              else setMessage('请继续涂抹虚线内的射灯，注意覆盖灯座和下方的灯头。')
            },
            overlay: () => step === 1 && <g className="light-target">
              <rect x="705" y="6" width="65" height="87" rx="31" />
              <path d="M738 30V70" />
              <circle cx="738" cy="30" r="16" />
            </g>,
          }} />
        {toolbar({ tool: 'brush', highlight: step === 0, activate: () => { if (step === 0) go(1) } })}
        {step >= 1 && step <= 3 && <div className="tool-options">
          <BrushControls lessonStep={step} mode={step === 3 ? 'eraser' : 'brush'} choose={() => go(3)}
            size={brush} resize={setBrush} />
          {step === 1 && <button className="secondary" onClick={() => { editor.current?.clearMask(); setMessage('') }}>清除蒙版</button>}
        </div>}
        {writing && <div className="console">
          <div className="console-head">
            <label htmlFor="light-prompt" className={step === 4 ? 'lesson-prompt-tip' : 'mode-tag'}>
              {step === 4 ? '↓ 点击输入修改要求' : '局部修图'}</label>
            <button className="secondary lesson-fill" onClick={() => fill(prompt)}>填入示例</button>
          </div>
          <textarea id="light-prompt" aria-label="主提示词" className={step === 4 ? 'lesson-focus' : ''}
            placeholder={prompt} maxLength={8000} value={text} onClick={() => { if (!text.trim()) fill(prompt) }}
            onChange={e => fill(e.target.value)} />
          <div className="console-controls">
            <div className="console-options">
              <button className="secondary" disabled>选择生成风格</button>
              <strong className="light-warning">不要选择生成风格</strong>
            </div>
            <div className="lesson-action">
              {step === 5 && <span className="lesson-arrow">直接开始渲染 ↓</span>}
              <button className={'generate' + (step === 5 ? ' lesson-focus' : '')}
                disabled={step !== 5} onClick={complete}>开始渲染</button>
            </div>
          </div>
        </div>}
      </div>
      <aside key={step} aria-live="polite">
        <small>实操教学 · 不扣额度</small>
        <h2>{steps[step][0]}</h2>
        {writing && <strong className="light-warning">局部修改时，请勿选择生成风格</strong>}
        <p>{steps[step][1]}</p>
        {!ready && !message && <p>正在加载练习图片…</p>}
        {message && <p role="alert">{message}</p>}
        {step === 1 && <figure><div className="light-example"><img src={maskExample} alt="顶部射灯的红色涂抹示例" /></div>
          <figcaption>涂抹示例 · 局部放大</figcaption></figure>}
        {step === 3 && <button onClick={() => go(4)}>下一步</button>}
      </aside>
    </div>
  </>
}
