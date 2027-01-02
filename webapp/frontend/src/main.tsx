import React, { useEffect, useState, type FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import { apiRequest, ApiError, type Session, type User } from './api'
import { Workspace } from './Workspace'
import { CreditPanel } from './CreditPanel'
import { AdminServiceSettings } from './SettingsDialog'
import { RecordsDialog } from './RecordsDialog'
import { StyleAdmin } from './StyleAdmin'
import { Spending } from './Spending'
import { GenerationErrors } from './GenerationErrors'
import { TaskLimits } from './TaskLimits'
import { AdminMonitor } from './AdminMonitor'
import { PromptSettings } from './CameraPromptSettings'
import { HelpLinkSettings } from './HelpLink'
import './styles.css'

function message(error: unknown): string {
  return error instanceof Error ? error.message : '操作失败，请稍后重试。'
}

function field(data: FormData, name: string): string {
  return String(data.get(name) ?? '')
}

function Login({ onLogin }: { onLogin: (session: Session) => void }) {
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    setBusy(true)
    setError('')
    try {
      onLogin(await apiRequest<Session>('/auth/login', {
        method: 'POST', body: { username: field(data, 'username'), password: field(data, 'password') },
      }))
    } catch (error) {
      setError(message(error))
    } finally {
      setBusy(false)
    }
  }
  return <section className="card login">
    <div className="eyebrow">ACCOUNT</div>
    <h1>登录工作台</h1>
    <p className="muted">请使用管理员分配的账号登录。</p>
    <form onSubmit={submit}>
      <label>账号<input name="username" autoComplete="username" required maxLength={128} /></label>
      <label>密码<input name="password" type="password" autoComplete="current-password" required maxLength={128} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      <button disabled={busy}>{busy ? '登录中…' : '登录'}</button>
    </form>
  </section>
}

function PasswordForm({ session, onChange, onClose }: {
  session: Session; onChange: (session: Session) => void; onClose?: () => void
}) {
  const minimum = session.user.role === 'admin' ? 12 : 8
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    const form = event.currentTarget
    if (field(data, 'new') !== field(data, 'confirm')) { setNotice(''); setError('两次输入的新密码不一致。'); return }
    setBusy(true)
    setError(''); setNotice('')
    try {
      onChange(await apiRequest<Session>('/auth/password', { method: 'POST', csrf: session.csrf_token,
        body: { current_password: field(data, 'current'), new_password: field(data, 'new') } }))
      form.reset()
      setNotice('密码已更新。')
      onClose?.()
    } catch (error) { setError(message(error)) } finally { setBusy(false) }
  }
  return <section className="card">
    <h2>修改密码</h2>
    <form onSubmit={submit}>
      <label>当前密码<input name="current" type="password" autoComplete="current-password" required maxLength={128} /></label>
      <label>新密码<input name="new" type="password" placeholder={`至少 ${minimum} 位`} autoComplete="new-password" required minLength={minimum} maxLength={128} /></label>
      <label>确认新密码<input name="confirm" type="password" autoComplete="new-password" required minLength={minimum} maxLength={128} /></label>
      {error && <p className="error" role="alert">{error}</p>}
      {notice && <p className="success" role="status">{notice}</p>}
      <div className="actions"><button disabled={busy}>保存密码</button>{onClose && <button type="button" className="secondary" onClick={onClose}>取消</button>}</div>
    </form>
  </section>
}

function UserAdmin({ session }: { session: Session }) {
  const [initial, setInitial] = useState('')
  const [users, setUsers] = useState<User[]>([])
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [busy, setBusy] = useState(false)
  const [keyId, setKeyId] = useState<string | null>(null)
  const [noteId, setNoteId] = useState<string | null>(null)
  const [creditDialog, setCreditDialog] = useState<string | null>(null)
  const csrf = session.csrf_token

  useEffect(() => {
    const controller = new AbortController()
    apiRequest<{ users: User[] }>('/admin/users', { csrf, signal: controller.signal })
      .then(result => setUsers(result.users))
      .catch(error => { if (!controller.signal.aborted) setError(message(error)) })
    apiRequest<{ initial_cny: string }>('/admin/credits/initial', { csrf, signal: controller.signal })
      .then(result => setInitial(result.initial_cny))
      .catch(error => { if (!controller.signal.aborted) setError(message(error)) })
    return () => controller.abort()
  }, [csrf])

  async function refresh() {
    const result = await apiRequest<{ users: User[] }>('/admin/users', { csrf })
    setUsers(result.users)
  }
  async function run(action: () => Promise<void>, success: string) {
    setBusy(true); setError(''); setNotice('')
    try { await action(); await refresh(); setNotice(success) }
    catch (error) { setError(message(error)) } finally { setBusy(false) }
  }
  function create(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    void run(async () => {
      await apiRequest('/admin/users/auto', { method: 'POST', csrf })
    }, '账号已创建，点击该用户的「复制密码」即可获取初始密码。')
  }
  function saveKey(event: FormEvent<HTMLFormElement>, id: string) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    void run(async () => {
      await apiRequest(`/admin/users/${id}/api-key`, { method: 'POST', csrf, body: { api_key: field(data, 'key') } })
      setKeyId(null)
    }, '独立密钥已保存。')
  }
  function useSharedKey(user: User) {
    if (!window.confirm(`确定清除 ${user.username} 的独立密钥？之后新任务使用平台共享密钥，尚未执行的独立密钥任务将停止。`)) return
    void run(async () => {
      await apiRequest(`/admin/users/${user.id}/api-key`, { method: 'POST', csrf, body: { api_key: null } })
      setKeyId(null)
    }, '已清除独立密钥。请确保平台共享密钥已配置。')
  }
  function toggle(user: User) {
    if (user.enabled && !window.confirm(`确定禁用账号 ${user.username}？`)) return
    void run(async () => {
      await apiRequest(`/admin/users/${user.id}`, { method: 'PATCH', csrf, body: { enabled: !user.enabled } })
    }, user.enabled ? '账号已禁用。' : '账号已启用。')
  }
  function reset(user: User) {
    if (!window.confirm(`确定为 ${user.username} 生成新的 8 位随机密码？旧密码和登录会话将立即失效。`)) return
    void run(async () => {
      await apiRequest(`/admin/users/${user.id}/password`, { method: 'POST', csrf })
    }, `${user.username} 密码已重置，请点击「复制密码」。`)
  }
  async function copyPassword(user: User) {
    setBusy(true); setError(''); setNotice('')
    try {
      const read = () => apiRequest<{ password: string }>(`/admin/users/${user.id}/copy-password`,
        { method: 'POST', csrf }).then(data => data.password)
      if (navigator.clipboard?.write && typeof ClipboardItem !== 'undefined') {
        const text = read().then(password => new Blob([password], { type: 'text/plain' }))
        await Promise.all([text, navigator.clipboard.write([new ClipboardItem({ 'text/plain': text })])])
      } else if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(await read())
      } else {
        throw new Error('当前浏览器无法复制密码，请使用 HTTPS 或本机地址访问。')
      }
      setNotice(`${user.username} 的密码已复制。`)
    } catch (e) {
      setError(e instanceof DOMException ? '复制失败，请允许浏览器访问剪贴板。' : message(e))
    } finally { setBusy(false) }
  }
  function saveNote(event: FormEvent<HTMLFormElement>, id: string) {
    event.preventDefault()
    const data = new FormData(event.currentTarget)
    void run(async () => {
      await apiRequest(`/admin/users/${id}/note`, { method: 'PATCH', csrf, body: { note: field(data, 'note') } })
      setNoteId(null)
    }, '备注已保存。')
  }
  return <section className="card admin">
    <h2>用户管理</h2>
    <p className="muted">从 user001 起自动分配账号，创建和重置时生成 8 位随机密码。用户自行改密后无法复制，旧账号需先重置才能复制。</p>
    {error && <p className="error" role="alert">{error}</p>}
    {notice && <p className="success" role="status">{notice}</p>}
    <form className="create-form" onSubmit={event => {
      event.preventDefault()
      const amount = field(new FormData(event.currentTarget), 'initial')
      void run(async () => {
        const saved = await apiRequest<{ initial_cny: string }>('/admin/credits/initial', {
          method: 'PATCH', csrf, body: { amount_cny: amount },
        })
        setInitial(saved.initial_cny)
      }, '初始额度已保存，仅对新建用户生效。')
    }}>
      <label>新用户初始额度（元）<input key={initial} type="number" name="initial" min="0" max="1000000"
        step="0.01" required defaultValue={initial} disabled={busy || !initial} /></label>
      <button className="secondary" disabled={busy || !initial}>保存初始额度</button>
    </form>
    <form onSubmit={create} className="create-form">
      <button disabled={busy}>自动创建用户</button>
      {initial && <span className="muted">当前初始额度 ¥{initial}，已有账号不受影响。</span>}
    </form>
    <div className="user-list">
      {users.map(user => <div className="user-row" key={user.id}>
        <div className="user-line">
          <span className="admin-user-name"><strong>{user.username}</strong> · {user.admin_note || (user.role === 'admin' ? '管理员' : '未备注')} · {user.enabled ? '启用' : '已禁用'}</span>
          <div className="actions">
          <button className="secondary" disabled={busy} onClick={() => setNoteId(noteId === user.id ? null : user.id)}>编辑备注</button>
          <button className="secondary" disabled={busy} onClick={() => setCreditDialog(user.id)}>增加额度</button>
          {user.id !== session.user.id && <>
            <button className="secondary" disabled={busy} onClick={() => toggle(user)}>{user.enabled ? '禁用' : '启用'}</button>
            {user.role === 'user' && <>
              <button className="secondary" disabled={busy || !user.can_copy_password}
                title={user.can_copy_password ? undefined : '无可复制的系统密码，如需重新分配请重置密码'}
                onClick={() => void copyPassword(user)}>复制密码</button>
              <button className="secondary" disabled={busy} onClick={() => reset(user)}>重置密码</button>
            </>}
            {user.role === 'user' && <button className="secondary" disabled={busy} onClick={() => setKeyId(keyId === user.id ? null : user.id)}>
              {user.provider_key_source === 'individual' ? '独立密钥' : '平台共享'}
              {user.enabled && user.provider_configured === false && (user.has_api_key ? ' · 配置异常' : ' · 未配置')}</button>}
          </>}
          </div>
        </div>
        {creditDialog === user.id && <CreditPanel user={user} csrf={csrf} onUpdated={refresh} onClose={() => setCreditDialog(null)} />}
        {noteId === user.id && <form className="reset-form" onSubmit={event => saveNote(event, user.id)}>
          <label>用户备注<textarea name="note" defaultValue={user.admin_note || ''} maxLength={500} rows={3} /></label>
          <button disabled={busy}>保存备注</button>
          <button type="button" className="secondary" onClick={() => setNoteId(null)}>取消</button>
        </form>}
        {keyId === user.id && <form className="reset-form" onSubmit={event => saveKey(event, user.id)}>
          <label>独立 API Key<input name="key" type="password" required maxLength={1024} autoComplete="new-password"
            placeholder="独立密钥失效时不会改用共享密钥" /></label>
          <button disabled={busy}>保存独立密钥</button>
          {user.has_api_key && <button type="button" disabled={busy} className="secondary"
            onClick={() => useSharedKey(user)}>恢复平台共享</button>}
          <button type="button" className="secondary" onClick={() => setKeyId(null)}>取消</button>
        </form>}
      </div>)}
      {!users.length && !error && <p className="muted">正在加载账号…</p>}
    </div>
  </section>
}

const adminSections = {
  monitor: '运行监控',
  users: '用户管理', spending: '用户用量统计', topups: '用户充值统计', provider: '服务配置', billing: '计费设置',
  limits: '并发设置', errors: '系统日志',
  promptStyles: '生成风格库', presetStyles: '转换风格库',
  cameraPrompt: '视角提示词',
  layoutPrompt: '立体布局提示词',
  analysisPrompt: '智能分析提示词',
  helpLink: '图文帮助',
  password: '修改密码', legacy: '桌面数据导入',
} as const
type AdminSection = keyof typeof adminSections

function AdminDashboard({ session, onChange, onLogout, error }: {
  session: Session; onChange: (session: Session) => void; onLogout: () => void; error: string
}) {
  const [section, setSection] = useState<AdminSection>('monitor')
  return <main className="admin-shell">
    <header className="admin-header">
      <h1><span className="mark" aria-hidden="true">✦</span> 管理后台</h1>
      <div className="actions"><span className="admin-identity">{session.user.username}</span>
        <button className="secondary" onClick={onLogout}>退出登录</button></div>
    </header>
    <div className="admin-layout">
      <nav className="admin-nav" aria-label="管理设置">
        {(Object.keys(adminSections) as AdminSection[]).map(item =>
          <button key={item} className="secondary" aria-current={section === item ? 'page' : undefined}
            onClick={() => setSection(item)}>{adminSections[item]}</button>)}
      </nav>
      <div className="admin-content">
        {error && <p className="error" role="alert">{error}</p>}
        {section === 'monitor' ? <AdminMonitor /> :
          section === 'users' ? <UserAdmin session={session} /> :
          section === 'password' ? <PasswordForm session={session} onChange={onChange} /> :
          <section className="card" aria-label={adminSections[section]}>
            <h2>{adminSections[section]}</h2>
            {section === 'helpLink' && <HelpLinkSettings csrf={session.csrf_token} />}
            {section === 'errors' && <GenerationErrors />}
            {section === 'limits' && <TaskLimits csrf={session.csrf_token} />}
            {(section === 'spending' || section === 'topups') && <Spending key={section} topups={section === 'topups'} csrf={session.csrf_token} />}
            {(section === 'provider' || section === 'billing') &&
              <AdminServiceSettings key={section} session={session} section={section} />}
            {(section === 'promptStyles' || section === 'presetStyles') &&
              <StyleAdmin key={section} kind={section === 'promptStyles' ? 'prompt' : 'preset'} session={session} />}
            {(section === 'cameraPrompt' || section === 'layoutPrompt' || section === 'analysisPrompt') &&
              <PromptSettings key={section} session={session} section={section} title={adminSections[section]} />}
            {section === 'legacy' && <RecordsDialog tab="legacy" session={session} />}
          </section>}
      </div>
    </div>
  </main>
}

function Workbench() {
  const [session, setSession] = useState<Session | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [attempt, setAttempt] = useState(0)
  const [panel, setPanel] = useState<'password' | null>(null)
  useEffect(() => {
    const controller = new AbortController()
    setLoading(true); setError('')
    apiRequest<Session>('/auth/session', { signal: controller.signal })
      .then(setSession)
      .catch(error => {
        if (!controller.signal.aborted && !(error instanceof ApiError && error.status === 401)) setError(message(error))
      })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [attempt])
  useEffect(() => {
    const expired = () => { setSession(null); setPanel(null); setError('登录已失效，请重新登录。') }
    window.addEventListener('session-expired', expired)
    return () => window.removeEventListener('session-expired', expired)
  }, [])
  async function logout() {
    if (!session) return
    await apiRequest('/auth/logout', { method: 'POST', csrf: session.csrf_token })
    setSession(null); setPanel(null); setError('')
  }
  if (session?.user.role === 'admin') {
    return <AdminDashboard key={session.user.id} session={session} onChange={setSession} error={error}
      onLogout={() => void logout().catch(error => setError(message(error)))} />
  }
  return <>
  {session && <div hidden={!!panel}><Workspace key={session.user.id} session={session} onPanel={setPanel} onLogout={logout} /></div>}
  {(!session || panel) && <main className="shell">
    <header className="topbar">
      <div className="brand"><span className="mark" aria-hidden="true">✦</span> AI效果图创作工作台</div>
      {session && <div className="actions">
        <span>{session.user.username}</span>
        <button className="secondary" onClick={() => setPanel(null)}>返回工作台</button>
        <button className="secondary" onClick={() => void logout().catch(error => setError(message(error)))}>退出</button>
      </div>}
    </header>
    <div className="content">
      {error && <p className="error" role="alert">{error} {!session && <button className="secondary" onClick={() => setAttempt(attempt + 1)}>重试连接</button>}</p>}
      {loading ? <p className="muted">正在检查登录状态…</p> : !session ? <Login onLogin={value => { setSession(value); setError('') }} /> :
        <PasswordForm session={session} onChange={setSession} onClose={() => setPanel(null)} />}
    </div>
  </main>}
  </>
}

createRoot(document.getElementById('root')!).render(<React.StrictMode><Workbench /></React.StrictMode>)
