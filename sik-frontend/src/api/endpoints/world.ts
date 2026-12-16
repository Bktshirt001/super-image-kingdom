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

export const worldApi = {
  list: () => http.get<never, { items: WorldRow[]; count: number }>('/worlds'),
}
