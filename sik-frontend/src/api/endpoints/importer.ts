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
  ok: boolean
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

export const importerApi = {
  /** 上传 .zip：世界包（md / world.json）或角色卡包，后端自动判定 */
  importZip: (
    file: File,
    opts: { world_id?: string; target_world?: string; overwrite?: boolean } = {},
  ) => {
    const form = new FormData()
    form.append('file', file)
    if (opts.world_id) form.append('world_id', opts.world_id)
    if (opts.target_world) form.append('target_world', opts.target_world)
    form.append('overwrite', opts.overwrite ? 'true' : 'false')
    return http.post<never, ZipImportResult>('/import/zip', form)
  },
}
