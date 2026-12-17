import { http } from '../http'

export interface WorldRow {
  world_id: string
  name: string
  file_count: number
  entry_count: number
  core_count: number
  card_count: number
  updated_at: string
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

export interface WorldDerived {
  wid: string
  world_id: string
  session_id: string
  branch_id: string
  source_node_id: string
  parent_topic: string
  summary: string
  confidence: number
  source: string
  importance: number
  tags: string[]
  conflict_check: string
  status: string
  created_at_min: number
}

export interface WorldDetail {
  world_id: string
  name: string
  default_scene: string
  style: string
  demo_cards: string[]
  entries: WorldEntry[]
}

export const worldApi = {
  list: () => http.get<never, { items: WorldRow[]; count: number }>('/worlds'),
  get: (worldId: string) => http.get<never, WorldDetail>(`/worlds/${worldId}`),
  create: (world_id: string, name = '') =>
    http.post<never, { ok: boolean; world: WorldRow }>('/worlds', { world_id, name }),
  update: (
    worldId: string,
    body: { name?: string; default_scene?: string; style?: string; demo_cards?: string[] },
  ) => http.put<never, { ok: boolean; world: WorldDetail }>(`/worlds/${worldId}`, body),
  derived: (
    worldId: string,
    filters?: { status?: string; source?: string; session_id?: string },
  ) =>
    http.get<never, { ok: boolean; items: WorldDerived[]; count: number }>(
      `/worlds/${worldId}/derived`,
      { params: filters && Object.keys(filters).length ? filters : undefined },
    ),
  reviewDerived: (worldId: string, derivedId: string, action: 'adopt' | 'reject' | 'pending') =>
    http.post<never, { ok: boolean; item: WorldDerived }>(
      `/worlds/${worldId}/derived/${derivedId}/review`,
      { action },
    ),
  writebackDerived: (worldId: string, derivedId: string) =>
    http.post<
      never,
      { ok: boolean; world_id: string; wid: string; file: string; title: string; entry_count: number }
    >(`/worlds/${worldId}/derived/${derivedId}/writeback`),
  removeDerived: (worldId: string, derivedId: string) =>
    http.delete<never, { ok: boolean; world_id: string; wid: string; deleted: boolean }>(
      `/worlds/${worldId}/derived/${derivedId}`,
    ),
  importMd: (worldId: string, file: File, overwrite = false) => {
    const form = new FormData()
    form.append('file', file)
    form.append('overwrite', overwrite ? 'true' : 'false')
    return http.post<never, { ok: boolean; world_id: string; file: string; entry_count: number }>(
      `/worlds/${worldId}/import`,
      form,
    )
  },
  exportUrl: (worldId: string) => `/api/worlds/${encodeURIComponent(worldId)}/export`,
  remove: (worldId: string) =>
    http.delete<
      never,
      {
        ok: boolean
        world_id: string
        files_removed: number
        cards_removed: number
        cards_deleted: number
        sessions_deleted: number
        derived_deleted: number
      }
    >(`/worlds/${worldId}`),
}
