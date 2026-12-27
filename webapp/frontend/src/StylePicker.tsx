import { useEffect, useState } from 'react'
import { apiRequest } from './api'

export type StyleKind = 'prompt' | 'preset'
export interface StyleChoice { index: number; name: string; category: string; prompt: string; has_preview: boolean }

export function StylePicker({ kind, onClose, onSelect, lessonPreview }: {
  lessonPreview?: string
  kind: StyleKind; onClose: () => void; onSelect: (style: StyleChoice) => void
}) {
  const [styles, setStyles] = useState<StyleChoice[] | null>(null)
  const [error, setError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    apiRequest<{ styles: StyleChoice[] }>(`/styles/${kind}`, { authenticated: true, signal: controller.signal })
      .then(data => setStyles(data.styles)).catch(err => {
        if (!controller.signal.aborted) setError(err instanceof Error ? err.message : '风格库读取失败')
      })
    return () => controller.abort()
  }, [kind])
  useEffect(() => {
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); onClose() } }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [onClose])
  const title = kind === 'prompt' ? '选择生成风格' : '调整风格'
  let choices = styles
  if (lessonPreview && (styles || error)) {
    const modern = styles?.find(style => /^现代简约(风格)?$/.test(style.name.trim()))
    const sample = modern ?? { index: -1, name: '现代简约', category: '教学示例', prompt: '', has_preview: false }
    choices = [sample, ...(styles ?? []).filter(style => style !== modern)]
  }
  return <div className="records-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <section className="style-picker" role="dialog" aria-modal="true" aria-label={title}>
      <header><strong>{title}</strong><button type="button" className="secondary" onClick={onClose}>关闭</button></header>
      {kind === 'preset' && <small>点击风格即可开始渲染</small>}
      {lessonPreview && <strong className="lesson-style-tip">↓ 点击「现代简约」</strong>}
      {error && <p role="alert" className="error">{lessonPreview ? '风格库暂不可用，使用教学示例。' : error}</p>}
      {!styles && !error && <p>正在加载风格…</p>}
      {choices?.length === 0 && <p>风格库暂无内容。</p>}
      <div className="style-cards">{choices?.map((style, i) => <button key={style.index} type="button"
        disabled={!!lessonPreview && i !== 0}
        className="style-card" onClick={() => onSelect(style)}>
        {style.has_preview ? <img src={`/api/styles/${kind}/${style.index}/preview`} alt="" loading="lazy" /> :
          lessonPreview && i === 0 && <img src={lessonPreview} alt="" />}
        <span><strong>{style.name}</strong><small>{style.category}</small></span>
      </button>)}</div>
    </section>
  </div>
}
