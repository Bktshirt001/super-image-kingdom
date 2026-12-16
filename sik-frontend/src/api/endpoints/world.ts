import { http } from '../http'

export interface WorldRow {
  world_id: string
  name: string
  file_count: number
  entry_count: number
  core_count: number
  card_count: number
  updated_at: string
  builtin?: boolean
}

export interface WorldEntry {
  entry_id: string
  file: string
  title: string
  importance: number
  tags: string[]
  summary: string
  body: string
}

export const worldApi = {
  list: () => http.get<never, { items: WorldRow[]; count: number }>('/worlds'),
  get: (worldId: string) =>
    http.get<never, { world_id: string; entries: WorldEntry[] }>(`/worlds/${worldId}`),
  create: (world_id: string, name = '') =>
    http.post<never, { ok: boolean; world: WorldRow }>('/worlds', { world_id, name }),
  importMd: (worldId: string, file: File, overwrite = false) => {
    const form = new FormData()
    form.append('file', file)
    form.append('overwrite', overwrite ? 'true' : 'false')
    return http.post<never, { ok: boolean; world_id: string; file: string; entry_count: number }>(
      `/worlds/${worldId}/import`,
      form,
    )
  },
}
