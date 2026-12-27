import { useEffect, useRef, useState, type FormEvent } from 'react'
import { apiRequest, requestKey, type User } from './api'

export function CreditPanel({ user, csrf, onUpdated, onClose }: { user: User; csrf: string; onUpdated: () => Promise<void>; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => { const el = dialog.current; el?.showModal(); return () => el?.close() }, [])
  const [amount, setAmount] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [request, setRequest] = useState<{ amount: string; key: string } | null>(null)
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
  return <dialog ref={dialog} className="credit-dialog" onCancel={onClose}>
    <header className="user-line"><strong>增加额度 · {user.username}</strong>
      <button className="secondary" onClick={onClose} disabled={busy}>关闭</button></header>
    <p>当前余额 ¥{user.credit_cny ?? '未知'}</p>
    <form onSubmit={e => void topup(e)} className="actions">
      <label>增加额度（元）<input type="number" min="0.01" max="1000000" step="0.01" required value={amount}
        onChange={e => { setAmount(e.target.value); setRequest(null) }} /></label>
      <button disabled={busy}>增加额度</button>
    </form>
    {error && <p className="error" role="alert">{error}</p>}
  </dialog>
}
