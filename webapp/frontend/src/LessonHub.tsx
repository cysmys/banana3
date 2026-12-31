import { useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { CanvasViewport, type EditorHandle } from './CanvasViewport'
import { bounds, rectangle, type Annotation, type Point } from './editor'
import { ShapePicker } from './ShapePicker'
import { ManualLink } from './HelpLink'
import { StylePicker } from './StylePicker'
import type { Asset } from './workspaceApi'
import './lesson.css'
import { InpaintLesson, ceilingResult } from './InpaintLesson'
import { BoxLesson, suiteResult } from './BoxLesson'

const room = new URL('./lesson/bedroom.webp', import.meta.url).href
const result = new URL('./lesson/example.webp', import.meta.url).href
const asset: Asset = { id: 'practice', kind: 'upload', width: 1680, height: 945, size_bytes: 2044224, created_at: 0 }
const wall = { ...rectangle([.255, .16], [.66, .82], 'rect'), name: '卧室背景墙', description: '卧室背景墙' }
// Clockwise around the cabinet, measured on the supplied annotated photo.
const outline: Point[] = [[.665,.16],[.71,.08],[.754,.014],[.897,.014],[.903,.995],[.74,.995],[.665,.82]]
const wardrobe: Annotation = { ...bounds(outline), shape: 'polygon', points: outline, name: '衣柜', description: '靠墙定制通顶衣柜，厚度60厘米' }
const samplePrompt = '这是卧室的毛坯图，包含瓷砖地板，窗帘，吊顶，床，床头柜，房门，吊顶'
const titles = ['认识空间标注', '打开空间标注', '选择矩形', '框出卧室背景墙', '描述背景墙', '选择多边形', '沿衣柜轮廓落点', '描述衣柜', '填写主提示词', '选择生成风格', '选择现代简约', '开始渲染']
const tips = [
  '在这间毛坯卧室里，先框出正面的背景墙，再沿右侧墙面画出通顶衣柜。练习不会消耗额度，也不会改动你的作品。',
  '点击画布左侧发光的空间标注图标。',
  '正面的墙面轮廓规则，点击左侧的矩形工具。',
  '按住鼠标左键，从虚线框左上角拖到右下角后松开。大致重合即可。',
  '用名称识别标注，在要求里描述你想要的效果。可以自己填写，也可以使用示例。',
  '右侧墙面有透视变化。选择多边形，让衣柜沿墙面延伸。',
  '按发光圆点的顺序单击。移动鼠标可以预览下一条边，按 Backspace 撤回上一点。',
  '写清衣柜的位置、高度和进深。实际使用时，还可为每个标注单独上传参考图。',
  '标注说明了局部要求。现在请在画布下方描述整个卧室的地板、家具和其他细节，也可以填入示例。',
  '写好提示词后，点击下方「选择生成风格」，为整个卧室选定装修风格。',
  '点击高亮的「现代简约」风格卡片。',
  '两个标注、主提示词和风格都准备好了。点击「开始渲染」完成练习。此次不会真实生图或扣费。',
]
function matchesWall(a: Annotation) {
  const area = (b: Annotation) => (b.xmax - b.xmin) * (b.ymax - b.ymin)
  const overlap = Math.max(0, Math.min(a.xmax, wall.xmax) - Math.max(a.xmin, wall.xmin)) *
    Math.max(0, Math.min(a.ymax, wall.ymax) - Math.max(a.ymin, wall.ymin))
  return overlap / (area(a) + area(wall) - overlap) >= .6
}

function Target({ step, vertices, scale }: { step: number; vertices: Point[]; scale: number }) {
  const xy = ([x,y]: Point) => [x * asset.width, y * asset.height]
  if (step === 3) {
    const [x,y] = xy([wall.xmin, wall.ymin])
    const [w,h] = xy([wall.xmax - wall.xmin, wall.ymax - wall.ymin])
    return <g transform={`translate(${x} ${y})`} className="lesson-target">
      <rect width={w} height={h} /><circle r="10" /><circle cx={w} cy={h} r="10" />
      <g className="lesson-demo">
        <rect width={w} height={h} className="demo-area" />
        <path d="M0 0 5 42 15 32 24 50 33 45 24 28 39 28Z" fill="white" stroke="#161a23" strokeWidth="3" className="demo-pointer" />
      </g>
    </g>
  }
  if (step !== 6) return null
  const count = vertices.length
  const [x,y] = xy(count === outline.length ? vertices[0] : outline[count])
  const [fromX,fromY] = count ? xy(vertices[count-1]) : [x,y]
  return <g className="lesson-target">
    <polygon points={outline.map(p => xy(p).join(',')).join(' ')} />
    {outline.slice(count).map((p,i) => <circle key={i} cx={xy(p)[0]} cy={xy(p)[1]} r="7" />)}
    {count > 0 && <line className="lesson-path" x1={fromX} y1={fromY} x2={x} y2={y} />}
    <circle cx={x} cy={y} r={10/scale} className="lesson-beacon" />
  </g>
}

export type LessonToolbar = (practice: { activate: () => void; highlight: boolean; tool?: 'brush' | 'box' | 'annotate' }) => ReactNode
interface Props {
  introDone: boolean; toolbar: LessonToolbar; checkpoint: number
  inpaintDone: boolean; finishInpaint: () => Promise<void>
  boxDone: boolean; finishBox: () => Promise<void>
  close: () => void; intro: () => void; save: (value: number) => Promise<void>
}

export function LessonHub({ introDone, toolbar, checkpoint, close, intro, save, inpaintDone, finishInpaint, boxDone, finishBox }: Props) {
  const [practice, setPractice] = useState<'box' | 'inpaint' | null>(null)
  const [saving, setSaving] = useState(false)
  const [saveFailed, setSaveFailed] = useState(false)
  const request = useRef(0)
  async function savePractice() {
    const id = ++request.current
    setSaving(true)
    setSaveFailed(false)
    try { await (practice === 'box' ? finishBox() : finishInpaint()) }
    catch { if (request.current === id) setSaveFailed(true) }
    finally { if (request.current === id) setSaving(false) }
  }
  const dialog = useRef<HTMLDialogElement>(null)
  const completion = useRef<HTMLDialogElement>(null)
  const [attempt, setAttempt] = useState(0)
  const editor = useRef<EditorHandle>(null)
  const [step, setStep] = useState(-1)
  const [ready, setReady] = useState(false)
  const [count, setCount] = useState(0)
  const [replay, setReplay] = useState(0)
  const [notice, setNotice] = useState('')
  const [syncError, setSyncError] = useState(false)
  const [items, setItems] = useState<Annotation[]>([])
  const [name, setName] = useState('')
  const [description, setDescription] = useState('')
  const [example, setExample] = useState(false)
  const [prompt, setPrompt] = useState('')
  const [finishing, setFinishing] = useState(false)
  const [style, setStyle] = useState('')
  const promptField = useRef<HTMLTextAreaElement>(null)
  const body = useRef<HTMLDivElement>(null)
  const panel = useRef<HTMLElement>(null)
  useLayoutEffect(() => {
    if (body.current) body.current.inert = step === 10
    if (panel.current) panel.current.scrollTop = 0
    if (step === 8) promptField.current?.focus({ preventScroll: true })
  }, [step])
  const target = step < 5 ? wall : wardrobe
  const progress = useRef(checkpoint)
  useLayoutEffect(() => {
    const el = dialog.current!
    el.showModal()
    return () => el.close()
  }, [])
  function record(value: number) {
    progress.current = Math.max(progress.current, value)
    const next = progress.current
    void save(next).then(() => {
      if (progress.current === next) setSyncError(false)
    }).catch(() => { if (progress.current === next) setSyncError(true) })
  }
  function go(next: number) {
    setNotice(''); setStep(next); setName(''); setDescription('')
  }
  function replace(next: Annotation[]) {
    setItems(next)
    editor.current?.loadAnnotations(next)
  }
  function restart() {
    completion.current?.close()
    setAttempt(n => n + 1)
    setReady(false); setItems([]); setCount(0); setPrompt(''); setStyle('')
    setExample(false); setFinishing(false); setSyncError(false); go(0)
  }
  function submitLabel() {
    const updated = [...items]
    updated[updated.length - 1] = { ...updated[updated.length - 1], name: name.trim(), description: description.trim() }
    replace(updated)
    go(step + 1)
    if (step === 4) record(2)
  }
  function changePrompt(value: string) {
    setPrompt(value)
    if (!value.trim()) go(8)
    else if (step === 8) go(style ? 11 : 9)
  }
  async function finish() {
    if (finishing || step !== 11 || !style || !prompt.trim()) return
    setFinishing(true)
    try {
      await save(3)
      progress.current = 3
      setSyncError(false)
      completion.current?.showModal()
    } catch {
      setNotice('进度未保存，请再次点击「开始渲染」重试。练习不会扣费。')
      setFinishing(false)
    }
  }
  const closing = count === outline.length
  const drawing = step === 3 || step === 6
  const menu = step < 0 && !practice
  const Practice = practice === 'box' ? BoxLesson : InpaintLesson
  const title = practice === 'box' ? '立方体摆放与空间标注' : practice ? '局部修改' : '空间标注'
  return <dialog className={'lesson-dialog ' + (menu ? 'lesson-menu' : 'lesson-room')}
    ref={dialog} aria-modal="true" aria-label={menu ? '帮助中心' : title + '练习'}
    onCancel={e => { e.preventDefault(); close() }}
    onDragOver={e => e.preventDefault()} onDrop={e => e.preventDefault()}>
    {menu ? <>
      <header><h2>帮助中心</h2><button className="ghost" onClick={close} aria-label="关闭帮助中心">✕</button></header>
      <ManualLink />
      <p>快速入门</p>
      <button className="lesson-link" onClick={intro}><span>工作台基础介绍<small>认识工具栏、画布、最近任务与账号设置</small></span>
        <b>{introDone ? '重新查看' : '开始查看'} →</b></button>
      <p>专项实操</p>
      <button className="lesson-link" onClick={restart}><span>空间标注<small>卧室背景墙与通顶衣柜 · 约 2 分钟 · 免费</small></span>
        <b>{['开始练习','学习中','继续练习','已完成 · 重练'][checkpoint]} →</b></button>
      <button className="lesson-link" onClick={() => setPractice('inpaint')}><span>局部修改<small>用蒙版将射灯换成吸顶灯 · 约 1 分钟 · 免费</small></span>
        <b>{inpaintDone ? '已完成 · 重练' : '开始练习'} →</b></button>
      <button className="lesson-link" onClick={() => setPractice('box')}><span>立方体摆放与空间标注<small>校准透视、摆放衣柜、标注墙面与门 · 免费</small></span>
        <b>{boxDone ? '已完成 · 重练' : '开始练习'} →</b></button>
    </> : practice ? <Practice key={attempt} toolbar={toolbar} close={close} complete={() => {
      completion.current?.showModal()
      void savePractice()
    }} /> : <>
      <header><strong>空间标注练习</strong><progress max={titles.length} value={step+1} /><span>{step+1} / {titles.length}</span>
        <button className="ghost" disabled={step === 10} onClick={close}>退出练习</button></header>
      <div className="lesson-body" ref={body}>
        <div className={'lesson-view' + (step >= 8 ? ' with-console' : '')}>
          <CanvasViewport key={attempt} ref={editor} tool="annotate" shape={step < 5 ? 'rect' : 'polygon'} asset={asset}
            brushSize={10} onVertexCount={setCount} onEditorChange={() => {}} onAnnotationsChange={(_, next) => {
              setItems(next); go(step + 1)
            }}
            onOpen={() => {}} onDropFile={() => {}} uploadReference={async () => null} onError={setNotice} regions={[]}
            practice={{ image: room, onReady: () => setReady(true), drawing,
              overlay: (vertices, scale) => <Target key={replay} step={step} vertices={vertices} scale={scale} />,
              acceptRect(item) {
                if (matchesWall(item)) return true
                setNotice('再试一次，让矩形尽量覆盖正面墙上的虚线框。')
                return false
              },
              acceptPoint(p, index, scale) {
                const q = outline[index]
                if (!q) { setNotice('请点回第一个顶点，或单击鼠标右键闭合。'); return false }
                if (Math.hypot((p[0]-q[0])*asset.width, (p[1]-q[1])*asset.height) > Math.max(43, 16/scale)) {
                  setNotice('请点击金色光圈内的点。'); return false
                }
                setNotice(''); return true
              },
              acceptFinish(n) {
                if (step !== 6 || !n) return false
                if (n !== outline.length) setNotice('还有顶点没画完，请继续点击发光的圆点。')
                return n === outline.length
              } }} />
          {toolbar({ activate: () => { if (step === 1) go(2) }, highlight: step === 1 })}
          {step >= 2 && step < 8 && <div className="lesson-tools">
            <div className={step === 2 ? 'pick-wall' : step === 5 ? 'pick-wardrobe' : ''}>
              <ShapePicker shape={step === 2 ? undefined : step < 6 ? 'rect' : 'polygon'} setShape={id => {
                if (step !== 2 && step !== 5) return
                if (id === target.shape) go(step + 1)
                else setNotice(step === 2 ? '请先选择矩形。' : '请点击中间的多边形。')
              }} />
              {(step === 2 || step === 5) && <span className="lesson-arrow">↑ 点击{step === 2 ? '矩形' : '多边形'}</span>}
            </div>
          </div>}
          {step >= 8 && example && <img src={result} alt="预先生成的卧室示例效果" className="lesson-result" />}
          {step >= 8 && <div className="console">
            <div className="console-head">
              <label htmlFor="lesson-prompt" className={step === 8 ? 'lesson-prompt-tip' : 'mode-tag'}>
                {step === 8 ? '↓ 自己填写或使用示例' : '主提示词'}
              </label>
              <button className="secondary lesson-fill" disabled={finishing} onClick={() => {
                changePrompt(samplePrompt)
                promptField.current?.focus({ preventScroll: true })
              }}>填入示例</button>
            </div>
            <textarea id="lesson-prompt" ref={promptField} className={step === 8 ? 'lesson-focus' : ''} aria-label="主提示词" value={prompt}
              maxLength={8000} placeholder="输入提示词，描述希望生成或修改的效果…" onChange={e => changePrompt(e.target.value)} />
            <div className="console-controls">
              <div className="console-options">
                <div className="lesson-action">
                  {step === 9 && <span className="lesson-arrow">↓ 点击选择风格</span>}
                  <button type="button" className={'secondary' + (step === 9 ? ' lesson-focus' : '')}
                    disabled={!prompt.trim() || finishing} onClick={() => go(10)}>选择生成风格</button>
                </div>
                {style && <span className="mode-tag">{style}</span>}
                <select disabled aria-label="操作模式"><option>图片编辑</option></select>
                <select disabled aria-label="画面比例"><option>原图比例</option></select>
                <select disabled aria-label="分辨率"><option>1K</option></select>
              </div>
              <div className="lesson-action">
                {step === 11 && <span className="lesson-arrow">点击开始渲染 ↓</span>}
                <button type="button" className={'generate' + (step === 11 ? ' lesson-focus' : '')}
                  disabled={step !== 11 || finishing} onClick={finish}>开始渲染</button>
              </div>
            </div>
            <div className="source-note">原图 {asset.width} × {asset.height} · {items.length} 个空间标注</div>
          </div>}
        </div>
        <aside ref={panel} aria-live="polite">
          <small>实操教学 · 不扣额度</small>
          <h2>{titles[step]}</h2><p>{tips[step]}</p>
          {notice && <p role="alert">{notice}</p>}
          {step === 0 && <>
            {checkpoint === 2 && <button disabled={!ready} onClick={() => { replace([wall]); go(5) }}>用示例背景墙继续练习衣柜</button>}
            <button disabled={!ready} onClick={() => { go(1); record(1) }}>{ready ? '开始练习' : '加载毛坯图…'}</button>
          </>}
          {step === 6 && <>
            <strong>{closing ? '点击起点或右键闭合' : `下一个顶点 · ${count + 1} / ${outline.length}`}</strong>
            <button className="secondary" disabled={!count} onClick={() => { editor.current?.undo(); setNotice('') }}>撤销上一点</button>
          </>}
          {drawing && <>
            <button className="secondary" onClick={() => { setReplay(replay+1); setNotice('') }}>再演示一次</button>
            <button className="ghost" onClick={() => { replace([...items, { ...target, name: '', description: '' }]); go(step+1) }}>帮我画好这一步</button>
          </>}
          {(step === 4 || step === 7) && <>
            <label>物品名称<input maxLength={80} placeholder={target.name} value={name} onChange={e => setName(e.target.value)} /></label>
            <label>物品要求<textarea maxLength={1000} placeholder={target.description} value={description} onChange={e => setDescription(e.target.value)} /></label>
            <button className="secondary" onClick={() => { setName(target.name); setDescription(target.description) }}>填入示例</button>
            <button disabled={!name.trim() || !description.trim()} onClick={submitLabel}>保存标注</button>
            <button className="ghost" onClick={() => { replace(items.slice(0,-1)); go(step-1) }}>重新绘制</button>
          </>}
          {step >= 8 && <>
            {items.map((a,i) => <div key={i} className="lesson-label"><b>{i+1} · {a.name}</b><p>{a.description}</p></div>)}
            <button className="secondary" onClick={() => setExample(!example)}>{example ? '查看我的标注' : '查看示例效果'}</button>
          </>}
          {syncError && <button className="secondary" onClick={() => record(progress.current)}>进度未保存，点击重试</button>}
        </aside>
      </div>
      {step === 10 && <StylePicker kind="prompt" lessonPreview={result}
        onClose={() => go(style ? 11 : 9)} onSelect={choice => { setStyle(choice.name); go(11) }} />}
    </>}
    {!menu && <dialog className="lesson-complete" ref={completion} aria-labelledby="lesson-done-title"
        onCancel={e => { e.preventDefault(); e.stopPropagation(); close() }}>
        <button type="button" className="ghost lesson-exit" onClick={close} aria-label="返回工作台">✕</button>
        <h2 id="lesson-done-title">
        <svg width="26" height="26" viewBox="0 0 60 60" aria-hidden="true">
          <circle cx="30" cy="30" r="28" fill="#f5c45118" stroke="currentColor" strokeWidth="2" />
          <path d="M17 30l9 9 17-18" fill="none" stroke="currentColor" strokeWidth="4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
          {title}教学结束
        </h2>
        {practice === 'box' ? <img src={suiteResult} alt="卧室转角衣柜成品效果图" width="1525" height="854" /> :
          practice ? <img src={ceilingResult} alt="射灯改为吸顶灯的效果图示例" width="1525" height="859" /> :
          <img src={result} alt="现代简约卧室效果图示例" width="1520" height="853" />}
        <small>预先生成的示例效果 · 未扣费 · {practice && saving ? '正在保存学习进度…' :
          practice && saveFailed ? '学习进度未保存' : '学习进度已保存'}</small>
        {practice && saveFailed && <p role="alert">可以继续学习，也可以
          <button className="secondary" onClick={savePractice}>重试保存</button>
        </p>}
        <div>
          <button className="secondary" onClick={() => {
            if (!practice) return restart()
            completion.current?.close(); setAttempt(n => n + 1)
          }}>再次学习</button>
          <button onClick={() => { completion.current?.close(); setPractice(null); go(-1) }}>继续学习其他教学</button>
        </div>
      </dialog>}
  </dialog>
}
