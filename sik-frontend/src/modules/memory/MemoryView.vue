<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { sessionApi, type SessionEvent } from '../../api/endpoints/session'
import type { ApiError } from '../../api/http'

const route = useRoute()
const router = useRouter()
const sid = String(route.params.id ?? '')

const title = ref('')
const storyLabel = ref('')
const events = ref<SessionEvent[]>([])
const keyword = ref('')
const onlyOffscreen = ref(false)
const loading = ref(false)
const searching = ref(false)
const error = ref('')
const loaded = ref(false)

const visible = computed(() =>
  onlyOffscreen.value ? events.value.filter((e) => e.offscreen) : events.value,
)

async function load() {
  error.value = ''
  try {
    const [det, res] = await Promise.all([
      sessionApi.detail(sid),
      sessionApi.events(sid, keyword.value.trim()),
    ])
    title.value = det.session.title
    storyLabel.value = det.story_label
    events.value = res.items
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取记忆失败'
  } finally {
    loading.value = false
    loaded.value = true
  }
}

async function search() {
  if (searching.value) return
  searching.value = true
  loading.value = true
  try {
    await load()
  } finally {
    searching.value = false
  }
}

onMounted(() => {
  loading.value = true
  load()
})
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div class="head-left">
        <button class="back" @click="router.push(`/session/${sid}`)">← 回到剧情</button>
        <p class="eyebrow">MEMORY</p>
        <h1 class="page-title">{{ title || '记忆与传闻' }}</h1>
        <p class="page-sub">当前时刻 {{ storyLabel }} · 你不在场时发生的事，也会留在这里</p>
      </div>
    </header>

    <div class="toolbar">
      <input
        v-model="keyword"
        class="input search"
        placeholder="搜一句话，比如「夜蔷薇」「后厨」"
        @keydown.enter="search"
      />
      <button class="btn btn-ghost btn-sm" :disabled="searching" @click="search">
        {{ searching ? '查找中…' : '查找' }}
      </button>
      <button
        class="btn btn-ghost btn-sm"
        :class="{ on: onlyOffscreen }"
        @click="onlyOffscreen = !onlyOffscreen"
      >
        {{ onlyOffscreen ? '只看不在场：开' : '只看不在场' }}
      </button>
    </div>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="loading && !events.length" class="hint loading">正在读取记忆…</p>

    <div v-if="loaded && !loading && !events.length" class="empty">
      <div class="empty-sigil">◇</div>
      <p>还没有沉淀下来的记忆。多玩几轮、或者让时间流逝一段，这里就会有东西。</p>
    </div>

    <div v-else-if="loaded && !loading && !visible.length" class="empty">
      <div class="empty-sigil">◇</div>
      <p>没有符合条件的记忆。换个关键词，或者关掉「只看不在场」。</p>
    </div>

    <ul v-else class="events">
      <li v-for="ev in visible" :key="ev.event_id" class="event">
        <div class="ev-head">
          <span class="clock">{{ ev.story_label }}</span>
          <span v-if="ev.offscreen" class="badge offscreen">不在场</span>
          <span v-for="tag in ev.tags" :key="tag" class="tag">{{ tag }}</span>
          <span class="imp" :title="`重要度 ${ev.importance}`">重要度 {{ ev.importance }}</span>
        </div>
        <p class="summary">{{ ev.summary || '（没有摘要）' }}</p>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.head-left {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
}

.back {
  margin-bottom: 14px;
  background: transparent;
  border: none;
  padding: 0;
  color: var(--text-dim);
  font: inherit;
  font-size: 12px;
  letter-spacing: 0.06em;
  cursor: pointer;
}

.back:hover {
  color: var(--text);
}

.toolbar {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
  margin: 4px 0 14px;
}

.search {
  flex: 1 1 240px;
  max-width: 420px;
}

.btn.on {
  color: var(--accent);
  border-color: var(--accent-line);
}

.loading {
  padding: 40px 0;
  text-align: center;
}

.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 72px 24px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-lg);
  color: var(--text-dim);
  text-align: center;
  font-size: 13px;
}

.empty-sigil {
  color: var(--accent);
  font-size: 16px;
  opacity: 0.8;
}

.events {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.event {
  padding: 12px 14px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ev-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.clock {
  color: var(--accent);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.08em;
}

.badge {
  padding: 1px 8px;
  font-size: 10px;
  color: var(--text-faint);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
}

.badge.offscreen {
  color: var(--accent);
  border-color: var(--accent-line);
}

.tag {
  padding: 1px 7px;
  font-size: 10px;
  color: var(--text-faint);
  background: var(--surface-2);
  border-radius: 999px;
}

.imp {
  margin-left: auto;
  font-size: 11px;
  color: var(--text-faint);
  letter-spacing: 0.04em;
}

.summary {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.8;
}
</style>
