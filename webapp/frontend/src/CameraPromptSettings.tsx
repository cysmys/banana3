import { useEffect, useState } from 'react'
import { apiRequest, type Session } from './api'

const endpoints = {
  cameraPrompt: '/admin/camera-prompt',
  layoutPrompt: '/admin/layout-prompt',
  analysisPrompt: '/admin/analysis-prompt',
}

export function PromptSettings({ session, section, title }: {
  session: Session; section: keyof typeof endpoints; title: string
}) {
  const endpoint = endpoints[section]
  const [template, setTemplate] = useState<string | null>(null)
  const [suffix, setSuffix] = useState('')
  const [notice, setNotice] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [loadAttempt, setLoadAttempt] = useState(0)

  useEffect(() => {
    const controller = new AbortController()
    setError('')
    apiRequest<{ template: string; suffix?: string }>(endpoint, { authenticated: true, signal: controller.signal })
      .then(result => {
        setSuffix(result.suffix ?? '')
        setTemplate(result.template)
      })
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
        <label>{title}<textarea value={template} maxLength={8000} rows={section === 'analysisPrompt' ? 4 : 9} required disabled={busy}
          aria-describedby="template-help" onChange={event => { setTemplate(event.target.value); setNotice('') }} /></label>
        {section === 'analysisPrompt' ? <small id="template-help">描述希望识别的物品和区域。保存后，下次执行智能分析时生效。</small> :
          section === 'layoutPrompt' ? <small id="template-help">用于含立方体的图片编辑。系统自动追加编号、逐面要求、平面标注、主提示词和画幅设置。</small> :
          <small id="template-help">保留 <code>{'{direction}'}</code> 和 <code>{'{angle}'}</code> 表示方向和角度。
          用 <code>{'{subject}'}</code> 插入拍摄主体。旧模板没有这个占位符时，系统会在末尾补上用户填写的主体。</small>}
        <div className="actions"><button disabled={busy}>保存{title}</button></div>
        {section === 'analysisPrompt' && <section className="analysis-preview" aria-label="整体提示词预览">
          <h3>整体提示词预览 <small>只读</small></h3>
          {suffix ? <pre tabIndex={0}>{template.trim() + suffix}</pre> :
            <p className="muted">未加载到格式规则，请重启新版后端并刷新页面。</p>}
        </section>}
      </form>}
  </>
}
