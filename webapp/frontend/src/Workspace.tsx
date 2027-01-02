import { useCallback, useEffect, useRef, useState } from 'react'
import { apiRequest, ApiError, requestKey, type Session } from './api'
import { CanvasViewport, type EditorHandle, type Tool } from './CanvasViewport'
import { BrushControls, brushPath } from './BrushControls'
import { WorkspaceGuide } from './WorkspaceGuide'
import { ShapePicker } from './ShapePicker'
import { LessonHub } from './LessonHub'
import { CameraViewDialog } from './CameraViewDialog'
import { LayoutPreview, type PreviewData } from './LayoutPreview'
import { emptyEditor, type Annotation, type EditorState, type Shape } from './editor'
import { RecordsDialog, type HistoryItem, type RecordsTab } from './RecordsDialog'
import { quotaLabel, type Quota } from './SettingsDialog'
import { StylePicker, type StyleChoice, type StyleKind } from './StylePicker'
import { assetDownloadUrl, assetFilename, retryLocalImage, thumbnailUrl, getJobs, isActive, lookupJob, modeLabels, statusLabels, submitJob, uploadAsset,
  type Asset, type CameraView, type Job, type JobInput, type Region, type Mode } from './workspaceApi'
import { MAX_UPLOAD_BYTES, PHOTO_TYPES, preparePhoto } from './photoUpload'
import { ReferenceCrop, type CropRequest } from './ReferenceCrop'
import './workspace.css'

const errors: Record<string, string> = {
  api_error: '生成服务请求失败', api_timeout: '生成服务请求超时', job_timeout: '任务超时',
  provider_dns_failed: '服务商域名解析失败，请检查本机 DNS',
  provider_address_blocked: '服务商域名解析到非公网地址，请检查 DNS 或代理的虚拟地址设置',
  api_connection_error: '无法连接生成服务，请检查网络和 HTTPS 证书',
  api_unauthorized: '生成服务鉴权失败，请联系管理员',
  provider_unconfigured: '生成服务配置不可用或已变更，请联系管理员',
  api_forbidden: '服务商拒绝访问，请检查账号权限',
  api_not_found: '接口不存在，请检查 Base URL 和模型',
  api_rate_limited: '服务商请求频率受限，请稍后再试',
  invalid_response: '生成服务未返回有效图片', download_failed: '生成图片下载失败',
  save_failed: '生成图片保存失败', invalid_result: '生成图片格式无效',
  dispatch_rejected: '任务已拒绝执行', worker_failed: '后台任务异常',
  worker_stopped: '后台服务已停止', invalid_input: '原图或蒙版无效',
}
const errorText = (error: unknown) => error instanceof Error ? error.message : '操作失败。'
const jobLabel = (job: Job) => job.camera_view
  ? `改变视角 · ${job.camera_view.direction} ${job.camera_view.angle}°`
  : modeLabels[job.mode]
const pendingName = (id: string) => `workspace-pending:${id}`
function readPending(id: string): string | null {
  try { return sessionStorage.getItem(pendingName(id)) } catch { return null }
}
function writePending(id: string, key: string | null) {
  try {
    if (key) sessionStorage.setItem(pendingName(id), key)
    else sessionStorage.removeItem(pendingName(id))
  } catch { /* Storage may be unavailable in private browsing. */ }
}

const paths: Record<string, string> = {
  copy: 'M8 8h12v13H8z M4 16V3h12',
  style: 'M12 3l2.5 6.5L21 12l-6.5 2.5L12 21l-2.5-6.5L3 12l6.5-2.5z',
  new: 'M6 3h8l4 4v14H6z M14 3v5h4 M9 14h6 M12 11v6',
  open: 'M3 7h7l2 2h9l-3 11H3z M3 7V5h7l2 2h7v2',
  clear: 'M4 17l9-11 6 5-8 9H7z M11 20h10',
  export: 'M12 3v12 M7 10l5 5 5-5 M4 17v4h16v-4',
  select: 'M5 3l14 10-7 1-3 7z',
  brush: brushPath,
  analyze: 'M9 3h6 M12 3v4 M4 9V5h4 M20 9V5h-4 M4 15v4h4 M20 15v4h-4 M9 12h6 M12 9v6',
  annotate: 'M4 5h16v14H4z M4 9h3 M17 15h3',
  box: 'M12 2L22 7.5V17L12 22 2 17V7.5Z M2 7.5L12 13 22 7.5 M12 13V22',
  camera: 'M7 7l2-3h6l2 3h4v12H3V7z M15 13a3 3 0 1 1-6 0a3 3 0 1 1 6 0',
  help: 'M22 12a10 10 0 1 1-20 0 10 10 0 1 1 20 0 M9 9a3 3 0 1 1 4.4 2.65Q12 12.4 12 14 M12 17h.01',
}
function Icon({ name }: { name: string }) {
  return <svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7"
    strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>
}

interface Props {
  session: Session
  onPanel: (panel: 'password') => void
  onLogout: () => Promise<void>
}

function recentImages(jobs: Job[]) {
  const images = new Map<string, { asset: Asset; job?: Job; isSource: boolean }>()
  for (const job of jobs) {
    for (const result of job.results) {
      // A previous result may already be listed as the source of a newer edit.
      images.set(result.id, { asset: result, job, isSource: images.has(result.id) })
    }
    const source = job.source_asset
    if (source && job.results.length) {
      images.set(source.id, { asset: source, job: images.get(source.id)?.job, isSource: true })
    }
  }
  return [...images.values()]
}

export function Workspace({ session, onPanel, onLogout }: Props) {
  const [baseMode, setMode] = useState<Mode>('text_to_image')
  const [prompt, updatePrompt] = useState('')
  const promptVersion = useRef(0)
  const setPrompt = useCallback((value: string) => {
    promptVersion.current++
    updatePrompt(value)
  }, [])
  const [stylePicker, setStylePicker] = useState<StyleKind | null>(null)
  const [cameraOpen, setCameraOpen] = useState(false)
  const [preview, setPreview] = useState<{ body: JobInput; data: PreviewData } | null>(null)
  const [previewing, setPreviewing] = useState(false)
  const [promptStyle, setPromptStyle] = useState<StyleChoice | null>(null)
  const [ratio, setRatio] = useState('原图比例')
  const [jobMenu, setJobMenu] = useState<string | null>(null)
  const [resolution, setResolution] = useState('1K')
  const [asset, setAsset] = useState<Asset | null>(null)
  const [mask, setMask] = useState<Asset | null>(null)
  const [editor, setEditor] = useState<EditorState>(emptyEditor)
  const [annotationLoad, setAnnotationLoad] = useState<{ id: string; state: 'ready' | 'failed' } | null>(null)
  const [annotationRetry, setAnnotationRetry] = useState(0)
  const [annotationSaves, setAnnotationSaves] = useState<Record<string, 'saving' | 'failed'>>({})
  const [toolMode, setToolMode] = useState<Tool>('select')
  const [shape, setShape] = useState<Shape>('rect')
  const [vertexCount, setVertexCount] = useState(0)
  const [brushSize, setBrushSize] = useState(32)
  const [regionSelection, setRegionSelection] = useState(-1)
  const promptInput = useRef<HTMLTextAreaElement>(null)
  const referenceInput = useRef<HTMLInputElement>(null)
  const [mainReference, setMainReference] = useState<string | null>(null)
  const referenceVersion = useRef(0)
  useEffect(() => {
    referenceVersion.current++
    setMainReference(null)
  }, [asset?.id])
  const mode = regionSelection >= 0 ? 'inpaint' : baseMode
  const [recordsTab, setRecordsTab] = useState<Exclude<RecordsTab, 'legacy'> | null>(null)
  const [quota, setQuota] = useState<Quota | null>(null)
  const [quotaNotice, setQuotaNotice] = useState(false)
  const warned = useRef(false)
  const [jobs, setJobs] = useState<Job[]>([])
  const [error, setError] = useState('')
  const [pollError, setPollError] = useState('')
  const [busy, setBusy] = useState(false)
  const [submittingRender, setSubmittingRender] = useState(false)
  const renderDrafts = useRef(new Map<string, {draft: string; text: string}>())
  const pendingDraft = useRef<{key: string; draft: string; text: string; version: number} | null>(null)
  const [uploading, setUploading] = useState(false)
  const [crop, setCrop] = useState<CropRequest | null>(null)
  useEffect(() => () => crop?.resolve(null), [crop])
  const [guide, setGuide] = useState<number | null>(session.user.guide_status === 'new' ? 0 : null)
  const [helpOpen, setHelpOpen] = useState(false)
  const [lesson, setLesson] = useState(session.user.annotation_lesson ?? 0)
  const [inpaintDone, setInpaintDone] = useState(!!session.user.inpaint_lesson_done)
  const [boxDone, setBoxDone] = useState(!!session.user.box_lesson_done)
  const [introDone, setIntroDone] = useState(session.user.guide_status === 'completed')
  const [railCollapsed, setCollapsed] = useState(false)
  const collapsed = railCollapsed && guide !== 4
  const [thumbSize, setThumbSize] = useState<'small' | 'medium' | 'large'>('medium')
  const [pending, setPending] = useState<string | null>(() => readPending(session.user.id))
  const fileInput = useRef<HTMLInputElement>(null)
  const maskInput = useRef<HTMLInputElement>(null)
  const submitLock = useRef(false)
  const watched = useRef(new Set<string>())
  const pollVersion = useRef(0)
  const analysisDialog = useRef<HTMLDialogElement>(null)
  const [analysisSource, setAnalysisSource] = useState<string | null>(null)
  useEffect(() => {
    if (analysisSource) analysisDialog.current?.showModal()
  }, [analysisSource])
  const [completion, setCompletion] = useState<{text:string; failed:boolean} | null>(null)
  useEffect(() => {
    if (!completion) return
    const timer = window.setTimeout(() => setCompletion(null), 5000)
    return () => window.clearTimeout(timer)
  }, [completion])
  const observeJobs = useCallback((items: Job[]) => {
    let count = 0
    const notices: string[] = []
    let failed = false
    for (const job of items) {
      if (isActive(job)) watched.current.add(job.id)
      else {
        renderDrafts.current.delete(job.id)
        if (!watched.current.delete(job.id)) continue
        if (job.mode === 'analyze') {
          if (job.status === 'succeeded') {
            notices.push(job.analysis?.length ? '智能分析已完成，识别到 '+job.analysis.length+' 个区域' : '智能分析已完成，未识别到可修改区域')
          } else {
            failed = true
            notices.push(job.status === 'timed_out' ? '智能分析超时，请重试' : '智能分析失败，请查看最近任务')
          }
        } else if (job.status === 'succeeded' && job.results.length) count++
      }
    }
    if (count) notices.unshift(count > 1 ? count+' 个任务已完成' : '任务已完成')
    if (notices.length) setCompletion({text:notices.join(' · '), failed})
  }, [])
  const editorState = useRef(editor)
  editorState.current = editor
  const annotationDrafts = useRef(new Map<string, Annotation[]>())
  const annotationWrites = useRef(new Map<string, Promise<void>>())
  const editorHandle = useRef<EditorHandle>(null)
  const uploadedMask = useRef<{ revision: number; asset: Asset } | null>(null)
  const mounted = useRef(true)
  const csrf = session.csrf_token
  const userId = session.user.id
  const hintKey = `workbench.toolHints.${userId}`
  const [hintsEnabled, setHintsEnabled] = useState(() => {
    try { return localStorage.getItem(hintKey) !== 'off' } catch { return true }
  })
  const [hint, setHint] = useState<{ label: string; left: number; top: number } | null>(null)
  function toggleHints() {
    setHintsEnabled(!hintsEnabled)
    try { localStorage.setItem(hintKey, hintsEnabled ? 'off' : 'on') } catch { /* 本次使用仍生效 */ }
  }
  function showHint(button: HTMLButtonElement, label: string) {
    if (!hintsEnabled) return
    const rect = button.getBoundingClientRect()
    setHint({ label, left: button.parentElement!.getBoundingClientRect().right + 8, top: rect.top + rect.height / 2 })
  }
  useEffect(() => {
    const hide = () => setHint(null)
    window.addEventListener('resize', hide)
    window.addEventListener('scroll', hide, true)
    return () => {
      window.removeEventListener('resize', hide)
      window.removeEventListener('scroll', hide, true)
    }
  }, [])
  const quotaVersion = useRef(0)
  const refreshQuota = useCallback(async (force = false) => {
    const version = ++quotaVersion.current
    try {
      const q = await apiRequest<Quota>(force ? '/quota?refresh=true' : '/quota', { authenticated: true })
      if (!mounted.current || version !== quotaVersion.current) return
      setQuota(q)
      const threshold = Number(q.low_quota_cny)
      const low = q.status === 'ok' && q.cny !== null && threshold > 0 && Number(q.available_cny ?? q.cny) < threshold
      if (!low) setQuotaNotice(false)
      if (!warned.current && low) {
        warned.current = true; setQuotaNotice(true)
      }
    } catch {
      if (mounted.current && version === quotaVersion.current) setQuota({ status: 'unavailable', cny: null })
    }
  }, [])
  const creditState = jobs.filter(job => job.mode !== 'analyze').map(job => job.id + job.status).sort().join(',')
  useEffect(() => { void refreshQuota() }, [creditState, refreshQuota])
  useEffect(() => {
    const timer = window.setInterval(() => void refreshQuota(), 15000)
    const focus = () => void refreshQuota()
    window.addEventListener('focus', focus)
    return () => { window.clearInterval(timer); window.removeEventListener('focus', focus) }
  }, [refreshQuota])
  useEffect(() => {
    if (!quotaNotice || guide !== null) return
    const timer = window.setTimeout(() => setQuotaNotice(false), 10000)
    return () => window.clearTimeout(timer)
  }, [quotaNotice, guide])
  function persistAnnotations(assetId: string, annotations: Annotation[]) {
    annotationDrafts.current.set(assetId, annotations)
    setAnnotationSaves(current => ({ ...current, [assetId]: 'saving' }))
    const queued = annotationWrites.current.get(assetId) ?? Promise.resolve()
    const write = queued.then(async () => {
      if (annotationDrafts.current.get(assetId) !== annotations) return
      try {
        await apiRequest(`/assets/${assetId}/annotations`, { method: 'PATCH', csrf, body: { annotations } })
        if (annotationDrafts.current.get(assetId) !== annotations) return
        annotationDrafts.current.delete(assetId)
        if (mounted.current) setAnnotationSaves(current => {
          const next = { ...current }; delete next[assetId]; return next
        })
      } catch {
        if (mounted.current && annotationDrafts.current.get(assetId) === annotations) {
          setAnnotationSaves(current => ({ ...current, [assetId]: 'failed' }))
        }
      }
    }).finally(() => {
      if (annotationWrites.current.get(assetId) === write) annotationWrites.current.delete(assetId)
    })
    annotationWrites.current.set(assetId, write)
    return write
  }
  useEffect(() => {
    setPreview(null)
    setAnnotationLoad(null)
    if (!asset) return
    const assetId = asset.id
    const draft = annotationDrafts.current.get(assetId)
    if (draft) {
      editorHandle.current?.loadAnnotations(draft)
      setAnnotationLoad({ id: assetId, state: 'ready' })
      return
    }
    const controller = new AbortController()
    apiRequest<{ annotations: Annotation[] }>(
      `/assets/${assetId}/annotations`, { authenticated: true, signal: controller.signal })
      .then(data => {
        if (controller.signal.aborted) return
        editorHandle.current?.loadAnnotations(data.annotations)
        setAnnotationLoad({ id: assetId, state: 'ready' })
      })
      .catch(() => {
        if (!controller.signal.aborted) setAnnotationLoad({ id: assetId, state: 'failed' })
      })
    return () => controller.abort()
  }, [asset?.id, annotationRetry])
  const annotationReady = !!asset && annotationLoad?.id === asset.id && annotationLoad.state === 'ready'
  const annotationSave = asset ? annotationSaves[asset.id] : undefined
  const dirty = editor.hasMask || !!annotationSave
  const pageDirty = editor.hasMask || Object.keys(annotationSaves).length > 0
  useEffect(() => {
    if (!pageDirty) return
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = '' }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [pageDirty])

  const remember = useCallback((key: string | null) => {
    if (!key) pendingDraft.current = null
    setPending(key); writePending(userId, key)
  }, [userId])
  const mergeJob = useCallback((job: Job, key: string) => {
    pollVersion.current++
    const submitted = pendingDraft.current
    if (submitted?.key === key) {
      renderDrafts.current.set(job.id, {draft: submitted.draft, text: submitted.text})
      // A slow submission must not clear text typed for the next task.
      if (submitted.version === promptVersion.current) setPrompt('')
    }
    watched.current.add(job.id)
    observeJobs([job])
    setJobs(current => [job, ...current.filter(item => item.id !== job.id)]
      .sort((a, b) => b.created_at - a.created_at))
  }, [observeJobs, setPrompt])

  const checkPending = useCallback(async (key: string) => {
    try {
      const job = await lookupJob(key)
      if (!mounted.current) return
      mergeJob(job, key); remember(null); setError('')
    } catch (err) {
      if (mounted.current && !(err instanceof ApiError && err.status === 404)) setError(errorText(err))
    }
  }, [mergeJob, remember])

  useEffect(() => {
    mounted.current = true
    let stopped = false, fetching = false
    let interacted = !document.hidden
    const activity = () => { interacted = !document.hidden }
    const events = ['pointerdown', 'pointermove', 'keydown', 'wheel', 'focus', 'visibilitychange']
    events.forEach(name => window.addEventListener(name, activity, { passive: true }))
    async function refresh() {
      if (fetching) return
      fetching = true
      const version = pollVersion.current
      try {
        const activeNow = interacted && !document.hidden
        interacted = false
        const [recent, active] = await Promise.all([getJobs(), getJobs(true, activeNow)])
        if (stopped || version !== pollVersion.current) return
        const combined = [...active, ...recent.filter(job => !active.some(item => item.id === job.id))]
          .sort((a, b) => b.created_at - a.created_at)
        setJobs(combined); setPollError('')
        observeJobs(combined)
      } catch (err) {
        if (!stopped) setPollError(errorText(err))
      } finally { fetching = false }
    }
    void refresh()
    const saved = readPending(userId)
    if (saved) void checkPending(saved)
    const timer = window.setInterval(() => void refresh(), 3000)
    const focus = () => void refresh()
    window.addEventListener('focus', focus)
    return () => {
      stopped = true; mounted.current = false
      window.clearInterval(timer); window.removeEventListener('focus', focus)
      events.forEach(name => window.removeEventListener(name, activity))
    }
  }, [userId, checkPending, observeJobs])

  async function openRecent(item: Asset) {
    if (!selectAsset(item) || !item.unread) return
    const update = (unread: boolean) => {
      pollVersion.current++
      setJobs(current => current.map(job => job.results.some(r => r.id === item.id)
        ? {...job, results: job.results.map(r => r.id === item.id ? {...r, unread} : r)} : job))
    }
    update(false)
    try {
      await apiRequest('/assets/'+item.id+'/viewed', { method: 'POST', csrf })
      update(false)
    } catch {
      update(true)
      setError('查看状态未保存，请再次点击缩略图。')
    }
  }
  function selectAsset(next: Asset) {
    if (asset?.id === next.id) return true
    if (dirty && !window.confirm('当前有蒙版或尚未保存的标注，仍要切换图片吗？')) return false
    uploadedMask.current = null; setAsset(next); setMask(null)
    setPrompt('')
    setEditor(emptyEditor); setToolMode('select'); setRegionSelection(-1); setMode('image_to_image'); setError('')
    return true
  }
  function restore(item: HistoryItem) {
    if (!selectAsset(item)) return
    const meta = item.metadata
    setPrompt(meta.prompt ?? '')
    if (meta.aspect_ratio && ['1:1', '16:9', '9:16', '4:3', '3:4', '3:2', '2:3', '21:9', '原图比例'].includes(meta.aspect_ratio)) setRatio(meta.aspect_ratio)
    if (meta.resolution && ['1K', '2K', '4K'].includes(meta.resolution)) setResolution(meta.resolution)
    setMode('image_to_image'); setToolMode('select')
    setRecordsTab(null)
  }
  function changeMode(next: Mode) {
    setRegionSelection(-1); setMode(next); setError('')
    if (next === 'upscale' && resolution === '1K') setResolution('2K')
  }
  function clearCanvas(resetPrompt = false) {
    if (dirty && !window.confirm('当前有蒙版或尚未保存的标注，仍要清空画布吗？')) return
    uploadedMask.current = null
    setAsset(null); setMask(null); setMode('text_to_image'); setError('')
    setEditor(emptyEditor); setToolMode('select'); setRegionSelection(-1)
    setPrompt('')
    if (resetPrompt) setPromptStyle(null)
  }
  async function uploadReference(file: File): Promise<string | null> {
    if (uploading) return null
    if (!PHOTO_TYPES.includes(file.type)) {
      setError('请选择 JPG、PNG 或 WebP 图片。'); return null
    }
    setUploading(true); setError('')
    try {
      const photo = await preparePhoto(file, 800, source => new Promise(resolve => {
        if (!mounted.current) return resolve(null)
        setCrop({ source, resolve })
      }))
      if (!photo || !mounted.current) return null
      if (photo.size > MAX_UPLOAD_BYTES) throw new Error('处理后的参考图超过 20 MiB。')
      const uploaded = await uploadAsset(photo, 'upload', csrf)
      return uploaded.id
    } catch (err) { setError(errorText(err)); return null } finally { setUploading(false) }
  }
  async function upload(file: File, kind: 'upload' | 'mask') {
    if (uploading) return
    if (!PHOTO_TYPES.includes(file.type)) {
      setError('请选择 JPG、PNG 或 WebP 图片。'); return
    }
    if (kind === 'mask' && !asset) { setError('请先打开原图。'); return }
    setUploading(true); setError('')
    try {
      const prepared = kind === 'upload' ? await preparePhoto(file, 1200) : file
      if (prepared.size > MAX_UPLOAD_BYTES) throw new Error('上传文件超过 20 MiB。')
      const uploaded = await uploadAsset(prepared, kind, csrf)
      if (!mounted.current) return
      if (kind === 'mask') {
        if (uploaded.width !== asset?.width || uploaded.height !== asset?.height) {
          setError('蒙版尺寸须与原图一致。'); return
        }
        setMask(uploaded)
      } else selectAsset(uploaded)
    } catch (err) { if (mounted.current) setError(errorText(err)) } finally { if (mounted.current) setUploading(false) }
  }

  // Match the submitted canvas, not every job running in the background.
  function draftKey(currentMode: Mode) {
    const local = currentMode === 'inpaint'
    return JSON.stringify([
      asset?.id, currentMode, ratio, resolution, promptStyle?.name,
      currentMode !== 'upscale' && mainReference,
      currentMode === 'image_to_image' && editor.annotations,
      local && (analysis[regionSelection] ?? (editor.hasMask ? editor.revision : mask?.id)),
    ])
  }

  async function queue(body: JobInput, localMask = false, region?: Region, draft = draftKey(mode)) {
    if (submitLock.current || pending || activeAnalysis) return
    submitLock.current = true; setBusy(true); setError('')
    setSubmittingRender(body.mode !== 'analyze')
    const version = promptVersion.current
    const revision = editorState.current.revision
    try {
      if (body.mode === 'image_to_image' && body.source_asset_id) {
        await annotationWrites.current.get(body.source_asset_id)
        if (annotationDrafts.current.has(body.source_asset_id)) throw new Error('原图标注尚未保存，请重试保存后再生图。')
      }
      if (region) {
        const file = await editorHandle.current?.exportMask(region)
        if (!file) throw new Error('无法生成分析蒙版。')
        body.mask_asset_id = (await uploadAsset(file, 'mask', csrf)).id
        if (!mounted.current) return
      } else if (localMask) {
        if (uploadedMask.current?.revision !== revision) {
          const file = await editorHandle.current?.exportMask()
          if (!file) throw new Error('蒙版为空。')
          uploadedMask.current = { revision, asset: await uploadAsset(file, 'mask', csrf) }
        }
        if (!mounted.current) return
        body.mask_asset_id = uploadedMask.current.asset.id
      }
      const key = requestKey()
      if (body.mode !== 'analyze') pendingDraft.current = {key, draft, text: prompt.trim(), version}
      remember(key)
      const job = await submitJob(body, csrf, key)
      if (!mounted.current) { writePending(userId, null); return }
      mergeJob(job, key)
      remember(null)
    } catch (err) {
      if (err instanceof ApiError && ((err.status >= 400 && err.status < 500) ||
        err.code === 'provider_unconfigured' || err.code === 'individual_key_invalid' || err.code === 'vision_unconfigured')) {
        remember(null)
      }
      if (mounted.current) setError(errorText(err))
    } finally {
      submitLock.current = false
      if (mounted.current) { setBusy(false); setSubmittingRender(false) }
    }
  }

  async function generate(presetStyle?: StyleChoice, previewOnly = false) {
    if (busy || activeAnalysis || (generating && !presetStyle) || uploading || pending || previewing) return
    const taskMode = presetStyle ? 'image_to_image' : mode
    if (insufficientQuota && !previewOnly) {
      setError('剩余额度不足，无法生图，请联系管理员充值。'); return
    }
    const target = taskMode === 'inpaint' ? analysis[regionSelection] : undefined
    const reference = taskMode !== 'upscale' && !presetStyle ? mainReference : null
    if (taskMode !== 'upscale' && !prompt.trim() && !promptStyle && !presetStyle && !(target && reference) && !(taskMode === 'image_to_image' && editor.annotations.length)) {
      setError('请输入提示词。'); return
    }
    if (taskMode !== 'text_to_image' && !asset) { setError('请先打开或选择原图。'); return }
    if (taskMode === 'image_to_image' && !annotationReady) { setError('请先载入原图标注。'); return }
    if (target && !prompt.trim() && !reference) { setError('请输入修改要求或上传参考图。'); return }
    if (taskMode === 'inpaint' && !target && !mask && !editor.hasMask) { setError('请先绘制或上传蒙版。'); return }
    const body: JobInput = { mode: taskMode, prompt: prompt.trim(), aspect_ratio: ratio, resolution }
    if (reference) body.reference_asset_id = reference
    if (target) {
      body.prompt = '仅修改蒙版中的「'+target.name+'」，其他部分保持不变。'+(prompt.trim() || '按参考图中的款式和材质替换该物品。')
      if (body.prompt.length > 8000) { setError('修改要求过长，请缩短提示词。'); return }
    }
    if (promptStyle) { body.prompt_style_name = promptStyle.name; body.prompt_style_prompt = promptStyle.prompt }
    if (presetStyle) {
      setRegionSelection(-1)
      body.style_name = presetStyle.name
      body.style_prompt = presetStyle.prompt
      setMode('image_to_image')
      setToolMode('select')
    }
    if (taskMode !== 'text_to_image' && asset) body.source_asset_id = asset.id
    if (taskMode === 'inpaint' && !editor.hasMask && mask) body.mask_asset_id = mask.id
    if (taskMode === 'image_to_image') {
      body.annotations = editor.annotations
      body.persist_annotations = false
    }
    if (previewOnly) {
      setPreviewing(true); setError('')
      try {
        const data = await apiRequest<PreviewData>('/layout-preview', { method: 'POST', csrf, body })
        if (editorState.current === editor && editorHandle.current) setPreview({ body, data })
        else setError('画布已变化，请重新预览。')
      } catch (err) { setError(errorText(err)) } finally { setPreviewing(false) }
      return
    }
    await queue(body, taskMode === 'inpaint' && editor.hasMask, target, draftKey(taskMode))
  }

  function openCameraView() {
    if (!asset) { setError('请先打开或生成一张图片，再设置新视角。'); return }
    if (insufficientQuota) { setError('剩余额度不足，无法生图，请联系管理员充值。'); return }
    if (busy || activeAnalysis || uploading || pending) { setError('请先等待或处理当前任务。'); return }
    setError(''); setCameraOpen(true)
  }

  function applyCameraView(view: CameraView) {
    if (!asset || busy || uploading || pending || insufficientQuota) return
    setCameraOpen(false)
    void queue({ mode: 'image_to_image', source_asset_id: asset.id, camera_view: view,
      prompt: prompt.trim(), aspect_ratio: ratio, resolution, persist_annotations: false })
  }

  function chooseTool(next: Tool) {
    if (!asset && next !== 'select') { setError('请先打开或选择原图。'); return }
    if ((next === 'annotate' || next === 'box') && !annotationReady) { setError('请先载入原图标注。'); return }
    setRegionSelection(-1); setToolMode(next); setError('')
    if (next === 'brush' || next === 'eraser') setMode('inpaint')
    if (next === 'annotate' || next === 'box') setMode('image_to_image')
  }
  function openAnalysis() {
    if (!asset) { setError('请先打开或选择原图。'); return }
    if (activeAnalysis) { setError('智能分析任务已提交，请等待完成。'); return }
    if (busy || uploading || pending) { setError('请先等待或处理当前任务。'); return }
    setError('')
    setAnalysisSource(asset.id)
  }
  function analyze() {
    if (!asset || activeAnalysis || busy || uploading || pending) return
    setAnalysisSource(null)
    chooseTool('select')
    void queue({ mode: 'analyze', prompt: '', aspect_ratio: ratio, resolution, source_asset_id: asset.id })
  }

  useEffect(() => {
    function shortcuts(event: KeyboardEvent) {
      if (document.querySelector('.workbench')?.closest('[hidden]') || document.querySelector('[aria-modal="true"]')) return
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'o') {
        event.preventDefault(); fileInput.current?.click()
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 's' && asset) {
        event.preventDefault()
        const link = document.createElement('a'); link.href = assetDownloadUrl(asset.id); link.download = assetFilename(asset); link.click()
      }
    }
    window.addEventListener('keydown', shortcuts)
    return () => window.removeEventListener('keydown', shortcuts)
  }, [asset])

  const results = recentImages(jobs)
  const active = jobs.filter(isActive).reverse().sort((a,b) => Number(b.status === 'running') - Number(a.status === 'running'))
  const activeAnalysis = active.find(job => job.mode === 'analyze')
  const insufficientQuota = quota?.available_cny !== undefined && quota.price_cny !== undefined &&
    Number(quota.available_cny) < Number(quota.price_cny)
  const analysisJob = jobs.find(job => job.mode === 'analyze' && job.status === 'succeeded' && job.source_asset_id === asset?.id)
  const analysis = analysisJob?.analysis ?? []
  const currentDraft = active.length ? draftKey(mode) : null
  const generating = submittingRender || active.some(job => {
    const submitted = renderDrafts.current.get(job.id)
    return submitted && submitted.draft === currentDraft && (!prompt.trim() || submitted.text === prompt.trim())
  })
  useEffect(() => { setRegionSelection(-1) }, [analysisJob?.id])
  const tool = (name: string, label: string, action: () => void, selected = false) =>
    <button key={name} type="button" className={selected ? 'tool selected' : 'tool'} aria-label={label}
      onPointerEnter={e => { if (e.pointerType !== 'touch') showHint(e.currentTarget, label) }}
      onPointerLeave={() => setHint(null)}
      onFocus={e => { if (e.currentTarget.matches(':focus-visible')) showHint(e.currentTarget, label) }}
      onBlur={() => setHint(null)} onKeyDown={e => { if (e.key === 'Escape') setHint(null) }}
      onClick={() => { setHint(null); action() }}>
      {name === 'hints' ? <span aria-hidden="true" className={hintsEnabled ? 'hint-icon' : 'hint-icon off'}>文</span> : <Icon name={name} />}
    </button>
  function toolbar(practice?: { activate: () => void; highlight: boolean; tool?: string }) {
    const render: typeof tool = practice ? (name, label) => {
      const active = name === (practice.tool ?? 'annotate')
      return <button key={name} type="button" aria-label={label} disabled={!active}
        className={active ? 'tool ' + (practice.highlight ? 'lesson-focus' : 'selected') : 'tool'}
        onClick={active ? practice.activate : undefined}>
        {name === 'hints' ? <span aria-hidden="true" className="hint-icon">文</span> : <Icon name={name} />}
        {active && practice.highlight && <span className="lesson-arrow" aria-hidden="true">← 点击{label}</span>}
      </button>
    } : tool
    return (
      <aside className="toolstrip" aria-label="画布工具">
        {render('select', '选择与平移', () => chooseTool('select'), toolMode === 'select')}
        {render('brush', '画笔', () => chooseTool('brush'), toolMode === 'brush' || toolMode === 'eraser')}
        <span className="tool-divider" />
        {render('analyze', '智能分析', openAnalysis, !!activeAnalysis)}
        {render('annotate', '空间标注', () => chooseTool('annotate'), toolMode === 'annotate')}
        {render('box', '立方体摆放', () => chooseTool('box'), toolMode === 'box')}
        {render('style', '调整风格', () => {
          if (!asset) { setError('请先打开或生成一张图片，再调整风格。'); return }
          if (busy || activeAnalysis || uploading || pending) { setError('请先等待或处理当前任务。'); return }
          if (!annotationReady) { setError('请先载入原图标注。'); return }
          setStylePicker('preset')
        }, stylePicker === 'preset')}
        {render('camera', '改变视角', openCameraView, cameraOpen)}
        <span className="tool-divider" />
        {render('hints', hintsEnabled ? '关闭中文提示' : '开启中文提示', toggleHints)}
      </aside>
    )
  }
  return <div className="workbench">
    {completion && <div role="status" className={'render-complete'+(completion.failed?' failed':'')}>
      <span aria-hidden="true">{completion.failed?'!':'✓'}</span> {completion.text}
    </div>}
    <header className="workbar">
      <div className="work-brand"><span className="mark">✦</span> AI效果图创作工作台</div>
      <div className="bar-group">
        <button className="ghost" onClick={() => clearCanvas(true)}><Icon name="new" />新建画布</button>
        <button className="ghost" data-guide="open" disabled={uploading} onClick={() => fileInput.current?.click()}><Icon name="open" />{uploading ? '正在处理图片…' : '打开图片'}</button>
        <button className="ghost" disabled={!asset} onClick={() => clearCanvas()}><Icon name="clear" />清空画布</button>
      </div>
      <div className="bar-spacer" />
      <div className="bar-group">
        {asset ? <a className="ghost" href={assetDownloadUrl(asset.id)} download={assetFilename(asset)}><Icon name="export" />导出</a> :
          <button className="ghost" disabled><Icon name="export" />导出</button>}
        <button className="ghost" disabled={!vertexCount && !editor.canUndo} onClick={() => editorHandle.current?.undo()}>撤销</button>
        <button className="ghost" disabled={!!vertexCount || !editor.canRedo} onClick={() => editorHandle.current?.redo()}>重做</button>
        <button className="ghost" onClick={() => setRecordsTab('history')}>历史记录</button>
        <button className="ghost" onClick={() => setRecordsTab('usage')}>使用日志</button>
        <button className="ghost quota-pill" onClick={() => void refreshQuota(true)}
          title={quota?.cny && quota.available_cny ? `账户余额 ¥${quota.cny} · 冻结 ¥${(Number(quota.cny) - Number(quota.available_cny)).toFixed(2)} · 可用 ¥${quota.available_cny}（点击刷新）` : '点击刷新剩余额度'}>
          剩余额度：{quotaLabel(quota)}</button>
        <button className="ghost guide-help" onClick={() => setHelpOpen(true)}><Icon name="help" />帮助中心</button>
        <details className="account-menu"><summary>设置 · {session.user.username}</summary>
          <div className="account-pop">
            <button className="secondary" onClick={e => { e.currentTarget.closest('details')?.removeAttribute('open'); onPanel('password') }}>修改密码</button>
            <button className="secondary" onClick={() => {
              if (dirty && !window.confirm('退出会丢弃当前画布编辑，是否继续？')) return
              void onLogout().catch(err => setError(errorText(err)))
            }}>退出登录</button>
          </div>
        </details>
      </div>
    </header>
    <div className={`work-body ${collapsed ? 'history-collapsed' : ''}`}>
      <section className="viewport" aria-label="创作区">
        <CanvasViewport ref={editorHandle} asset={asset} tool={toolMode} shape={shape} onVertexCount={setVertexCount}
          uploadReference={uploadReference}
          brushSize={brushSize} onEditorChange={setEditor} onAnnotationsChange={persistAnnotations}
          onError={setError} regions={toolMode === 'select' ? analysis : []} selectedRegion={regionSelection}
          onRegion={i=>{
            setError('')
            setRegionSelection(i===regionSelection ? -1 : i)
            promptInput.current?.focus({preventScroll:true})
            promptInput.current?.select()
          }}
          onOpen={() => fileInput.current?.click()} onDropFile={file => void upload(file, 'upload')} />
        {toolbar()}
        {hint && <span className="tool-hint" role="tooltip" style={{ left: hint.left, top: hint.top }}>{hint.label}</span>}
        {(toolMode === 'brush' || toolMode === 'eraser' || toolMode === 'annotate') && <div className="tool-options">
          {toolMode === 'annotate' ? <>
            <ShapePicker shape={shape} setShape={setShape} />
            {shape === 'polygon' ? <>
              <small>{vertexCount >= 32 ? '已达 32 点上限' : vertexCount ? '已添加 ' + vertexCount + ' 个顶点' : '单击添加顶点'} · 点起点或右键闭合</small>
              <button className="secondary vertex-undo" disabled={!vertexCount}
                onClick={() => editorHandle.current?.undo()}>撤销上一点 <kbd>Backspace</kbd></button>
            </> : <small>拖动绘制，拖动控制点调整</small>}
          </> : <><BrushControls mode={toolMode} choose={chooseTool} size={brushSize} resize={setBrushSize} />
            <button className="secondary" disabled={!editor.hasMask} onClick={() => editorHandle.current?.clearMask()}>清除蒙版</button></>}
        </div>}
        <form className={generating ? 'console generating' : 'console'} onSubmit={event => { event.preventDefault(); void generate() }}>
          <div className="console-head"><span className="mode-tag">{modeLabels[mode]}</span>
            {analysis[regionSelection] && <button type="button" className="pin-target"
              onClick={()=>setRegionSelection(-1)}>修改 · {analysis[regionSelection].name} ×</button>}
            <span className="console-hint">Ctrl + Enter 开始渲染</span></div>
          <textarea ref={promptInput} aria-label="提示词" value={prompt} maxLength={8000} placeholder={analysis[regionSelection] ? '输入对「'+analysis[regionSelection].name+'」的修改要求…' : mode === 'upscale' ? '可选，输入放大补充要求…' : '输入提示词，描述希望生成或修改的效果…'}
            onChange={event => setPrompt(event.target.value)}
            onKeyDown={event => { if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') { event.preventDefault(); void generate() } }} />
          <div className="console-controls">
            <div className="console-options">
              {mode !== 'upscale' && <div className="main-reference">
                <button type="button" className="secondary" disabled={uploading || busy}
                  onClick={()=>referenceInput.current?.click()}>
                  {mainReference && <img src={thumbnailUrl(mainReference)} alt="" onError={retryLocalImage} />}
                  {mainReference ? '更换参考图' : '＋ 参考图'}
                </button>
                {mainReference && <button type="button" className="secondary" aria-label="移除主参考图"
                  disabled={uploading} onClick={()=>setMainReference(null)}>×</button>}
              </div>}
              <button type="button" className="secondary" onClick={() => setStylePicker('prompt')}>选择生成风格</button>
              {promptStyle && <button type="button" className="secondary" onClick={() => setPromptStyle(null)}>{promptStyle.name} ×</button>}
              <select aria-label="操作模式" value={mode} onChange={event => changeMode(event.target.value as Mode)}>
                {(['text_to_image', 'image_to_image', 'inpaint', 'upscale'] as Mode[]).map(value =>
                  <option key={value} value={value}>{modeLabels[value]}</option>)}
              </select>
              <select aria-label="画面比例" value={ratio} onChange={event => setRatio(event.target.value)}>
                {['1:1', '16:9', '9:16', '4:3', '3:4', '3:2', '2:3', '21:9', '原图比例'].map(value => <option key={value}>{value}</option>)}
              </select>
              <select aria-label="分辨率" value={resolution} onChange={event => setResolution(event.target.value)}>
                {(mode === 'upscale' ? ['2K', '4K'] : ['1K', '2K', '4K']).map(value => <option key={value}>{value}</option>)}
              </select>
              {analysis[regionSelection] ? <button type="button" className="secondary" onClick={()=>{
                editorHandle.current?.addRegions([analysis[regionSelection]])
                chooseTool('brush')
              }}>加入蒙版</button> : mode === 'inpaint' && <button type="button" className="secondary" disabled={uploading}
                onClick={() => maskInput.current?.click()}>{mask ? '更换蒙版' : '上传蒙版'}</button>}
            </div>
            {mode === 'image_to_image' && editor.annotations.length > 0 &&
              <button className="secondary preview-action" type="button" disabled={previewing || uploading || busy || generating || !!activeAnalysis || !!pending}
                onClick={() => void generate(undefined, true)}>{previewing ? '合成中…' : '发送预览'}</button>}
            <button className="generate" disabled={busy || generating || !!activeAnalysis || uploading || !!pending || previewing ||
              (mode === 'image_to_image' && !!asset && !annotationReady) ||
              insufficientQuota}>
              {activeAnalysis ? (activeAnalysis.status === 'queued' ? '分析排队中' : '正在分析') : generating ? '正在渲染' : '开始渲染'}</button>
          </div>
          {mode !== 'text_to_image' && <div className="source-note">{asset ? `原图 ${asset.width} × ${asset.height}` : '请先打开原图'}
            {mode === 'inpaint' && (analysis[regionSelection] ? ' · 已选中 '+analysis[regionSelection].name : editor.hasMask ? ' · 已绘制蒙版' : mask ? ' · 蒙版已上传' : ' · 请绘制或上传蒙版')}
            {mode === 'image_to_image' && !!editor.annotations.length && ` · ${editor.annotations.length} 个空间标注`}</div>}
          {asset && annotationLoad?.id === asset.id && annotationLoad.state === 'failed' &&
            <div className="pending-notice" role="alert">原图标注读取失败。
              <button type="button" className="secondary" onClick={() => {
                setError(''); setAnnotationRetry(value => value + 1)
              }}>重新读取标注</button></div>}
          {annotationSave === 'saving' && <div className="source-note save-overlay" role="status">正在保存原图标注…</div>}
          {asset && annotationSave === 'failed' && <div className="pending-notice" role="alert">原图标注尚未保存。
            <button type="button" className="secondary" onClick={() => {
              const draft = annotationDrafts.current.get(asset.id)
              if (draft) void persistAnnotations(asset.id, draft)
            }}>重试保存</button></div>}
          {editor.warning && <p className="error console-error" role="status">{editor.warning}</p>}
          {error && <p className="error console-error" role="alert">{error}</p>}
          {pending && !busy && <div className="pending-notice">上次提交结果未确认。
            <button type="button" className="secondary" onClick={() => void checkPending(pending)}>查询任务</button>
            <button type="button" className="secondary" onClick={() => {
              if (window.confirm('上次请求可能已执行。确认放弃该提交标识？再次生成可能重复计费。')) remember(null)
            }}>解除锁定</button></div>}
        </form>
        <input ref={fileInput} hidden type="file" accept="image/png,image/jpeg,image/webp"
          onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void upload(file, 'upload') }} />
        <input ref={maskInput} hidden type="file" accept="image/png,image/jpeg,image/webp"
          onChange={event => { const file = event.target.files?.[0]; event.target.value = ''; if (file) void upload(file, 'mask') }} />
        <input ref={referenceInput} hidden type="file" aria-label="上传主参考图" accept="image/png,image/jpeg,image/webp"
          onChange={async event => {
            const file = event.target.files?.[0]
            event.target.value = ''
            if (!file || uploading) return
            const version = ++referenceVersion.current
            const id = await uploadReference(file)
            if (id && version === referenceVersion.current && mounted.current) setMainReference(id)
          }} />
      </section>
      <aside className="history-rail" aria-label="最近任务">
        <div className="rail-header">
          {!collapsed && <h2>最近任务</h2>}
          <button className="rail-toggle" aria-expanded={!collapsed} aria-label={collapsed ? '展开任务栏' : '折叠任务栏'}
            title="折叠或展开任务栏" onClick={() => setCollapsed(!collapsed)}>{collapsed ? '‹' : '›'}</button>
        </div>
        {!collapsed && <>
          <div className="thumb-control"><label>缩略图 <select value={thumbSize} onChange={event => setThumbSize(event.target.value as typeof thumbSize)}>
            <option value="small">小</option><option value="medium">中</option><option value="large">大</option></select></label></div>
          <div className="rail-scroll">
            {pollError && <p className="error" role="alert">{pollError}</p>}
            {active.map(job => <div className="job-item" key={job.id}><span className="job-dot" />{jobLabel(job)} · {job.mode === 'analyze' && job.status === 'running' ? '分析中' : statusLabels[job.status]}{job.prompt && <small className="job-prompt">{job.prompt}</small>}</div>)}
            {jobs.filter(job => !isActive(job) && job.status !== 'succeeded').map(job =>
              <div className="job-item" key={job.id} onContextMenu={event => {
                event.preventDefault(); setJobMenu(jobMenu === job.id ? null : job.id)
              }}>{jobLabel(job)} · {statusLabels[job.status]}<small>{errors[job.error_code ?? ''] ?? '任务未完成'}</small>
                {jobMenu === job.id && <button type="button" className="secondary" onClick={() => {
                  if (!window.confirm('从最近任务移除这条失败记录？使用日志会保留。')) return
                  void apiRequest(`/jobs/${job.id}/hide`, { method: 'POST', csrf }).then(() => {
                    setJobs(current => current.filter(item => item.id !== job.id)); setJobMenu(null)
                  }).catch(err => setError(errorText(err)))
                }}>删除记录</button>}
              </div>)}
            <div className={`thumb-list ${thumbSize}`}>
              {results.map(({ asset: item, job, isSource }) => <div className="thumb-card" key={item.id}><button className={'thumb'+(asset?.id === item.id ? ' selected' : '')+(item.unread ? ' unread' : '')}
                onClick={() => void openRecent(item)} aria-pressed={asset?.id === item.id} title={`${job ? jobLabel(job) : '原图'} · ${item.width}×${item.height}`}>
                <img src={thumbnailUrl(item.id)} alt={isSource ? '原图' : '生成结果'} loading="lazy" decoding="async" onError={retryLocalImage} />
                <span className="thumb-detail">{item.unread && <span className="unread-label">未查看</span>}<span className="thumb-dimensions">{item.width} × {item.height}</span>
                  {isSource && <span className="source-label" aria-hidden="true">原图</span>}
                  {job?.prompt && <span className="job-prompt" title={job.prompt}>{job.prompt}</span>}</span>
              </button>{job?.prompt && <button type="button" className="copy-prompt" aria-label="复用提示词" title="复用提示词"
                onClick={() => setPrompt(job.prompt ?? '')}><Icon name="copy" /></button>}
              </div>)}
            </div>
            {!jobs.length && !pollError && <p className="rail-empty">生成的图片将在这里显示。</p>}
          </div>
        </>}
      </aside>
    </div>
    {asset && analysisSource === asset.id && <dialog ref={analysisDialog} className="analysis-dialog"
      aria-modal="true" aria-labelledby="analysis-title" onClose={()=>setAnalysisSource(null)}>
      <h2 id="analysis-title"><Icon name="analyze" />智能分析</h2>
      <p>AI 将识别当前图片中的家具、墙面等可修改区域，并用呼吸点和名称标出位置。</p>
      <p>分析完成后，点击一个点，输入修改要求或上传参考图，再点击「开始渲染」。</p>
      <small>分析期间暂时无法渲染，原图不会被修改。</small>
      <footer>
        <button type="button" className="secondary" onClick={()=>analysisDialog.current?.close()}>取消分析</button>
        <button type="button" disabled={busy || !!activeAnalysis || uploading || !!pending} onClick={analyze}>开始分析</button>
      </footer>
    </dialog>}
    {recordsTab && <RecordsDialog key={recordsTab} tab={recordsTab} session={session}
      onClose={() => setRecordsTab(null)} onRestore={restore} />}
    {stylePicker && <StylePicker key={stylePicker} kind={stylePicker} onClose={() => setStylePicker(null)}
      onSelect={style => {
        setStylePicker(null); setError('')
        if (stylePicker === 'prompt') setPromptStyle(style)
        else void generate(style)
      }} />}
    {preview && preview.body.source_asset_id === asset?.id && <LayoutPreview data={preview.data}
      disabled={generating || !!activeAnalysis || uploading || !!pending || insufficientQuota} close={() => setPreview(null)}
      send={() => { setPreview(null); void queue(preview.body) }} />}
    {cameraOpen && asset && <CameraViewDialog assetId={asset.id} disabled={busy || !!activeAnalysis || uploading || !!pending || insufficientQuota}
      onClose={() => setCameraOpen(false)} onApply={applyCameraView} />}
    {helpOpen && <LessonHub introDone={introDone} toolbar={toolbar} checkpoint={lesson}
      boxDone={boxDone} finishBox={async () => {
        if (boxDone) return
        await apiRequest('/auth/guide/box', { method: 'POST', csrf })
        setBoxDone(true)
      }}
      inpaintDone={inpaintDone} finishInpaint={async () => {
        if (inpaintDone) return
        await apiRequest('/auth/guide/inpaint', { method: 'POST', csrf })
        setInpaintDone(true)
      }}
      close={() => setHelpOpen(false)} intro={() => { setHelpOpen(false); setGuide(0) }}
      save={async checkpoint => {
        if (checkpoint <= lesson) return
        await apiRequest('/auth/guide/annotations', { method: 'POST', csrf, body: { checkpoint } })
        setLesson(previous => Math.max(previous, checkpoint))
      }} />}
    {guide !== null && <WorkspaceGuide step={guide} onStep={setGuide} onFinish={(status, password) => {
      if (status === 'completed') setIntroDone(true)
      setGuide(null)
      if (password) onPanel('password')
      void apiRequest('/auth/guide', { method: 'POST', csrf, body: { status } })
        .catch(() => { if (mounted.current) setError('引导状态未保存，下次登录可能再次显示。可通过右上角问号重试。') })
    }} />}
    {crop && <ReferenceCrop source={crop.source} resolve={area => { crop.resolve(area); setCrop(null) }} />}
    {quotaNotice && guide === null && <div className="quota-notice" role="status">
      <span>剩余额度 {quotaLabel(quota)}，请及时充值。</span>
      <button className="secondary" aria-label="关闭额度提醒" onClick={() => setQuotaNotice(false)}>关闭</button>
    </div>}
  </div>
}
