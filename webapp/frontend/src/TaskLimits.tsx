import { useEffect, useState, type FormEvent } from 'react'
import { apiRequest } from './api'

const fields = {
  global_concurrency: '总体并发数', user_concurrency: '个人并发数',
  max_global_queue: '总体任务数', max_user_queue: '个人任务数',
}
type Limits = Record<keyof typeof fields, number>
const path = '/admin/task-limits'

export function TaskLimits({ csrf }: { csrf: string }) {
  const [limits, setLimits] = useState<Limits>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    const controller = new AbortController()
    setError('')
    apiRequest<Limits>(path, { authenticated: true, signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setLimits(data) })
      .catch(() => { if (!controller.signal.aborted) setError('无法加载并发设置') })
    return () => controller.abort()
  }, [retry])

  if (!limits) return error
    ? <button className="secondary" onClick={() => setRetry(n => n + 1)}>{error}，点击重试</button>
    : <p role="status">正在加载并发设置…</p>

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const data = new FormData(event.currentTarget)
    const body = Object.fromEntries(Object.keys(fields).map(k => [k, Number(data.get(k))])) as Limits
    setSaved(false)
    if (body.user_concurrency > body.global_concurrency || body.max_user_queue > body.max_global_queue) {
      setError('个人上限不能超过对应的总体上限。')
      return
    }
    if (body.global_concurrency > body.max_global_queue || body.user_concurrency > body.max_user_queue) {
      setError('并发数不能超过对应的任务数。')
      return
    }
    setBusy(true)
    setError('')
    try {
      setLimits(await apiRequest<Limits>(path, { method: 'PATCH', csrf, body }))
      setSaved(true)
    } catch (err) {
      setError(err instanceof Error ? err.message : '保存失败，请重试。')
    } finally { setBusy(false) }
  }

  function input(key: keyof Limits, max: number) {
    return <label>{fields[key]}<input name={key} type="number" inputMode="numeric" min={1} max={max}
      required step={1} disabled={busy} defaultValue={limits?.[key]} /></label>
  }
  return <form onSubmit={save} onChange={() => { setSaved(false); setError('') }}>
    <small className="muted">总体限制适用于本站，个人限制对每个账号分别生效。</small>
    <fieldset className="task-limits">
      <legend>同时执行</legend>
      <small>同一时间可以运行的任务数，范围 1–100。</small>
      {input('global_concurrency', 100)}{input('user_concurrency', 100)}
    </fieldset>
    <fieldset className="task-limits">
      <legend>任务总量</legend>
      <small>排队中和执行中的任务合计，范围 1–500。</small>
      {input('max_global_queue', 500)}{input('max_user_queue', 500)}
    </fieldset>
    <small className="muted">保存后立即生效。调低上限不会取消已有任务，超出限制时将暂停接收或启动新任务。</small>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="actions">
      <button disabled={busy}>{busy ? '保存中…' : '保存并发设置'}</button>
      {saved && <span className="success" role="status">并发设置已生效。</span>}
    </div>
  </form>
}
