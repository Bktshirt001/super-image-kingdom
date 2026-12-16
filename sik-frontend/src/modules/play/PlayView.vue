<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import NarrativeBlock from '../../components/NarrativeBlock.vue'
import SpeechBubble from '../../components/SpeechBubble.vue'
import { useStoryStore } from '../../stores/story'

const route = useRoute()
const router = useRouter()
const store = useStoryStore()

const draft = ref('')
const scroller = ref<HTMLElement | null>(null)
const loadError = ref('')
const mode = ref<'player' | 'auto'>('player')

const SOURCE_LABEL: Record<string, string> = {
  player_declared: '按你说的时长',
  llm_estimated: '模型推断的时长',
  rule_default: '按动作默认时长',
  fallback: '兜底时长',
}

/** 本轮时间流逝的来源（悬停可见），让玩家知道钟是怎么走的 */
const tickHint = computed(() => {
  const meta = store.lastMeta
  if (!meta) return ''
  const label = SOURCE_LABEL[meta.duration_source] ?? meta.duration_source
  return meta.duration_note ? `${label}：${meta.duration_note}` : label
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
const rows = computed(() => {
  const out: { seq: number; segment: (typeof store.segments)[number]['segment']; mark: string }[] = []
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

onMounted(async () => {
  const id = String(route.params.id ?? '')
  if (!id) {
    router.replace('/')
    return
  }
  try {
    await store.load(id)
    await scrollToBottom()
  } catch {
    loadError.value = '会话不存在或已删除'
  }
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

async function submit() {
  const text = draft.value
  if (!text.trim() || store.sending) return
  draft.value = ''
  await store.send(text, mode.value)
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.shiftKey) {
    e.preventDefault()
    submit()
  }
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
      </p>

      <template v-for="row in rows" :key="row.seq">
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

      <p v-if="store.sending" class="thinking">正在构思……</p>
      <p v-if="store.error" class="error">{{ store.error }}</p>
    </main>

    <footer class="composer">
      <textarea
        v-model="draft"
        rows="2"
        placeholder="描述你的行动（Enter 发送，Shift+Enter 换行）"
        :disabled="store.sending"
        @keydown="onKeydown"
      />
      <button class="send" :disabled="store.sending || !draft.trim()" @click="submit">
        {{ store.sending ? '生成中' : '发送' }}
      </button>
    </footer>
  </div>
</template>

<style scoped>
.layout {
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
  gap: 10px;
  padding: 12px 18px 16px;
  border-top: 1px solid var(--line);
  background: var(--surface-1);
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
</style>