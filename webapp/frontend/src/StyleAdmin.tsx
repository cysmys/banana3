import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest, type Session } from './api'
import type { StyleChoice, StyleKind } from './StylePicker'

const MAX_PREVIEW_BYTES = 5 * 1024 * 1024
const imageTypes = ['image/jpeg', 'image/png', 'image/webp']
const label = { prompt: '主输入框 · 风格选择', preset: '左侧工具栏 · 风格转换' }

function readPreview(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1])
    reader.onerror = () => reject(new Error('缩略图读取失败。'))
    reader.readAsDataURL(file)
  })
}

export function StyleAdmin({ kind, session }: { kind: StyleKind; session: Session }) {
  const [styles, setStyles] = useState<StyleChoice[] | null>(null)
  const [selected, setSelected] = useState<StyleChoice | 'new' | null>(null)
  const [file, setFile] = useState<File | null>(null)
  const [localPreview, setLocalPreview] = useState('')
  const [revision, setRevision] = useState(0)
  const [retry, setRetry] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')

  useEffect(() => {
    const controller = new AbortController()
    apiRequest<{ styles: StyleChoice[] }>(`/admin/styles/${kind}`, { authenticated: true, signal: controller.signal })
      .then(result => { if (!controller.signal.aborted) setStyles(result.styles) })
      .catch(err => { if (!controller.signal.aborted) setError(err instanceof Error ? err.message : '风格库读取失败。') })
    return () => controller.abort()
  }, [kind, retry])

  useEffect(() => {
    if (!file) {
      setLocalPreview('')
      return
    }
    const url = URL.createObjectURL(file)
    setLocalPreview(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  function select(style: typeof selected) {
    setFile(null)
    setError('')
    setNotice('')
    setSelected(style)
  }

  function previewUrl(style: StyleChoice) {
    return `/api/styles/${kind}/${style.index}/preview?v=${revision}`
  }

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!selected || busy) return
    const form = new FormData(event.currentTarget)
    setBusy(true); setError(''); setNotice('')
    try {
      const replacement = file ? { preview_base64: await readPreview(file) } : {}
      const index = selected === 'new' ? '' : `/${selected.index}`
      const result = await apiRequest<{ style: StyleChoice }>(`/admin/styles/${kind}${index}`, {
        method: selected === 'new' ? 'POST' : 'PATCH', csrf: session.csrf_token,
        body: { name: form.get('name'), category: form.get('category'), prompt: form.get('prompt'), ...replacement },
      })
      setStyles(current => selected === 'new' ? [...(current ?? []), result.style] :
        (current ?? []).map(style => style.index === result.style.index ? result.style : style))
      setRevision(value => value + 1)
      setSelected(null)
      setFile(null)
      setNotice(selected === 'new' ? '风格已新增。' : '风格已保存。')
    } catch (err) {
      setError(err instanceof Error ? err.message : '风格保存失败。')
    } finally {
      setBusy(false)
    }
  }

  const original = selected === 'new' ? null : selected
  const editorPreview = localPreview || (original?.has_preview ? previewUrl(original) : '')
  return <>
    <div className="style-admin-heading">
      <p className="muted">{label[kind]}</p>
      <button type="button" disabled={busy || !styles} onClick={() => select('new')}>新增风格</button>
    </div>
    {error && <p role="alert" className="error">{error}</p>}
    {notice && <p role="status" className="success">{notice}</p>}
    {!styles && (error ? <button type="button" className="secondary" onClick={() => {
      setError(''); setRetry(value => value + 1)
    }}>重试</button> : <p role="status">正在加载风格…</p>)}
    {selected && <form className="style-admin-editor" key={selected === 'new' ? 'new' : selected.index} onSubmit={save}>
      <h3>{selected === 'new' ? '新增风格' : `编辑 ${selected.name}`}</h3>
      <div className="style-admin-fields">
        <label>风格名称<input name="name" required maxLength={80} defaultValue={original?.name} disabled={busy} autoFocus /></label>
        <label>分类<input name="category" required maxLength={80} defaultValue={original?.category ?? '为你推荐'} disabled={busy} /></label>
      </div>
      <label>风格提示词<textarea name="prompt" required maxLength={8000} rows={7} defaultValue={original?.prompt} disabled={busy} /></label>
      <div className="style-admin-upload">
        {editorPreview && <img src={editorPreview} alt="当前缩略图" />}
        <label>{original?.has_preview ? '更换缩略图' : '上传缩略图'}
          <input type="file" accept={imageTypes.join(',')} disabled={busy} onChange={event => {
            const input = event.currentTarget
            const next = input.files?.[0] ?? null
            if (next && (!imageTypes.includes(next.type) || next.size > MAX_PREVIEW_BYTES)) {
              input.value = ''
              setFile(null)
              setError('缩略图须为 JPG、PNG 或 WebP，最大 5 MiB。')
              return
            }
            setError(''); setFile(next)
          }} />
        </label>
      </div>
      <div className="actions"><button disabled={busy}>{busy ? '正在保存…' : '保存风格'}</button>
        <button className="secondary" type="button" disabled={busy} onClick={() => select(null)}>取消</button></div>
    </form>}
    {styles?.length === 0 && <p className="muted">暂无风格。</p>}
    <div className="style-admin-grid">{styles?.map(style =>
      <article className="style-admin-item" key={style.index}>
        {style.has_preview
          ? <img src={previewUrl(style)} alt="" loading="lazy" />
          : <div className="style-admin-empty">暂无缩略图</div>}
        <div><strong>{style.name}</strong><small>{style.category}</small></div>
        <button className="secondary" type="button" disabled={busy} aria-label={`编辑 ${style.name}`}
          onClick={() => select(style)}>编辑</button>
      </article>)}</div>
  </>
}
