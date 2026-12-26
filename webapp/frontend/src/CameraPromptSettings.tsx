import { useEffect, useState } from 'react'
import { apiRequest, type Session } from './api'

export function CameraPromptSettings({ session, layout }: { session: Session; layout: boolean }) {
  const endpoint = layout ? '/admin/layout-prompt' : '/admin/camera-prompt'
  const title = layout ? '立体布局提示词' : '视角提示词'
  const [template, setTemplate] = useState<string | null>(null)
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setError('')
    apiRequest<{ template: string }>(endpoint, { authenticated: true, signal: controller.signal })
      .then(result => setTemplate(result.template))
      .catch(err => { if (!controller.signal.aborted) setError(err.message) })
    return () => controller.abort()
  }, [loadAttempt, endpoint])

  async function save() {
    if (busy || template === null) return
    setBusy(true); setNotice(''); setError('')
    try {
      const result = await apiRequest<{ template: string }>(endpoint, {
        method: 'PATCH', csrf: session.csrf_token, body: { template },
      })
      setTemplate(result.template)
      setNotice(title + '已保存。')
    } catch (err) {
      setError(err instanceof Error ? err.message : title + '保存失败。')
    } finally { setBusy(false) }
  }

  return <>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="success" role="status">{notice}</p>}
    {template === null ? (error ? <button className="secondary" onClick={() => setLoadAttempt(value => value + 1)}>重试</button>
      : <p className="muted" role="status">正在加载…</p>) :
      <form onSubmit={event => { event.preventDefault(); void save() }}>
        <label>{title}<textarea value={template} maxLength={8000} rows={9} required disabled={busy}
          aria-describedby="camera-template-help" onChange={event => { setTemplate(event.target.value); setNotice('') }} /></label>
        {layout ? <small id="camera-template-help">用于含立方体的图片编辑。系统自动追加编号、逐面要求、平面标注、主提示词和画幅设置。</small> :
          <small id="camera-template-help">保留 <code>{'{direction}'}</code> 和 <code>{'{angle}'}</code> 表示方向和角度。
          用 <code>{'{subject}'}</code> 插入拍摄主体。旧模板没有这个占位符时，系统会在末尾补上用户填写的主体。</small>}
        <div className="actions"><button disabled={busy}>保存{title}</button></div>
      </form>}
  </>
}
