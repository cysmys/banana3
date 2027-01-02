export interface User {
  admin_note?: string
  credit_cny?: string
  id: string
  username: string
  role: 'admin' | 'user'
  enabled: boolean
  created_at: number
  has_api_key?: boolean
  provider_key_source?: 'shared' | 'individual' | 'admin'
  provider_configured?: boolean
  can_copy_password?: boolean
  guide_status?: 'new' | 'skipped' | 'completed'
  annotation_lesson?: number
  inpaint_lesson_done?: boolean
  box_lesson_done?: boolean
}

export interface Session {
  user: User
  csrf_token: string
}

interface ErrorBody {
  error?: { code?: string; message?: string; request_id?: string }
}

export class ApiError extends Error {
  constructor(message: string, readonly code: string, readonly status: number, readonly requestId?: string) {
    super(message)
    this.name = 'ApiError'
  }
}

export async function apiRequest<T>(
  path: string,
  options: { method?: 'GET' | 'POST' | 'PATCH'; body?: unknown; file?: Blob; csrf?: string;
    idempotencyKey?: string; authenticated?: boolean; signal?: AbortSignal; activity?: boolean } = {},
): Promise<T> {
  const headers: Record<string, string> = {}
  if (options.body !== undefined) headers['Content-Type'] = 'application/json'
  if (options.file) headers['Content-Type'] = options.file.type
  if (options.csrf) headers['X-CSRF-Token'] = options.csrf
  if (options.activity) headers['X-Workbench-Active'] = '1'
  if (options.idempotencyKey) headers['Idempotency-Key'] = options.idempotencyKey
  let response: Response
  try {
    response = await fetch(`/api${path}`, {
      method: options.method ?? 'GET',
      credentials: 'same-origin',
      headers,
      body: options.file ?? (options.body === undefined ? undefined : JSON.stringify(options.body)),
      signal: options.signal,
    })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError('无法连接服务，请检查后端是否已启动。', 'network_error', 0)
  }
  let body: unknown
  try {
    body = await response.json()
  } catch {
    throw new ApiError('服务返回了无法识别的响应。', 'invalid_response', response.status)
  }
  if (!response.ok) {
    const detail = (body as ErrorBody | null)?.error
    if (response.status === 401 && (options.csrf || options.authenticated)) window.dispatchEvent(new Event('session-expired'))
    throw new ApiError(detail?.message ?? '请求失败。', detail?.code ?? 'http_error', response.status, detail?.request_id)
  }
  return body as T
}
export function requestKey() {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('')
}
