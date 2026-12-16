import { defineStore } from 'pinia'
import { computed, ref } from 'vue'
import { sessionApi, type Segment, type TurnMode, type TurnResult } from '../api/endpoints/session'
import type { ApiError } from '../api/http'

export interface DisplaySegment {
  seq: number
  storyMin: number
  segment: Segment
}

export const useStoryStore = defineStore('story', () => {
  const sessionId = ref('')
  const title = ref('')
  const protagonistId = ref('')
  const storyLabel = ref('第1天 00:00')
  const segments = ref<DisplaySegment[]>([])
  const sending = ref(false)
  const error = ref('')
  const lastMeta = ref<TurnResult | null>(null)

  const isEmpty = computed(() => segments.value.length === 0)

  function reset() {
    sessionId.value = ''
    title.value = ''
    protagonistId.value = ''
    segments.value = []
    storyLabel.value = '第1天 00:00'
    error.value = ''
    lastMeta.value = null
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
  }

  async function send(input: string, mode: TurnMode = 'player') {
    const text = input.trim()
    if (!text || !sessionId.value || sending.value) return
    sending.value = true
    error.value = ''
    try {
      const result = await sessionApi.turn(sessionId.value, text, undefined, mode)
      lastMeta.value = result
      storyLabel.value = result.story_label
      // 时间跳变按「这一轮走完后的时刻」记，时间水印才能显示「过去了多久」
      merge(
        result.segments.map((segment, i) => ({
          seq: result.seq_from + i,
          storyMin: result.story_time.total_minutes,
          segment,
        })),
      )
    } catch (e) {
      error.value = (e as ApiError).message ?? '生成失败'
    } finally {
      sending.value = false
    }
  }

  return {
    sessionId, title, protagonistId, storyLabel, segments, sending, error, lastMeta,
    isEmpty, load, send, reset,
  }
})
