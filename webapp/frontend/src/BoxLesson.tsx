import { useLayoutEffect, useRef, useState } from 'react'
import { CanvasViewport, type EditorHandle } from './CanvasViewport'
import { RoomCalibration } from './RoomCalibration'
import { ShapePicker } from './ShapePicker'
import { StylePicker } from './StylePicker'
import { project, resizeBox, sides, type Box } from './box'
import { bounds, rectangle, type Point, type Annotation } from './editor'
import { place, floorAnchor, type Room } from './room'
import type { Asset } from './workspaceApi'
import type { LessonToolbar } from './LessonHub'

const photo = new URL('./lesson/suite.webp', import.meta.url).href
const layout = new URL('./lesson/suite-layout.webp', import.meta.url).href
export const suiteResult = new URL('./lesson/suite-result.webp', import.meta.url).href
const asset: Asset = { id: 'practice-suite', width: 1680, height: 945, kind: 'upload', size_bytes: 2031902, created_at: 0 }
const {width: w, height: h} = asset
// Normalized inside the photo, excluding the calibration dialog's margins.
const room: Room = [[.2055,.196],[.782,.198],[.7805,.784],[.199,.788],[.0464,.936],[.939,.947]]
const start: Room = [[.29,.29],[.70,.29],[.70,.69],[.29,.69],[.13,.86],[.87,.86]]
const floor: Point = [.44,.86]
const labels = [
  {name: '衣柜的背面', description: '衣柜的背面'},
  {name: '衣柜的侧面', description: '铝合金玻璃门，内部是带灯带层板'},
]
const door: Point[] = [[.837,.304],[.924,.232],[.926,.926],[.841,.843]]
const marks: Annotation[] = [
  {...rectangle([.20,.202],[.597,.789],'rect'), name: '卧室背景墙', description: '卧室背景墙'},
  {...bounds(door), shape: 'polygon', points: door, name: '卫生间门', description: '铝合金磨砂玻璃门'},
  {...rectangle([.76,.196],[.789,.797],'rect'), name: '衣柜延伸', description: '转角衣柜延伸'},
]
const settings = [
  ['宽度',11,1,100,2], ['高度',100,1,100,3], ['进深',80,1,100,4], ['旋转',0,-180,180,3],
] as const
const stages = [
  '选择立方体摆放','校准房间透视','点击地面添加立方体','调整衣柜尺寸','移动衣柜到右侧',
  '点击左侧面','描述衣柜的背面','点击正面','描述衣柜的侧面','打开空间标注',
  ...marks.flatMap(m => [m.shape === 'rect' ? '选择矩形' : '选择多边形', '画出' + m.name, '描述' + m.name]),
  '填写主提示词','选择现代简约风格','开始渲染',
]
const xy = ([x,y]: Point) => [x*w, y*h]
const coords = (ps: Point[]) => ps.map(p => xy(p).join(',')).join(' ')
function targetBox(box: Box) {
  return place({...resizeBox(box,.11,1), depth:.8, yaw:0}, .74, .4)
}
function near(a: Point, b: Point, radius: number) {
  return Math.hypot((a[0]-b[0])*w, (a[1]-b[1])*h) <= radius
}
function matches(a: Annotation, b: Annotation) {
  const dx = Math.max(.014,(b.xmax-b.xmin)*.15)
  return Math.abs(a.xmin-b.xmin) < dx && Math.abs(a.xmax-b.xmax) < dx &&
    Math.abs(a.ymin-b.ymin) < .07 && Math.abs(a.ymax-b.ymax) < .07 &&
    a.xmax-a.xmin > (b.xmax-b.xmin)*.5
}
export function BoxLesson({toolbar, close, complete}: {
  toolbar: LessonToolbar; close: () => void; complete: () => void
}) {
  const editor = useRef<EditorHandle>(null)
  const [step,setStep] = useState(0)
  const [ready,setReady] = useState(false)
  const [items,setItems] = useState<Annotation[]>([])
  const [count,setCount] = useState(0)
  const [name,setName] = useState('')
  const [description,setDescription] = useState('')
  const [message,setMessage] = useState('')
  const [prompt,setPrompt] = useState('')
  const [picker,setPicker] = useState(false)
  const [style,setStyle] = useState('')
  const [reference,setReference] = useState(false)
  const box = items[0] as Box | undefined
  const values = box ? [Math.round((box.xmax-box.xmin)*100), Math.round((box.ymax-box.ymin)*100), Math.round(box.depth*100), box.yaw] : []
  const [dragging,setDragging] = useState<number | null>(null)
  const arrow = useRef<HTMLSpanElement>(null)
  const controls = useRef<HTMLElement>(null)
  const pending = settings.findIndex(([,goal,,,delta],i) => Math.abs(goal-values[i]) > delta)
  const active = dragging ?? pending
  const sized = active < 0
  const hint = settings[active]
  // Native range controls may capture the pointer inside their shadow tree.
  useLayoutEffect(() => {
    if (dragging === null) return
    const release = () => {
      const [,goal,,,delta] = settings[dragging]
      const n = values[dragging]
      if (Math.abs(n-goal)<=delta && n!==goal) adjust(dragging,goal)
      setDragging(null)
    }
    window.addEventListener('pointerup',release,true)
    window.addEventListener('pointercancel',release,true)
    window.addEventListener('blur',release)
    return () => {
      window.removeEventListener('pointerup',release,true)
      window.removeEventListener('pointercancel',release,true)
      window.removeEventListener('blur',release)
    }
  })
  useLayoutEffect(() => {
    const panel = controls.current, tip = arrow.current
    if (step !== 3 || !panel || !tip) return
    const target = panel.querySelector<HTMLElement>('.suite-current input, .suite-confirm.lesson-focus')
    if (!target) return
    function align() {
      const r = target!.getBoundingClientRect(), area = panel!.getBoundingClientRect()
      const middle = r.top + r.height / 2
      tip!.hidden = middle < area.top || middle > area.bottom
      tip!.style.top = (middle - area.top) + 'px'
    }
    target.closest('label, button')?.scrollIntoView({block:'nearest', inline:'nearest'})
    const observer = new ResizeObserver(align)
    observer.observe(panel)
    observer.observe(target)
    panel.addEventListener('scroll',align)
    align()
    return () => { observer.disconnect(); panel.removeEventListener('scroll',align) }
  }, [step,active])
  const mark = marks[Math.floor((step-10)/3)]
  const pick = !!mark && (step-10)%3 === 0
  const draw = !!mark && (step-10)%3 === 1
  const face = step <= 6 ? '左侧面' : '正面'
  const editing = step === 6 || step === 8 || (!!mark && !pick && !draw)
  const sample = mark ?? labels[face === '左侧面' ? 0 : 1]
  function go(n: number) {
    setStep(n); setName(''); setDescription(''); setMessage(''); setReference(false)
  }
  function replace(next: Annotation[]) {
    setItems(next); editor.current?.loadAnnotations(next)
  }
  function adjust(i: number, n: number) {
    if (!box) return
    const [width,height,depth,yaw] = values.map((v,k) => k === i ? n : v)
    replace([place({...resizeBox(box,width/100,height/100), depth: depth/100,yaw}, (box.xmin+box.xmax)/2,box.distance!)])
  }
  function changed(next: Annotation[]) {
    setItems(next)
    if (step === 4) {
      const moved = next[0] as Box
      if (Math.abs((moved.xmin+moved.xmax)/2-.74) > .045 || moved.distance! > .49) {
        setMessage('拖动柜体，让它与右侧虚线重合。向上拖动可以靠近后墙。')
        return
      }
      replace([targetBox(moved)])
    }
    go(step+1)
  }
  function save() {
    if (!box) return
    const design = {name:name.trim(), description:description.trim()}
    if (mark) replace([...items.slice(0,-1),{...items[items.length-1],...design}])
    else {
      const updated: Box = {...box,faces:{...box.faces,[face]:design}}
      replace([updated])
    }
    go(step+1)
  }
  function overlay(vertices: Point[], scale: number) {
    if (step === 2) return <g className="lesson-target">
      <circle cx={floor[0]*w} cy={floor[1]*h} r={14/scale} className="lesson-beacon" />
      <text x={floor[0]*w} y={floor[1]*h-26/scale} className="box-caption" fontSize={17/scale}>点击地面</text>
    </g>
    if (step === 4 && box) {
      const goal = targetBox(box)
      return <g className="lesson-target">
        {project(goal,w,h).map(f => <polygon key={f.side} points={coords(f.points)} />)}
        <polyline className="lesson-path" points={coords([floorAnchor(box),floorAnchor(goal)])} />
        <text className="box-caption" x={.70*w} y={h/2} fontSize={17/scale}>拖到这里</text>
      </g>
    }
    if (step >= 5 && step <= 8 && box) {
      const side = project(box,w,h).find(f => f.side === face)
      if (side) return <polygon className="box-goal" points={coords(side.points)} />
    }
    if (!draw) return null
    if (mark.shape === 'rect') {
      const x=mark.xmin*w, y=mark.ymin*h, width=(mark.xmax-mark.xmin)*w, height=(mark.ymax-mark.ymin)*h
      return <g className="lesson-target" transform={`translate(${x} ${y})`}>
        <rect width={width} height={height} />
        <g className="lesson-demo">
          <rect className="demo-area" width={width} height={height} />
          <circle r={6/scale} fill="#fff" stroke="#392c16"><animateTransform attributeName="transform" type="translate"
            values={`0 0;0 0;${width} ${height};${width} ${height}`} keyTimes="0;.15;.75;1" dur="3s" repeatCount="indefinite"/></circle>
        </g>
      </g>
    }
    const next = door[vertices.length] ?? vertices[0]
    const [x,y] = xy(next)
    return <g className="lesson-target">
      <polygon points={coords(door)} />
      {vertices.length > 0 && <polyline className="lesson-path" points={coords([vertices[vertices.length-1], next])} />}
      <circle className="lesson-beacon" cx={x} cy={y} r={10/scale} />
    </g>
  }
  function fill(value:string) { setPrompt(value); go(!value.trim() ? 19 : style ? 21 : 20) }
  return <>
    <header><strong>立方体摆放与空间标注</strong><progress max={stages.length} value={step+1} /><span>{step+1} / {stages.length}</span>
      <button className="ghost" onClick={close}>退出练习</button></header>
    <div className="lesson-body suite-lesson">
      <div className={'lesson-view' + (step >= 19 ? ' with-console' : '')}>
        <CanvasViewport ref={editor} asset={asset} brushSize={10} tool={step < 9 ? 'box' : 'annotate'}
          shape={mark?.shape ?? 'rect'} onAnnotationsChange={(_,next) => changed(next)} onVertexCount={setCount}
          onOpen={() => {}} onDropFile={() => {}} uploadReference={async () => null}
          onError={setMessage} onEditorChange={() => {}} regions={[]}
          practice={{image:photo,room,overlay,onReady:()=>setReady(true),drawing:ready && (step === 2 || step === 4 || draw),
            acceptFloor(p) {
              if (near(p,floor,65)) return true
              setMessage('请点击地面上的金色圆点。'); return false
            },
            acceptRect(item) {
              if (matches(item,mark)) return true
              setMessage('请沿虚线框重新拖动，尽量覆盖整个区域。'); return false
            },
            acceptPoint(p,i,scale) {
              if (door[i] && near(p,door[i],Math.max(48,14/scale))) { setMessage(''); return true }
              setMessage('请依次点击发光圆点。'); return false
            },
            acceptFinish(n) {
              if (n === 4) return true
              if (n) setMessage('还需要补齐门洞的四个顶点。')
              return false
            }}} />
        {toolbar({tool:step < 9 ? 'box' : 'annotate',highlight:step === 0 || step === 9,
          activate:()=>{ if (ready && (step === 0 || step === 9)) go(step+1) }})}
        {mark && <div className="lesson-tools"><div className={pick ? mark.shape === 'rect' ? 'pick-wall' : 'pick-wardrobe' : ''}>
          <ShapePicker shape={pick ? undefined : mark.shape} setShape={id => {
            if (!pick) return
            if (id === mark.shape) go(step+1)
            else setMessage('请选择高亮的形状。')
          }}/>
          {pick && <span className="lesson-arrow">↑ 点击{mark.shape === 'rect' ? '矩形' : '多边形'}</span>}
        </div></div>}
        {reference && <img className="lesson-result" src={layout} alt="目标衣柜和三个标注的位置示意图" />}
        {step===3 && <span ref={arrow} className="lesson-arrow suite-direction">
          {sized ? '已对齐，点击确认尺寸' :
            Math.abs(values[active]-hint[1])<=hint[4] ? '已到目标，松开滑块' :
            `向${values[active]>hint[1]?'左':'右'}拖动${hint[0]}滑块至 ${hint[1]}${active===3?'°':'%'}`}
        </span>}
        {step >= 19 && <div className="console">
          <div className="console-head"><label className="lesson-prompt-tip" htmlFor="suite-prompt">主提示词</label>
            <button className="secondary lesson-fill" onClick={()=>fill('这是卧室的毛坯图，包含瓷砖地板，窗帘，吊顶，床，床头柜，房门，吊顶')}>填入示例</button></div>
          <textarea id="suite-prompt" value={prompt} className={step===19?'lesson-focus':''} maxLength={8000}
            placeholder="描述卧室的整体设计要求" onChange={e=>fill(e.target.value)}/>
          <div className="console-controls"><div className="console-options"><div className="lesson-action">
            {step===20 && <span className="lesson-arrow">↓ 点击选择风格</span>}
            <button disabled={!prompt.trim()} className="secondary" onClick={()=>setPicker(true)}>选择生成风格</button>
          </div><span className="mode-tag">{style}</span></div>
          <div className="lesson-action">{step===21 && <span className="lesson-arrow">点击开始渲染 ↓</span>}
            <button className="generate" disabled={step!==21} onClick={complete}>开始渲染</button></div></div>
        </div>}
      </div>
      <aside key={step} ref={controls} aria-live="polite">
        <small>实操教学 · 不扣额度</small><h2>{stages[step]}</h2>
        {step===0 && <p>{ready ? '点击左侧立方体图标，先校准卧室，再摆放衣柜，最后补充三个平面标注。' : '正在加载卧室图片…'}</p>}
        {step===2 && <p>点击地面上闪动的金色圆点，先放置一个衣柜，再调整尺寸和位置。</p>}
        {step===3 && <><p>把发光的圆点拖到金色三角标记处，松开后继续下一项。</p>
          {settings.map(([label,goal,min,max,delta],i) => {
            const unit = i===3 ? '°' : '%'
            const done = Math.abs(values[i]-goal)<=delta
            return <label key={label} className={'suite-slider'+(active===i?' suite-current':'')+(done?' suite-done':'')}>
              <span>{label} {values[i]}{unit}<b>{done?'✓ ':''}目标 {goal}{unit}</b></span>
              <div className="suite-track">
                <input type="range" aria-label={label} aria-valuetext={`${values[i]}${unit}，目标 ${goal}${unit}`}
                  min={min} max={max} value={values[i]} onChange={e=>adjust(i,Number(e.target.value))}
                  onPointerDown={e=>{ if (e.button===0) setDragging(i) }}/>
                <i aria-hidden="true" style={{left: ((goal-min)/(max-min)*100)+'%'}} />
              </div>
            </label>
          })}
          <button className={'suite-confirm'+(sized?' lesson-focus':'')} disabled={!sized} onClick={()=>go(4)}>确认尺寸</button></>}
        {step===4 && <p>按住柜体中间，向右拖到虚线轮廓内，背部靠近后墙。松开后会自动对齐。</p>}
        {step>=5 && step<=8 && <><p>选择「{face}」，为高亮面填写名称和提示词。</p>
          <div className="box-faces">{sides.map(s=><button key={s} disabled={s!==face || editing}
            className={s===face && !editing?'secondary lesson-focus':'secondary'} aria-pressed={s===face && editing}
            onClick={()=>go(step+1)}>{s}</button>)}</div></>}
        {step===9 && <p>衣柜已摆好。点击左侧空间标注，接着画出卧室背景墙、卫生间门和衣柜延伸。</p>}
        {pick && <p>为「{mark.name}」选择高亮的绘制工具。</p>}
        {draw && (mark.shape==='rect' ? <p>按住鼠标左键，沿虚线从左上角拖到右下角。{step===17 && '只框选衣柜右侧的窄条。'}</p> :
          <><p>{count===4?'点击起点或右键闭合。':`沿门框依次点击圆点，下一点 ${count+1} / 4。`}</p>
            <button className="secondary" disabled={!count} onClick={()=>editor.current?.undo()}>撤销上一点</button></>)}
        {message && <p role="alert">{message}</p>}
        {editing && <>
          <label>{mark?'物品名称':'面名称'}<input maxLength={80} value={name} placeholder={sample.name} onChange={e=>setName(e.target.value)}/></label>
          <label>{mark?'物品要求':'面提示词'}<textarea value={description} maxLength={1000} placeholder={sample.description} onChange={e=>setDescription(e.target.value)}/></label>
          <button className="secondary" onClick={()=>{setName(sample.name);setDescription(sample.description)}}>填入示例</button>
          <button disabled={!name.trim() || !description.trim()} onClick={save}>{mark?'保存标注':'保存此面'}</button>
          {mark && <button className="ghost" onClick={()=>{replace(items.slice(0,-1));go(step-1)}}>重新绘制</button>}
        </>}
        {step>=19 && <p>{step===19?'两个柜面和三个平面标注已保存，请补充卧室整体设计要求。':step===20?'点击下方「选择生成风格」，选择现代简约。':'点击「开始渲染」查看预先生成的卧室成品图。本次不提交真实渲染。'}</p>}
        {step!==1 && <button className="secondary" onClick={()=>setReference(!reference)}>{reference?'返回练习画布':'查看摆放示意图'}</button>}
      </aside>
    </div>
    {step===1 && <RoomCalibration asset={asset} lesson={{image:photo,target:room,start}} previous={start}
      confirm={()=>go(2)} cancel={()=>go(0)}/>}
    {picker && <StylePicker kind="prompt" lessonPreview={suiteResult} onClose={()=>setPicker(false)}
      onSelect={choice=>{setStyle(choice.name); setPicker(false);go(21)}}/>}
  </>
}
