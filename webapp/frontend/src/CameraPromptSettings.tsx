import { useEffect, useState } from 'react'
import { apiRequest, type Session } from './api'

export function CameraPromptSettings({ session }: { session: Session }) {
  const [template, setTemplate] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setError('')
    apiRequest<{ template: string }>('/admin/camera-prompt', { authenticated: true, signal: controller.signal })
      .then(result => setTemplate(result.template))
      .catch(err => { if (!controller.signal.aborted) setError(err.message) })
    return () => controller.abort()
  }, [loadAttempt])

  async function save() {
    if (busy || template === null) return
    setBusy(true); setNotice(''); setError('')
    try {
      const result = await apiRequest<{ template: string }>('/admin/camera-prompt', {
        method: 'PATCH', csrf: session.csrf_token, body: { template },
      })
      setTemplate(result.template)
      setNotice('视角提示词已保存。')
    } catch (err) {
      setError(err instanceof Error ? err.message : '视角提示词保存失败。')
    } finally { setBusy(false) }
  }

  return <>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="success" role="status">{notice}</p>}
    {template === null ? (error ? <button className="secondary" onClick={() => setLoadAttempt(value => value + 1)}>重试</button>
      : <p className="muted" role="status">正在加载…</p>) :
      <form onSubmit={event => { event.preventDefault(); void save() }}>
        <label>视角提示词<textarea value={template} maxLength={8000} rows={9} required disabled={busy}
          aria-describedby="camera-template-help" onChange={event => { setTemplate(event.target.value); setNotice('') }} /></label>
        <small id="camera-template-help">保留 <code>{'{direction}'}</code> 和 <code>{'{angle}'}</code> 表示方向和角度。
          用 <code>{'{subject}'}</code> 插入拍摄主体。旧模板没有这个占位符时，系统会在末尾补上用户填写的主体。</small>
        <div className="actions"><button disabled={busy}>保存视角提示词</button></div>
      </form>}
  </>
}
