<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import ConfirmDialog from '../../components/ConfirmDialog.vue'
import NewSessionDialog from '../../components/NewSessionDialog.vue'
import { useSessionStore } from '../../stores/session'
import { worldApi, type WorldRow } from '../../api/endpoints/world'
import { sessionApi, type SaveImportResult, type SessionRow } from '../../api/endpoints/session'
import type { ApiError } from '../../api/http'

const router = useRouter()
const store = useSessionStore()

const dialogOpen = ref(false)
const dialogWorld = ref<string | undefined>(undefined)
const worlds = ref<WorldRow[]>([])
const pendingDelete = ref<SessionRow | null>(null)
const deleting = ref(false)
const deleteError = ref('')
const saveInput = ref<HTMLInputElement | null>(null)
const importing = ref(false)
const importNotice = ref('')
const importError = ref('')
/** 每个世界分组可以折叠 / 展开；默认展开 */
const collapsed = ref<Record<string, boolean>>({})

function pickImport() {
  if (importing.value) return
  saveInput.value?.click()
}

function importSummary(res: SaveImportResult) {
  const parts = [
    `已导入「${res.title}」`,
    `${res.counts.segments} 段剧情`,
    `${res.counts.characters} 个角色`,
    `${res.counts.events} 条记忆`,
  ]
  if (res.world_created) parts.push(`用包内世界书重建世界「${res.world_id}」`)
  if (res.card_errors.length) parts.push(`${res.card_errors.length} 张卡未能导入`)
  return parts.join('，')
}

async function onPickImport(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.zip')) {
    importNotice.value = ''
    importError.value = '存档包应为 .zip 文件'
    return
  }
  importing.value = true
  importNotice.value = ''
  importError.value = ''
  try {
    const res = await sessionApi.importSave(file)
    importNotice.value = importSummary(res)
    if (res.card_errors.length) {
      importError.value = res.card_errors
        .slice(0, 3)
        .map((e) => `${e.file}：${e.message}`)
        .join('；')
    }
    await store.load()
    await loadWorlds()
  } catch (e) {
    importError.value = (e as ApiError).message ?? '导入存档失败'
  } finally {
    importing.value = false
  }
}

function toggleGroup(worldId: string) {
  collapsed.value[worldId] = !collapsed.value[worldId]
}

function isCollapsed(worldId: string) {
  return !!collapsed.value[worldId]
}

async function loadWorlds() {
  try {
    worlds.value = (await worldApi.list()).items
  } catch {
    worlds.value = []
  }
}

onMounted(() => {
  void store.load()
  void loadWorlds()
})

/** 按世界（游戏）分组的会话列表：世界顺序跟世界列表一致，未登记的归到末尾 */
const groups = computed(() => {
  const byWorld = new Map<string, SessionRow[]>()
  for (const s of store.items) {
    const wid = s.world_id || '未分组'
    const bucket = byWorld.get(wid)
    if (bucket) bucket.push(s)
    else byWorld.set(wid, [s])
  }
  const order = worlds.value.map((w) => w.world_id)
  const known = order.filter((id) => byWorld.has(id))
  const rest = [...byWorld.keys()].filter((id) => !order.includes(id))
  return [...known, ...rest].map((id) => ({
    world_id: id,
    name: worlds.value.find((w) => w.world_id === id)?.name ?? id,
    rows: byWorld.get(id)!,
  }))
})

function openDialog(worldId?: string) {
  dialogWorld.value = worldId
  dialogOpen.value = true
}

function clock(min: number) {
  const day = Math.floor(min / 1440) + 1
  const rest = min % 1440
  const pad = (n: number) => String(n).padStart(2, '0')
  return `第${day}天 ${pad(Math.floor(rest / 60))}:${pad(rest % 60)}`
}

function onCreated(row: SessionRow) {
  dialogOpen.value = false
  router.push(`/session/${row.session_id}`)
}

async function confirmDelete() {
  const target = pendingDelete.value
  if (!target || deleting.value) return
  deleting.value = true
  deleteError.value = ''
  try {
    await store.remove(target.session_id)
    pendingDelete.value = null
  } catch (e) {
    deleteError.value = (e as ApiError).message ?? '删除失败'
  } finally {
    deleting.value = false
  }
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <p class="eyebrow">TIMELINES</p>
        <h1 class="page-title">会话</h1>
        <p class="page-sub">每一条时间线都可以回溯、可以分叉</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" :disabled="importing" @click="pickImport()">
          {{ importing ? '导入中…' : '导入存档' }}
        </button>
        <button class="btn btn-primary" @click="openDialog()">＋ 新建会话</button>
        <input
          ref="saveInput"
          class="hidden-file"
          type="file"
          accept=".zip"
          @change="onPickImport"
        />
      </div>
    </header>

    <p v-if="store.error || deleteError || importError" class="err">
      {{ store.error || deleteError || importError }}
    </p>
    <p v-if="importNotice" class="ok notice-line">{{ importNotice }}</p>

    <p v-if="store.loading && !store.items.length" class="hint loading">正在读取时间线…</p>

    <div v-else-if="!store.items.length" class="empty">
      <div class="empty-sigil">◆</div>
      <p>还没有故事。选一个世界书、挑几张角色卡，故事就从第一句话开始。</p>
      <button class="btn btn-primary" @click="openDialog()">开启第一条时间线</button>
    </div>

    <template v-else>
      <section v-for="g in groups" :key="g.world_id" class="group">
        <header class="group-head">
          <div class="group-title">
            <button
              class="group-toggle"
              :aria-expanded="!isCollapsed(g.world_id)"
              :title="isCollapsed(g.world_id) ? '展开这个世界的会话' : '收起这个世界的会话'"
              @click="toggleGroup(g.world_id)"
            >
              <span class="chev" :class="{ closed: isCollapsed(g.world_id) }">▾</span>
              <h2>{{ g.name }}</h2>
            </button>
            <span class="group-id">{{ g.world_id }}</span>
            <span class="group-count">{{ g.rows.length }} 条时间线</span>
          </div>
          <button class="btn btn-ghost btn-sm" @click="openDialog(g.world_id)">＋ 新建</button>
        </header>

        <ul v-show="!isCollapsed(g.world_id)" class="grid">
          <li
            v-for="s in g.rows"
            :key="s.session_id"
            class="card"
            @click="router.push(`/session/${s.session_id}`)"
          >
            <div class="card-top">
              <span class="clock">{{ clock(s.story_min) }}</span>
              <span class="state" :class="{ running: s.state === 'running' }">
                {{ s.state === 'running' ? '生成中' : '空闲' }}
              </span>
            </div>
            <h2>{{ s.title }}</h2>
            <p class="meta">
              <span>分支 {{ s.branch_id }}</span>
            </p>
            <div class="card-foot">
              <span class="open-hint">进入 →</span>
              <div class="card-actions">
                <button
                  class="btn btn-ghost btn-sm"
                  @click.stop="router.push(`/session/${s.session_id}/timeline`)"
                >
                  时间轴
                </button>
                <a
                  class="btn btn-ghost btn-sm export-link"
                  :href="sessionApi.exportUrl(s.session_id)"
                  :download="`sik-save-${s.session_id}.zip`"
                  title="导出这个存档包（剧情、快照、记忆、角色与衍生设定）"
                  @click.stop
                >
                  导出
                </a>
                <button class="btn btn-danger btn-sm" @click.stop="pendingDelete = s">删除</button>
              </div>
            </div>
          </li>
        </ul>
      </section>
    </template>

    <NewSessionDialog
      :open="dialogOpen"
      :initial-world-id="dialogWorld"
      @close="dialogOpen = false"
      @created="onCreated"
    />

    <ConfirmDialog
      :open="!!pendingDelete"
      :title="`删除「${pendingDelete?.title ?? ''}」？`"
      desc="该会话的全部片段、时间轴与快照都会被删除，且不可恢复。"
      confirm-text="删除"
      danger
      @confirm="confirmDelete"
      @cancel="pendingDelete = null"
    />
  </div>
</template>

<style scoped>
.loading {
  padding: 40px 0;
  text-align: center;
}

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.hidden-file {
  display: none;
}

.notice-line {
  margin: 4px 0 14px;
}

.export-link {
  text-decoration: none;
}

.group {
  margin-bottom: 28px;
}

.group:last-child {
  margin-bottom: 0;
}

.group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 10px;
  padding-bottom: 8px;
  border-bottom: 1px solid var(--line);
}

.group-title {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 10px;
  min-width: 0;
}

.group-toggle {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 0;
  background: transparent;
  border: none;
  cursor: pointer;
  color: inherit;
}

.group-toggle h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 600;
  letter-spacing: 0.03em;
  color: var(--text);
}

.group-toggle:hover h2 {
  color: var(--accent);
}

.chev {
  display: inline-block;
  font-size: 12px;
  color: var(--text-faint);
  transition: transform 0.2s var(--ease-out);
}

.chev.closed {
  transform: rotate(-90deg);
}

.group-id {
  font-size: 11px;
  color: var(--text-faint);
  letter-spacing: 0.08em;
}

.group-count {
  font-size: 11px;
  color: var(--text-faint);
}

.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 14px;
  padding: 72px 24px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-lg);
  color: var(--text-dim);
  text-align: center;
  font-size: 13px;
}

.empty p {
  margin: 0;
  max-width: 420px;
  line-height: 1.8;
}

.empty-sigil {
  color: var(--accent);
  font-size: 16px;
  opacity: 0.8;
}

.grid {
  list-style: none;
  margin: 0;
  padding: 0;
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(320px, 1fr));
  gap: 14px;
}

.card {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 18px 20px 14px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    background 0.2s ease,
    transform 0.2s var(--ease-out);
}

.card:hover {
  border-color: var(--accent-line);
  background: var(--surface-1);
  transform: translateY(-2px);
}

.card-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 11px;
  letter-spacing: 0.06em;
}

.clock {
  color: var(--accent);
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.1em;
}

.state {
  padding: 1px 8px;
  border-radius: 999px;
  border: 1px solid var(--line);
  color: var(--text-faint);
}

.state.running {
  border-color: var(--accent-line);
  color: var(--accent);
}

.card h2 {
  margin: 4px 0 0;
  font-family: var(--font-display);
  font-size: 21px;
  font-weight: 600;
  letter-spacing: 0.03em;
  color: var(--text);
}

.meta {
  margin: 0;
  display: flex;
  gap: 12px;
  color: var(--text-faint);
  font-size: 11px;
}

.card-foot {
  margin-top: 12px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
  display: flex;
  align-items: center;
  justify-content: space-between;
}

.open-hint {
  font-size: 12px;
  color: var(--text-dim);
  letter-spacing: 0.08em;
}

.card:hover .open-hint {
  color: var(--accent);
}

.card-actions {
  display: flex;
  gap: 6px;
}
</style>
