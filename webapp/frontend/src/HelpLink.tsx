import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from './api'

function useHelpLink() {
  const [url, setUrl] = useState<string | null>(null)
  const [failed, setFailed] = useState(false)
  const [attempt, setAttempt] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setFailed(false)
    apiRequest<{ url: string }>('/help-link', { authenticated: true, signal: controller.signal })
      .then(data => {
        if (!data.url.startsWith('https://')) throw new Error()
        setUrl(data.url)
      })
      .catch(() => { if (!controller.signal.aborted) setFailed(true) })
    return () => controller.abort()
  }, [attempt])
  const status = failed
    ? <button className="secondary" onClick={() => setAttempt(n => n + 1)}>图文帮助链接加载失败，点击重试</button>
    : <p role="status">正在加载图文帮助…</p>
  return { url, setUrl, status }
}

export function HelpLinkSettings({ csrf }: { csrf: string }) {
  const { url, setUrl, status } = useHelpLink()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  async function save(event: FormEvent) {
    event.preventDefault()
    if (!url || busy) return
    setBusy(true); setError(''); setSaved(false)
    try {
      const result = await apiRequest<{ url: string }>('/admin/help-link', {
        method: 'PATCH', csrf, body: { url: url.trim() },
      })
      setUrl(result.url); setSaved(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败，请重试。')
    } finally { setBusy(false) }
  }
  if (url === null) return status
  return <form onSubmit={save}>
    <label>图文帮助链接<input type="url" required maxLength={2083} pattern="https://.+" placeholder="https://"
      disabled={busy} value={url} onChange={e => { setUrl(e.target.value); setSaved(false); setError('') }} /></label>
    <small>请填写所有用户都能访问的 HTTPS 地址。保存后，用户下次打开帮助中心即可看到新链接。</small>
    <div className="actions"><button disabled={busy}>{busy ? '保存中…' : '保存链接'}</button></div>
    {saved && <p className="success" role="status">图文帮助链接已保存。</p>}
    {error && <p className="error" role="alert">{error}</p>}
  </form>
}

export function ManualLink() {
  const { url, status } = useHelpLink()
  if (!url) return status
  const host = new URL(url).hostname
  const source = host === 'feishu.cn' || host.endsWith('.feishu.cn') ? '飞书知识库' : host
  return <a className="lesson-manual" href={url} target="_blank" rel="noopener noreferrer">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14" />
    </svg>
    <span><strong>图文帮助</strong><small>在新标签页打开{source}</small></span>
    <span aria-hidden="true">↗</span>
  </a>
}
