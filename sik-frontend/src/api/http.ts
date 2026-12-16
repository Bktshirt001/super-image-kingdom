import axios from 'axios'

export interface ApiError {
  code: string
  message: string
  detail?: string
  status?: number
}

export const http = axios.create({
  baseURL: '/api',
  timeout: 30_000,
})

http.interceptors.response.use(
  (res) => res.data,
  (err) => {
    const body = err?.response?.data
    const normalized: ApiError = {
      code: body?.code ?? `E_HTTP_${err?.response?.status ?? 0}`,
      message: body?.message ?? err?.message ?? '请求失败',
      detail: body?.detail,
      status: err?.response?.status,
    }
    return Promise.reject(normalized)
  },
)

export interface MetaInfo {
  app: string
  version: string
  schema_version: number
  migrations_applied: number
  db_path: string
  data_dir: string
  queue_backend: string
  engine: { hot_window_min: number; turn_token_budget: number }
  counts: Record<string, number>
}

export const api = {
  health: () => http.get<never, { ok: boolean; version: string }>('/health'),
  meta: () => http.get<never, MetaInfo>('/meta'),
  sessions: () => http.get<never, unknown[]>('/sessions'),
}
