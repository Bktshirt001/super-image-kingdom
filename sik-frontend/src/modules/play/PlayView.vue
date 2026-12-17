<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import NarrativeBlock from '../../components/NarrativeBlock.vue'
import SpeechBubble from '../../components/SpeechBubble.vue'
import type { Segment } from '../../api/endpoints/session'
import { useStoryStore, type DraftPayload } from '../../stores/story'
import { connectSessionSocket } from '../../composables/useSessionSocket'

const route = useRoute()
const router = useRouter()
const store = useStoryStore()

const draft = ref('')
const scroller = ref<HTMLElement | null>(null)
const composer = ref<HTMLTextAreaElement | null>(null)
const loadError = ref('')
const mode = ref<'player' | 'auto'>('player')
const tickMinutes = ref(120)
const showCast = ref(false)
/** 每轮玩家发言后，自动让世界流逝一段（记在本地） */
const autoTick = ref(false)
try {
  autoTick.value = window.localStorage.getItem('sik.autoTick') === '1'
} catch {
  // 隐私模式等拿不到 localStorage 时保持默认关闭
}
watch(autoTick, (on) => {
  try {
    window.localStorage.setItem('sik.autoTick', on ? '1' : '0')
  } catch {
    // 忽略
  }
})

const RELATION_LABEL: Record<number, string> = {
  [-2]: '敌视',
  [-1]: '戒备',
  0: '陌生',
  1: '友善',
  2: '信赖',
}

function relationLabel(score: number) {
  return RELATION_LABEL[score] ?? '陌生'
}

/** 本轮角色成长变化（关系 / 情绪 / 持有物） */
const growthLine = computed(() => {
  const items = store.lastMeta?.growth ?? []
  if (!items.length) return ''
  const parts: string[] = []
  for (const g of items) {
    const bits: string[] = []
    if (g.relation_delta) bits.push(`关系${g.relation_delta > 0 ? '+' : ''}${g.relation_delta}`)
    if (g.mood) bits.push(`情绪 ${g.mood}`)
    if (g.holdings?.length) bits.push(`带着 ${g.holdings.join('、')}`)
    if (bits.length) parts.push(`${g.name}：${bits.join('，')}`)
  }
  return parts.length ? `角色变化 · ${parts.join(' ｜ ')}` : ''
})

const SOURCE_LABEL: Record<string, string> = {
  player_declared: '按你说的时长',
  llm_estimated: '模型推断的时长',
  rule_default: '按动作默认时长',
  fallback: '兜底时长',
  time_passed: '时间流逝',
}

/** 本轮时间流逝的来源（悬停可见），让玩家知道钟是怎么走的 */
const tickHint = computed(() => {
  const meta = store.lastMeta
  if (!meta) return ''
  const label = SOURCE_LABEL[meta.duration_source] ?? meta.duration_source
  return meta.duration_note ? `${label}：${meta.duration_note}` : label
})

/** 自动模式下，提醒玩家 NPC 会连续接话、下一轮带本轮上下文 */
const autoHint = computed(() => {
  if (mode.value !== 'auto') return ''
  const meta = store.lastMeta
  const bits: string[] = []
  if (meta?.chain_count) bits.push(`上一轮接了 ${meta.chain_count} 轮`)
  if (meta?.hit_hard_limit) bits.push('已达单轮上限')
  const tail = bits.length ? `（${bits.join('，')}）` : ''
  return `自动模式：NPC 会连续接话直到停下，下一轮会带上这一轮的剧情作为上下文${tail}`
})

/** 跳过一段时间之后，告诉玩家「听见了什么、错过了什么」 */
const tickSummary = computed(() => {
  const tick = store.lastMeta?.tick
  if (!tick) return ''
  const heard = tick.heard_segments ? `你听见了 ${tick.heard_segments} 段动静` : '这段时间没有人打扰你'
  const missed = tick.offscreen_count
    ? `；别处发生的事你不在场，已记入记忆（${tick.offscreen_count} 处）`
    : ''
  return `${heard}${missed}`
})

function clockLabel(totalMin: number) {
  const day = Math.floor(totalMin / 1440) + 1
  const rest = totalMin % 1440
  const pad = (n: number) => String(n).padStart(2, '0')
  return `第${day}天 ${pad(Math.floor(rest / 60))}:${pad(rest % 60)}`
}

function spanLabel(delta: number) {
  if (delta < 60) return `${delta} 分钟`
  const hours = Math.floor(delta / 60)
  const mins = delta % 60
  return mins ? `${hours} 小时 ${mins} 分钟` : `${hours} 小时`
}

/** 时间水印：时间跳变的那一条前面插一条「过去了多久」 */
type Row = { seq: number; segment: Segment; mark: string }

const rows = computed<Row[]>(() => {
  const out: Row[] = []
  let prev: number | null = null
  for (const item of store.segments) {
    let mark = ''
    if (prev === null || item.storyMin !== prev) {
      const label = clockLabel(item.storyMin)
      mark = prev === null || item.storyMin <= prev
        ? label
        : `${label} · 过去了 ${spanLabel(item.storyMin - prev)}`
      prev = item.storyMin
    }
    out.push({ seq: item.seq, segment: item.segment, mark })
  }
  return out
})

/**
 * 缓冲后逐字回放：整轮结果先缓存在 store 里，再按顺序、匀速地把字吐出来，
 * 这样旁白与台词的顺序稳定、出字也齐整。
 */
const reveal = ref<{ seqs: number[]; position: number; chars: number; step: number } | null>(null)
const revealing = computed(() => reveal.value !== null)
const busy = computed(() => store.sending || revealing.value)
let revealTimer: number | null = null

const REVEAL_INTERVAL_MS = 30

function segmentLength(segment: Segment) {
  return segment.type === 'narrative' ? segment.content.length : segment.text.length
}

function stopRevealTimer() {
  if (revealTimer !== null) {
    window.clearInterval(revealTimer)
    revealTimer = null
  }
}

function startReveal(prevMaxSeq: number) {
  const newRows = store.segments.filter((s) => s.seq > prevMaxSeq)
  if (!newRows.length) return
  const total = newRows.reduce((sum, row) => sum + segmentLength(row.segment), 0)
  reveal.value = {
    seqs: newRows.map((s) => s.seq),
    position: 0,
    chars: 0,
    // 整轮越长约 160 个节拍（≈5 秒），保证长回复不至于拖太久
    step: Math.max(2, Math.ceil(total / 160)),
  }
  stopRevealTimer()
  tickReveal()
  revealTimer = window.setInterval(tickReveal, REVEAL_INTERVAL_MS)
}

function tickReveal() {
  const r = reveal.value
  if (!r) {
    stopRevealTimer()
    return
  }
  while (r.position < r.seqs.length) {
    const row = store.segments.find((s) => s.seq === r.seqs[r.position])
    if (!row) {
      r.position += 1
      r.chars = 0
      continue
    }
    // 玩家自己的气泡在发送时就已即时显示，不再逐字回放
    if (row.segment.type === 'speech'
      && store.protagonistId
      && row.segment.char_id === store.protagonistId) {
      r.position += 1
      r.chars = 0
      continue
    }
    r.chars += r.step
    if (r.chars >= segmentLength(row.segment)) {
      r.position += 1
      r.chars = 0
      continue
    }
    break
  }
  if (r.position >= r.seqs.length) {
    reveal.value = null
    stopRevealTimer()
  }
  void scrollToBottom()
}

/** 把还没回放到的行藏起来、正在回放的切片显示 */
const displayRows = computed<Row[]>(() => {
  const r = reveal.value
  if (!r) return rows.value
  const batch = new Set(r.seqs)
  const done = new Set(r.seqs.slice(0, r.position))
  const current = r.seqs[r.position]
  const out: Row[] = []
  for (const row of rows.value) {
    if (!batch.has(row.seq) || done.has(row.seq)) {
      out.push(row)
      continue
    }
    if (row.seq !== current || r.chars <= 0) continue
    const segment = row.segment
    if (segment.type === 'narrative') {
      out.push({ ...row, segment: { ...segment, content: segment.content.slice(0, r.chars) } })
    } else {
      out.push({ ...row, segment: { ...segment, text: segment.text.slice(0, r.chars) } })
    }
  }
  return out
})

let disposeSocket: (() => void) | null = null

/** 后端通过 WebSocket 推送的实时草稿 / 开始 / 错误事件 */
function onSocketEvent(event: Record<string, unknown>) {
  if (event.type === 'draft') {
    store.applyDraft(event as DraftPayload)
    void scrollToBottom()
  } else if (event.type === 'turn_start' || event.type === 'error') {
    store.clearDrafts()
  }
}

onMounted(async () => {
  const id = String(route.params.id ?? '')
  if (!id) {
    router.replace('/')
    return
  }
  try {
    await store.load(id)
    disposeSocket = connectSessionSocket(id, onSocketEvent)
    await scrollToBottom()
  } catch {
    loadError.value = '会话不存在或已删除'
  }
})

onBeforeUnmount(() => {
  disposeSocket?.()
  disposeSocket = null
  stopRevealTimer()
  store.clearDrafts()
})

watch(
  () => store.segments.length,
  () => scrollToBottom(),
)

async function scrollToBottom() {
  await nextTick()
  const el = scroller.value
  if (el) el.scrollTop = el.scrollHeight
}

function maxSeq() {
  return store.segments.reduce((m, s) => Math.max(m, s.seq), 0)
}

/** 跑一轮（send 或 tick）；如果这轮从 WS 收到过实时草稿，就不再走逐字回放 */
async function runRound(kind: 'chat' | 'tick', input = '') {
  const prevMax = maxSeq()
  const draftsBefore = store.draftsSeen
  if (kind === 'chat') await store.send(input, mode.value)
  else await store.tick(tickMinutes.value)
  if (store.draftsSeen === draftsBefore && !store.error) startReveal(prevMax)
}

async function submit() {
  const text = draft.value
  if (!text.trim() || busy.value) return
  draft.value = ''
  await runRound('chat', text)
  if (autoTick.value && !store.error && !busy.value) {
    await runRound('tick')
  }
}

async function skipTime() {
  if (busy.value) return
  await runRound('tick')
}

async function stopGeneration() {
  await store.cancel()
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    submit()
  }
}

/** 点一下推荐回答：填进输入框，玩家还可以自己改 */
async function useSuggestion(text: string) {
  if (busy.value) return
  draft.value = text
  await nextTick()
  composer.value?.focus()
}
</script>

<template>
  <div class="layout">
    <header class="bar">
      <button class="back" @click="router.push('/')">← 会话</button>
      <span class="title">{{ store.title || '…' }}</span>
      <button
        class="timeline-link"
        :disabled="!store.sessionId"
        @click="router.push(`/session/${store.sessionId}/timeline`)"
      >
        时间轴
      </button>
      <button
        class="timeline-link"
        :disabled="!store.sessionId"
        @click="router.push(`/session/${store.sessionId}/events`)"
      >
        记忆
      </button>
      <button
        class="timeline-link"
        :class="{ on: showCast }"
        :disabled="!store.sessionId"
        @click="showCast = !showCast"
      >
        人物
      </button>
      <span class="mode-switch" title="玩家主导：只推进一轮；自动推进：NPC 会自己接话直到停下">
        <button :class="{ on: mode === 'player' }" @click="mode = 'player'">我主导</button>
        <button :class="{ on: mode === 'auto' }" @click="mode = 'auto'">自动</button>
      </span>
      <span class="clock">{{ store.storyLabel }}</span>
      <span v-if="store.lastMeta" class="tick" :title="tickHint">
        +{{ store.lastMeta.duration_min }} 分
      </span>
      <span v-if="store.lastMeta" class="model">
        {{ store.lastMeta.llm.provider === 'mock' ? '演示模型' : store.lastMeta.llm.model }}
      </span>
    </header>

    <main ref="scroller" class="stream">
      <p v-if="loadError" class="error">{{ loadError }}</p>
      <p v-if="store.isEmpty && !store.sending" class="hint">
        输入你的第一个动作，比如「我走到吧台前，向老板打听最近的怪事」。
        带引号的句子会被当成你说的话，单独显示成一个气泡。
        也可以什么都不说，点下面的「让时间流逝」，让世界自己走一会儿。
      </p>

      <template v-for="row in displayRows" :key="row.seq">
        <p v-if="row.mark" class="time-mark">{{ row.mark }}</p>
        <NarrativeBlock v-if="row.segment.type === 'narrative'" :content="row.segment.content" />
        <SpeechBubble
          v-else
          :name="row.segment.name"
          :text="row.segment.text"
          :action="row.segment.action"
          :avatar="row.segment.avatar_ref"
          :self="!!store.protagonistId && row.segment.char_id === store.protagonistId"
        />
      </template>

      <SpeechBubble
        v-if="store.pending"
        :name="'我'"
        :text="store.pending.text"
        :action="store.pending.action"
        :self="true"
      />

      <div v-for="block in store.drafts" :key="block.key" class="draft">
        <p v-if="block.kind === 'tick' && block.area" class="draft-area">{{ block.area }}</p>
        <template v-for="(item, i) in block.items" :key="i">
          <SpeechBubble
            v-if="item.type === 'speech' && String(item.text ?? '').trim()"
            :name="String(item.name ?? '')"
            :text="String(item.text ?? '')"
            :action="(item.action as string | null) ?? null"
            :self="false"
          />
          <NarrativeBlock
            v-else-if="String(item.content ?? '').trim()"
            :content="String(item.content ?? '')"
          />
        </template>
      </div>

      <p v-if="store.sending && !store.drafts.length" class="thinking">
        {{ store.busyKind === 'tick' ? '时间在流逝……' : '正在构思……' }}
      </p>
      <p v-if="store.error" class="error">{{ store.error }}</p>
      <p v-if="growthLine && !busy && !store.error" class="growth-note">{{ growthLine }}</p>
    </main>

    <aside v-if="showCast" class="cast">
      <div class="cast-head">
        <span>人物</span>
        <button class="cast-close" @click="showCast = false">关闭</button>
      </div>
      <p v-if="!store.characters.length" class="cast-empty">这个会话里还没有角色。</p>
      <div v-for="c in store.characters" :key="c.char_id" class="cast-card">
        <div class="cast-name">
          <span class="cast-avatar">{{ (c.name || '?').slice(0, 1) }}</span>
          <span class="cast-name-text">{{ c.name }}</span>
          <span v-if="c.is_protagonist" class="cast-badge">主角</span>
        </div>
        <p v-if="c.identity" class="cast-identity">{{ c.identity }}</p>
        <div class="cast-tags">
          <span class="cast-tag">
            {{ relationLabel(c.relation_score) }} {{ c.relation_score > 0 ? '+' : '' }}{{ c.relation_score }}
          </span>
          <span class="cast-tag">情绪 {{ c.mood || '未知' }}</span>
          <span v-if="c.holdings.length" class="cast-tag cast-tag-wide">
            带着 {{ c.holdings.join('、') }}
          </span>
        </div>
      </div>
    </aside>

    <footer class="composer">
      <p v-if="autoHint" class="auto-hint">{{ autoHint }}</p>
      <div v-if="store.suggestions.length && !busy" class="suggest-row">
        <span class="suggest-label" title="点一下填进输入框，可以改完再发">接下来可以</span>
        <button
          v-for="(item, idx) in store.suggestions"
          :key="idx"
          class="suggest-chip"
          @click="useSuggestion(item)"
        >
          {{ item }}
        </button>
      </div>
      <div class="timebar">
        <span
          class="time-label"
          title="你不说话的时候，世界也会继续运转：NPC 自己活动，你只听得见附近的声音，远处发生的事会写进记忆"
        >
          世界会自己动
        </span>
        <select v-model.number="tickMinutes" :disabled="busy">
          <option :value="30">30 分钟</option>
          <option :value="120">2 小时</option>
          <option :value="240">4 小时</option>
          <option :value="720">12 小时</option>
        </select>
        <button class="time-btn" :disabled="busy" @click="skipTime">让时间流逝</button>
        <label class="auto-tick" title="每轮对话结束后自动让时间流逝一段（用左边的时长），一次最多演算 4 个区域">
          <input v-model="autoTick" type="checkbox" :disabled="busy" />
          每轮后自动流逝
        </label>
        <span v-if="tickSummary" class="time-note">{{ tickSummary }}</span>
      </div>
      <div class="input-row">
        <textarea
          ref="composer"
          v-model="draft"
          rows="2"
          placeholder="描述你的行动（Enter 发送，Shift+Enter 换行）"
          :disabled="busy"
          @keydown="onKeydown"
        />
        <button v-if="store.sending" class="stop" @click="stopGeneration">停止</button>
        <button class="send" :disabled="busy || !draft.trim()" @click="submit">
          {{ store.sending ? '生成中' : revealing ? '回放中' : '发送' }}
        </button>
      </div>
    </footer>
  </div>
</template>

<style scoped>
.layout {
  position: relative;
  display: flex;
  flex-direction: column;
  height: 100%;
  max-width: 900px;
  margin: 0 auto;
  border-left: 1px solid var(--line);
  border-right: 1px solid var(--line);
  background: var(--bg);
}
.bar {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 12px 18px;
  border-bottom: 1px solid var(--line);
  background: var(--surface-1);
  font-size: 12px;
  color: var(--text-faint);
}
.title {
  color: var(--text);
  font-size: 14px;
}
.timeline-link {
  background: transparent;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  padding: 3px 9px;
  color: var(--text-dim);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}
.timeline-link:hover {
  color: var(--accent);
  border-color: var(--accent-line);
}
.timeline-link.on {
  color: var(--accent);
  border-color: var(--accent-line);
  background: var(--accent-soft);
}
.cast {
  position: absolute;
  top: 0;
  right: 0;
  bottom: 0;
  width: 280px;
  padding: 14px 14px 18px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  background: var(--surface-1);
  border-left: 1px solid var(--line);
  box-shadow: -12px 0 30px rgba(0, 0, 0, 0.35);
  z-index: 6;
}
.cast-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  color: var(--text-dim);
  font-size: 12px;
  letter-spacing: 0.08em;
}
.cast-close {
  background: transparent;
  border: none;
  color: var(--text-faint);
  cursor: pointer;
  font: inherit;
  font-size: 11px;
}
.cast-close:hover {
  color: var(--accent);
}
.cast-empty {
  color: var(--text-faint);
  font-size: 12px;
}
.cast-card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 11px;
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
}
.cast-name {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text);
  font-size: 13px;
}
.cast-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  background: var(--surface-3);
  border: 1px solid var(--line-strong);
  color: var(--accent);
  font-size: 12px;
}
.cast-badge {
  margin-left: auto;
  padding: 1px 7px;
  border: 1px solid var(--accent-line);
  border-radius: 999px;
  color: var(--accent);
  font-size: 10px;
}
.cast-identity {
  margin: 0;
  color: var(--text-faint);
  font-size: 11px;
  line-height: 1.5;
}
.cast-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.cast-tag {
  padding: 2px 6px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-1);
  color: var(--text-dim);
  font-size: 11px;
}
.cast-tag-wide {
  flex-basis: 100%;
}
.growth-note {
  align-self: center;
  margin: 0;
  padding: 4px 10px;
  border: 1px dashed var(--line);
  border-radius: var(--r-sm);
  color: var(--text-faint);
  font-size: 11px;
  text-align: center;
}
.mode-switch {
  display: inline-flex;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  overflow: hidden;
}
.mode-switch button {
  background: transparent;
  border: none;
  padding: 3px 9px;
  color: var(--text-faint);
  font: inherit;
  font-size: 11px;
  cursor: pointer;
}
.mode-switch button.on {
  background: var(--accent-soft);
  color: var(--accent);
}
.clock {
  margin-left: auto;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}
.tick {
  color: var(--text-faint);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  cursor: help;
}
.model {
  padding: 1px 8px;
  border: 1px solid var(--line-strong);
  border-radius: 999px;
}
.back {
  background: transparent;
  border: none;
  color: var(--text-dim);
  cursor: pointer;
  font: inherit;
}
.back:hover {
  color: var(--text);
}
.stream {
  flex: 1;
  overflow-y: auto;
  padding: 26px 24px 12px;
  display: flex;
  flex-direction: column;
  gap: 16px;
}
.hint {
  color: var(--text-faint);
  font-size: 13px;
  text-align: center;
  margin-top: 60px;
}
.thinking {
  color: var(--text-faint);
  font-size: 13px;
  animation: breath 1.4s ease-in-out infinite;
}
.draft {
  display: flex;
  flex-direction: column;
  gap: 12px;
  opacity: 0.78;
}
.draft-area {
  margin: 0;
  color: var(--text-faint);
  font-size: 11px;
  letter-spacing: 0.06em;
}
.auto-hint {
  margin: 0;
  padding: 5px 10px;
  border: 1px solid var(--accent-line);
  border-radius: var(--r-sm);
  background: var(--accent-soft);
  color: var(--accent);
  font-size: 11px;
  line-height: 1.5;
}
.auto-tick {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: var(--text-faint);
  cursor: pointer;
  white-space: nowrap;
}
.time-mark {
  align-self: center;
  margin: 6px 0 -4px;
  color: var(--text-faint);
  font-size: 11px;
  letter-spacing: 0.06em;
  font-variant-numeric: tabular-nums;
}
@keyframes breath {
  0%, 100% { opacity: 0.35; }
  50% { opacity: 1; }
}
.error {
  color: var(--danger);
  font-size: 13px;
}
.composer {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 10px 18px 16px;
  border-top: 1px solid var(--line);
  background: var(--surface-1);
}
.suggest-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}
.suggest-label {
  color: var(--text-faint);
  letter-spacing: 0.04em;
  white-space: nowrap;
}
.suggest-chip {
  max-width: 100%;
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 999px;
  color: var(--text-dim);
  font: inherit;
  font-size: 12px;
  line-height: 1.5;
  padding: 4px 12px;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.15s var(--ease-out), color 0.15s var(--ease-out),
    background 0.15s var(--ease-out);
}
.suggest-chip:hover {
  color: var(--text);
  border-color: var(--accent-line);
  background: var(--surface-3);
}
.timebar {
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 26px;
  font-size: 11px;
  color: var(--text-faint);
}
.time-label {
  cursor: help;
  letter-spacing: 0.04em;
}
.timebar select {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  color: var(--text-dim);
  font: inherit;
  font-size: 11px;
  padding: 2px 6px;
  outline: none;
}
.timebar select:focus {
  border-color: var(--accent);
}
.time-btn {
  background: transparent;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-sm);
  color: var(--text-dim);
  font: inherit;
  font-size: 11px;
  padding: 3px 10px;
  cursor: pointer;
}
.time-btn:hover:not(:disabled) {
  color: var(--accent);
  border-color: var(--accent-line);
}
.time-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.time-note {
  color: var(--text-faint);
  font-size: 11px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.input-row {
  display: flex;
  gap: 10px;
}
textarea {
  flex: 1;
  resize: none;
  padding: 9px 12px;
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  color: var(--text);
  font: inherit;
  font-size: 14px;
  line-height: 1.6;
  outline: none;
}
textarea:focus {
  border-color: var(--accent);
}
.send {
  align-self: flex-end;
  padding: 9px 20px;
  background: var(--accent);
  color: #14161a;
  border: none;
  border-radius: var(--r-sm);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.send:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.stop {
  align-self: flex-end;
  padding: 9px 16px;
  background: transparent;
  border: 1px solid var(--danger);
  border-radius: var(--r-sm);
  color: var(--danger);
  font: inherit;
  font-size: 13px;
  cursor: pointer;
}
.stop:hover {
  background: rgba(229, 98, 98, 0.12);
}
</style>