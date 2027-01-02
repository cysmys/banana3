import { useEffect, useState } from 'react'
import { apiRequest, type Session } from './api'
import { assetDownloadUrl, assetFilename, assetUrl, retryLocalImage, thumbnailUrl, type Asset } from './workspaceApi'
import type { Annotation } from './editor'
import './records.css'

export interface HistoryItem extends Asset {
  metadata: { prompt?: string; mode?: string; aspect_ratio?: string; resolution?: string; annotations?: Annotation[]; reference_asset_id?: string }
}
interface UsageRow {
  refund_cny?: string | null
  charged_cny: string | null
  id: string; completed_at: number; mode: string; succeeded: boolean; duration_seconds: number | null
  actual_cost: string | null; currency: string | null; actual_cost_cny: string | null
  estimated_cost_cny: string | null; quota: string | null; quota_unit: string | null; quota_currency: string | null
}
interface Report {
  total: number; success: number; unknown_cost: number; estimated_count: number; items: UsageRow[]
  groups: { kind: string; provider: string; unit: string; currency: string; value: string }[]
}
interface Preview { fingerprint: string; history: number; usage: number; issues: string[]; unknown_fields: string[] }
interface ImportResult { history: number; usage: number; skipped: number; conflicts: string[];
  verified: { history: number; usage: number }; verification_failures: string[]; expected: number }
interface Batch { fingerprint: string; report: Preview; result: ImportResult; imported_at: number }
export type RecordsTab = 'history' | 'usage' | 'legacy'
const titles = { history: '历史记录', usage: '使用日志', legacy: '桌面数据导入' }
const modes: Record<string, string> = { text_to_image: '文生图', image_to_image: '图片编辑', inpaint: '局部修图',
  upscale: '画质放大', analyze: '画面分析', image_edit: '图片编辑', local_retouch: '局部修图', source: '原始图片' }
const errorText = (e: unknown) => e instanceof Error ? e.message : '请求失败'
const dateTime = (seconds: number) => new Date(seconds * 1000).toLocaleString('zh-CN', { hour12: false })
function localDay(d: Date) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
export function periodRange(day: string, period: 'day' | 'week' | 'month') {
  const [y, m, d] = day.split('-').map(Number)
  const start = new Date(y, m - 1, d)
  if (period === 'week') start.setDate(start.getDate() - (start.getDay() + 6) % 7)
  if (period === 'month') start.setDate(1)
  const end = new Date(start)
  if (period === 'month') end.setMonth(end.getMonth() + 1)
  else end.setDate(end.getDate() + (period === 'week' ? 7 : 1))
  return [Math.floor(start.getTime() / 1000), Math.floor(end.getTime() / 1000)]
}
function costText(row: UsageRow) {
  const values: string[] = []
  if (row.charged_cny != null) values.push(`本站扣费 ¥${row.charged_cny}`)
  if (row.refund_cny) values.push(`已退回 ¥${row.refund_cny}`)
  if (row.actual_cost !== null && row.currency) values.push(`实际 ${row.actual_cost} ${row.currency}`)
  if (row.actual_cost_cny !== null && (row.actual_cost === null || row.currency?.toUpperCase() !== 'CNY')) values.push(`实际人民币 ${row.actual_cost_cny} 元`)
  if (!values.length) values.push('实际费用未知')
  if (row.estimated_cost_cny !== null) values.push(`估算 ¥${row.estimated_cost_cny}`)
  return values.join(' · ')
}

type RecordsProps = { session: Session } & (
  { tab: 'legacy'; onClose?: () => void; onRestore?: never } |
  { tab: 'history' | 'usage'; onClose: () => void; onRestore: (item: HistoryItem) => void }
)

export function RecordsDialog({ tab, session, onClose, onRestore }: RecordsProps) {
  const [offset, setOffset] = useState(0)
  const [size, setSize] = useState<'small' | 'medium' | 'large'>('medium')
  const [items, setItems] = useState<HistoryItem[]>([])
  const [total, setTotal] = useState(0)
  const [selected, setSelected] = useState<HistoryItem | null>(null)
  const [period, setPeriod] = useState<'day' | 'week' | 'month'>('day')
  const [day, setDay] = useState(() => localDay(new Date()))
  const [report, setReport] = useState<Report | null>(null)
  const [preview, setPreview] = useState<Preview | null>(null)
  const [result, setResult] = useState<ImportResult | null>(null)
  const [batches, setBatches] = useState<Batch[] | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [refresh, setRefresh] = useState(0)
  const limit = 40
  useEffect(() => {
    if (!onClose) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose() }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [onClose])
  useEffect(() => {
    const controller = new AbortController()
    if (tab === 'legacy' || !day) return
    setError(''); setBusy(true); setSelected(null); setReport(null)
    const [start, end] = periodRange(day, period)
    const request = tab === 'history'
      ? apiRequest<{ items: HistoryItem[]; total: number }>(`/history?offset=${offset}&limit=${limit}`, { signal: controller.signal, authenticated: true })
      : apiRequest<Report>(`/usage?start=${start}&end=${end}&offset=${offset}&limit=${limit}`, { signal: controller.signal, authenticated: true })
    request.then(data => {
      if (controller.signal.aborted) return
      if ('groups' in data) { setReport(data); setTotal(data.total) }
      else { setItems(data.items); setTotal(data.total) }
    }).catch(e => { if (!controller.signal.aborted) setError(errorText(e)) })
      .finally(() => { if (!controller.signal.aborted) setBusy(false) })
    return () => controller.abort()
  }, [tab, offset, day, period, refresh])
  async function inspect() {
    setBusy(true); setError(''); setResult(null); setPreview(null)
    try { setPreview(await apiRequest<Preview>('/admin/legacy/preview', { authenticated: true })) }
    catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  async function importData() {
    if (!preview || !window.confirm('将预览中的桌面数据复制到初始管理员账号？原始文件保持不变。')) return
    setBusy(true); setError('')
    try {
      setResult(await apiRequest<ImportResult>('/admin/legacy/import', { method: 'POST', csrf: session.csrf_token,
        body: { fingerprint: preview.fingerprint } }))
      setPreview(null)
    } catch (e) { setError(errorText(e)); setPreview(null) } finally { setBusy(false) }
  }
  async function audit() {
    setBusy(true); setError('')
    try { setBatches((await apiRequest<{ batches: Batch[] }>('/admin/legacy/batches', { authenticated: true })).batches) }
    catch (e) { setError(errorText(e)) } finally { setBusy(false) }
  }
  const content = <>
      {error && <p role="alert" className="error">{error}</p>}
      {tab === 'history' && <>
        <label>缩略图 <select value={size} onChange={e => setSize(e.target.value as typeof size)}>
          <option value="small">小</option><option value="medium">中</option><option value="large">大</option></select></label>
        <div className={`records-grid ${size}`}>
          {items.map(item => <button key={item.id} className={selected?.id === item.id ? 'chosen' : ''} onClick={() => setSelected(item)}>
            <img src={thumbnailUrl(item.id)} alt="历史缩略图" loading="lazy" onError={retryLocalImage} />
            <small>{item.kind === 'upload' ? '上传图片' : '生成结果'} · {dateTime(item.created_at)}</small>
          </button>)}
        </div>
        {selected && <div className="record-preview"><img src={assetUrl(selected.id)} alt="历史图片预览" onError={retryLocalImage} />
          <div><p>{selected.width} × {selected.height} · {modes[selected.metadata.mode ?? ''] ?? '图片'}</p>
            <button onClick={() => onRestore?.(selected)}>恢复到画布</button>{' '}
            <a href={assetDownloadUrl(selected.id)} download={assetFilename(selected)}>下载图片</a></div></div>}
      </>}
      {tab === 'usage' && <>
        <div className="records-filters">
          <label>查询周期 <select value={period} onChange={e => { setPeriod(e.target.value as typeof period); setOffset(0) }}>
            <option value="day">日</option><option value="week">周</option><option value="month">月</option></select></label>
          <label>日期 <input type="date" value={day} onChange={e => { setDay(e.target.value); setOffset(0) }} /></label>
          <button className="secondary" onClick={() => setRefresh(n => n + 1)}>刷新</button>
        </div>
        {report && <>
          <p>共 {report.total} 次 · 成功 {report.success} · 失败 {report.total - report.success} · 实际费用未知 {report.unknown_cost} 次 · 有估算 {report.estimated_count} 次</p>
          <div className="usage-groups">{report.groups.map((g, i) => <div key={i}>
            {{ actual: '实际', actual_cny: '实际人民币表示', charged: '本站扣费', estimated: '估算', quota: '额度' }[g.kind] ?? g.kind}
            {' · '}{g.provider.startsWith('未知服务/') ? '未知服务（单条）' : g.provider} · {g.value} {g.unit} {g.currency}
          </div>)}</div>
          <div className="usage-table"><table><thead><tr><th>详细日期</th><th>操作</th><th>用时</th><th>费用</th><th>状态</th></tr></thead>
            <tbody>{report.items.map(row => <tr key={row.id}><td>{dateTime(row.completed_at)}</td><td>{modes[row.mode] ?? row.mode}</td>
              <td>{row.duration_seconds === null ? '未知' : `${Number(row.duration_seconds).toFixed(1)} 秒`}</td>
              <td>{costText(row)}</td><td>{row.succeeded ? '成功' : '失败'}</td></tr>)}</tbody></table></div>
        </>}
      </>}
      {tab === 'legacy' && <>
        <p>只读检查服务端配置的桌面目录。确认后复制到初始管理员账号，原文件保持不变。</p>
        <div className="records-filters"><button onClick={() => void inspect()} disabled={busy}>检查并预览</button>
          <button className="secondary" onClick={() => void audit()} disabled={busy}>查看导入记录</button></div>
        {preview && <div><p>可导入图片 {preview.history} 条，日志 {preview.usage} 条。</p>
          {!!preview.issues.length && <details><summary>检查问题 {preview.issues.length} 项</summary>
            <ul>{preview.issues.map((issue, i) => <li key={i}>{issue}</li>)}</ul></details>}
          {!!preview.unknown_fields.length && <p>未知字段 {preview.unknown_fields.join('、')}</p>}
          <button onClick={() => void importData()} disabled={busy}>确认导入</button></div>}
        {result && <p role="status">已导入图片 {result.history} 条、日志 {result.usage} 条，跳过 {result.skipped} 条，冲突 {result.conflicts.length} 条。
          校验通过图片 {result.verified.history} 条、日志 {result.verified.usage} 条，异常 {result.verification_failures.length} / {result.expected} 条。</p>}
        {batches && (batches.length ? batches.map((batch, i) => <details key={i}>
          <summary>{dateTime(batch.imported_at)} · 校验 {batch.result.verified.history} 张图片、{batch.result.verified.usage} 条日志</summary>
          <p>检查问题 {batch.report.issues.length} 项 · 未知字段 {batch.report.unknown_fields.join('、') || '无'}</p>
          <ul>{batch.report.issues.map((issue, n) => <li key={n}>{issue}</li>)}</ul>
        </details>) : <p>暂无导入记录。</p>)}
      </>}
      {tab !== 'legacy' && <footer>
        {busy ? '加载中…' : !total && !error ? '暂无记录' : `共 ${total} 条`}
        <button className="secondary" disabled={!offset || busy} onClick={() => setOffset(Math.max(0, offset - limit))}>上一页</button>
        <button className="secondary" disabled={offset + limit >= total || busy} onClick={() => setOffset(offset + limit)}>下一页</button>
      </footer>}
  </>
  if (!onClose) return content
  return <div className="records-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <section className="records-dialog" role="dialog" aria-modal="true" aria-label={titles[tab]}>
      <header><h2>{titles[tab]}</h2><button className="secondary" onClick={onClose} autoFocus>关闭</button></header>
      {content}
    </section>
  </div>
}
