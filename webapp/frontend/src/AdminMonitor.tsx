import { useEffect, useRef, useState, type ReactNode } from 'react'
import { apiRequest } from './api'
import './monitor.css'

type Load = { online: number; running: number; queued: number }
type Sample = Load & { at: number; cpu: number | null; memory: number | null }
type Capacity = { total: number; used: number; percent: number }
type Account = { username: string; note: string; running: number; queued: number; login: number; last: number;
  state: 'online' | 'away' | 'offline' }
type Snapshot = Load & {
  at: number; logged: number; away: number
  limits: { global_concurrency: number; max_global_queue: number }
  resources: { at: number; cpu: number | null; cores: number; memory: Capacity | null; disk: Capacity | null } | null
  tasks: { id: string; username: string; note: string; operation: string; status: 'running' | 'queued'; since: number }[]
  history: Sample[]; users?: Account[]
}
const status = { online: '在线', away: '暂离', offline: '离线' }
const clock = (seconds: number) => new Date(seconds * 1000).toLocaleTimeString('zh-CN', {hour12:false})
const duration = (seconds: number) => seconds < 60 ? Math.max(0, seconds)+' 秒' :
  seconds < 3600 ? Math.floor(seconds/60)+' 分 '+seconds%60+' 秒' : Math.floor(seconds/3600)+' 小时 '+Math.floor(seconds%3600/60)+' 分'
const storageKey = 'monitor.refresh.seconds'
const valid = (n: number) => Number.isInteger(n) && n >= 3 && n <= 300
const presets = [3,5,10,15,30,60,0]

function readInterval() {
  try {
    const n = Number(localStorage.getItem(storageKey) ?? 10)
    if (valid(n) || n === 0) return n
  } catch { /* private browsing */ }
  return 10
}

function useSnapshot(seconds: number, users: boolean) {
  const [data, setData] = useState<Snapshot>()
  const [error, setError] = useState(false)
  const [busy, setBusy] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let timer = 0, pending: AbortController | undefined, disposed = false
    async function refresh() {
      if (disposed || pending || document.hidden) return
      const controller = new AbortController()
      pending = controller
      setBusy(true)
      const timeout = window.setTimeout(() => controller.abort(), 12000)
      try {
        const snapshot = await apiRequest<Snapshot>(users ? '/admin/monitor?users=true' : '/admin/monitor',
          { authenticated:true, signal:controller.signal })
        if (!disposed) { setData(snapshot); setError(false) }
      } catch {
        if (!disposed) setError(true)
      } finally {
        window.clearTimeout(timeout)
        pending = undefined
        if (!disposed) {
          setBusy(false)
          if (seconds && !document.hidden) timer = window.setTimeout(refresh, seconds*1000)
        }
      }
    }
    function visibility() {
      window.clearTimeout(timer)
      if (!document.hidden) void refresh()
    }
    document.addEventListener('visibilitychange', visibility)
    void refresh()
    return () => {
      disposed = true
      pending?.abort()
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', visibility)
    }
  }, [seconds, users, retry])
  return { data, error, busy, refresh: () => setRetry(n => n+1) }
}

function Metric({ title, value, hint, percent, warn=80, danger=100, action }:
  { title:string; value:ReactNode; hint:string; percent?:number|null; warn?:number; danger?:number; action?:()=>void }) {
  const tone = percent == null ? '' : percent >= danger ? 'critical' : percent >= warn ? 'warning' : percent >= 60 ? 'medium' : 'low'
  const contents = <>
    <span>{title}</span>
    <strong>{value}</strong>
    {action ? <span className="mon-link">查看用户 →</span> :
      <span className="mon-track"><i style={{width: Math.min(percent ?? 0,100)+'%'}} /></span>}
    <small>{hint}</small>
  </>
  return action ? <button className="mon-metric" onClick={action}>{contents}</button> :
    <div className={'mon-metric '+tone}>{contents}</div>
}

const series = {
  cpu:['CPU','#f4c64e'], memory:['内存','#66d5c4'], online:['在线','#66d5c4'],
  running:['执行','#f4c64e'], queued:['排队','#90afff'],
}
type Key = keyof typeof series
function Chart({ data, minutes, resource=false }: {data:Snapshot; minutes:number; resource?:boolean}) {
  const keys:Key[] = resource ? ['cpu','memory'] : ['online','running','queued']
  const start = data.at-minutes*60
  const samples = data.history.filter(p=>p.at >= start && p.at <= data.at)
  const [hover, setHover] = useState<number>()
  const top = resource ? 100 : Math.max(1,...samples.flatMap(p=>keys.map(k=>p[k] ?? 0)))
  const x = (at:number) => (at-start)/(minutes*60)*100
  const nearest = hover == null ? undefined : samples.reduce<Sample|undefined>((best,p) =>
    !best || Math.abs(x(p.at)-hover)<Math.abs(x(best.at)-hover) ? p : best, undefined)
  return <section className="mon-chart">
    <h3>{resource ? '服务器资源' : '在线与任务'} <small>{nearest ? clock(nearest.at) : '最近 '+minutes+' 分钟'}</small></h3>
    <div className="mon-legend">{keys.map(k=><span key={k} style={{color:series[k][1]}}>
      {series[k][0]} {nearest && (nearest[k] == null ? '—' : nearest[k]+(resource?'%':''))}
    </span>)}</div>
    <div className="mon-plot" onPointerLeave={()=>setHover(undefined)} onPointerMove={e=>{
      const rect = e.currentTarget.getBoundingClientRect()
      setHover(100*(e.clientX-rect.left)/rect.width)
    }}>
      <small>{top}{resource?'%':''}</small>
      <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-label={resource?'资源趋势':'人数与任务趋势'}>
        {keys.map(k=>{
          let prev = 0
          const d = samples.map(p=>{
            const v = p[k]
            if (v == null) { prev=0; return '' }
            const command = p.at-prev > 12 ? 'M' : 'L'
            prev=p.at
            return command+x(p.at)+' '+(100-v/top*100)
          }).join(' ')
          return <path key={k} d={d} fill="none" stroke={series[k][1]} strokeWidth="2" vectorEffect="non-scaling-stroke" />
        })}
      </svg>
      {nearest && <i style={{left:x(nearest.at)+'%'}} />}
      {samples.length<2 && <span>正在采集趋势…</span>}
    </div>
    <div className="mon-axis"><span>{clock(start)}</span><span>{clock(data.at)}</span></div>
  </section>
}

function People({data, close, error}:{data:Snapshot;close:()=>void;error:boolean}) {
  const ref = useRef<HTMLDialogElement>(null)
  const [q,query] = useState('')
  const [filter,select] = useState('all')
  const [sort,order] = useState('activity')
  useEffect(()=>{ ref.current?.showModal() },[])
  const rows = data.users?.filter(u=>
    (u.username+' '+u.note).toLowerCase().includes(q.trim().toLowerCase()) &&
    (filter==='all' || filter===u.state || (filter==='running' && u.running>0)))
    .sort((a,b)=>sort==='activity'? b.last-a.last : b.login-a.login)
  return <dialog ref={ref} className="credit-dialog mon-dialog" aria-label="登录用户" onCancel={close}>
    <div className="mon-row"><h2>登录用户 · {data.logged}</h2><button className="secondary" onClick={close}>关闭</button></div>
    <p className="muted">按有效登录账号去重，不含管理员。最近 60 秒活跃为在线，超过 5 分钟为离线。</p>
    <div className="mon-row">
      <input aria-label="搜索登录用户" placeholder="搜索用户名或备注" value={q} onChange={e=>query(e.target.value)} />
      <select aria-label="用户状态" value={filter} onChange={e=>select(e.target.value)}>
        <option value="all">全部状态</option><option value="online">在线</option><option value="away">暂离</option>
        <option value="offline">离线</option><option value="running">正在执行任务</option>
      </select>
      <select aria-label="用户排序" value={sort} onChange={e=>order(e.target.value)}>
        <option value="activity">最近活跃优先</option><option value="login">最近登录优先</option>
      </select>
    </div>
    {error && <p className="error">更新失败，请关闭窗口后重试。</p>}
    {!rows && !error && <p>正在加载…</p>}
    {rows?.length===0 && <p className="muted">没有符合条件的账号</p>}
    {rows?.map(u=><div className="mon-person" key={u.username}>
      <div><b>{u.username}</b> <span className={u.state}>{status[u.state]}</span><small>{u.note || '暂无备注'}</small></div>
      <div>登录 {new Date(u.login*1000).toLocaleString('zh-CN',{hour12:false})}<small>最近活跃 · {duration(data.at-u.last)}前</small></div>
      <div>执行 {u.running} · 排队 {u.queued}</div>
    </div>)}
  </dialog>
}

function Overview({data, open}:{data:Snapshot;open:()=>void}) {
  const [minutes, range] = useState(10)
  const {running,queued,limits,resources:r} = data
  const active = running+queued
  const recent = data.history.filter(p=>data.at-p.at<=30)
  const sustained = recent.length>=6 && recent.every(p=>p.cpu!=null && p.cpu>=75)
  const peak = Math.max(-1,...data.history.map(p=>p.cpu ?? -1))
  const waiting = data.tasks.filter(t=>t.status==='queued').reduce((n,t)=>Math.max(n,data.at-t.since),0)
  const alerts:string[] = []
  if (sustained) alerts.push('CPU 持续繁忙')
  if ((r?.memory?.percent ?? 0)>=70) alerts.push('内存使用偏高')
  if ((r?.disk?.percent ?? 0)>=75) alerts.push('磁盘空间紧张')
  if (active>=limits.max_global_queue*.8) alerts.push('任务已占用至少 80%')
  if (waiting>=180) alerts.push('最长排队 '+duration(waiting))
  const capacity = (v?:Capacity|null) => v ? [v.used, v.total].map(x=>(x/2**30).toFixed(2)).join(' / ')+' GiB' : '暂无采样'
  const pct = (v?:number|null) => v==null?'—':v+'%'
  return <>
    {alerts.length>0 && <div className={'mon-alert '+(waiting>=600 || active>=limits.max_global_queue ||
      (r?.memory?.percent??0)>=85 || (r?.disk?.percent??0)>=90 || (sustained && recent.every(p=>(p.cpu ?? 0)>=90)) ? 'critical':'warning')}>
      {alerts.join(' · ')}</div>}
    <div className="mon-grid">
      <Metric title="在线用户" value={<>{data.online} <em>人</em></>} hint={`已登录 ${data.logged} · 暂离 ${data.away}`} action={open} />
      <Metric title="当前任务" value={<>{active} <em>/ {limits.max_global_queue}</em></>} hint={`排队 ${queued} · 执行 ${running}`} percent={active/limits.max_global_queue*100} />
      <Metric title="执行并发" value={<>{running} <em>/ {limits.global_concurrency}</em></>} hint={`空闲名额 ${Math.max(0,limits.global_concurrency-running)}`} percent={running/limits.global_concurrency*100} />
      <Metric title="CPU 使用率" value={pct(r?.cpu)} percent={r?.cpu} warn={75} danger={90}
        hint={r ? `${r.cores ?? '—'} 核 · 近期峰值 ${peak<0?'—':pct(peak)}`:'暂无采样'} />
      <Metric title="内存使用率" value={pct(r?.memory?.percent)} percent={r?.memory?.percent} warn={70} danger={85} hint={capacity(r?.memory)} />
      <Metric title="数据盘使用率" value={pct(r?.disk?.percent)} percent={r?.disk?.percent} warn={75} danger={90} hint={capacity(r?.disk)} />
    </div>
    <div className="mon-row"><h3>运行趋势</h3>
      <select aria-label="趋势时间" value={minutes} onChange={e=>range(Number(e.target.value))}>
        {[5,10,30,60].map(m=><option key={m} value={m}>{m===60?'最近 1 小时':`最近 ${m} 分钟`}</option>)}
      </select>
    </div>
    <div className="mon-charts"><Chart data={data} minutes={minutes} resource /><Chart data={data} minutes={minutes} /></div>
    <section className="mon-tasks"><h3>当前任务 · {active}</h3>
      {!active && <p className="muted">暂无执行或排队中的任务</p>}
      {data.tasks.map(t=><div className="mon-task" key={t.id}>
        <div><b>{t.username}</b><small>{t.note || '暂无备注'}</small></div><span>{t.operation}</span>
        <span className={t.status}>{t.status==='running'?'执行中':'排队中'}</span><span>{duration(data.at-t.since)}</span>
      </div>)}
    </section>
  </>
}

export function AdminMonitor() {
  const [seconds, change] = useState(readInterval)
  const [custom, showCustom] = useState(!presets.includes(seconds))
  const [draft, edit] = useState(String(seconds || 10))
  const [people, show] = useState(false)
  const {data, busy, refresh, error} = useSnapshot(seconds, people)
  function save(n:number) {
    change(n)
    try { localStorage.setItem(storageKey,String(n)) } catch { /* session only */ }
  }
  return <section className="monitor" aria-label="运行监控">
    <div className="mon-row">
      <div><h2>运行监控</h2><small role="status">{data?'更新于 '+clock(data.at):busy?'正在获取数据…':'暂无数据'}</small></div>
      <div className="actions">
        <select aria-label="刷新间隔" value={custom?'custom':seconds} onChange={e=>{
          const v=e.target.value
          showCustom(v==='custom')
          if (v!=='custom') save(Number(v))
        }}>
          {presets.map(n=><option key={n} value={n}>{n?`每 ${n} 秒刷新`:'关闭自动刷新'}</option>)}
          <option value="custom">自定义间隔</option>
        </select>
        {custom && <><input aria-label="自定义秒数" type="number" min="3" max="300" value={draft} onChange={e=>edit(e.target.value)} />
          <button className="secondary" disabled={!valid(Number(draft))} onClick={()=>save(Number(draft))}>应用</button>
          <small>{valid(Number(draft)) ? (seconds?`当前 ${seconds} 秒`:'已关闭'):'请输入 3～300 的整数'}</small></>}
        <button onClick={refresh} disabled={busy}>立即刷新</button>
      </div>
    </div>
    {error && <p role="alert" className="error">刷新失败。{data?'保留上次数据，请留意更新时间。':'请重试。'}</p>}
    {data && <Overview data={data} open={()=>show(true)} />}
    {people && data && <People data={data} close={()=>show(false)} error={error} />}
  </section>
}
