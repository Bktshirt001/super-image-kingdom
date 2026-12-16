import { http } from '../http'

export interface SnapshotRow {
  node_id: string
  story_min: number
  story_label: string
  action_type: string
  status: string
  has_snapshot: boolean
  character_count: number
  created_at: string
}

export interface SnapshotDetail {
  node_id: string
  story_time: { total_minutes: number }
  memory_digest: string
  event_ids: string[]
  character_states: Record<string, unknown>
  area_graph_version: number
  character_areas: Record<string, string>
  derived_world_ids: string[]
  hot_tail: unknown[]
  created_at: string
}

export interface ForkResult {
  ok: boolean
  session_id: string
  title: string
  node_id: string
  source_session_id: string
  story_min: number
  story_label: string
  nodes_copied: number
  segments_copied: number
  characters_copied: number
  events_copied: number
}

export interface RewindResult {
  ok: boolean
  mode: string
  node_id: string
  branch_id: string
  story_time: { total_minutes: number }
  deprecated_count: number
}

export const snapshotApi = {
  list: (sid: string, limit = 200) =>
    http.get<never, { ok: boolean; items: SnapshotRow[] }>(`/sessions/${sid}/snapshots`, {
      params: { limit },
    }),
  get: (nodeId: string) =>
    http.get<never, { ok: boolean; snapshot: SnapshotDetail }>(`/snapshots/${nodeId}`),
  fork: (nodeId: string, title?: string) =>
    http.post<never, ForkResult>(`/snapshots/${nodeId}/fork`, { title: title ?? null }),
  rewind: (nodeId: string, mode: 'view' | 'replay' | 'fork') =>
    http.post<never, RewindResult>(`/snapshots/${nodeId}/rewind`, { mode }),
}
