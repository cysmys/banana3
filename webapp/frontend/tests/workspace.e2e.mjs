// Local browser test. All API requests are handled by this in-process mock.
import assert from 'node:assert/strict'
import { randomUUID } from 'node:crypto'
import { existsSync } from 'node:fs'
import { createServer as httpServer } from 'node:http'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { createServer as viteServer } from 'vite'
import react from '@vitejs/plugin-react'

const browserPath = process.env.NB_TEST_BROWSER || [
  'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
].find(existsSync)
if (!browserPath) throw new Error('Set NB_TEST_BROWSER to a Chrome/Chromium executable path.')

const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=', 'base64')
const admin = { id: randomUUID(), username: 'admin', role: 'admin', enabled: true, created_at: 1 }
let manualUrl = 'https://my.feishu.cn/wiki/Uzrkwfe7Bi8JHWkur8GcACESnfh'
const user = { id: randomUUID(), username: 'user001', role: 'user', enabled: true, created_at: 1, guide_status: 'new' }
const assets = new Map(), assetData = new Map(), jobs = new Map(), keys = new Map()
const savedAnnotations = new Map()
const imageRequests = new Map()
const submittedBodies = []
const usageRanges = []
let threshold = '20.00'
let initialCredit = '20.00'
let cameraTemplate = '向{direction}调整{angle}度。'
let layoutTemplate = '测试布局'
let analysisTemplate = '请仔细分析这张图片中的主要物体、背景元素以及可独立修改的局部区域/部位。'
let previewBody
let providerConfig = { base_url: 'https://provider.invalid/v1', model: 'mock-image', vision_model: '',
  has_key: true, key_source: 'stored', can_store_key: true }
let submitted = 0, uncertain = false
let refunded = false
let monitorUnavailable = false
let limits = { global_concurrency: 100, user_concurrency: 1, max_global_queue: 500, max_user_queue: 5 }
const styleCatalogs = {
  prompt: [{ index: 0, name: '测试风格', category: '测试', prompt: '测试风格提示', has_preview: false }],
  preset: [{ index: 0, name: '测试风格', category: '测试', prompt: '测试风格提示', has_preview: false }],
}
function json(res, status, value, headers = {}) {
  res.writeHead(status, { 'Content-Type': 'application/json', ...headers })
  res.end(JSON.stringify(value))
}
const api = httpServer(async (req, res) => {
  const url = new URL(req.url, 'http://127.0.0.1')
  const path = url.pathname
  const chunks = []
  for await (const chunk of req) chunks.push(chunk)
  const body = Buffer.concat(chunks)
  if (path === '/api/auth/login') {
    const account = JSON.parse(body).username === admin.username ? admin : user
    return json(res, 200, { user: account, csrf_token: 'mock-csrf' }, { 'Set-Cookie': `mock_session=${account.role}; HttpOnly; Path=/` })
  }
  const role = req.headers.cookie?.match(/mock_session=(admin|user)/)?.[1]
  if (path === '/api/admin/monitor') {
    assert.equal(role, 'admin')
    if (monitorUnavailable) return json(res,503,{})
    const at = Math.floor(Date.now()/1000)
    const sample = {at, online:1, running:1, queued:1, cpu:32, memory:48}
    const account = {username:'user001',note:'测试设计师',login:at-120,last:at-3,state:'online',running:1,queued:1}
    return json(res,200,{ ...sample, logged:1, away:0, limits, resources:{at,cpu:32,cores:2,memory:null,disk:null},
      tasks:[{id:'a', username:'user001',note:account.note,operation:'图片编辑',since:at-43,status:'running'},
        {id:'b', username:'user001',note:'',operation:'智能分析',since:at-8,status:'queued'}],
      users:url.searchParams.get('users')==='true'?[account]:undefined,
      history:[{...sample,at:at-5,cpu:30}, sample] })
  }
  if (path === '/api/admin/task-limits') {
    assert.equal(role, 'admin')
    if (req.method === 'PATCH') {
      assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
      limits = JSON.parse(body)
      assert.deepEqual(limits, { global_concurrency: 2, user_concurrency: 1, max_global_queue: 20, max_user_queue: 3 })
    }
    return json(res, 200, limits)
  }
  if (path === '/api/admin/generation-errors') {
    assert.equal(role, 'admin')
    return json(res, 200, { types: { api_rate_limited: '请求受限' }, more: false,
      items: url.searchParams.has('user') ? [] : [{ id: 'mock-failed-id', username: 'user001',
        mode: 'inpaint', finished_at: 1798617700, message: '请求受限', upstream_status: 429 }] })
  }
  if (!role) return json(res, 401, { error: { code: 'unauthenticated' } })
  if (path === '/api/auth/session') return json(res, 200, { user: role === 'admin' ? admin : user, csrf_token: 'mock-csrf' })
  if (path === '/api/auth/guide/box') {
    assert.equal(role, 'user')
    assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
    user.box_lesson_done = true
    return json(res, 200, { ok: true })
  }
  if (path === '/api/auth/guide/inpaint') {
    assert.equal(role, 'user')
    assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
    user.inpaint_lesson_done = true
    return json(res, 200, { ok: true })
  }
  if (path === '/api/auth/guide/annotations') {
    assert.equal(role, 'user')
    assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
    user.annotation_lesson = Math.max(user.annotation_lesson ?? 0, JSON.parse(body).checkpoint)
    return json(res, 200, { ok: true })
  }
  if (path === '/api/auth/guide') {
    assert.equal(role, 'user')
    assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
    if (user.guide_status !== 'completed') user.guide_status = JSON.parse(body).status
    return json(res, 200, { ok: true })
  }
  const styleRoute = path.match(/^\/api\/(admin\/)?styles\/(prompt|preset)(?:\/(\d+))?$/)
  if (styleRoute) {
    const [, adminOnly, kind, index] = styleRoute
    const catalog = styleCatalogs[kind]
    if (adminOnly && role !== 'admin') return json(res, 403, {})
    if (req.method === 'GET') return json(res, 200, { styles: catalog })
    const { preview_base64, ...fields } = JSON.parse(body)
    const position = index === undefined ? catalog.length : Number(index)
    const style = { ...fields, index: position, has_preview: !!preview_base64 }
    catalog[position] = style
    return json(res, req.method === 'POST' ? 201 : 200, { style })
  }
  if (path === '/api/admin/users') return json(res, 200, { users: [admin, user] })
  if (path === `/api/admin/users/${user.id}/api-key`) {
    assert.equal(role, 'admin')
    user.has_api_key = JSON.parse(body).api_key !== null
    user.provider_key_source = user.has_api_key ? 'individual' : 'shared'
    return json(res, 200, { ok: true })
  }
  if (path === `/api/admin/users/${user.id}/password`) {
    assert.equal(body.length, 0)
    user.can_copy_password = true
    return json(res, 200, { ok: true })
  }
  if (path === `/api/admin/users/${user.id}/copy-password`) {
    assert.equal(req.method, 'POST')
    assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
    return json(res, 200, { password: 'Mock8pwd' })
  }
  if (path === '/api/admin/credits/initial') {
    if (req.method === 'PATCH') initialCredit = Number(JSON.parse(body).amount_cny).toFixed(2)
    return json(res, 200, { initial_cny: initialCredit })
  }
  if (path === '/api/admin/topups') return json(res, 200, { users: [
    { ...user, cents: url.searchParams.get('month') === '2024-02' ? 5300 : 0 }] })
  if (path === `/api/admin/topups/${user.id}`) return json(res, 200, {
    entries: url.searchParams.get('month') === '2024-02' ? [3000, 2300].map((cents, i) => ({
      id: i, created_at: Date.parse('2024-02-29T00:15:00+08:00') / 1000 - i * 60, cents,
      day_cents: 5300, month_cents: 5300, balance_cents: 7300 - i * 3000, actor: 'admin' })) : [], more: false })
  if (path === '/api/admin/spending') return json(res, 200, { users: [
    { ...user, cents: refunded ? 0 : 80, admin_note: '测试用户' }, { id: 'other', username: 'user002', cents: 0 }] })
  if (path === `/api/admin/spending/${user.id}/refund/1`) {
    assert.equal(role, 'admin')
    assert.equal(req.method, 'POST')
    assert.equal(req.headers['x-csrf-token'], 'mock-csrf')
    assert.equal(refunded, false)
    refunded = true
    return json(res, 200, { refunded, amount_cny: '0.80' })
  }
  if (path === `/api/admin/spending/${user.id}`) {
    const month = url.searchParams.get('month')
    const first = Date.parse((month || '2026-12') + '-01T00:00:00Z')
    const days = month ? new Date(Date.UTC(new Date(first).getUTCFullYear(), new Date(first).getUTCMonth()+1, 0)).getUTCDate() : 7
    return json(res, 200, { days: Array.from({ length: days }, (_, i) => ({
      date: new Date(first + i * 86400000).toISOString().slice(0, 10), cents: i === days - 1 && !refunded ? 80 : 0 })) })
  }
  if (path === `/api/admin/spending/${user.id}/details`) return json(res, 200, {
    entries: url.searchParams.get('day') === '2024-02-29' ? [
      { id: 1, job_id: 'mock-task', refundable: !refunded, refunded_at: refunded ? 1798617700 : null,
        created_at: 1798617600, mode: 'image_to_image', duration_seconds: 15, cents: 80, balance_cents: 1920 }] : [], more: false })
  if (path === '/api/help-link') return json(res, 200, {url:manualUrl})
  if (path === '/api/admin/help-link' && role === 'admin' && req.method === 'PATCH') {
    manualUrl = JSON.parse(body).url
    return json(res, 200, {url:manualUrl})
  }
  if (path === '/api/admin/analysis-prompt') {
    if (role !== 'admin') return json(res, 403, {})
    if (req.method === 'PATCH') {
      assert.deepEqual(Object.keys(JSON.parse(body)), ['template'])
      analysisTemplate = JSON.parse(body).template
      return json(res, 200, { template: analysisTemplate })
    }
    return json(res, 200, { template: analysisTemplate, suffix: '\n固定 JSON 规则及 bbox 坐标' })
  }
  if (path === '/api/admin/layout-prompt') {
    if (req.method === 'PATCH') layoutTemplate = JSON.parse(body).template
    return json(res, 200, { template: layoutTemplate })
  }
  if (path === '/api/layout-preview') {
    previewBody = JSON.parse(body)
    const images = ['布局底图', '空间标注图', '参考图'].map(title => ({
      title, url: 'data:image/png;base64,' + png.toString('base64')
    }))
    return json(res, 200, { images, labels: ['1. 衣柜 正面'] })
  }
  if (path === '/api/admin/camera-prompt') {
    if (role !== 'admin') return json(res, 403, {})
    if (req.method === 'PATCH') cameraTemplate = JSON.parse(body).template
    return json(res, 200, { template: cameraTemplate })
  }
  if (path === '/api/admin/credits/price') return json(res, 200, { price_cny: '0.40' })
  if (path === '/api/quota') return json(res, 200, { status: 'ok', cny: '2.96', available_cny: '2.56', low_quota_cny: threshold })
  if (path === '/api/preferences') {
    if (req.method === 'PATCH') threshold = Number(JSON.parse(body).low_quota_cny).toFixed(2)
    return json(res, 200, { low_quota_cny: threshold })
  }
  if (path === '/api/admin/provider') {
    if (req.method === 'PATCH') {
      const input = JSON.parse(body)
      providerConfig = { ...providerConfig, base_url: input.base_url, model: input.model, vision_model: input.vision_model }
    }
    return json(res, 200, providerConfig)
  }
  if (path === '/api/admin/provider/check') return json(res, 200, { reachable: true, model_listed: true })
  if (path === '/api/history') return json(res, 200, {
    items: [...assets.values()].filter(a => a.kind === 'result').map(a => ({ ...a, metadata: { prompt: '历史提示', mode: 'inpaint' } })),
    total: [...assets.values()].filter(a => a.kind === 'result').length,
  })
  if (path === '/api/usage') {
    usageRanges.push([Number(url.searchParams.get('start')), Number(url.searchParams.get('end'))])
    return json(res, 200, { total: 1, success: 0, unknown_cost: 1, estimated_count: 1,
      groups: [{ kind: 'estimated', provider: 'mock', unit: 'CNY', currency: '', value: '2.5' }],
      items: [{ id: 'log', completed_at: 1767225600, mode: 'inpaint', succeeded: false,
        duration_seconds: null, actual_cost: null, currency: null, actual_cost_cny: null, estimated_cost_cny: '2.5' }] })
  }
  if (path === '/api/admin/legacy/preview') return json(res, 200, { fingerprint: 'a'.repeat(64),
    history: 1, usage: 2, issues: ['缺失图片 example.png'], unknown_fields: ['history:extra'] })
  if (path === '/api/assets' && req.method === 'POST') {
    const media_type = req.headers['content-type']
    let width, height
    if (media_type === 'image/webp') {
      const header = body.toString('ascii', 12, 16)
      if (header === 'VP8X') {
        width = 1 + body.readUIntLE(24, 3)
        height = 1 + body.readUIntLE(27, 3)
      } else {
        assert.equal(header, 'VP8 ')
        width = body.readUInt16LE(26) & 0x3fff
        height = body.readUInt16LE(28) & 0x3fff
      }
    } else {
      assert.equal(media_type, 'image/png')
      width = body.readUInt32BE(16)
      height = body.readUInt32BE(20)
    }
    const asset = { id: randomUUID(), kind: url.searchParams.get('kind'), width, height, media_type,
      size_bytes: body.length, created_at: 1 }
    assets.set(asset.id, asset); assetData.set(asset.id, body)
    return json(res, 201, { asset })
  }
  if (path.endsWith('/viewed') && req.method === 'POST') {
    const result = assets.get(path.split('/')[3])
    result.unread = false
    return json(res, 200, {ok:true})
  }
  if (/^\/api\/assets\/[^/]+\/(content|thumbnail)$/.test(path)) {
    const id = path.split('/')[3]
    if (path.endsWith('/content')) imageRequests.set(id, (imageRequests.get(id) ?? 0) + 1)
    res.writeHead(200, { 'Content-Type': assets.get(id)?.media_type ?? 'image/png', 'Cache-Control': 'no-store' })
    return res.end(assetData.get(id) ?? png)
  }
  const annotationRoute = path.match(/^\/api\/assets\/([^/]+)\/annotations$/)
  if (annotationRoute) {
    const id = annotationRoute[1]
    if (req.method === 'PATCH') {
      savedAnnotations.set(id, JSON.parse(body).annotations)
      return json(res, 200, { saved: true })
    }
    return json(res, 200, { annotations: savedAnnotations.get(id) ?? [] })
  }
  if (path === '/api/jobs' && req.method === 'POST') {
    const key = req.headers['idempotency-key']
    if (keys.has(key)) return json(res, 202, { job: jobs.get(keys.get(key)) })
    const input = JSON.parse(body)
    submittedBodies.push(input)
    const status = [...jobs.values()].some(item => item.status === 'running') ? 'queued' : 'running'
    const job = { id: randomUUID(), mode: input.mode, status, created_at: Date.now() / 1000,
      started_at: null, finished_at: null, error_code: null, results: [], source_asset_id: input.source_asset_id,
      source_asset: assets.get(input.source_asset_id) ?? null, camera_view: input.camera_view }
    submitted++; keys.set(key, job.id); jobs.set(job.id, job)
    if (uncertain) { uncertain = false; return json(res, 503, { error: { message: '模拟连接异常' } }) }
    return json(res, 202, { job })
  }
  if (path === '/api/jobs') {
    const list = [...jobs.values()].filter(job => url.searchParams.get('active') !== 'true' || ['queued', 'running'].includes(job.status))
    return json(res, 200, { jobs: list })
  }
  if (path.startsWith('/api/job-requests/')) {
    const job = jobs.get(keys.get(path.split('/').pop()))
    return json(res, job ? 200 : 404, job ? { job } : { error: { code: 'not_found' } })
  }
  return json(res, 404, { error: { code: 'not_found' } })
})

await new Promise(resolve => api.listen(0, '127.0.0.1', resolve))
const apiPort = api.address().port
let vite, browser
try {
  vite = await viteServer({
    configFile: false, root: fileURLToPath(new URL('../', import.meta.url)), plugins: [react()],
    server: { host: '127.0.0.1', port: Number(process.env.NB_TEST_PORT || 5173), strictPort: true, proxy: { '/api': `http://127.0.0.1:${apiPort}` } },
  })
  await vite.listen()
  const port = vite.httpServer.address().port
  browser = await chromium.launch({ executablePath: browserPath, headless: true })
  const adminPage = await browser.newPage({ viewport: { width: 390, height: 740 }, hasTouch: true })
  const adminRequests = []
  adminPage.on('request', request => adminRequests.push(new URL(request.url()).pathname))
  await adminPage.goto(`http://127.0.0.1:${port}`)
  await adminPage.getByLabel('账号').fill('admin')
  await adminPage.getByLabel('密码').fill('test-only-password')
  await adminPage.getByRole('button', { name: '登录', exact: true }).click()
  await adminPage.getByRole('heading', { name: '管理后台' }).waitFor()
  await adminPage.getByRole('heading', {name:'运行监控'}).waitFor()
  const interval = adminPage.getByLabel('刷新间隔')
  assert.equal(await interval.inputValue(),'10')
  await adminPage.getByText('32%',{exact:true}).waitFor()
  assert.equal(await adminPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await adminPage.getByRole('button',{name:/在线用户/}).click()
  const people = adminPage.getByRole('dialog',{name:'登录用户'})
  await people.getByText('测试设计师').waitFor()
  await people.getByLabel('搜索登录用户').fill('missing')
  await people.getByText('没有符合条件的账号').waitFor()
  await people.getByRole('button',{name:'关闭'}).click()
  await interval.selectOption('custom')
  await adminPage.getByLabel('自定义秒数').fill('2')
  const apply = adminPage.getByRole('button',{name:'应用',exact:true})
  assert.ok(await apply.isDisabled())
  await adminPage.getByLabel('自定义秒数').fill('4')
  const isOverview = r => r.url().endsWith('/api/admin/monitor')
  await Promise.all([adminPage.waitForResponse(isOverview),apply.click()])
  await adminPage.getByText('当前 4 秒').waitFor()
  const monitorButton = adminPage.getByRole('button',{name:'立即刷新'})
  const startRefresh = Date.now()
  await adminPage.waitForResponse(isOverview, {timeout:8000})
  assert.ok(Date.now()-startRefresh >= 3000)
  monitorUnavailable = true
  await monitorButton.click()
  await adminPage.getByText(/刷新失败。保留/).waitFor()
  await adminPage.getByText('32%',{exact:true}).waitFor()
  monitorUnavailable = false
  await adminPage.getByRole('button', { name: '用户管理', exact: true }).click()
  const afterMonitor = adminRequests.filter(p=>p==='/api/admin/monitor').length
  await adminPage.evaluate(() => {
    Object.defineProperty(navigator, 'clipboard', { value: {
      write: async items => { window.copied = await (await items[0].getType('text/plain')).text() },
      writeText: async text => { window.copied = text },
    } })
  })
  const copyPassword = adminPage.getByRole('button', { name: '复制密码' })
  await copyPassword.waitFor()
  assert.ok(await copyPassword.isDisabled())
  assert.equal(await adminPage.getByText('使用记录', { exact: true }).count(), 0)
  adminPage.once('dialog', dialog => dialog.accept())
  await adminPage.getByRole('button', { name: '重置密码' }).click()
  await copyPassword.click()
  await adminPage.getByText('user001 的密码已复制。').waitFor()
  assert.equal(await adminPage.evaluate(() => window.copied), 'Mock8pwd')
  assert.equal(await adminPage.getByText('Mock8pwd').count(), 0)
  await adminPage.getByLabel('新用户初始额度（元）').fill('12.50')
  await adminPage.getByRole('button', { name: '保存初始额度' }).click()
  await adminPage.getByText(/当前初始额度 ¥12.50/).waitFor()
  const openLimits = adminPage.getByRole('button', { name: '并发设置', exact: true })
  await openLimits.click()
  await adminPage.getByLabel('总体并发数').fill('2')
  await adminPage.getByLabel('个人并发数').fill('3')
  await adminPage.getByRole('button', { name: '保存并发设置' }).click()
  await adminPage.getByText('个人上限不能超过对应的总体上限。').waitFor()
  await adminPage.getByLabel('个人并发数').fill('1')
  await adminPage.getByLabel('总体任务数').fill('20')
  await adminPage.getByLabel('个人任务数').fill('3')
  await adminPage.getByRole('button', { name: '保存并发设置' }).click()
  await adminPage.getByText('并发设置已生效。').waitFor()
  assert.equal(await adminPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await adminPage.getByRole('button', { name: '用户管理', exact: true }).click()
  await openLimits.click()
  assert.equal(await adminPage.getByLabel('总体并发数').inputValue(), '2')
  await adminPage.getByRole('button', { name: '系统日志' }).click()
  await adminPage.getByText(/HTTP 429/).click()
  await adminPage.getByText('mock-failed-id').waitFor()
  await adminPage.getByLabel('用户名或用户 ID').fill('user002')
  await adminPage.getByRole('button', { name: '查询', exact: true }).click()
  await adminPage.getByText('没有符合条件的生图异常。').waitFor()
  await adminPage.getByRole('button', { name: '重置', exact: true }).click()
  await adminPage.getByText(/HTTP 429/).waitFor()
  await adminPage.getByRole('button', { name: '用户充值统计' }).click()
  await adminPage.getByLabel('查询月份').fill('2024-02')
  await adminPage.getByText('充值合计 ¥53.00').waitFor()
  await adminPage.locator('.spend-row').click()
  await adminPage.getByText('2024-02-29 · 当日合计 ¥53.00').waitFor()
  await adminPage.getByText('¥23.00', { exact: true }).waitFor()
  assert.equal(await adminPage.locator('.topup-date').count(), 1)
  await adminPage.getByText('返回用户排行', { exact: false }).click()
  assert.equal(await adminPage.getByLabel('查询月份').inputValue(), '2024-02')
  assert.equal(await adminPage.getByRole('button', { name: '一周' }).count(), 0)
  await adminPage.getByRole('button', { name: '用户用量统计' }).click()
  await adminPage.locator('.spend-row').first().click()
  await adminPage.locator('.spend-day').last().waitFor()
  assert.equal(await adminPage.locator('.spend-day').count(), 7)
  await adminPage.getByRole('button', { name: '一个月' }).click()
  await adminPage.getByLabel('查询月份').fill('2024-02')
  await adminPage.getByRole('button', { name: '2024-02-29 ¥0.80' }).click()
  await adminPage.getByText('¥19.20', { exact: true }).waitFor()
  adminPage.once('dialog', dialog => dialog.dismiss())
  await adminPage.getByRole('button', { name: '全额退款' }).click()
  assert.equal(refunded, false)
  adminPage.once('dialog', dialog => dialog.accept())
  await adminPage.getByRole('button', { name: '全额退款' }).click()
  await adminPage.getByText('已退 ¥0.80').waitFor()
  await adminPage.getByRole('button', { name: '2024-02-29 ¥0.00' }).waitFor()
  assert.equal(await adminPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  assert.equal(await adminPage.locator('.spend-day').count(), 29)
  await adminPage.locator('.spend-day').first().click()
  await adminPage.getByText('当天无扣费记录').waitFor()
  await adminPage.getByText('返回用户排行', { exact: false }).click()
  await adminPage.locator('.spend-row').last().waitFor()
  await adminPage.getByRole('button', { name: '立体布局提示词' }).click()
  await adminPage.getByRole('textbox', { name: '立体布局提示词' }).fill('保留柜体')
  await adminPage.getByRole('button', { name: '保存立体布局提示词' }).click()
  await adminPage.getByText('立体布局提示词已保存。').waitFor()
  assert.equal(layoutTemplate, '保留柜体')
  await adminPage.getByRole('button', { name: '智能分析提示词' }).click()
  const analysisField = adminPage.getByRole('textbox', { name: '智能分析提示词' })
  assert.equal(await analysisField.inputValue(), analysisTemplate)
  const promptPreview = adminPage.getByRole('region',{name:'整体提示词预览'}).locator('pre')
  assert.equal(await promptPreview.textContent(),analysisTemplate+'\n固定 JSON 规则及 bbox 坐标')
  assert.equal(await promptPreview.evaluate(el=>el.isContentEditable),false)
  await analysisField.fill('优先识别柜体。')
  assert.equal(await promptPreview.textContent(),'优先识别柜体。\n固定 JSON 规则及 bbox 坐标')
  await adminPage.getByRole('button', { name: '保存智能分析提示词' }).click()
  await adminPage.getByText('智能分析提示词已保存。').waitFor()
  assert.equal(analysisTemplate, '优先识别柜体。')
  assert.equal(await promptPreview.textContent(),analysisTemplate+'\n固定 JSON 规则及 bbox 坐标')
  await adminPage.getByRole('button', { name: '视角提示词' }).click()
  const cameraPromptField = adminPage.getByRole('textbox', { name: '视角提示词' })
  await cameraPromptField.fill('测试：机位向{direction}旋转{angle}度。')
  await adminPage.getByRole('button', { name: '保存视角提示词' }).click()
  await adminPage.getByText('视角提示词已保存。').waitFor()
  await adminPage.getByRole('button', { name: '用户管理' }).click()
  await adminPage.getByRole('button', { name: '视角提示词' }).click()
  await cameraPromptField.waitFor()
  assert.equal(await cameraPromptField.inputValue(), '测试：机位向{direction}旋转{angle}度。')
  await adminPage.getByRole('button', { name: '用户管理' }).click()
  await adminPage.getByText('user001', { exact: true }).waitFor()
  await adminPage.getByRole('button', { name: '平台共享' }).click()
  await adminPage.getByLabel('独立 API Key').fill(randomUUID())
  await adminPage.getByRole('button', { name: '保存独立密钥' }).click()
  await adminPage.getByRole('button', { name: '独立密钥', exact: true }).click()
  assert.equal(await adminPage.getByLabel('独立 API Key').inputValue(), '')
  adminPage.once('dialog', dialog => dialog.accept())
  await adminPage.getByRole('button', { name: '恢复平台共享' }).click()
  await adminPage.getByRole('button', { name: '平台共享' }).waitFor()
  const navigation = adminPage.getByRole('navigation', { name: '管理设置' })
  await navigation.getByRole('button', { name: '服务配置' }).click()
  await adminPage.getByLabel('平台共享 API Key', { exact: true }).waitFor()
  assert.equal(await adminPage.getByLabel('平台共享 API Key', { exact: true }).inputValue(), '')
  await adminPage.getByRole('button', { name: '检查已保存连接' }).click()
  await adminPage.getByText(/已保存的服务连接成功/).waitFor()
  await navigation.getByRole('button', { name: '计费设置' }).click()
  await adminPage.getByLabel('每次成功生图费用（元）').waitFor()
  assert.equal(Number(await adminPage.getByLabel('每次成功生图费用（元）').inputValue()), .4)
  await adminPage.getByLabel('低额度提醒金额（元）').fill('10')
  await adminPage.getByRole('button', { name: '保存提醒金额' }).click()
  await adminPage.getByText('已保存，所有用户下次刷新余额时生效。').waitFor()
  assert.equal(threshold, '10.00')
  await navigation.getByRole('button', { name: '生成风格库' }).click()
  await adminPage.getByRole('button', { name: '编辑 测试风格' }).click()
  await adminPage.getByLabel('风格提示词').fill('更新后的生成提示词')
  await adminPage.getByRole('button', { name: '保存风格' }).click()
  await adminPage.getByText('风格已保存。').waitFor()
  assert.equal(styleCatalogs.prompt[0].prompt, '更新后的生成提示词')
  await navigation.getByRole('button', { name: '转换风格库' }).click()
  await adminPage.getByRole('button', { name: '新增风格' }).click()
  await adminPage.getByLabel('风格名称').fill('新增转换风格')
  await adminPage.getByLabel('风格提示词').fill('保留原图构图')
  await adminPage.getByLabel('上传缩略图').setInputFiles({ name: 'preview.png', mimeType: 'image/png', buffer: png })
  await adminPage.getByRole('button', { name: '保存风格' }).click()
  await adminPage.getByText('风格已新增。').waitFor()
  assert.equal(styleCatalogs.preset[1].has_preview, true)
  assert.equal(await navigation.getByRole('button', { name: '个人偏好' }).count(), 0)
  await navigation.getByRole('button', { name: '修改密码' }).click()
  await adminPage.getByLabel('当前密码').waitFor()
  await navigation.getByRole('button', { name: '桌面数据导入' }).click()
  await adminPage.getByRole('button', { name: '检查并预览' }).click()
  await adminPage.getByText('可导入图片 1 条，日志 2 条。').waitFor()
  assert.equal(adminRequests.filter(p=>p==='/api/admin/monitor').length, afterMonitor)
  assert.equal(await adminPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await adminPage.reload()
  await adminPage.getByRole('heading', { name: '管理后台' }).waitFor()
  await adminPage.getByText('当前 4 秒').waitFor()
  await interval.selectOption('0')
  await adminPage.setViewportSize({width:1440,height:900})
  await adminPage.getByText('32%',{exact:true}).waitFor()
  await adminPage.getByLabel('趋势时间').selectOption('60')
  assert.equal(await adminPage.locator('.mon-plot path').count(),5)
  assert.equal(await adminPage.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
  await adminPage.setViewportSize({width:390,height:740})
  assert.equal(await adminPage.locator('.canvas-stage, .generate').count(), 0)
  assert.equal(adminRequests.includes('/api/jobs'), false)
  await adminPage.getByRole('button', {name:'图文帮助'}).click()
  const manualField = adminPage.getByLabel('图文帮助链接')
  assert.equal(await manualField.inputValue(), manualUrl)
  await manualField.fill('https://example.org/new-help')
  await adminPage.getByRole('button', {name:'保存链接'}).click()
  await adminPage.getByText('图文帮助链接已保存。').waitFor()
  await adminPage.close()

  const page = await browser.newPage({ viewport: { width: 1280, height: 800 } })
  await page.goto(`http://127.0.0.1:${port}`)
  await page.getByLabel('账号').fill('user001')
  await page.getByLabel('密码').fill('test-only-password')
  await page.getByRole('button', { name: '登录', exact: true }).click()
  const guide = page.locator('.workspace-guide')
  const guideButton = name => guide.getByRole('button', { name })
  const help = page.getByRole('button', { name: '帮助中心', exact: true })
  await guide.getByText('欢迎使用 AI效果图创作工作台').waitFor()
  await guideButton('开始体验').click()
  for (const title of ['认识左侧工具栏', '从一张毛坯图开始', '描述你想要的效果', '在最近任务里接着创作', '设置自己的登录密码']) {
    await guide.getByRole('heading', { name: title }).waitFor()
    const [card, ring] = await Promise.all([guide.locator('.guide-card').boundingBox(), guide.locator('.guide-spot').boundingBox()])
    assert.ok(await guide.locator('.guide-spot').evaluate(el => {
      const halo = getComputedStyle(el, '::after')
      return getComputedStyle(el).animationName === 'none' && halo.boxShadow !== 'none' &&
        (matchMedia('(prefers-reduced-motion: reduce)').matches || halo.animationName === 'guide-glow')
    }), title)
    assert.ok(card.x + card.width <= ring.x || ring.x + ring.width <= card.x ||
      card.y + card.height <= ring.y || ring.y + ring.height <= card.y, title)
    if (title !== '设置自己的登录密码') await guideButton('下一步').click()
  }
  assert.equal(await page.locator('.account-menu').evaluate(el => el.open), true)
  await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/auth/guide')), guideButton('完成引导').click()])
  assert.equal(user.guide_status, 'completed')
  assert.equal(await page.locator('.account-menu').evaluate(el => el.open), false)
  assert.equal(submitted, 0)
  await page.getByRole('heading', { name: 'AI效果图创作工作台' }).waitFor()
  await page.getByRole('button', { name: '关闭额度提醒' }).waitFor()
  const rail = page.getByRole('complementary', { name: '最近任务' })
  const canvas = page.locator('.canvas-stage')
  const tools = page.getByRole('complementary', { name: '画布工具' })
  const brushTool = tools.getByRole('button', { name: '画笔', exact: true })
  const toolHint = page.locator('.tool-hint')
  assert.equal(await tools.locator('button[title]').count(), 0)
  for (const width of [1440, 1366, 820]) {
    await page.setViewportSize({ width, height: width === 1440 ? 900 : 768 })
    await brushTool.hover()
    await toolHint.waitFor({ timeout: 500 })
    assert.equal(await toolHint.textContent(), '画笔')
    const stripBounds = await tools.boundingBox()
    assert.ok((await toolHint.boundingBox()).x > stripBounds.x + stripBounds.width)
    assert.equal(await tools.getByRole('button', { name: '橡皮擦' }).count(), 0)
    await tools.getByRole('button', { name: '智能分析' }).hover()
    await page.locator('.tool-hint', { hasText: '智能分析' }).waitFor({ timeout: 500 })
    await page.mouse.move(400, 200)
    await toolHint.waitFor({ state: 'hidden', timeout: 500 })
    const [stageBox, promptBox, generateBox, railBox] = await Promise.all(
      [canvas, page.locator('.console'), page.locator('.generate'), rail].map(item => item.boundingBox()))
    assert.ok(stageBox.height > 0 && stageBox.y + stageBox.height <= promptBox.y, 'prompt must leave the canvas visible')
    assert.ok(promptBox.x + promptBox.width <= railBox.x, 'prompt must stay out of the task panel')
    assert.ok(generateBox.y + generateBox.height <= promptBox.y + promptBox.height, 'generate button must stay inside the prompt area')
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true)
    if (width >= 1366) {
      const optionLineCount = await page.locator('.console-options').evaluate(options =>
        new Set([...options.children].map(control => control.getBoundingClientRect().top)).size)
      assert.equal(optionLineCount, 1, 'desktop prompt options must stay on one line')
    }
  }
  const expandedWidth = (await canvas.boundingBox()).width
  await rail.getByRole('button', { name: '折叠任务栏' }).click()
  assert.ok((await canvas.boundingBox()).width > expandedWidth)
  await help.click()
  assert.equal(await help.innerText(), '帮助中心')
  const manual = page.getByRole('link', { name: /图文帮助/ })
  await manual.waitFor()
  assert.equal(await manual.getAttribute('href'), 'https://example.org/new-help')
  assert.equal(await manual.getAttribute('target'), '_blank')
  await page.getByRole('button', { name: /工作台基础介绍/ }).click()
  await guideButton('开始体验').click()
  for (let i = 0; i < 3; i++) await guideButton('下一步').click()
  assert.equal(await page.locator('.rail-toggle').getAttribute('aria-expanded'), 'true')
  await page.keyboard.press('Escape')
  await guide.waitFor({ state: 'detached' })
  assert.equal(await page.locator('.rail-toggle').getAttribute('aria-expanded'), 'false')
  await rail.getByRole('button', { name: '展开任务栏' }).click()
  await page.setViewportSize({ width: 1280, height: 800 })
  await page.getByRole('button', { name: '关闭额度提醒' }).waitFor({ state: 'hidden', timeout: 15000 })
  await tools.getByRole('button', { name: '关闭中文提示' }).click()
  await brushTool.hover()
  assert.equal(await toolHint.count(), 0)
  await page.reload()
  await page.getByRole('heading', { name: 'AI效果图创作工作台' }).waitFor()
  await tools.getByRole('button', { name: '开启中文提示' }).click()
  await brushTool.hover()
  await toolHint.waitFor({ timeout: 500 })
  await page.getByRole('button', { name: '关闭额度提醒' }).click()
  await page.getByRole('button', { name: '剩余额度：¥2.56' }).waitFor()
  assert.match(await page.locator('.quota-pill').getAttribute('title'), /冻结 ¥0.40/)
  assert.equal(await page.getByRole('button', { name: '设置', exact: true }).count(), 0)
  await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/quota?refresh=true')),
    page.getByRole('button', { name: '剩余额度：¥2.56' }).click()])
  assert.equal(await page.getByRole('dialog', { name: '设置' }).count(), 0)
  assert.equal(await page.getByLabel('低额度提醒金额（元）').count(), 0)
  assert.equal(await page.getByRole('button', { name: '关闭额度提醒' }).count(), 0)
  const preparation = await page.evaluate(async () => {
    const { preparePhoto } = await import('/src/photoUpload.ts')
    const makeFile = async (width, height) => {
      const canvas = document.createElement('canvas')
      canvas.width = width; canvas.height = height
      return new File([await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg'))],
        'photo.jpg', { type: 'image/jpeg' })
    }
    const small = await makeFile(900, 600)
    const portrait = await preparePhoto(await makeFile(1800, 2400), 1200)
    const bitmap = await createImageBitmap(portrait)
    const dimensions = [bitmap.width, bitmap.height]
    bitmap.close()
    const toBlob = HTMLCanvasElement.prototype.toBlob
    let fallback
    try {
      HTMLCanvasElement.prototype.toBlob = function (callback, type, quality) {
        toBlob.call(this, callback, type === 'image/webp' ? 'image/png' : type, quality)
      }
      fallback = (await preparePhoto(await makeFile(2400, 1800), 1200)).type
    } finally { HTMLCanvasElement.prototype.toBlob = toBlob }
    return { smallKept: await preparePhoto(small, 1200) === small, dimensions, format: portrait.type, fallback }
  })
  assert.deepEqual(preparation, { smallKept: true, dimensions: [900, 1200], format: 'image/webp', fallback: 'image/jpeg' })
  const highRes = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = 4096; canvas.height = 4096
    const context = canvas.getContext('2d')
    context.fillStyle = '#abcdef'; context.fillRect(0, 0, 4096, 4096)
    return canvas.toDataURL('image/png').split(',')[1]
  }), 'base64')
  const imageWithoutFallback = /\/api\/assets\/[^/]+\/content$/
  await page.route(imageWithoutFallback, route => route.fulfill({ status: 503, body: 'Image delivery unavailable' }))
  await page.locator('input[type=file]').first().setInputFiles({ name: 'source.png', mimeType: 'image/png', buffer: highRes })
  await page.getByAltText('当前画布图片').waitFor()
  await page.waitForFunction(() => document.querySelector('.canvas-image')?.naturalWidth === 1200)
  assert.equal([...assets.values()].at(-1).media_type, 'image/webp')
  assert.ok([...assets.values()].at(-1).size_bytes < highRes.length)
  assert.match(await page.getByRole('link', { name: '导出' }).getAttribute('download'), /\.webp$/)
  assert.match(await page.getByAltText('当前画布图片').getAttribute('src'), /[?&]local=true$/)
  await page.unroute(imageWithoutFallback)
  const [download] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: '导出' }).click()
  ])
  assert.match(download.suggestedFilename(), /\.webp$/)
  assert.match(download.url(), /\/content\?download=true$/)
  assert.equal(await download.failure(), null)
  await page.getByRole('button', { name: '选择生成风格' }).click()
  await page.getByRole('dialog', { name: '选择生成风格' }).getByRole('button', { name: /测试风格/ }).click()
  await page.getByRole('button', { name: '测试风格 ×' }).click()
  assert.equal(submitted, 0)
  const styleSource = [...assets.values()].at(-1)
  await page.getByLabel('操作模式').selectOption('text_to_image')
  await page.getByRole('button', { name: '调整风格', exact: true }).click()
  await page.getByRole('dialog', { name: '调整风格' }).getByRole('button', { name: /测试风格/ }).click()
  await page.getByText('图片编辑 · 生成中').waitFor()
  assert.ok(await page.getByRole('button',{name:'正在渲染',exact:true}).isDisabled())
  assert.equal(submitted, 1)
  assert.equal(submittedBodies[0].source_asset_id, styleSource.id)
  assert.equal(submittedBodies[0].style_name, '测试风格')
  assert.equal(submittedBodies[0].style_prompt, '测试风格提示')
  const styleJob = [...jobs.values()][0]
  styleJob.status = 'succeeded'
  await page.getByRole('button', { name: '开始渲染', exact: true }).waitFor()
  const stage = page.locator('.canvas-stage')
  const before = await page.locator('.canvas-image').getAttribute('style')
  const box = await stage.boundingBox()
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.mouse.wheel(0, -120)
  await page.waitForFunction(old => document.querySelector('.canvas-image')?.getAttribute('style') !== old, before)
  const zoomed = await page.locator('.canvas-image').getAttribute('style')
    await page.mouse.down()
    await page.mouse.move(box.x + box.width / 2 + 45, box.y + box.height / 2 + 20, { steps: 5 })
    await page.mouse.up()
    const dragged = await page.locator('.canvas-image').getAttribute('style')
    assert.notEqual(dragged, zoomed, 'left mouse drag should pan the canvas')
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2)
  await page.keyboard.down('Space')
  await page.mouse.down()
  await page.mouse.move(box.x + box.width / 2 + 80, box.y + box.height / 2 + 35, { steps: 5 })
  await page.mouse.up()
  await page.keyboard.up('Space')
  assert.notEqual(await page.locator('.canvas-image').getAttribute('style'), zoomed)
  await stage.dblclick({ position: { x: 30, y: 30 } })
  await page.getByRole('button', { name: /适应/ }).waitFor()
  const fitted = await page.locator('.canvas-image').getAttribute('style')
  await page.setViewportSize({ width: 1100, height: 700 })
  await page.waitForFunction(old => document.querySelector('.canvas-image')?.getAttribute('style') !== old, fitted)
  await page.getByRole('button', { name: '画笔' }).click()
  const largeRect = await page.locator('.canvas-image').boundingBox()
  await page.mouse.move(largeRect.x + largeRect.width * .4, largeRect.y + largeRect.height * .4)
  await page.mouse.down()
  await page.mouse.move(largeRect.x + largeRect.width * .45, largeRect.y + largeRect.height * .4, { steps: 4 })
  await page.mouse.up()
  assert.equal(await page.locator('.mask-layer').evaluate(c => c.width), 1200)
  await page.getByRole('button', { name: '撤销', exact: true }).click()
  await page.getByLabel('操作模式').selectOption('inpaint')
  const maskPng = Buffer.from(await page.evaluate(() => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 1200
    return canvas.toDataURL('image/png').split(',')[1]
  }), 'base64')
  await page.locator('input[type=file]').nth(1).setInputFiles({ name: 'mask.png', mimeType: 'image/png', buffer: maskPng })
  await page.getByText('蒙版已上传', { exact: false }).waitFor()
  await page.locator('textarea').fill('模拟局部修改')
  await page.getByRole('button', { name: '开始渲染', exact: true }).click()
  await page.getByText('局部修图 · 生成中').waitFor()
  assert.equal(await page.getByLabel('提示词',{exact:true}).inputValue(),'')
  assert.equal(submittedBodies.at(-1).prompt,'模拟局部修改')
  assert.ok(await page.getByRole('button',{name:'正在渲染',exact:true}).isDisabled())
  assert.equal(await page.locator('.console.generating').evaluate(el=>getComputedStyle(el,'::before').animationName),'light-ring')
  await page.getByLabel('提示词',{exact:true}).press('Control+Enter')
  assert.equal(submitted, 2)
  assert.equal(submittedBodies.at(-1).style_prompt, undefined)
  await page.reload()
  await page.getByText('局部修图 · 生成中').waitFor()
  const job = [...jobs.values()].at(-1)
  const result = { id: randomUUID(), kind: 'result', width: 800, height: 600, size_bytes: png.length, created_at: 2 }
  result.unread = true
  assets.set(result.id, result); job.status = 'succeeded'; job.results = [result]
  const uploadThumb = rail.locator('.thumb').filter({ has: page.locator(`img[src*="${job.source_asset_id}"]`) })
  await uploadThumb.waitFor({ timeout: 10000 })
  assert.equal(await rail.getByRole('button', { name: '查看原图' }).count(), 0)
  await uploadThumb.click()
  await page.waitForFunction(id => document.querySelector('.canvas-image')?.src.includes(id), job.source_asset_id)
  await rail.locator('.thumb.unread').waitFor()
  await rail.getByAltText('生成结果').click()
  await rail.locator('.thumb.unread').waitFor({state:'detached'})
  const imagePoint = async (x, y) => {
    const r = await page.locator('.canvas-image').boundingBox()
    return [r.x + r.width * x, r.y + r.height * y]
  }
  const jitterClick = async (x, y) => {
    await page.mouse.move(x, y)
    await page.mouse.down()
    await page.mouse.move(x + 3, y + 2, { steps: 3 })
    await page.mouse.up()
  }
  const stroke = async (x1, y1, x2, y2) => {
    const a = await imagePoint(x1, y1), b = await imagePoint(x2, y2)
    await page.mouse.move(...a); await page.mouse.down()
    await page.mouse.move(...b, { steps: 8 }); await page.mouse.up()
  }
  const alphaAt = async (x, y) => page.locator('.mask-layer').evaluate((c, [px, py]) =>
    c.getContext('2d').getImageData(Math.floor(c.width * px), Math.floor(c.height * py), 1, 1).data[3], [x, y])
  await page.getByRole('button', { name: '画笔' }).click()
  const preZoom = await page.locator('.canvas-image').getAttribute('style')
  const zoomPoint = await imagePoint(.35, .35)
  const ring = page.locator('.brush-cursor')
  const sizeSlider = page.getByRole('slider', { name: /画笔大小/ })
  const checkRing = async point => {
    await ring.waitFor({ state: 'visible', timeout: 3000 })
    const box = await ring.boundingBox()
    const photo = await page.locator('.canvas-image').boundingBox()
    const expected = Number(await sizeSlider.inputValue()) * photo.width / result.width
    assert.ok(Math.abs(box.width - expected) < .1 && Math.abs(box.height - expected) < .1)
    assert.ok(Math.abs(box.x + box.width/2 - point[0]) < 1 && Math.abs(box.y + box.height/2 - point[1]) < 1)
    assert.equal(await ring.evaluate(el => getComputedStyle(el.parentElement).cursor), 'none')
  }
  await page.mouse.move(...zoomPoint)
  await checkRing(zoomPoint)
  await sizeSlider.press('PageUp')
  await checkRing(zoomPoint)
  await page.mouse.wheel(0, -120)
  await page.waitForFunction(old => document.querySelector('.canvas-image')?.getAttribute('style') !== old, preZoom)
  await checkRing(zoomPoint)
  await stroke(.25, .35, .4, .35)
  assert.ok(await alphaAt(.32, .35))
  await page.getByRole('button', { name: /适应/ }).click()
  await page.keyboard.press('Control+z')
  assert.equal(await alphaAt(.32, .35), 0)
  await page.keyboard.press('Control+Shift+z')
  assert.ok(await alphaAt(.32, .35))
  const maskTools = page.getByRole('group', {name:'蒙版工具'})
  const paintedSize = await sizeSlider.inputValue()
  await maskTools.getByRole('button', { name: '橡皮擦' }).click()
  assert.equal(await sizeSlider.inputValue(), paintedSize)
  await ring.waitFor({ state: 'hidden' })
  const erasePoint = await imagePoint(.32, .35)
  await page.mouse.move(...erasePoint)
  await checkRing(erasePoint)
  await sizeSlider.press('PageDown')
  await checkRing(erasePoint)
  const erasedSize = await sizeSlider.inputValue()
  await maskTools.getByRole('button', { name: '画笔' }).click()
  assert.equal(await sizeSlider.inputValue(), erasedSize)
  await maskTools.getByRole('button', { name: '橡皮擦' }).click()
  await stroke(.31, .35, .34, .35)
  assert.equal(await alphaAt(.32, .35), 0)
  await page.getByRole('button', { name: '撤销', exact: true }).click()
  assert.ok(await alphaAt(.32, .35))
  await page.locator('textarea[aria-label="提示词"]').fill('模拟修图')
  await page.getByRole('button', { name: '开始渲染', exact: true }).click()
  await new Promise(resolve => setTimeout(resolve, 300))
  ;[...jobs.values()].at(-1).status = 'succeeded'
  await page.waitForFunction(() => !document.querySelector('.generate')?.disabled)
  assert.equal(submittedBodies.at(-1).mode, 'inpaint')
  assert.equal(assets.get(submittedBodies.at(-1).mask_asset_id).kind, 'mask')
  await page.getByRole('button', { name: '空间标注' }).click()
  await stroke(.55, .32, .70, .48)
  await page.getByLabel('标注名称').fill('沙发')
  const cropDialog = page.getByRole('dialog', {name:'裁剪参考图'})
  const confirmCrop = cropDialog.getByRole('button', {name:'确认上传'})
  const annotationFile = page.locator('.annotation-editor input[type=file]')
  const sampleRef = {name:'sample.png',mimeType:'image/png',buffer:highRes}
  const beforeCrop = assets.size
  await annotationFile.setInputFiles(sampleRef)
  await cropDialog.getByText('取消').click()
  await cropDialog.waitFor({state:'hidden'})
  assert.equal(assets.size, beforeCrop)
  await annotationFile.setInputFiles(sampleRef)
  const cropBounds = await cropDialog.locator('canvas').boundingBox()
  const handle = await cropDialog.locator('[data-corner=se]').boundingBox()
  await page.mouse.move(handle.x + handle.width/2, handle.y + handle.height/2)
  await page.mouse.down()
  await page.mouse.move(cropBounds.x + cropBounds.width, cropBounds.y + cropBounds.height / 2, {steps:6})
  await page.mouse.up()
  assert.equal(assets.size, beforeCrop)
  await confirmCrop.click()
  await page.getByAltText('此标注参考图').waitFor()
  const cropped = [...assets.values()].at(-1)
  assert.equal(cropped.media_type,'image/webp')
  assert.equal(cropped.width,800)
  assert.ok(Math.abs(cropped.height-400)<4)
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await page.getByRole('button', { name: '选择与平移' }).click()
  const sofa = page.locator('.annotation-layer g rect').first()
  const originalSofa = await sofa.boundingBox()
  await jitterClick(...await imagePoint(.625, .40))
  assert.equal(await page.getByLabel('标注名称').inputValue(), '沙发')
  assert.deepEqual(await sofa.boundingBox(), originalSofa)
  await page.getByAltText('此标注参考图').waitFor()
  const beforePan = await imagePoint(.5, .5)
  await stroke(.35, .45, .40, .45)
  await page.locator('.annotation-editor').waitFor({state:'hidden'})
  assert.ok((await imagePoint(.5, .5))[0] > beforePan[0] + 5)
  await stroke(.40, .45, .35, .45)
  await page.getByRole('button', { name: '空间标注' }).click()
  await stroke(.625, .40, .60, .44)
  await page.waitForFunction(() => {
    const layer = document.querySelector('.annotation-layer')
    const rect = layer?.querySelector('g rect')
    return rect && Math.abs(Number(rect.getAttribute('x')) / layer.viewBox.baseVal.width - .525) < .012
  })
  const corner = await page.locator('.annotation-layer g circle').nth(2).boundingBox()
  const beforeResize = await sofa.boundingBox()
  await jitterClick(corner.x + corner.width / 2, corner.y + corner.height / 2)
  assert.deepEqual(await sofa.boundingBox(), beforeResize)
  const resizeTarget = await imagePoint(.70, .50)
  await page.mouse.move(corner.x + corner.width / 2, corner.y + corner.height / 2)
  await page.mouse.down()
  await page.mouse.move(...resizeTarget, { steps: 8 })
  await page.mouse.up()
  const shapes = page.getByRole('group', { name: '标注形状' })
  assert.equal(await shapes.getByRole('button').count(), 3)
  await shapes.getByRole('button', { name: '椭圆' }).click()
  await stroke(.35, .38, .48, .51)
  await page.locator('.annotation-layer ellipse').waitFor()
  await page.getByLabel('标注名称').fill('灯')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  {
    const before = [submitted, assets.size, await page.locator('.annotation-layer').innerHTML()]
    await help.click()
    await page.getByRole('button', { name: /^空间标注.*开始练习/ }).click()
    const lesson = page.locator('.lesson-room')
    const press = name => lesson.getByRole('button', { name, exact: true }).click({ timeout: 5000 })
    await press('开始练习')
    assert.equal(await lesson.locator('.toolstrip button').count(), 8)
    assert.equal(await lesson.locator('.toolstrip button:enabled').count(), 1)
    await lesson.getByText('← 点击空间标注').waitFor()
    assert.ok(await lesson.locator('.lesson-arrow').evaluate(el => {
      const style = getComputedStyle(el)
      return parseFloat(style.fontSize) >= 16 && (style.animationName === 'lesson-nudge' || matchMedia('(prefers-reduced-motion: reduce)').matches)
    }))
    await press('空间标注')
    await lesson.getByText('↑ 点击矩形').waitFor()
    await press('矩形')
    const photo = await lesson.locator('.canvas-image').boundingBox()
    const point = (x,y) => [photo.x + x * photo.width, photo.y + y * photo.height]
    const draw = async (x,y) => {
      await page.mouse.move(...point(.255,.16))
      await page.mouse.down()
      await page.mouse.move(...point(x,y), { steps: 10 })
      await page.mouse.up()
    }
    await draw(.35,.35)
    await lesson.getByRole('alert').waitFor({ timeout: 3000 })
    await draw(.66,.82)
    await press('填入示例')
    assert.equal(await lesson.getByLabel('物品名称').inputValue(), '卧室背景墙')
    await Promise.all([page.waitForResponse(r => r.url().endsWith('/api/auth/guide/annotations') &&
      r.request().postDataJSON().checkpoint === 2), press('保存标注')])
    await press('退出练习')
    await help.click()
    await page.getByRole('button', { name: /空间标注.*继续练习/ }).click()
    await press('用示例背景墙继续练习衣柜')
    await lesson.getByText('↑ 点击多边形').waitFor()
    await press('多边形')
    await page.mouse.click(...point(.665,.16))
    await page.keyboard.press('Backspace')
    await lesson.getByText('下一个顶点 · 1 / 7').waitFor({ timeout: 3000 })
    for (const p of [[.675,.16],[.71,.08],[.754,.014],[.897,.014],[.903,.995],[.74,.995],[.665,.82]]) {
      await page.mouse.click(...point(...p))
    }
    const beacon = await lesson.locator('.lesson-beacon').boundingBox()
    assert.ok(Math.abs(beacon.x + beacon.width/2 - point(.675,.16)[0]) < 2)
    await page.mouse.click(...point(.675,.16))
    await press('填入示例')
    assert.equal(await lesson.getByLabel('物品要求').inputValue(), '靠墙定制通顶衣柜，厚度60厘米')
    await press('保存标注')
    await press('查看示例效果')
    await lesson.locator('.lesson-result').evaluate(img => img.decode())
    await press('查看我的标注')
    assert.equal(user.annotation_lesson, 2)
    const render = lesson.getByRole('button', { name: '开始渲染', exact: true })
    assert.equal(await lesson.locator('.console').getByRole('button', { name: '填入示例' }).count(), 1)
    assert.ok(await render.isDisabled())
    await lesson.getByLabel('主提示词').fill('自己的设计')
    await lesson.getByLabel('主提示词').fill('')
    assert.ok(await lesson.getByRole('button', { name: '选择生成风格' }).isDisabled())
    await press('填入示例')
    assert.equal(await lesson.getByLabel('主提示词').inputValue(), '这是卧室的毛坯图，包含瓷砖地板，窗帘，吊顶，床，床头柜，房门，吊顶')
    await press('选择生成风格')
    await lesson.locator('.style-card').first().waitFor()
    await page.keyboard.press('Escape')
    await press('选择生成风格')
    await lesson.getByRole('button', { name: /现代简约/ }).click()
    assert.equal(user.annotation_lesson, 2)
    await press('开始渲染')
    const done = page.getByRole('dialog', { name: '空间标注教学结束' })
    await done.waitFor({ timeout: 5000 })
    const finishedImage = done.getByAltText('现代简约卧室效果图示例')
    await finishedImage.waitFor()
    assert.deepEqual(await finishedImage.evaluate(async img => {
      await img.decode()
      return [img.naturalWidth, img.naturalHeight, getComputedStyle(img).objectFit]
    }), [1520, 853, 'contain'])
    assert.equal(user.annotation_lesson, 3)
    await done.getByRole('button', { name: '再次学习' }).click()
    await press('开始练习')
    await press('空间标注')
    await press('矩形')
    await press('帮我画好这一步')
    await press('填入示例')
    await press('保存标注')
    await press('多边形')
    await press('帮我画好这一步')
    await press('填入示例')
    await press('保存标注')
    assert.equal(await lesson.getByLabel('主提示词').inputValue(), '')
    assert.ok(await render.isDisabled())
    await press('填入示例')
    await press('选择生成风格')
    await lesson.getByRole('button', { name: /现代简约/ }).click()
    await press('开始渲染')
    await done.getByRole('button', { name: '继续学习其他教学' }).click()
    await page.getByRole('button', { name: /空间标注.*已完成/ }).waitFor({ timeout: 5000 })
    await page.getByRole('button', { name: /局部修改.*开始练习/ }).click()
    await press('画笔')
    const light = lesson.getByAltText('局部修改练习原图')
    await light.evaluate(img => img.decode())
    await lesson.getByAltText('顶部射灯的红色涂抹示例').evaluate(img => img.decode())
    await lesson.getByRole('slider').press('ArrowRight')
    const photoBox = await light.boundingBox()
    const spot = (x,y) => [photoBox.x + x / 1526 * photoBox.width, photoBox.y + y / 860 * photoBox.height]
    await page.mouse.click(...spot(430,350))
    await lesson.getByRole('alert').waitFor({timeout: 3000})
    assert.ok(await lesson.getByRole('button', { name: '橡皮擦' }).isDisabled())
    await press('清除蒙版')
    await page.mouse.move(...spot(738,31))
    await page.mouse.down()
    await page.mouse.move(...spot(738,72), {steps: 6})
    await page.mouse.up()
    await press('橡皮擦')
    await press('下一步')
    assert.ok(await render.isDisabled())
    await lesson.getByLabel('主提示词').click()
    assert.equal(await lesson.getByLabel('主提示词').inputValue(), '清除蒙版处射灯，改成吸顶灯')
    assert.ok(await lesson.getByRole('button', { name: '选择生成风格' }).isDisabled())
    await lesson.getByText('不要选择生成风格', {exact: true}).waitFor()
    await page.route('**/api/auth/guide/inpaint', route => route.fulfill({
      status: 405, json: { error: { code: 'http_error' } }
    }), { times: 1 })
    await press('开始渲染')
    const lightDone = page.getByRole('dialog', { name: '局部修改教学结束' })
    await lightDone.getByRole('img').evaluate(img => img.decode())
    await lightDone.getByRole('button', { name: '重试保存' }).click({ timeout: 5000 })
    await lightDone.getByText(/学习进度已保存/).waitFor({ timeout: 5000 })
    assert.equal(user.inpaint_lesson_done, true)
    assert.equal(user.annotation_lesson, 3)
    await lightDone.getByRole('button', { name: '继续学习其他教学' }).click()
    await page.getByRole('button', { name: /局部修改.*已完成/ }).waitFor({ timeout: 5000 })
    await page.getByRole('button', { name: /立方体摆放与空间标注.*开始练习/ }).click()
    const suite = lesson.locator('.canvas-image')
    await suite.evaluate(img => img.decode())
    await press('立方体摆放')
    const photoArea = await lesson.locator('.room-photo').boundingBox({timeout:4000})
    const pull = async (a,b) => {
      await page.mouse.move(...a)
      await page.mouse.down()
      await page.mouse.move(...b,{steps:8})
      await page.mouse.up()
    }
    const confirmRoom = lesson.getByRole('button',{name:'确认透视校准'})
    for (let i=0; i<6; i++) {
      assert.ok(await confirmRoom.isDisabled())
      const handle = await lesson.locator('[data-corner="'+i+'"]').boundingBox()
      const target = await lesson.locator('.room-photo .box-goal').boundingBox()
      assert.ok(target.x > photoArea.x)
      await pull([handle.x+handle.width/2, handle.y+handle.height/2], [target.x+target.width/2,target.y+target.height/2])
    }
    await press('确认透视校准')
    const suiteRect = await suite.boundingBox()
    const pt = (x,y) => [suiteRect.x+x*suiteRect.width,suiteRect.y+y*suiteRect.height]
    await page.mouse.click(...pt(.44,.86))
    await lesson.getByRole('slider',{name:'宽度'}).waitFor({timeout:3500})
    assert.ok(await lesson.getByRole('button',{name:'确认尺寸'}).isDisabled())
    for (const [label,value] of [['宽度',11],['高度',100],['进深',80]]) {
      const slider = lesson.getByRole('slider',{name:label})
      const current = lesson.locator('.suite-current')
      assert.equal(await current.locator('input').getAttribute('aria-label'),label)
      const track = await current.locator('.suite-track').boundingBox()
      const marker = await current.locator('i').boundingBox()
      const tip = await lesson.locator('.suite-direction').boundingBox()
      const y = track.y+track.height/2
      assert.ok(tip.x+tip.width < track.x && Math.abs(tip.y+tip.height/2-y)<3)
      const x = track.x+track.width*(Number(await slider.inputValue())-1)/99
      await pull([x,y],[marker.x+marker.width/2,y])
      assert.equal(Number(await slider.inputValue()),value)
    }
    assert.equal(await lesson.locator('.suite-done').count(),4)
    await press('确认尺寸')
    await pull(pt(.44,.52),pt(.673,.51))
    const promptExample = async (label, text, saveButton) => {
      await press('填入示例')
      assert.equal(await lesson.getByLabel(label).inputValue(),text)
      await press(saveButton)
    }
    await press('左侧面')
    await promptExample('面提示词','衣柜的背面','保存此面')
    await press('正面')
    await promptExample('面提示词','铝合金玻璃门，内部是带灯带层板','保存此面')
    await press('空间标注')
    await press('矩形')
    await pull(pt(.20,.202),pt(.597,.789))
    await promptExample('物品要求','卧室背景墙','保存标注')
    await press('多边形')
    for(const p of [[.837,.304],[.924,.232],[.926,.926],[.841,.843],[.837,.304]]) await page.mouse.click(...pt(...p))
    await promptExample('物品要求','铝合金磨砂玻璃门','保存标注')
    await press('矩形')
    await pull(pt(.76,.196),pt(.789,.797))
    await promptExample('物品要求','转角衣柜延伸','保存标注')
    assert.equal(await lesson.locator('[data-face]').count(),2)
    await press('填入示例')
    await press('选择生成风格')
    await lesson.getByRole('button',{name:/现代简约/}).click()
    await press('开始渲染')
    const boxDone = page.getByRole('dialog',{name:'立方体摆放与空间标注教学结束'})
    await boxDone.getByAltText('卧室转角衣柜成品效果图').evaluate(img=>img.decode())
    await boxDone.getByText(/学习进度已保存/).waitFor({timeout:4000})
    assert.equal(user.box_lesson_done,true)
    await boxDone.getByRole('button',{name:'继续学习其他教学'}).click()
    await page.getByRole('button', { name: '关闭帮助中心' }).click()
    await lesson.waitFor({ state: 'detached', timeout: 5000 })
    assert.deepEqual([submitted, assets.size, await page.locator('.annotation-layer').innerHTML()], before)
  }
  await shapes.getByRole('button', { name: '多边形' }).click()
  const draft = page.locator('.polygon-draft')
  const start = await imagePoint(.25, .55)
  await page.mouse.click(...start)
  await draft.locator('circle').waitFor()
  await page.mouse.move(...await imagePoint(.40, .60))
  await draft.locator('line').waitFor()
  assert.ok(await draft.locator('line').evaluate(l => Number(l.getAttribute('x2')) > Number(l.getAttribute('x1'))))
  await page.mouse.click(...await imagePoint(.4, .55))
  await page.keyboard.press('Backspace')
  assert.equal(await draft.locator('circle').count(), 1)
  await page.mouse.click(...await imagePoint(.4, .55))
  await page.keyboard.press('Control+z')
  assert.equal(await draft.locator('circle').count(), 1)
  await page.mouse.click(...await imagePoint(.4, .55))
  await page.getByRole('button', { name: /撤销上一点/ }).click()
  assert.equal(await draft.locator('circle').count(), 1)
  await page.mouse.click(...await imagePoint(.4, .55))
  await page.mouse.click(...await imagePoint(.35, .72))
  await page.mouse.move(start[0] + 6, start[1])
  await draft.locator('.close-ring').waitFor()
  await page.mouse.click(start[0] + 6, start[1])
  await draft.waitFor({ state: 'detached' })
  assert.equal(await page.locator('.annotation-layer g polygon').evaluate(el => el.points.length), 3)
  await page.keyboard.press('Control+z')
  await page.locator('.annotation-layer g polygon').waitFor({ state: 'detached' })
  for (const [x, y] of [[.25, .55], [.4, .55], [.35, .72]]) {
    await page.mouse.click(...await imagePoint(x, y))
  }
  await page.mouse.click(...await imagePoint(.35, .72), { button: 'right' })
  await page.getByLabel('标注名称').fill('地毯')
  await page.getByRole('button', { name: '保存', exact: true }).click()
  await stroke(.34, .61, .37, .64)
  const annotationSource = assets.get(submittedBodies.at(-1).source_asset_id)
  await page.getByRole('button', { name: '开始渲染', exact: true }).click()
  await new Promise(resolve => setTimeout(resolve, 300))
  const annotatedJob = [...jobs.values()].at(-1)
  assert.equal(annotatedJob.source_asset_id, annotationSource.id)
  const rendered = { ...annotationSource, id: randomUUID(), kind: 'result', media_type: 'image/png' }
  assets.set(rendered.id, rendered)
  assetData.set(rendered.id, highRes)
  annotatedJob.results = [rendered]
  annotatedJob.status = 'succeeded'
  await page.waitForFunction(() => !document.querySelector('.generate')?.disabled)
  const annotations = submittedBodies.at(-1).annotations
  assert.deepEqual(annotations.map(a => a.shape), ['rect', 'ellipse', 'polygon'])
  assert.deepEqual(annotations.map(a => a.name), ['沙发', '灯', '地毯'])
  assert.ok(Math.abs(annotations[0].xmin - .525) < .015)
  assert.ok(Math.abs(annotations[0].xmax - .70) < .015)
  assert.ok(annotations[2].points[0][0] > .25)
  assert.deepEqual(savedAnnotations.get(annotationSource.id), annotations)
  assert.equal(savedAnnotations.has(rendered.id), false)
  const annotatedCard = page.locator('.thumb-card').filter({ has: page.locator(`img[src*="${rendered.id}"]`) })
  const firstCard = page.locator('.thumb-card').filter({ has: page.locator(`img[src*="${result.id}"]`) })
  const thumbnails = rail.getByLabel('缩略图')
  for (const [size, pixels] of [['small', 42], ['large', 78], ['medium', 58]]) {
    await thumbnails.selectOption(size)
    assert.equal((await firstCard.locator('img').boundingBox()).width, pixels)
  }
  const requireCanvasImage = async id => page.waitForFunction(idToShow => {
    const active = document.querySelector('.canvas-image')
    return active?.src.includes(idToShow) && active.complete && active.naturalWidth > 0
  }, id)
  await annotatedCard.waitFor()
  await requireCanvasImage(annotationSource.id)
  // The completed job must leave the existing painted mask on the source.
  assert.ok(await alphaAt(.32,.35))
  page.once('dialog', dialog => dialog.accept())
  await annotatedCard.locator('.thumb').click()
  await requireCanvasImage(rendered.id)
  const firstRenderedRequests = imageRequests.get(rendered.id)
  await firstCard.locator('.thumb').click()
  await requireCanvasImage(result.id)
  const firstOlderRequests = imageRequests.get(result.id)
  await annotatedCard.locator('.thumb').click()
  await requireCanvasImage(rendered.id)
  await firstCard.locator('.thumb').click()
  await requireCanvasImage(result.id)
  assert.equal(imageRequests.get(rendered.id), firstRenderedRequests)
  assert.equal(imageRequests.get(result.id), firstOlderRequests)
  const sourceThumb = rail.locator('.thumb').filter({ has: page.locator(`img[src*="${annotationSource.id}"]`) })
  await annotatedCard.locator('.thumb').click()
  await sourceThumb.click()
  await page.locator('.annotation-layer text').filter({ hasText: '沙发' }).waitFor()
  assert.match(await page.getByAltText('当前画布图片').getAttribute('src'), new RegExp(annotationSource.id))
  await page.reload()
  await sourceThumb.waitFor()
  assert.equal(await page.locator('.canvas-image').count(), 0)
  assert.equal(await guide.count(), 0)
  await sourceThumb.click()
  await page.locator('.annotation-layer text').filter({ hasText: '沙发' }).waitFor()
  await page.getByLabel('提示词', { exact: true }).fill('')
  await page.getByRole('button', { name: '改变视角' }).click()
  const cameraDialog = page.getByRole('dialog', { name: '改变视角' })
  const orbit = cameraDialog.getByRole('slider', { name: '水平视角' })
  assert.ok((await cameraDialog.getByAltText('当前画布原图').getAttribute('src')).includes(annotationSource.id))
  assert.equal(await cameraDialog.getByRole('button', { name: '应用视角并生成' }).isDisabled(), true)
  const bounds = await orbit.boundingBox()
  const orbitPoint = (x, y) => [bounds.x + bounds.width * x / 480, bounds.y + bounds.height * y / 316]
  await page.mouse.move(...orbitPoint(240, 264))
  await page.mouse.down()
  await page.mouse.move(...orbitPoint(455, 145), { steps: 8 })
  assert.equal(await orbit.getAttribute('aria-valuenow'), '90')
  await page.mouse.move(...orbitPoint(44, 166), { steps: 8 })
  await page.mouse.up()
  assert.equal(await orbit.getAttribute('aria-valuenow'), '-90')
  await orbit.press('ArrowRight')
  assert.equal(await orbit.getAttribute('aria-valuenow'), '-75')
  await cameraDialog.getByLabel('图中拍摄主体').fill('左侧餐柜')
  const degrees = cameraDialog.getByRole('spinbutton')
  await degrees.fill('91')
  assert.equal(await cameraDialog.getByRole('button', { name: '应用视角并生成' }).isDisabled(), true)
  await degrees.fill('50')
  assert.equal(await orbit.getAttribute('aria-valuenow'), '50')
  await cameraDialog.getByRole('button', { name: '应用视角并生成' }).click()
  await page.getByText('改变视角 · 右侧 50° · 生成中').waitFor()
  const cameraJob = [...jobs.values()].at(-1)
  assert.deepEqual(submittedBodies.at(-1), { mode: 'image_to_image', source_asset_id: annotationSource.id,
    camera_view: { direction: '右侧', angle: 50, subject: '左侧餐柜' }, prompt: '', aspect_ratio: '原图比例', resolution: '1K',
    persist_annotations: false })
  const cameraResult = { ...rendered, id: randomUUID() }
  assets.set(cameraResult.id, cameraResult)
  assetData.set(cameraResult.id, highRes)
  cameraJob.results = [cameraResult]
  cameraJob.status = 'succeeded'
  await page.waitForFunction(() => !document.querySelector('.generate')?.disabled)
  assert.deepEqual(savedAnnotations.get(annotationSource.id), annotations)
  assert.equal(await sourceThumb.count(), 1)
  await sourceThumb.click()
  await page.locator('.annotation-layer text').filter({ hasText: '沙发' }).waitFor()
  await page.getByRole('button', { name: '立方体摆放' }).click()
  const calibration = page.getByRole('dialog', { name: '房间透视校准' })
  await calibration.getByRole('button', { name: '取消' }).click()
  await page.mouse.click(...await imagePoint(.43, .55))
  await calibration.waitFor()
  assert.equal(await page.locator('[data-face]').count(), 0)
  const calibrationHandle = await calibration.locator('[data-corner="4"]').boundingBox()
  await page.mouse.move(calibrationHandle.x + calibrationHandle.width/2, calibrationHandle.y + calibrationHandle.height/2)
  await page.mouse.down()
  await page.mouse.move(calibrationHandle.x + 4*calibrationHandle.width, calibrationHandle.y - 7*calibrationHandle.height)
  await page.mouse.up()
  assert.equal(await calibration.getByText('确认透视校准').isDisabled(), true)
  await calibration.getByText('重置校准点').click()
  await calibration.getByText('确认透视校准').click()
  await page.mouse.click(...await imagePoint(.43, .55))
  assert.equal(await page.locator('[data-face]').count(), 0)
  await page.mouse.click(...await imagePoint(.43, .83))
  const panel = page.getByRole('region', { name: '立方体属性' })
  await panel.waitFor()
  await page.evaluate(() => {
    window.stageHeights = []
    window.observer = new ResizeObserver(entries => window.stageHeights.push(entries[0].contentRect.height))
    window.observer.observe(document.querySelector('.canvas-stage'))
  })
  const beforeDrag = await page.locator('[data-face="正面"]').boundingBox()
  await jitterClick(...await imagePoint(.43, .55))
  assert.deepEqual(await page.locator('[data-face="正面"]').boundingBox(), beforeDrag)
  await stroke(.43, .55, .46, .62)
  const afterDrag = await page.locator('[data-face="正面"]').boundingBox()
  assert.ok(afterDrag.height > beforeDrag.height, 'closer boxes must appear larger')
  for (const face of ['底面','左侧面','背面','正面','右侧面','顶面','正面']) {
    await panel.getByRole('button', { name: face }).click()
    assert.equal(await panel.getByLabel('面名称').count(), 1)
    assert.equal(await panel.getByLabel('面提示词').count(), 1)
  }
  assert.equal(await page.evaluate(() => {
    window.observer.disconnect()
    return new Set(window.stageHeights).size
  }), 1)
  await panel.getByLabel('立方体名称').fill('衣柜')
  await panel.getByLabel('面提示词').fill('奶白柜门')
  await panel.getByLabel('面提示词').blur()
  await panel.locator('input[type=file]').setInputFiles({ name: 'front.png', mimeType: 'image/png', buffer: highRes })
  await confirmCrop.click()
  await panel.getByAltText('正面参考图').waitFor()
  await panel.getByRole('button', { name: '右侧面' }).click()
  await panel.getByLabel('面提示词').fill('原木色饰面')
  await panel.getByLabel('面提示词').blur()
  await panel.locator('input[type=file]').setInputFiles({ name: 'side.png', mimeType: 'image/png', buffer: highRes })
  await confirmCrop.click()
  await panel.getByAltText('右侧面参考图').waitFor()
  await panel.getByLabel('旋转').press('ArrowRight')
  const saveBox = panel.getByRole('button', { name: '保存', exact: true })
  const deleteBounds = await panel.getByRole('button', { name: '删除立方体' }).boundingBox()
  const saveBounds = await saveBox.boundingBox()
  assert.ok(saveBounds.x > deleteBounds.x && saveBounds.y === deleteBounds.y)
  assert.equal(await panel.locator('header button').count(), 0)
  await saveBox.click()
  await panel.waitFor({state:'hidden'})
  const countBefore = submitted
  await page.getByRole('button', { name: '发送预览' }).click()
  const layout = page.getByRole('dialog', { name: '发送预览' })
  await layout.getByRole('button', { name: '空间标注图' }).click()
  await layout.getByAltText('空间标注图').waitFor()
  assert.equal(submitted, countBefore)
  const boxItem = previewBody.annotations.at(-1)
  assert.equal(boxItem.name, '衣柜')
  assert.equal(boxItem.yaw, 1)
  assert.equal(boxItem.room.length, 6)
  assert.ok(boxItem.distance > 0)
  assert.equal(boxItem.faces.正面.description, '奶白柜门')
  assert.equal(boxItem.faces.右侧面.description, '原木色饰面')
  assert.notEqual(boxItem.faces.正面.reference_asset_id, boxItem.faces.右侧面.reference_asset_id)
  assert.deepEqual(previewBody.annotations.slice(0, 3), annotations)
  await layout.getByRole('button', { name: '开始渲染' }).click()
  await page.getByText('图片编辑 · 生成中').waitFor()
  assert.deepEqual(submittedBodies.at(-1), previewBody)
  ;[...jobs.values()].at(-1).status = 'succeeded'
  await page.waitForFunction(() => !document.querySelector('.generate')?.disabled)
  await page.reload()
  await sourceThumb.click()
  await page.locator('[data-face="正面"]').waitFor()
  assert.deepEqual(savedAnnotations.get(annotationSource.id).at(-1), boxItem)
  assert.equal(await page.locator('.toolstrip button[aria-label="画质放大"]').count(), 0)
  assert.equal(await page.locator('select[aria-label="操作模式"] option[value="upscale"]').count(), 1)
  const analyzeTool = tools.getByRole('button', {name:'智能分析'})
  const analysisDialog = page.getByRole('dialog',{name:'智能分析'})
  const beforeAnalysis = submitted
  await analyzeTool.click()
  await analysisDialog.getByRole('button',{name:'取消分析'}).click()
  await analysisDialog.waitFor({state:'hidden'})
  assert.equal(submitted,beforeAnalysis)
  await analyzeTool.click()
  await analysisDialog.getByRole('button',{name:'开始分析'}).click()
  await page.getByRole('button',{name:'正在分析'}).waitFor()
  assert.ok(await page.locator('.generate').isDisabled())
  await page.getByLabel('提示词',{exact:true}).press('Control+Enter')
  assert.equal(submitted,beforeAnalysis+1)
  const analysisJob = [...jobs.values()].at(-1)
  assert.equal(analysisJob.mode, 'analyze')
  analysisJob.status = 'succeeded'
  analysisJob.analysis = [{ name: '窗户', description: '', xmin: .1, ymin: .1, xmax: .2, ymax: .2 }]
  const windowPin = page.getByRole('button',{name:'窗户',exact:true})
  await page.locator('.render-complete').filter({hasText:'智能分析已完成，识别到 1 个区域'}).waitFor()
  assert.ok(await page.locator('.generate').isEnabled())
  await windowPin.click({ timeout: 10000 })
  assert.equal(await windowPin.getAttribute('aria-pressed'),'true')
  assert.ok(await page.getByLabel('提示词',{exact:true}).evaluate(el=>document.activeElement===el))
  const mainRef = page.getByLabel('上传主参考图')
  await mainRef.setInputFiles({name:'window.png',mimeType:'image/png',buffer:highRes})
  await confirmCrop.click()
  await page.locator('.main-reference img').waitFor()
  const refId = [...assets.keys()].at(-1)
  assert.equal(assets.get(refId).width,800)
  assert.ok((await page.locator('.main-reference img').getAttribute('src')).includes(refId))
  await page.getByLabel('提示词',{exact:true}).fill('换成白色窗框')
  const editRequest = page.waitForResponse(r=>r.url().endsWith('/api/jobs') && r.request().method()==='POST')
  await page.locator('.generate').click()
  await editRequest
  const editBody = submittedBodies.at(-1)
  assert.equal(editBody.mode,'inpaint')
  assert.equal(editBody.source_asset_id,annotationSource.id)
  assert.equal(editBody.reference_asset_id,refId)
  assert.match(editBody.prompt,/窗户.*换成白色窗框/)
  assert.equal(assets.get(editBody.mask_asset_id).kind,'mask')
  assert.equal(await alphaAt(.15,.15),0)
  ;[...jobs.values()].at(-1).status='succeeded'
  await page.waitForFunction(() => !document.querySelector('.generate')?.disabled)
  await page.getByRole('button',{name:'移除主参考图'}).click()
  assert.equal(await page.locator('.main-reference img').count(),0)
  await page.getByRole('button', { name: '加入蒙版' }).click()
  assert.ok(await alphaAt(.15, .15))
  await page.locator('.account-menu summary').click()
  await page.getByRole('button', { name: '修改密码' }).click()
  await page.getByRole('heading', { name: '修改密码' }).waitFor()
  assert.equal(await page.locator('input[name="new"]').getAttribute('minlength'), '8')
  await page.getByRole('button', { name: '返回工作台' }).click()
  await page.locator('.thumb').first().waitFor()
  assert.ok(await alphaAt(.15, .15))
  await page.getByRole('button', { name: '历史记录', exact: true }).click()
  const historyDialog = page.getByRole('dialog', { name: '历史记录' })
  await historyDialog.getByLabel('缩略图').selectOption('large')
  await historyDialog.locator('.records-grid.large button').first().click()
  await historyDialog.getByAltText('历史图片预览').waitFor()
  await historyDialog.getByRole('button', { name: '关闭' }).click()
  await page.getByRole('button', { name: '使用日志', exact: true }).click()
  const usageDialog = page.getByRole('dialog', { name: '使用日志' })
  await usageDialog.getByLabel('日期').fill('2025-12-31')
  const monthRange = await page.evaluate(() => [new Date(2025, 11, 1).getTime() / 1000, new Date(2026, 0, 1).getTime() / 1000])
  const monthResponse = page.waitForResponse(r => r.url().includes(`/api/usage?start=${monthRange[0]}&end=${monthRange[1]}`))
  await usageDialog.getByLabel('查询周期').selectOption('month')
  await monthResponse
  await usageDialog.getByRole('cell', { name: /实际费用未知/ }).waitFor()
  assert.deepEqual(usageRanges.at(-1), monthRange)
  const weekRange = await page.evaluate(() => [new Date(2025, 11, 29).getTime() / 1000, new Date(2026, 0, 5).getTime() / 1000])
  const weekResponse = page.waitForResponse(r => r.url().includes(`/api/usage?start=${weekRange[0]}&end=${weekRange[1]}`))
  await usageDialog.getByLabel('查询周期').selectOption('week')
  await weekResponse
  assert.deepEqual(usageRanges.at(-1), weekRange)
  await usageDialog.getByRole('button', { name: '关闭' }).click()
  await page.setViewportSize({ width: 390, height: 740 })
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth), true)
  await help.click()
  await page.getByRole('button', { name: /工作台基础介绍/ }).click()
  await guideButton('开始体验').click()
  for (let i = 0; i < 5; i++) {
    const card = await guide.locator('.guide-card').boundingBox()
    assert.ok(card.x >= 0 && card.x + card.width <= 390 && card.y >= 0 && card.y + card.height <= 740)
    if (i < 4) await guideButton('下一步').click()
  }
  await guideButton('立即修改密码').click()
  await page.getByRole('heading', { name: '修改密码' }).waitFor()
  await page.getByRole('button', { name: '返回工作台' }).click()
  assert.equal(submitted, 8)
  page.once('dialog', dialog => dialog.accept())
  await page.getByRole('button', { name: '新建画布' }).click()
  await page.locator('textarea').fill('模拟提交异常')
  uncertain = true
  await page.getByRole('button', { name: '开始渲染', exact: true }).click()
  await page.getByText('上次提交结果未确认。').waitFor()
  assert.equal(await page.getByLabel('提示词',{exact:true}).inputValue(),'模拟提交异常')
  await page.reload()
  await page.getByText('文生图 · 生成中').waitFor()
  assert.equal(submitted, 9)
  await page.setViewportSize({width:1440,height:900})
  const running = [...jobs.values()].at(-1)
  await rail.locator('.thumb').first().click()
  await page.getByLabel('提示词',{exact:true}).fill('第二项排队修改')
  await page.locator('.generate').click()
  await page.getByText('图片编辑 · 排队中').waitFor()
  assert.equal(await page.getByLabel('提示词',{exact:true}).inputValue(),'')
  assert.ok(await page.getByRole('button',{name:'正在渲染',exact:true}).isDisabled())
  await page.getByLabel('提示词',{exact:true}).fill('准备另一项修改')
  assert.ok(await page.getByRole('button',{name:'开始渲染',exact:true}).isEnabled())
  await page.getByLabel('提示词',{exact:true}).fill('第二项排队修改')
  assert.ok(await page.getByRole('button',{name:'正在渲染',exact:true}).isDisabled())
  const queued = [...jobs.values()].at(-1)
  assert.notEqual(queued.id,running.id)
  assert.equal(queued.status,'queued')
  await page.locator('input[type=file]').first().setInputFiles({name:'next.png',mimeType:'image/png',buffer:highRes})
  await page.waitForFunction(() => !document.querySelector('.generate').disabled)
  const nextSource = [...assets.keys()].at(-1)
  await requireCanvasImage(nextSource)
  assert.equal(await page.getByLabel('提示词',{exact:true}).inputValue(),'')
  assert.equal(await page.locator('.console.generating').count(),0)
  await page.getByLabel('提示词',{exact:true}).fill('正在编辑的第三张图')
  const fresh = {...result,id:randomUUID(),unread:true}
  assets.set(fresh.id,fresh)
  running.results=[fresh]; running.status='succeeded'; queued.status='running'
  const toast = page.locator('.render-complete')
  await toast.waitFor({timeout:10000})
  const started = Date.now()
  await requireCanvasImage(nextSource)
  assert.equal(await page.getByLabel('提示词',{exact:true}).inputValue(),'正在编辑的第三张图')
  await toast.waitFor({state:'detached',timeout:7000})
  assert.ok(Date.now()-started > 4400)
  await page.reload()
  const newCard = rail.locator('.thumb').filter({has:page.locator('img[src*="'+fresh.id+'"]')})
  await newCard.locator('.unread-label').waitFor()
  assert.equal(await toast.count(),0)
  await page.getByLabel('提示词',{exact:true}).fill('切图前的输入')
  await newCard.click()
  assert.equal(await page.getByLabel('提示词',{exact:true}).inputValue(),'')
  await requireCanvasImage(fresh.id)
  await newCard.locator('.unread-label').waitFor({state:'detached'})
  assert.equal(fresh.unread,false)
  await analyzeTool.click()
  await analysisDialog.getByRole('button',{name:'开始分析'}).click()
  await page.getByRole('button',{name:'分析排队中'}).waitFor()
  const delayedAnalysis = [...jobs.values()].at(-1)
  assert.equal(delayedAnalysis.mode,'analyze')
  await uploadThumb.click()
  assert.ok(await page.locator('.generate').isDisabled())
  queued.status='succeeded'
  delayedAnalysis.status='failed'
  await toast.filter({hasText:'智能分析失败'}).waitFor({timeout:10000})
  assert.ok(await page.locator('.generate').isEnabled())
  console.log('Workspace browser test passed: upload, zoom, pan, fit, mask, undo/redo, annotations, analysis, generation, reload, account navigation, mobile layout, uncertain submission recovery.')
} finally {
  await browser?.close()
  await vite?.close()
  await new Promise(resolve => api.close(resolve))
}
