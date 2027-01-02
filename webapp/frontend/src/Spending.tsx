import { Fragment, useEffect, useState } from 'react'
import { apiRequest } from './api'
import { modeLabels } from './workspaceApi'
import './spending.css'

type Account = { id: string; username: string; admin_note: string; cents: number }
type Day = { date: string; cents: number }
type Entry = { id: number; created_at: number; mode: keyof typeof modeLabels | null
  job_id?: string; refundable?: boolean; refunded_at?: number; refunded_by?: string; refund_balance_cents?: number
  duration_seconds: number | null; cents: number; balance_cents: number }
type BillingActions = { csrf: string; revision: number; reload: () => void }
const yuan = (cents: number) => '¥' + (cents / 100).toFixed(2)
const total = (items: { cents: number }[]) => yuan(items.reduce((sum, item) => sum + item.cents, 0))
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', hourCycle: 'h23',
  hour: '2-digit', minute: '2-digit', second: '2-digit' })

export function useReport<T>(path: string, revision = 0) {
  const [result, setResult] = useState<{ path: string; data?: T; error?: string }>()
  useEffect(() => {
    const controller = new AbortController()
    setResult(undefined)
    apiRequest<T>(path, { authenticated: true, signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setResult({ path, data }) })
      .catch(error => { if (!controller.signal.aborted) setResult({ path, error: error.message }) })
    return () => controller.abort()
  }, [path, revision])
  return result?.path === path ? result : undefined
}

function Details({ user, day, csrf, revision, reload }: { user: Account; day: Day } & BillingActions) {
  const [offset, setOffset] = useState(0)
  const [pending, setPending] = useState<number>()
  const [error, setError] = useState('')
  const result = useReport<{ entries: Entry[]; more: boolean
    reconciliation?: { balanced: boolean; balance_cny: string; expected_cny: string } }>(
    `/admin/spending/${user.id}/details?day=${day.date}&offset=${offset}`, revision)
  const check = result?.data?.reconciliation
  async function refund(row: Entry) {
    if (pending || !window.confirm(`确认将 ${day.date} ${clock.format(row.created_at * 1000)} 的生图扣费 ${yuan(row.cents)} 全额退回 ${user.username} 的站内余额？\n任务 ${row.job_id}\n退款后无法撤销，图片仍会保留。`)) return
    setPending(row.id)
    setError('')
    try {
      await apiRequest(`/admin/spending/${user.id}/refund/${row.id}`, { method: 'POST', csrf })
      reload()
    } catch (e) {
      setError((e instanceof Error ? e.message : '未能确认退款结果') + ' 请刷新核对。')
    } finally {
      setPending(undefined)
    }
  }
  return <section className="spend-details" aria-live="polite">
    <div className="spend-head"><strong>{day.date} · 使用明细</strong><b>{yuan(day.cents)}</b></div>
    {check && <p className={check.balanced ? 'muted' : 'error'}>账户余额 ¥{check.balance_cny} · {check.balanced ? '对账一致' : `对账异常，流水合计 ¥${check.expected_cny}`}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {!result?.data ? <p>{result?.error || '正在加载明细…'}</p> :
      !result.data.entries.length ? <p className="muted">当天无扣费记录</p> :
      <div className="spend-scroll"><table>
        <thead><tr><th>扣费时间</th><th>操作</th><th>用时</th><th>原扣费</th><th>扣后余额</th><th>退款</th></tr></thead>
        <tbody>{result.data.entries.map(r => <tr key={r.id}>
          <td>{clock.format(r.created_at * 1000)}</td><td>{r.mode && modeLabels[r.mode] || '生图'}</td>
          <td>{r.duration_seconds == null ? '—' : r.duration_seconds.toFixed(1) + ' 秒'}</td>
          <td>{yuan(r.cents)}</td><td>{yuan(r.balance_cents)}</td>
          <td>{r.refunded_at ? <span className="success">已退 {yuan(r.cents)}<br />
            <small>{new Date(r.refunded_at * 1000).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', hour12: false })} · {r.refunded_by}</small>
            {r.refund_balance_cents != null && <><br />退后余额 {yuan(r.refund_balance_cents)}</>}</span>
            : r.refundable ? <button className="secondary" disabled={pending != null} onClick={() => void refund(r)}>
              {pending === r.id ? '退款中…' : '全额退款'}</button> : '—'}</td>
        </tr>)}</tbody>
      </table></div>}
    {(offset > 0 || result?.data?.more) && <div className="actions">
      <button className="secondary" disabled={!offset} onClick={() => setOffset(offset - 50)}>上一页</button>
      第 {offset / 50 + 1} 页
      <button className="secondary" disabled={!result?.data?.more} onClick={() => setOffset(offset + 50)}>下一页</button>
    </div>}
  </section>
}

function currentMonth() {
  return new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit' }).format(new Date())
}

function MonthPicker({ month, change }: { month: string; change: (value: string) => void }) {
  return <label>查询月份<input type="month" min="1971-01" value={month}
    onChange={e => { if (e.target.value) change(e.target.value) }} /></label>
}

function Daily({ user, initialMonth, revision, csrf, reload }: { user: Account; initialMonth: string } & BillingActions) {
  const [monthly, setMonthly] = useState(!!initialMonth)
  const [month, setMonth] = useState(initialMonth || currentMonth())
  const [end, setEnd] = useState('')
  const [selected, select] = useState<Day>()
  const range = monthly ? 'month=' + month : 'days=7' + (end ? '&end=' + end : '')
  const result = useReport<{ days: Day[] }>(`/admin/spending/${user.id}?${range}`, revision)
  const days = result?.data?.days
  const scale = Math.max(4, Math.ceil(Math.max(...(days || []).map(d => d.cents)) / 4) * 4)
  return <>
    <div className="spend-head">
      <strong>{user.username} {user.admin_note}</strong>
      <div className="actions">
        {[false, true].map(m => <button key={String(m)} aria-pressed={monthly === m} className={monthly === m ? '' : 'secondary'}
          onClick={() => { setMonthly(m); select(undefined) }}>{m ? '一个月' : '一周'}</button>)}
        {monthly ? <MonthPicker month={month} change={value => { setMonth(value); select(undefined) }} /> :
          <label>截止日期<input type="date" value={end || days?.[6]?.date || ''}
            onChange={e => { setEnd(e.target.value); select(undefined) }} /></label>}
      </div>
    </div>
    {!days ? <p>{result?.error || '正在加载每日费用…'}</p> : <>
      <div className="spend-head"><small>{days[0].date} 至 {days[days.length - 1].date} · 共 {days.length} 天</small>
        <b>合计 {total(days)}</b></div>
      <div className="spend-plot">
        <div className="spend-axis">{[4, 3, 2, 1, 0].map(i => <span key={i}>{yuan(scale * i / 4)}</span>)}</div>
        <div className="spend-scroll" ref={node => { if (node && !selected) node.scrollLeft = node.scrollWidth }}>
          <div className="spend-bars" style={{ minWidth: days.length * 54 }}>
          {days.map(d => <button key={d.date} className="spend-day" aria-pressed={selected?.date === d.date}
            aria-label={d.date + ' ' + yuan(d.cents)} onClick={() => select(d)}>
            <span style={{ height: 100 * d.cents / scale + '%' }}><small>{(d.cents / 100).toFixed(2)}</small></span>
            <time>{d.date.slice(5).replace('-', '/')}</time>
          </button>)}
        </div></div>
      </div>
      {selected ? <Details key={selected.date} user={user} day={days.find(d => d.date === selected.date) || selected}
        csrf={csrf} revision={revision} reload={reload} /> :
        <p className="muted">点击日期或柱形查看当天的扣费明细。</p>}
    </>}
  </>
}

type Topup = { id: number; created_at: number; cents: number; balance_cents: number
  actor: string | null; day_cents: number; month_cents: number }
const calendar = new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Shanghai' })
const dayOf = (row: Topup) => calendar.format(row.created_at * 1000)

function TopupDetails({ user, month }: { user: Account; month: string }) {
  const [offset, setOffset] = useState(0)
  const report = useReport<{ entries: Topup[]; more: boolean }>(
    `/admin/topups/${user.id}?month=${month}&offset=${offset}`)
  const rows = report?.data?.entries
  return <section className="spend-details" aria-live="polite">
    <div className="spend-head">
      <strong>{user.username} {user.admin_note} · {month} 充值明细</strong>
      {rows && <b>充值合计 {yuan(rows[0]?.month_cents ?? 0)}</b>}
    </div>
    {!rows ? <p>{report?.error || '正在加载充值明细…'}</p> :
      !rows.length ? <p className="muted">当月无充值记录</p> :
      <div className="spend-scroll"><table>
        <thead><tr><th>充值时间</th><th>充值金额</th><th>充值后余额</th><th>操作人</th></tr></thead>
        <tbody>{rows.map((row, i) => <Fragment key={row.id}>
          {(!i || dayOf(row) !== dayOf(rows[i - 1])) &&
            <tr className="topup-date"><th colSpan={4}>{dayOf(row)} · 当日合计 {yuan(row.day_cents)}</th></tr>}
          <tr><td>{clock.format(row.created_at * 1000)}</td><td>{yuan(row.cents)}</td>
            <td>{yuan(row.balance_cents)}</td><td>{row.actor || '—'}</td></tr>
        </Fragment>)}</tbody>
      </table></div>}
    {(offset > 0 || report?.data?.more) && <div className="actions">
      <button className="secondary" disabled={!offset} onClick={() => setOffset(offset - 50)}>上一页</button>
      第 {offset / 50 + 1} 页
      <button className="secondary" disabled={!report?.data?.more} onClick={() => setOffset(offset + 50)}>下一页</button>
    </div>}
  </section>
}

export function Spending({ topups, csrf }: { topups: boolean; csrf: string }) {
  const [month, setMonth] = useState(topups ? currentMonth() : '')
  const [user, select] = useState<Account>()
  const [revision, refresh] = useState(0)
  return <div className="spending">
    <div className="spend-head">
      {user ? <button className="secondary" onClick={() => select(undefined)}>‹ 返回用户排行</button> :
        <div className="actions">
          {!topups && <button className={month ? 'secondary' : ''} onClick={() => setMonth('')}>全部时间</button>}
          <MonthPicker month={month} change={setMonth} />
        </div>}
      <button className="secondary" onClick={() => refresh(revision + 1)}>刷新</button>
    </div>
    {user && topups ? <TopupDetails key={revision} user={user} month={month} /> :
      user ? <Daily user={user} initialMonth={month} revision={revision} csrf={csrf} reload={() => refresh(v => v + 1)} /> :
      <Ranking key={revision} month={month} topups={topups} select={select} />}
    <small>{topups ? '按北京时间统计当月充值，不含初始额度。' : '按北京时间统计生图净扣费，退款冲减原扣费日用量，不计入充值。'}</small>
  </div>
}

function Ranking({ select, month, topups }: { select: (user: Account) => void; month: string; topups: boolean }) {
  const result = useReport<{ users: Account[] }>((topups ? '/admin/topups' : '/admin/spending') + (month ? '?month=' + month : ''))
  const users = result?.data?.users
  if (!users) return <p>{result?.error || '正在加载用户排行…'}</p>
  if (!users.length) return <p>暂无普通用户</p>
  const max = users[0].cents
  return <>
    <div className="spend-head"><small>{month || '全部时间'} · {users.length} 位用户 · {topups ? '点击用户查看充值明细' : '点击用户查看每日费用'}</small>
      <b>{topups ? '充值合计' : '费用合计'} {total(users)}</b></div>
    <div className="spend-ranks">
      <div className="spend-scale"><span>用户名</span><span><i>0</i>{max > 1 && <i>{yuan(Math.round(max / 2))}</i>}<i>{yuan(max)}</i></span><span>{topups ? '充值' : '费用'}（元）</span></div>
      {users.map(u => <button key={u.id} className="spend-row" onClick={() => select(u)}>
        <span>{u.username}{u.admin_note && <small>{u.admin_note}</small>}</span>
        <span className="spend-track"><span style={{ width: 100 * u.cents / (max || 1) + '%' }} /></span>
        <strong>{yuan(u.cents)}</strong>
      </button>)}
    </div>
  </>
}
