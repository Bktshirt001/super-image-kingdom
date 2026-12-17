import { http } from '../http'

export interface SikCardMeta {
  card_id: string
  name: string
  sha256: string
  file_path: string
  source: string
  origin_ref: Record<string, unknown> | null
  tags: string[]
  world_id: string
  created_at: string
  has_avatar?: boolean
}

export interface SikMeta {
  card_id: string
  name: string
  aliases?: string[]
  tags?: string[]
  created?: string
  source?: string
  source_ref?: Record<string, unknown> | null
  fingerprint?: string
  needs_review?: boolean
}

export interface SikProfile {
  identity: string
  appearance: string
  personality: string
  speech_style: string
  relation_to_user: string
  first_scene: string
  key_details: string | string[]
  talkativeness: number
}

export interface SikOpening {
  first_mes: string
  mes_example: string
}

export interface SikLore {
  title: string
  keys: string[]
  content: string
  enabled: boolean
  priority: number
}

export interface SikCard {
  schema: string
  schema_version: string
  meta: SikMeta
  profile: SikProfile
  opening: SikOpening
  lore: SikLore[]
  assets: { avatar?: string | null; extra?: string[] }
}

export const sikApi = {
  list: (q = '', worldId?: string) =>
    http.get<never, { items: SikCardMeta[]; count: number; dir: string }>('/sik', {
      params: worldId ? { q, world_id: worldId } : { q },
    }),
  get: (id: string) => http.get<never, { ok: boolean; card: SikCard; path: string }>(`/sik/${id}`),
  importFile: (file: File, worldId = 'demo') => {
    const form = new FormData()
    form.append('file', file)
    form.append('world_id', worldId)
    return http.post<never, { ok: boolean; card: SikCardMeta }>('/sik/import', form)
  },
  remove: (id: string) => http.delete<never, { ok: boolean }>(`/sik/${id}`),
}

/** 酒馆卡转换（PNG chara/ccv3、JSON、charx）：上传 → 轮询任务 → 确认入库 */
export interface ConverterTaskPreview {
  format?: string
  keyword?: string | null
  filename?: string
  card?: SikCard
}

export interface ConverterTask {
  ok: boolean
  task_id: string
  filename: string
  status: string
  error_code: string | null
  preview: ConverterTaskPreview | null
  created_at?: string
}

export interface ConverterCommitBody {
  task_id: string
  world_id?: string
  edits?: Record<string, unknown>
  avatar_new?: boolean
}

export const converterApi = {
  upload: (file: File) => {
    const form = new FormData()
    form.append('file', file)
    return http.post<never, ConverterTask>('/converter/upload', form)
  },
  task: (taskId: string) =>
    http.get<never, ConverterTask>(`/converter/tasks/${encodeURIComponent(taskId)}`),
  commit: (body: ConverterCommitBody) =>
    http.post<never, { ok: boolean; card: SikCardMeta; duplicate: boolean }>('/converter/commit', body),
}
