import { http } from '../http'

export interface LLMProfile {
  name: string
  provider: 'openai_compat' | 'gemini'
  base_url: string
  api_key: string
  model: string
  supports_json_mode: boolean
  max_tokens: number
  temperature: number
}

export interface LLMSettings {
  configured: boolean
  profile: LLMProfile | null
  mode: string
  has_key: boolean
}

export interface LLMTestResult {
  ok: boolean
  provider?: string
  model?: string
  reply?: string
  demo?: boolean
  error?: string
}

export interface EngineInfo {
  hot_window_min: number
  turn_token_budget: number
  queue_backend: string
  data_dir: string
  db_path: string
  embedding_model?: string
}

export const settingsApi = {
  llm: () => http.get<never, LLMSettings>('/settings/llm'),
  saveLlm: (profile: LLMProfile) =>
    http.put<never, { ok: boolean; mode: string; has_key: boolean; api_key: string }>(
      '/settings/llm',
      profile,
    ),
  testLlm: () => http.post<never, LLMTestResult>('/settings/llm/test'),
  engine: () => http.get<never, EngineInfo>('/settings/engine'),
}
