import { useEffect, useState } from 'react'
import { apiRequest, type Session } from './api'
import './records.css'

export interface Quota { status: string; cny: string | null; available_cny?: string; price_cny?: string }
interface Provider {
  base_url: string; model: string; vision_model: string; has_key: boolean; key_source: string; can_store_key: boolean
}
const failure = (e: unknown) => e instanceof Error ? e.message : '操作失败'
export function quotaLabel(q: Quota | null) {
  if (!q) return '查询中'
  if (q.status === 'unlimited') return '不限'
  if (q.status === 'ok' && q.cny !== null) return `¥${Number(q.cny).toFixed(2)}`
  return q.status === 'unconfigured' ? '未配置' : '未知'
}

type SettingsProps = { session: Session; quota?: Quota | null; onSaved?: () => void; onRefresh?: () => void }

export function SettingsDialog({ onClose, ...props }: SettingsProps & { onClose: () => void }) {
  useEffect(() => {
    const close = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [onClose])
  return <div className="records-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <section className="records-dialog settings-dialog" role="dialog" aria-modal="true" aria-label="设置">
      <header><h2>设置</h2><button className="secondary" onClick={onClose} autoFocus>关闭</button></header>
      <PreferenceForm {...props} />
    </section>
  </div>
}

export function PreferenceForm({ session, quota, onSaved, onRefresh }: SettingsProps) {
  const [threshold, setThreshold] = useState('20.00')
  const [preferencesLoaded, setPreferencesLoaded] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const csrf = session.csrf_token
  useEffect(() => {
    const controller = new AbortController()
    apiRequest<{ low_quota_cny: string }>('/preferences', { authenticated: true, signal: controller.signal })
      .then(p => { setThreshold(p.low_quota_cny); setPreferencesLoaded(true) })
      .catch(e => { if (!controller.signal.aborted) setError(failure(e)) })
    return () => controller.abort()
  }, [])
  async function saveBasic() {
    setBusy(true); setError(''); setNotice('')
    try {
      const p = await apiRequest<{ low_quota_cny: string }>('/preferences', { method: 'PATCH', csrf,
        body: { low_quota_cny: threshold } })
      setThreshold(p.low_quota_cny); setNotice('个人偏好已保存。'); onSaved?.()
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }
  return <form onSubmit={e => { e.preventDefault(); void saveBasic() }}>
    <label>低额度提醒阈值（元）<input type="number" min="0" max="1000000" step="0.01" required
      value={threshold} onChange={e => setThreshold(e.target.value)} /></label>
    <p className="muted">设为 0 可关闭个人提醒。{quota && `个人剩余额度 ${quotaLabel(quota)}。`}</p>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="success" role="status">{notice}</p>}
    <div className="actions"><button disabled={busy || !preferencesLoaded}>保存个人偏好</button>
      {quota && <button type="button" className="secondary" onClick={onRefresh}>刷新额度</button>}</div>
  </form>
}

export function AdminServiceSettings({ session, section }: { session: Session; section: 'provider' | 'billing' }) {
  const [provider, setProvider] = useState<Provider | null>(null)
  const [price, setPrice] = useState<string | null>(null)
  const [base, setBase] = useState('')
  const [model, setModel] = useState('')
  const [vision, setVision] = useState('')
  const [key, setKey] = useState('')
  const [clear, setClear] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(true)
  const [retry, setRetry] = useState(0)
  const csrf = session.csrf_token

  function apply(p: Provider) {
    setProvider(p); setBase(p.base_url); setModel(p.model); setVision(p.vision_model); setKey(''); setClear(false)
  }

  useEffect(() => {
    const controller = new AbortController()
    const options = { authenticated: true, signal: controller.signal }
    setBusy(true); setError('')
    const pending = section === 'provider'
      ? apiRequest<Provider>('/admin/provider', options).then(apply)
      : apiRequest<{ price_cny: string }>('/admin/credits/price', options).then(p => setPrice(p.price_cny))
    pending.catch(e => { if (!controller.signal.aborted) setError(failure(e)) })
      .finally(() => { if (!controller.signal.aborted) setBusy(false) })
    return () => controller.abort()
  }, [section, retry])
  async function saveProvider() {
    setBusy(true); setError(''); setNotice('')
    try {
      apply(await apiRequest<Provider>('/admin/provider', { method: 'PATCH', csrf,
        body: { base_url: base, model, vision_model: vision, api_key: key || null, clear_key: clear } }))
      setNotice('服务配置已保存。')
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }
  async function check() {
    setBusy(true); setError(''); setNotice('')
    try {
      const r = await apiRequest<{ reachable: boolean; model_listed: boolean | null }>('/admin/provider/check', { method: 'POST', csrf })
      setNotice(`已保存的服务连接成功。模型列表匹配：${r.model_listed === null ? '未知' : r.model_listed ? '是' : '否'}。`)
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }
  async function savePrice() {
    setBusy(true); setError(''); setNotice('')
    try {
      const result = await apiRequest<{ price_cny: string }>('/admin/credits/price', {
        method: 'PATCH', csrf, body: { amount_cny: price },
      })
      setPrice(result.price_cny); setNotice('生图费用已保存。')
    } catch (e) { setError(failure(e)) } finally { setBusy(false) }
  }
  const loaded = section === 'billing' ? price !== null : provider !== null
  return <>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="success" role="status">{notice}</p>}
      {!loaded && (busy ? <p className="muted" role="status">正在加载…</p> :
        <button className="secondary" onClick={() => setRetry(n => n + 1)}>重试</button>)}
      {section === 'billing' && price !== null &&
        <form onSubmit={e => { e.preventDefault(); void savePrice() }}>
          <label>每次成功生图费用（元）<input type="number" min="0.01" max="1000000" step="0.01" required value={price} onChange={e => setPrice(e.target.value)} /></label>
          <div className="actions"><button disabled={busy}>保存生图费用</button></div>
        </form>}
      {section === 'provider' && provider && <form onSubmit={e => { e.preventDefault(); void saveProvider() }}>
        <label>Base URL<input type="url" value={base} maxLength={512} onChange={e => setBase(e.target.value)} placeholder="https://example.com/v1" /></label>
        <label>API Key<input type="password" autoComplete="new-password" value={key} maxLength={1024}
          onChange={e => { setKey(e.target.value); if (e.target.value) setClear(false) }}
          placeholder={provider.has_key ? '已配置，留空保留' : '输入密钥'} /></label>
        <label className="admin-checkbox"><input type="checkbox" checked={clear} onChange={e => { setClear(e.target.checked); if (e.target.checked) setKey('') }} />清除密钥</label>
        <small>{provider.can_store_key ? '新密钥加密保存在服务端。' : '保存新密钥需先配置服务端加密密钥。'} 更换服务主机需重新输入密钥或清除密钥。</small>
        <label>生图/修图模型<input value={model} required maxLength={128} onChange={e => setModel(e.target.value)} /></label>
        <label>视觉分析模型<input value={vision} maxLength={128} onChange={e => setVision(e.target.value)} placeholder="可选" /></label>
        <div className="actions"><button disabled={busy}>保存服务配置</button>
          <button type="button" className="secondary" disabled={busy} onClick={() => void check()}>检查已保存连接</button></div>
      </form>}
  </>
}
