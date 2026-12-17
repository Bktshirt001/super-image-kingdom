import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { sessionApi, type CharacterStatus, type Segment, type TurnMode, type TurnResult } from '../api/endpoints/session'
import type { ApiError } from '../api/http'
import { buildPlayerSpeech, type PlayerSpeech } from '../utils/playerSpeech'

export interface DisplaySegment {
  seq: number
  storyMin: number
  segment: Segment
}

/** 正在流式生成中的一块草稿（还没落库，生成完成后会被正式片段替换） */
export interface DraftBlock {
  key: string
  kind: 'narrative' | 'speech' | 'tick'
  round: number
  area?: string
  items: Record<string, unknown>[]
}

export interface DraftPayload {
  kind?: string
  round?: number
  area_id?: string
  area_name?: string
  items?: unknown[]
}

export const useStoryStore = defineStore('story', () => {
  const sessionId = ref('')
  const title = ref('')
  const protagonistId = ref('')
  const storyLabel = ref('第1天 00:00')
  const segments = ref<DisplaySegment[]>([])
  const sending = ref(false)
  const busyKind = ref<'' | 'chat' | 'tick'>('')
  const error = ref('')
  const lastMeta = ref<TurnResult | null>(null)
  const drafts = ref<DraftBlock[]>([])
  /** 本轮是否收到过 WS 草稿（收到就说明页面能实时看到生成，不用再回放一遍） */
  const draftsSeen = ref(0)
  /** 玩家刚发出去、后端还没回话时的即时气泡 */
  const pending = ref<PlayerSpeech | null>(null)
  /** 推荐回答项：玩家可以点一下填进输入框 */
  const suggestions = ref<string[]>([])
  const suggestionsLoading = ref(false)
  let suggestionSeq = 0
  /** 角色状态面板：关系、情绪、持有物（每轮生成后刷新） */
  const characters = ref<CharacterStatus[]>([])
  const charactersLoading = ref(false)
  let characterSeq = 0

  const isEmpty = computed(() => segments.value.length === 0)

  function reset() {
    sessionId.value = ''
    title.value = ''
    protagonistId.value = ''
    segments.value = []
    storyLabel.value = '第1天 00:00'
    error.value = ''
    lastMeta.value = null
    drafts.value = []
    draftsSeen.value = 0
    pending.value = null
    suggestionSeq += 1
    suggestions.value = []
    suggestionsLoading.value = false
    characterSeq += 1
    characters.value = []
    charactersLoading.value = false
  }

  async function loadCharacters() {
    const sid = sessionId.value
    if (!sid) return
    const token = ++characterSeq
    charactersLoading.value = true
    try {
      const res = await sessionApi.characters(sid)
      if (token === characterSeq && sid === sessionId.value) {
        characters.value = Array.isArray(res.items) ? res.items : []
      }
    } catch {
      // 角色状态拿不到不影响主线阅读
    } finally {
      if (token === characterSeq) charactersLoading.value = false
    }
  }

  async function loadSuggestions() {
    const sid = sessionId.value
    if (!sid) return
    const token = ++suggestionSeq
    suggestionsLoading.value = true
    try {
      const res = await sessionApi.suggestions(sid)
      if (token === suggestionSeq && sid === sessionId.value) {
        suggestions.value = Array.isArray(res.items) ? res.items : []
      }
    } catch {
      if (token === suggestionSeq) suggestions.value = []
    } finally {
      if (token === suggestionSeq) suggestionsLoading.value = false
    }
  }

  /** 收到 WebSocket 的 draft 事件：替换光标所在的那一块，保留其它块 */
  function applyDraft(payload: DraftPayload) {
    const kind: DraftBlock['kind'] =
      payload.kind === 'speech' ? 'speech' : payload.kind === 'tick' ? 'tick' : 'narrative'
    const round = Number(payload.round ?? 1)
    const key = `${kind}:${payload.area_id ?? ''}:${round}`
    const block: DraftBlock = {
      key,
      kind,
      round,
      area: payload.area_name,
      items: Array.isArray(payload.items) ? (payload.items as Record<string, unknown>[]) : [],
    }
    const index = drafts.value.findIndex((b) => b.key === key)
    if (index >= 0) drafts.value.splice(index, 1, block)
    else drafts.value.push(block)
    draftsSeen.value += 1
  }

  function clearDrafts() {
    drafts.value = []
  }

  /** 刷新 / 断线补齐都走这里：按 seq 去重后合并，保证不重复渲染 */
  function merge(incoming: DisplaySegment[]) {
    const seen = new Set(segments.value.map((s) => s.seq))
    for (const item of incoming) {
      if (seen.has(item.seq)) continue
      segments.value.push(item)
      seen.add(item.seq)
    }
    segments.value.sort((a, b) => a.seq - b.seq)
  }

  async function load(id: string) {
    reset()
    sessionId.value = id
    const detail = await sessionApi.detail(id)
    title.value = detail.session.title
    protagonistId.value = detail.session.protagonist_id ?? ''
    storyLabel.value = detail.story_label
    const page = await sessionApi.segments(id, 0)
    merge(page.items.map((s) => ({ seq: s.seq, storyMin: s.story_min, segment: s.segment })))
    void loadSuggestions()
    void loadCharacters()
  }

  async function send(input: string, mode: TurnMode = 'player') {
    const text = input.trim()
    if (!text || !sessionId.value || sending.value) return
    sending.value = true
    busyKind.value = 'chat'
    error.value = ''
    clearDrafts()
    pending.value = buildPlayerSpeech(text)
    try {
      const result = await sessionApi.turn(sessionId.value, text, undefined, mode)
      lastMeta.value = result
      storyLabel.value = result.story_label
      pending.value = null
      // 时间跳变按「这一轮走完后的时刻」记，时间水印才能显示「过去了多久」
      merge(
        result.segments.map((segment, i) => ({
          seq: result.seq_from + i,
          storyMin: result.story_time.total_minutes,
          segment,
        })),
      )
      void loadSuggestions()
      void loadCharacters()
    } catch (e) {
      pending.value = null
      const err = e as ApiError
      error.value = err.code === 'E_TURN_CANCELLED' ? '已停止生成' : err.message ?? '生成失败'
    } finally {
      sending.value = false
      busyKind.value = ''
      clearDrafts()
    }
  }

  /** 玩家不说话，让世界自己过一段时间：NPC 自主活动，只把「听得见」的片段交给你 */
  async function tick(minutes?: number) {
    if (!sessionId.value || sending.value) return
    sending.value = true
    busyKind.value = 'tick'
    error.value = ''
    clearDrafts()
    try {
      const result = await sessionApi.tick(sessionId.value, minutes)
      lastMeta.value = result
      storyLabel.value = result.story_label
      merge(
        result.segments.map((segment, i) => ({
          seq: result.seq_from + i,
          storyMin: result.story_time.total_minutes,
          segment,
        })),
      )
      void loadSuggestions()
      void loadCharacters()
    } catch (e) {
      const err = e as ApiError
      error.value = err.code === 'E_TURN_CANCELLED' ? '已停止生成' : err.message ?? '时间流逝失败'
    } finally {
      sending.value = false
      busyKind.value = ''
      clearDrafts()
    }
  }

  /** 让后端停掉正在跑的生成（玩家轮 / tick / 自动链）；等待中的请求会以 E_TURN_CANCELLED 返回 */
  async function cancel() {
    const sid = sessionId.value
    if (!sid || !sending.value) return
    try {
      await sessionApi.cancel(sid)
    } catch (e) {
      error.value = (e as ApiError).message ?? '停止失败'
    }
  }

  return {
    sessionId, title, protagonistId, storyLabel, segments, sending, busyKind, error, lastMeta,
    drafts, draftsSeen, pending, suggestions, suggestionsLoading, characters, charactersLoading, isEmpty,
    load, send, tick, cancel, reset, applyDraft, clearDrafts, loadSuggestions, loadCharacters,
  }
})
