import { useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest, requestKey, type User } from './api'

interface Entry {
  kind: 'initial' | 'topup' | 'generation'; amount_cny: string; balance_cny: string
  created_at: number; actor_name: string | null; job_id: string | null; image_count: number
}
interface History { cny: string; total: number; entries: Entry[] }

export function CreditPanel({ user, csrf, onUpdated, mode, onClose }: { user: User; csrf: string; onUpdated: () => Promise<void>; mode: 'topup' | 'history'; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { const el = dialog.current; el?.showModal(); return () => el?.close() }, [])
  const [history, setHistory] = useState<History | null>(null)
  const [amount, setAmount] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [request, setRequest] = useState<{ amount: string; key: string } | null>(null)
  useEffect(() => { if (mode === 'history') void load() }, [user.id, mode])
  async function load(offset = 0) {
    setBusy(true); setError('')
    try { setHistory(await apiRequest<History>(`/admin/users/${user.id}/credits?offset=${offset}`, { authenticated: true })) }
    catch (e) { setError(e instanceof Error ? e.message : '读取失败') } finally { setBusy(false) }
  }
  async function topup(event: FormEvent) {
    event.preventDefault()
    const attempt = request?.amount === amount ? request : { amount, key: requestKey() }
    setRequest(attempt); setBusy(true); setError('')
    try {
      await apiRequest(`/admin/users/${user.id}/credits`, { method: 'POST', csrf,
        body: { amount_cny: amount, request_key: attempt.key } })
      setAmount(''); setRequest(null); await onUpdated(); onClose()
    } catch (e) { setError(e instanceof Error ? e.message : '充值失败') } finally { setBusy(false) }
  }
  const [page, setPage] = useState(0)
  async function changePage(offset: number) { await load(offset); setPage(offset) }
  return <dialog ref={dialog} className="credit-dialog" onCancel={onClose}>
    <header className="user-line"><strong>{mode === 'topup' ? '增加额度' : '使用记录'} · {user.username}</strong>
      <button className="secondary" onClick={onClose} disabled={busy}>关闭</button></header>
    {mode === 'topup' && <>
    <p>当前余额 ¥{user.credit_cny ?? '未知'}</p>
    <form onSubmit={e => void topup(e)} className="actions">
      <label>增加额度（元）<input type="number" min="0.01" max="1000000" step="0.01" required value={amount}
        onChange={e => { setAmount(e.target.value); setRequest(null) }} /></label>
      <button disabled={busy}>增加额度</button>
    </form>
    </>}
    {error && <p className="error" role="alert">{error}</p>}
    {mode === 'history' && <><button className="secondary" disabled={busy} onClick={() => void changePage(0)}>刷新记录</button>
    {busy && <p>正在加载…</p>}
    {history && <><p>余额 ¥{history.cny} · 共 {history.total} 条记录</p>
      <div className="credit-entries">{history.entries.map((entry, i) => <p key={`${entry.created_at}-${page + i}`}>
        {new Date(entry.created_at * 1000).toLocaleString()} · {entry.kind === 'topup' ? `管理员 ${entry.actor_name ?? ''} 充值` : entry.kind === 'initial' ? '初始额度' : `生图扣费 · ${entry.image_count} 张`}
        {' '}· {Number(entry.amount_cny) > 0 ? '+' : ''}¥{entry.amount_cny} · 余额 ¥{entry.balance_cny}
      </p>)}</div>
      <div className="actions"><button className="secondary" disabled={busy || page === 0} onClick={() => void changePage(Math.max(0, page - 50))}>上一页</button>
        <button className="secondary" disabled={busy || page + 50 >= history.total} onClick={() => void changePage(page + 50)}>下一页</button></div></>}
    </>}
  </dialog>
}
