import { useLayoutEffect, useRef } from 'react'
import './guide.css'

const steps = [
  { target: '.toolstrip', title: '认识左侧工具栏',
    text: '把鼠标移到图标上查看工具名称。想指定家具位置，可以用空间标注或立方体摆放。局部修图、调整风格和改变视角也在这里。' },
  { target: '[data-guide="open"]', title: '从一张毛坯图开始',
    text: '点击顶部的「打开图片」，或直接把电脑里的照片拖入画布。滚轮缩放，拖动平移，双击让图片适应画布。' },
  { target: '.console', title: '描述你想要的效果',
    text: '在下方输入设计要求，选好风格、比例和清晰度，再点「开始渲染」。没有照片也可以直接输入文字。' },
  { target: '.history-rail', title: '在最近任务里接着创作',
    text: '点击缩略图，重新打开原图或效果图。点击任务右上角的复制图标，可复用提示词。更早的图片在顶部的「历史记录」里。' },
  { target: '.account-menu', title: '设置自己的登录密码',
    text: '打开右上角的账号菜单，选择「修改密码」。首次登录建议更换初始密码，新密码至少 8 位。随时点击问号都能再次查看引导。' },
]
const example = '改成现代简约卧室，暖白墙面、原木地板，保留门窗位置。'

function RoomIllustration() {
  return <svg className="guide-room" viewBox="0 0 320 118" fill="none" aria-hidden="true">
    <g stroke="#77879a" strokeWidth="1.4" strokeLinejoin="round">
      <path d="M15 111h290M34 111V6l58 23h142l52-23v105M92 29v62l-58 20M234 29v62l52 20M92 91h142"/>
      <path fill="#233042" d="M45 25l34 11v43l-34 8z"/><path d="M62 31v52M45 55l34 1M248 40l21-6v38l-21-3z"/>
      <path d="M99 111l30-20m32 20V91m56 20-24-20" opacity=".55"/>
    </g>
    <g stroke="#f5c451" strokeWidth="1.7" strokeLinejoin="round" strokeLinecap="round">
      <path d="M118 80V66q0-7 7-7h72q7 0 7 7v14M161 59v20M115 93v6m92-6v6"/>
      <path fill="#352f21" d="M111 93V77q0-4 4-4h7q4 0 4 4v3h70v-3q0-4 4-4h7q4 0 4 4v16z"/>
      <path d="M126 80v13m70-13v13M161 9v24m-14 10q14-22 28 0zM223 54v35m-7 0h14m-17-35h20l-5-14h-10z"/>
      <path fill="#f5c451" d="M266 8q1 10 10 11-9 1-10 11-1-10-10-11 9-1 10-11Z"/>
    </g>
  </svg>
}

type Props = {
  step: number
  onStep: (step: number) => void
  onFinish: (status: 'skipped' | 'completed', changePassword?: boolean) => void
}

export function WorkspaceGuide({ step, onStep, onFinish }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const card = useRef<HTMLElement>(null)
  const spot = useRef<HTMLDivElement>(null)
  const current = steps[step - 1]
  const last = step === steps.length
  useLayoutEffect(() => {
    const el = dialog.current!
    const x = window.scrollX, y = window.scrollY
    const menu = el.parentElement!.querySelector<HTMLDetailsElement>('.account-menu')!
    const wasOpen = menu.open
    menu.open = false
    el.showModal()
    return () => {
      el.close()
      menu.open = wasOpen
      window.scrollTo(x, y)
    }
  }, [])

  useLayoutEffect(() => {
    const root = dialog.current!.parentElement!
    const panel = card.current!
    panel.scrollTop = 0
    panel.focus({ preventScroll: true })
    if (!current) return
    const target = root.querySelector<HTMLElement>(current.target)!
    const ring = spot.current!
    const menu = root.querySelector<HTMLDetailsElement>('.account-menu')!
    menu.open = last
    const popup = last ? menu.querySelector<HTMLElement>('.account-pop') : null
    const clamp = (n: number, max: number) => Math.max(10, Math.min(n, max - 10))
    function place() {
      const rect = target.getBoundingClientRect()
      const pop = popup?.getBoundingClientRect()
      const x = Math.min(rect.left, pop?.left ?? rect.left) - 4
      const y = rect.top - 4
      const right = rect.right + 4
      const bottom = (pop?.bottom ?? rect.bottom) + 4
      Object.assign(ring.style, { left: x + 'px', top: y + 'px', width: right - x + 'px', height: bottom - y + 'px' })
      const w = panel.offsetWidth, h = panel.offsetHeight
      const vw = document.documentElement.clientWidth, vh = window.innerHeight
      let left = (x + right - w) / 2, top = (y + bottom - h) / 2
      if (right + 26 + w <= vw) left = right + 16
      else if (x >= w + 26) left = x - w - 16
      else if (vh - bottom >= y) top = bottom + 16
      else top = y - h - 16
      panel.style.left = clamp(left, vw - w) + 'px'
      panel.style.top = clamp(top, vh - h) + 'px'
    }
    function reveal() {
      target.scrollIntoView({ block: 'nearest', inline: 'nearest', behavior: 'instant' })
      place()
    }
    reveal()
    const observer = new ResizeObserver(place)
    observer.observe(target)
    observer.observe(panel)
    observer.observe(root)
    if (popup) observer.observe(popup)
    window.addEventListener('resize', reveal)
    window.addEventListener('scroll', place, true)
    return () => {
      observer.disconnect()
      window.removeEventListener('resize', reveal)
      window.removeEventListener('scroll', place, true)
      menu.open = false
    }
  }, [current, last])

  return <dialog ref={dialog} className={'workspace-guide' + (!current ? ' welcome' : '')}
    aria-modal="true" aria-labelledby="guide-title" onCancel={e => { e.preventDefault(); onFinish('skipped') }}
    onDragOver={e => e.preventDefault()} onDrop={e => e.preventDefault()}>
    {current && <div ref={spot} className="guide-spot" aria-hidden="true" />}
    <section className="guide-card" ref={card} tabIndex={-1} key={step}>
      {!current ? <>
        <RoomIllustration />
        <h2 id="guide-title">欢迎使用 AI效果图创作工作台</h2>
        <p>从毛坯照片到室内效果图，<br />用一分钟了解工作台的 5 个常用区域。</p>
        <div className="guide-actions">
          <button className="guide-skip" onClick={() => onFinish('skipped')}>跳过引导</button>
          <button onClick={() => onStep(1)}>开始体验 →</button>
        </div>
      </> : <>
        <div className="guide-progress"><span>{step} / {steps.length}</span>
          {steps.map((s, i) => <i key={s.target} className={i < step ? 'lit' : ''} />)}
          <button className="guide-skip" onClick={() => onFinish('skipped')}>跳过引导</button>
        </div>
        <h2 id="guide-title">{current.title}</h2>
        <p>{current.text}</p>
        {step === 2 && <div className="guide-drop" aria-hidden="true">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6">
            <rect x="2" y="3" width="20" height="17" rx="3"/><path d="M3 17l6-6 4 4 3-3 6 6"/><circle cx="16" cy="8" r="1"/>
          </svg>拖入画布</div>}
        {step === 3 && <div className="guide-example">示例 · {Array.from(example, (char, index) =>
          <span key={index} style={{ animationDelay: index * 36 + 'ms' }}>{char}</span>)}</div>}
        {step === 4 && <div className="guide-sample" aria-hidden="true">
          <RoomIllustration />
          <span>任务示例<small>原木风客厅，暖色灯光</small></span>
          <svg viewBox="0 0 24 24" stroke="currentColor" fill="none" strokeWidth="1.6">
            <path d="M4 16V4h12"/><rect x="8" y="8" width="12" height="13" rx="2"/>
          </svg>
        </div>}
        <div className="guide-actions">
          <button className="secondary" onClick={() => onStep(step - 1)}>上一步</button>
          {last ? <><button className="guide-skip" onClick={() => onFinish('completed')}>完成引导</button>
            <button onClick={() => onFinish('completed', true)}>立即修改密码</button></> :
            <button onClick={() => onStep(step + 1)}>下一步 →</button>}
        </div>
      </>}
    </section>
  </dialog>
}
