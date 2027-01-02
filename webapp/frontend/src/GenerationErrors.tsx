import { useState } from 'react'
import { useReport } from './Spending'
import { modeLabels } from './workspaceApi'
import './generationErrors.css'

type Failure = {
  id: string; username: string; owner_id: string; mode: keyof typeof modeLabels
  started_at: number | null; finished_at: number; request_model: string | null; resolution: string | null
  upstream_ms: number | null; upstream_status: number | null; upstream_id: string | null
  error_code: string; stage: string; message: string; retries: number; billing: string; upstream_billing: string
}
type Report = { items: Failure[]; more: boolean; types: Record<string, string> }
const clock = new Intl.DateTimeFormat('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'medium', hour12: false })
const stamp = (n: number | null) => n == null ? '未知' : clock.format(n * 1000)

export function GenerationErrors() {
  const [query, setQuery] = useState('')
  const [offset, page] = useState(0)
  const [revision, refresh] = useState(0)
  const [types, setTypes] = useState<Record<string, string>>({})
  const report = useReport<Report>('/admin/generation-errors?offset=' + offset + '&' + query, revision)
  function search(next: string) {
    if (report?.data) setTypes(report.data.types)
    page(0)
    setQuery(next)
    refresh(n => n + 1)
  }
  return <div className="failure-log">
    <p className="muted">仅显示生图失败和超时任务，按结束时间倒序排列（北京时间）。</p>
    <form onSubmit={e => {
      e.preventDefault()
      const params = new URLSearchParams()
      new FormData(e.currentTarget).forEach((v, k) => { if (String(v).trim()) params.set(k, String(v).trim()) })
      search(params.toString())
    }} onReset={() => search('')}>
      <label>开始日期<input type="date" name="start" /></label>
      <label>结束日期<input type="date" name="end" /></label>
      <label>用户名或用户 ID<input name="user" maxLength={80} placeholder="精确匹配" /></label>
      <label>错误类型<select name="error"><option value="">全部异常</option>
        {Object.entries(report?.data?.types ?? types).map(([code, title]) =>
          <option key={code} value={code}>{title}</option>)}</select></label>
      <label>任务 ID<input name="job_id" maxLength={64} placeholder="完整任务 ID" /></label>
      <div className="actions"><button type="submit">查询</button><button type="reset" className="secondary">重置</button></div>
    </form>
    {!report && <p role="status">查询中…</p>}
    {report?.error && <p className="error" role="alert">{report.error}</p>}
    {report?.data && <>
      {!report.data.items.length && <p>没有符合条件的生图异常。</p>}
      {report.data.items.map(r => <details key={r.id}>
        <summary><time>{stamp(r.finished_at)}</time> · {r.username} · {modeLabels[r.mode]} · {r.stage}
          <strong> {r.message} {r.upstream_status != null && ' · HTTP ' + r.upstream_status}</strong></summary>
        <dl>{Object.entries({
          '任务 ID': r.id, '用户 ID': r.owner_id, '请求模型': r.request_model, '分辨率': r.resolution,
          '开始时间': stamp(r.started_at), '结束时间': stamp(r.finished_at),
          '上游请求耗时': r.upstream_ms == null ? null : r.upstream_ms + ' ms',
          '上游请求 ID': r.upstream_id, '错误代码': r.error_code, '重试次数': r.retries,
          '用户扣费': r.billing, '上游扣费': r.upstream_billing,
        }).map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? '未知'}</dd></div>)}</dl>
      </details>)}
      {(offset > 0 || report.data.more) && <div className="actions">
        <button className="secondary" disabled={!offset} onClick={() => page(offset - 30)}>上一页</button>
        第 {offset / 30 + 1} 页
        <button className="secondary" disabled={!report.data.more} onClick={() => page(offset + 30)}>下一页</button>
      </div>}
    </>}
  </div>
}
