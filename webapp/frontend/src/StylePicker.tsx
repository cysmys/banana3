import { useEffect, useState } from 'react'
import { apiRequest } from './api'

export type StyleKind = 'prompt' | 'preset'
export interface StyleChoice { index: number; name: string; category: string; prompt: string; has_preview: boolean }

export function StylePicker({ kind, onClose, onSelect }: {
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
    const key = (event: KeyboardEvent) => { if (event.key === 'Escape') onClose() }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [onClose])
  const title = kind === 'prompt' ? '选择生成风格' : '调整风格'
  return <div className="records-backdrop" onMouseDown={e => { if (e.target === e.currentTarget) onClose() }}>
    <section className="style-picker" role="dialog" aria-modal="true" aria-label={title}>
      <header><strong>{title}</strong><button type="button" className="secondary" onClick={onClose}>关闭</button></header>
      {kind === 'preset' && <small>点击风格即可开始渲染</small>}
      {error && <p role="alert" className="error">{error}</p>}
      {!styles && !error && <p>正在加载风格…</p>}
      {styles?.length === 0 && <p>风格库暂无内容。</p>}
      <div className="style-cards">{styles?.map(style => <button key={style.index} type="button"
        className="style-card" onClick={() => onSelect(style)}>
        {style.has_preview && <img src={`/api/styles/${kind}/${style.index}/preview`} alt="" loading="lazy" />}
        <span><strong>{style.name}</strong><small>{style.category}</small></span>
      </button>)}</div>
    </section>
  </div>
}
