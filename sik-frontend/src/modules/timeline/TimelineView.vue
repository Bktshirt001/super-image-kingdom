<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import ConfirmDialog from '../../components/ConfirmDialog.vue'
import NarrativeBlock from '../../components/NarrativeBlock.vue'
import SpeechBubble from '../../components/SpeechBubble.vue'
import { snapshotApi, type SnapshotDetail, type SnapshotRow } from '../../api/endpoints/snapshot'
import { sessionApi, type Segment } from '../../api/endpoints/session'
import type { ApiError } from '../../api/http'

const route = useRoute()
const router = useRouter()
const sid = String(route.params.id ?? '')

const title = ref('')
const storyLabel = ref('')
const nodes = ref<SnapshotRow[]>([])
const loading = ref(false)
const error = ref('')
const notice = ref('')
const busy = ref('')
const openNode = ref<string | null>(null)
const detail = ref<SnapshotDetail | null>(null)
const pending = ref<{ kind: 'rewind' | 'fork'; node: SnapshotRow } | null>(null)

const hotTail = computed(() => (detail.value?.hot_tail ?? []) as Segment[])
const pendingTitle = computed(() => {
  if (!pending.value) return ''
  return pending.value.kind === 'rewind'
    ? `回溯到「${pending.value.node.story_label}」？`
    : `在「${pending.value.node.story_label}」分叉？`
})
const pendingDesc = computed(() => {
  if (!pending.value) return ''
  return pending.value.kind === 'rewind'
    ? `之后的节点会标记为已废弃、剧情时钟回拨到这一刻；旧片段不会删除，仍能翻看，但不再继续生成。`
    : `会复制到这一刻为止的片段、角色状态与快照，生成一条新的会话存档；原会话不受影响。`
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [det, snaps] = await Promise.all([sessionApi.detail(sid), snapshotApi.list(sid)])
    title.value = det.session.title
    storyLabel.value = det.story_label
    nodes.value = [...snaps.items].reverse()
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取时间轴失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

async function openDetail(node: SnapshotRow) {
  if (openNode.value === node.node_id) {
    openNode.value = null
    detail.value = null
    return
  }
  busy.value = node.node_id
  error.value = ''
  try {
    const res = await snapshotApi.get(node.node_id)
    detail.value = res.snapshot
    openNode.value = node.node_id
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取快照失败'
  } finally {
    busy.value = ''
  }
}

async function confirm() {
  const p = pending.value
  if (!p || busy.value) return
  busy.value = p.node.node_id
  error.value = ''
  notice.value = ''
  try {
    if (p.kind === 'rewind') {
      const res = await snapshotApi.rewind(p.node.node_id, 'replay')
      notice.value = `已回溯到 ${p.node.story_label}，${res.deprecated_count} 个后续节点标记为废弃`
      await load()
    } else {
      const res = await snapshotApi.fork(p.node.node_id)
      router.push(`/session/${res.session_id}`)
    }
  } catch (e) {
    error.value = (e as ApiError).message ?? '操作失败'
  } finally {
    pending.value = null
    busy.value = ''
  }
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div class="head-left">
        <button class="back" @click="router.push(`/session/${sid}`)">← 回到剧情</button>
        <p class="eyebrow">TIMELINE</p>
        <h1 class="page-title">{{ title || '时间轴' }}</h1>
        <p class="page-sub">当前时刻 {{ storyLabel }} · 最新的一轮在最上面，点开可以回看、回溯、分叉</p>
      </div>
    </header>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="notice" class="ok">{{ notice }}</p>
    <p v-if="loading && !nodes.length" class="hint loading">正在读取时间轴…</p>

    <div v-if="!loading && !nodes.length" class="empty">
      <div class="empty-sigil">◇</div>
      <p>还没有剧情节点。先回去玩一轮，时间轴会在这里长出来。</p>
    </div>

    <ol v-else class="timeline">
      <li
        v-for="n in nodes"
        :key="n.node_id"
        class="node"
        :class="{ deprecated: n.status !== 'active' }"
      >
        <span class="dot" />
        <div class="body">
          <div class="row">
            <span class="clock">{{ n.story_label }}</span>
            <span class="type">{{ n.action_type }}</span>
            <span v-if="n.status !== 'active'" class="badge">已废弃</span>
            <span v-if="n.has_snapshot" class="badge soft">
              快照 · {{ n.character_count }} 人
            </span>
          </div>
          <div class="actions">
            <button
              class="btn btn-ghost btn-sm"
              :disabled="!n.has_snapshot || busy === n.node_id"
              @click="openDetail(n)"
            >
              {{ openNode === n.node_id ? '收起' : n.has_snapshot ? '查看快照' : '无快照' }}
            </button>
            <button
              class="btn btn-ghost btn-sm"
              :disabled="!n.has_snapshot || busy === n.node_id"
              @click="pending = { kind: 'rewind', node: n }"
            >
              回溯到这里
            </button>
            <button
              class="btn btn-primary btn-sm"
              :disabled="!n.has_snapshot || busy === n.node_id"
              @click="pending = { kind: 'fork', node: n }"
            >
              在这里分叉
            </button>
          </div>

          <div v-if="openNode === n.node_id && detail" class="detail">
            <p class="digest">{{ detail.memory_digest || '（这一刻没有留下摘要）' }}</p>
            <p class="detail-meta">
              可见角色 {{ Object.keys(detail.character_states || {}).length }} 人 ·
              事件 {{ (detail.event_ids || []).length }} 条 ·
              区域图 v{{ detail.area_graph_version }} ·
              最后片段 {{ (detail.hot_tail || []).length }} 条
            </p>
            <div v-if="hotTail.length" class="hot">
              <template v-for="(seg, i) in hotTail" :key="i">
                <NarrativeBlock v-if="seg.type === 'narrative'" :content="seg.content" />
                <SpeechBubble v-else :name="seg.name" :text="seg.text" :action="seg.action" />
              </template>
            </div>
          </div>
        </div>
      </li>
    </ol>

    <ConfirmDialog
      :open="!!pending"
      :title="pendingTitle"
      :desc="pendingDesc"
      :confirm-text="pending?.kind === 'rewind' ? '回溯' : '分叉'"
      :danger="pending?.kind === 'rewind'"
      @confirm="confirm"
      @cancel="pending = null"
    />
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

.timeline {
  list-style: none;
  margin: 8px 0 0;
  padding: 0 0 0 6px;
  position: relative;
}

.timeline::before {
  content: '';
  position: absolute;
  left: 13px;
  top: 8px;
  bottom: 8px;
  width: 1px;
  background: var(--line-strong);
}

.node {
  position: relative;
  padding: 0 0 22px 34px;
}

.dot {
  position: absolute;
  left: 4px;
  top: 6px;
  width: 9px;
  height: 9px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 0 4px var(--bg);
}

.node.deprecated {
  opacity: 0.55;
}

.node.deprecated .dot {
  background: var(--text-faint);
}

.row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px;
}

.clock {
  color: var(--accent);
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.08em;
}

.type {
  color: var(--text-faint);
  font-size: 12px;
}

.badge {
  padding: 1px 8px;
  font-size: 10px;
  color: var(--text-faint);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
}

.badge.soft {
  color: var(--accent);
  border-color: var(--accent-line);
}

.actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 8px;
}

.detail {
  margin-top: 12px;
  padding: 14px 16px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.digest {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.8;
}

.detail-meta {
  margin: 0;
  color: var(--text-faint);
  font-size: 11px;
  letter-spacing: 0.04em;
}

.hot {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-top: 6px;
  border-top: 1px solid var(--line);
}
</style>
