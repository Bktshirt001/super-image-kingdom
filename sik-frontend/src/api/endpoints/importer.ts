import { http } from '../http'

export interface ImportedCardRow {
  file: string
  ok?: boolean
  card_id?: string
  name?: string
  format?: string
  duplicate?: boolean
  moved_from?: string | null
  error?: string
  message?: string
}

export interface ImportIssue {
  file: string
  code: string
  message: string
}

export interface ImportSkipped {
  file: string
  reason: string
}

export interface ZipImportResult {
  ok?: boolean
  kind: 'world' | 'cards'
  world_id: string
  world_created: boolean
  world_overwritten: boolean
  world: {
    world_id: string
    name: string
    file_count: number
    entry_count: number
    core_count: number
    card_count: number
    updated_at: string
  } | null
  md_imported: { file: string; entry_count: number }[]
  cards: ImportedCardRow[]
  skipped: ImportSkipped[]
  errors: ImportIssue[]
  zip: { filename: string; wrapper: string; file_count: number }
}

export interface ZipPreviewMdItem {
  file: string
  name: string
  ok: boolean
  entry_count?: number
  error?: string | null
}

export interface ZipPreviewCardItem {
  file: string
  ok: boolean
  card_id?: string
  name?: string
  format?: string
  identity?: string
  has_avatar?: boolean
  duplicate?: boolean
  moved_from?: string | null
  error?: string | null
  message?: string
}

export interface ZipPreview {
  kind: 'world' | 'cards'
  world_id: string
  world_name: string
  world_exists: boolean
  overwrite: boolean
  world_config: {
    name: string
    default_scene: string
    style: string
    demo_cards: string[]
  } | null
  md: ZipPreviewMdItem[]
  cards: ZipPreviewCardItem[]
  skipped: ImportSkipped[]
  errors: ImportIssue[]
  zip: { filename: string; wrapper: string; file_count: number }
}

export type ZipImportTaskStatus =
  | 'queued'
  | 'running'
  | 'ready'
  | 'committing'
  | 'done'
  | 'failed'

export interface ZipImportTask {
  ok?: boolean
  task_id: string
  filename: string
  status: ZipImportTaskStatus
  stage: string
  progress: number
  files_total: number
  files_done: number
  error: string | null
  error_code: string | null
  preview: ZipPreview | null
  result: ZipImportResult | null
}

export interface ZipImportOptions {
  world_id?: string
  target_world?: string
  overwrite?: boolean
}

function formOf(file: File, opts: ZipImportOptions): FormData {
  const form = new FormData()
  form.append('file', file)
  if (opts.world_id) form.append('world_id', opts.world_id)
  if (opts.target_world) form.append('target_world', opts.target_world)
  form.append('overwrite', opts.overwrite ? 'true' : 'false')
  return form
}

export const importerApi = {
  /** 同步解包导入（旧接口，保留兼容） */
  importZip: (file: File, opts: ZipImportOptions = {}) =>
    http.post<never, ZipImportResult>('/import/zip', formOf(file, opts)),
  /** 上传并后台分析，返回导入任务（含 task_id），轮询 task() */
  previewZip: (file: File, opts: ZipImportOptions = {}) =>
    http.post<never, ZipImportTask>('/import/zip/preview', formOf(file, opts)),
  /** 查询导入任务状态 / 预览 / 结果 */
  task: (taskId: string) =>
    http.get<never, ZipImportTask>(`/import/zip/tasks/${encodeURIComponent(taskId)}`),
  /** 确认导入：后台执行，返回提交中的任务，轮询 task() 到 done */
  commitZip: (payload: {
    task_id: string
    world_id?: string
    target_world?: string
    overwrite?: boolean
  }) => http.post<never, ZipImportTask>('/import/zip/commit', payload),
}
