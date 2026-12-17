import { http } from '../http'

export interface StoryTime {
  total_minutes: number
}

export interface SessionRow {
  session_id: string
  title: string
  world_id: string | null
  protagonist_id: string | null
  story_min: number
  branch_id: string
  state: string
  created_at: string
  updated_at: string
}

export interface SessionDetail {
  session: SessionRow
  story_time: StoryTime
  story_label: string
  segment_count: number
}

export interface NarrativeSegment {
  type: 'narrative'
  content: string
  duration: number
  time_weight: number
}

export interface SpeechSegment {
  type: 'speech'
  char_id: string
  name: string
  avatar_ref: string | null
  action: string | null
  text: string
  duration: number
  time_weight: number
}

export type Segment = NarrativeSegment | SpeechSegment

export interface StoredSegment {
  seg_id: string
  seq: number
  story_min: number
  node_id: string | null
  segment: Segment
}

export interface TickInfo {
  minutes: number
  heard_areas: string[]
  offscreen: { area_id: string; area_name: string; segments: number; event_id: string }[]
  offscreen_count: number
  heard_segments: number
}

export interface TurnResult {
  node_id: string
  story_time: StoryTime
  story_label: string
  period: string
  duration_min: number
  duration_source: 'player_declared' | 'llm_estimated' | 'rule_default' | 'fallback' | string
  duration_note?: string
  segments: Segment[]
  total_duration: number
  dropped: string[]
  seq_from: number
  seq_to: number
  llm: { provider: string; model: string; prompt_tokens_est: number }
  signal?: string
  chain_count?: number
  hit_hard_limit?: boolean
  tick?: TickInfo
  growth?: GrowthItem[]
}

export interface GrowthItem {
  char_id: string
  name: string
  relation_score: number
  relation_delta: number
  mood: string
  holdings: string[]
}

export interface TimelineNode {
  node_id: string
  parent_id: string | null
  branch_id: string
  story_min: number
  story_label: string
  action_type: string
  duration_min: number
  status: string
}

export type TurnMode = 'player' | 'auto'

export interface SessionEvent {
  event_id: string
  time_mark: number
  story_label: string
  summary: string
  importance: number
  tags: string[]
  participants: string[]
  memory_level: string
  status: string
  offscreen: boolean
}

export interface CharacterStatus {
  char_id: string
  card_id?: string | null
  name: string
  identity: string
  tier: string
  relation: string
  relation_score: number
  mood: string
  holdings: string[]
  area_id: string | null
  appear_count: number
  last_speech_min: number | null
  status: string
  is_protagonist: boolean
}

export interface SaveCounts {
  nodes: number
  segments: number
  snapshots: number
  characters: number
  character_areas: number
  events: number
  derived: number
  area_graphs: number
}

export interface SaveImportedCard {
  file: string
  card_id: string
  name: string
  duplicate: boolean
  moved_from?: string | null
}

export interface SaveCardError {
  file: string
  code: string
  message: string
}

export interface SaveImportResult {
  ok: boolean
  session_id: string
  title: string
  world_id: string
  world_created: boolean
  source_session_id: string
  source_filename: string
  counts: SaveCounts
  cards_imported: SaveImportedCard[]
  card_errors: SaveCardError[]
  warnings: string[]
}

export const sessionApi = {
  create: (payload: {
    title?: string
    demo?: boolean
    world_id?: string | null
    cards?: string[]
    opening?: boolean
  }) => http.post<never, SessionRow>('/sessions', payload),
  list: (worldId?: string) =>
    http.get<never, SessionRow[]>('/sessions', {
      params: worldId ? { world_id: worldId } : undefined,
    }),
  detail: (id: string) => http.get<never, SessionDetail>(`/sessions/${id}`),
  remove: (id: string) => http.delete<never, { ok: boolean }>(`/sessions/${id}`),
  turn: (id: string, input: string, scene?: string, mode: TurnMode = 'player') =>
    http.post<never, TurnResult>(`/sessions/${id}/turn`, { input, scene, mode }),
  tick: (id: string, minutes?: number, scene?: string) =>
    http.post<never, TurnResult>(`/sessions/${id}/tick`, { minutes, scene }),
  cancel: (id: string) =>
    http.post<never, { ok: boolean; cancelled: boolean }>(`/sessions/${id}/cancel`, {}),
  segments: (id: string, sinceSeq = 0) =>
    http.get<never, { items: StoredSegment[]; story_time: StoryTime }>(
      `/sessions/${id}/segments`,
      { params: { since_seq: sinceSeq } },
    ),
  timeline: (id: string) =>
    http.get<never, { items: TimelineNode[] }>(`/sessions/${id}/timeline`),
  events: (id: string, keyword = '') =>
    http.get<never, { ok: boolean; items: SessionEvent[]; count: number }>(
      `/sessions/${id}/events`,
      { params: keyword ? { keyword } : undefined },
    ),
  suggestions: (id: string, scene?: string) =>
    http.post<never, { ok: boolean; items: string[] }>(`/sessions/${id}/suggestions`, { scene }),
  characters: (id: string) =>
    http.get<never, { ok: boolean; items: CharacterStatus[]; count: number }>(
      `/sessions/${id}/characters`,
    ),
  exportUrl: (id: string) => `/api/sessions/${encodeURIComponent(id)}/export`,
  importSave: (file: File, targetWorld?: string) => {
    const form = new FormData()
    form.append('file', file)
    if (targetWorld) form.append('target_world', targetWorld)
    return http.post<never, SaveImportResult>('/sessions/import', form)
  },
}
