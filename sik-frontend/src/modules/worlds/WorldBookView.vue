<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import {
  worldApi,
  type WorldDerived,
  type WorldEntry,
  type WorldRow,
} from '../../api/endpoints/world'
import { sikApi, type SikCardMeta } from '../../api/endpoints/sik'
import type { ZipImportResult } from '../../api/endpoints/importer'
import type { ApiError } from '../../api/http'
import ConfirmDialog from '../../components/ConfirmDialog.vue'
import ZipImportDialog from '../../components/ZipImportDialog.vue'

const worlds = ref<WorldRow[]>([])
const activeId = ref('')
const entries = ref<WorldEntry[]>([])
const derived = ref<WorldDerived[]>([])
const reviewing = ref('')
const derivedStatus = ref('')
const derivedSource = ref('')
const derivedSession = ref('')
const confirmDerived = ref<WorldDerived | null>(null)
const loading = ref(false)
const loadingEntries = ref(false)
const error = ref('')
const notice = ref('')
const fileInput = ref<HTMLInputElement | null>(null)
const zipInput = ref<HTMLInputElement | null>(null)
const importing = ref(false)
const zipFile = ref<File | null>(null)
const zipDialogOpen = ref(false)
const overwrite = ref(false)
const showCreate = ref(false)
const newId = ref('')
const newName = ref('')
const creating = ref(false)
const showConfig = ref(false)
const cfgName = ref('')
const cfgScene = ref('')
const cfgStyle = ref('')
const cfgCards = ref<string[]>([])
const worldCards = ref<SikCardMeta[]>([])
const configSaving = ref(false)
const confirmDelete = ref(false)
const deleting = ref(false)

const active = computed(() => worlds.value.find((w) => w.world_id === activeId.value) ?? null)

const DERIVED_STATUS: Record<string, string> = {
  pending_review: '待确认',
  promoted: '已采纳',
  rejected: '已忽略',
  active: '生效中',
}

const DERIVED_SOURCES: Record<string, string> = {
  'auto-derived': '自动衍生',
  manual: '人工',
}

const derivedSessions = computed(() => {
  const seen = new Set<string>()
  for (const d of derived.value) if (d.session_id) seen.add(d.session_id)
  return [...seen]
})

const filteredDerived = computed(() =>
  derived.value.filter(
    (d) =>
      (!derivedStatus.value || d.status === derivedStatus.value) &&
      (!derivedSource.value || d.source === derivedSource.value) &&
      (!derivedSession.value || d.session_id === derivedSession.value),
  ),
)

const sections = computed(() => {
  const byFile = new Map<string, WorldEntry[]>()
  for (const e of entries.value) {
    const bucket = byFile.get(e.file)
    if (bucket) bucket.push(e)
    else byFile.set(e.file, [e])
  }
  return [...byFile.entries()].map(([file, rows]) => ({ file, rows }))
})

async function loadWorlds(prefer?: string) {
  loading.value = true
  error.value = ''
  try {
    const res = await worldApi.list()
    worlds.value = res.items
    const want =
      prefer ??
      (worlds.value.some((w) => w.world_id === activeId.value) ? activeId.value : '')
    activeId.value = want || worlds.value[0]?.world_id || ''
    if (activeId.value) await loadEntries()
    else {
      entries.value = []
      derived.value = []
      showConfig.value = false
    }
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取世界书失败'
  } finally {
    loading.value = false
  }
}

async function loadEntries() {
  if (!activeId.value) {
    entries.value = []
    derived.value = []
    return
  }
  loadingEntries.value = true
  error.value = ''
  derived.value = []
  try {
    const res = await worldApi.get(activeId.value)
    entries.value = res.entries
    cfgName.value = res.name || ''
    cfgScene.value = res.default_scene || ''
    cfgStyle.value = res.style || ''
    cfgCards.value = [...(res.demo_cards || [])]
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取条目失败'
  } finally {
    loadingEntries.value = false
  }
  try {
    const res = await worldApi.derived(activeId.value)
    derived.value = res.items
  } catch {
    derived.value = []
  }
}

async function writebackDerived(d: WorldDerived) {
  if (reviewing.value) return
  reviewing.value = d.wid
  error.value = ''
  notice.value = ''
  try {
    const res = await worldApi.writebackDerived(activeId.value, d.wid)
    notice.value = `已把衍生设定「${res.title}」写回世界书 ${res.file}（现在共 ${res.entry_count} 条条目）`
    await loadEntries()
  } catch (e) {
    error.value = (e as ApiError).message ?? '写回世界书失败'
  } finally {
    reviewing.value = ''
  }
}

function askDeleteDerived(d: WorldDerived) {
  confirmDerived.value = d
}

async function deleteDerived() {
  const d = confirmDerived.value
  if (!d || reviewing.value) return
  reviewing.value = d.wid
  error.value = ''
  notice.value = ''
  try {
    await worldApi.removeDerived(activeId.value, d.wid)
    confirmDerived.value = null
    notice.value = `已删除衍生设定「${d.parent_topic || '衍生设定'}」`
    await loadEntries()
  } catch (e) {
    error.value = (e as ApiError).message ?? '删除衍生设定失败'
  } finally {
    reviewing.value = ''
  }
}

async function review(d: WorldDerived, action: 'adopt' | 'reject' | 'pending') {
  if (reviewing.value) return
  reviewing.value = d.wid
  error.value = ''
  notice.value = ''
  try {
    const res = await worldApi.reviewDerived(activeId.value, d.wid, action)
    const idx = derived.value.findIndex((x) => x.wid === d.wid)
    if (idx >= 0) derived.value.splice(idx, 1, res.item)
    const verb = { adopt: '已采纳', reject: '已忽略', pending: '已设为待确认' }[action]
    notice.value = `${verb}衍生设定「${res.item.parent_topic || '衍生设定'}」`
    await loadEntries()
  } catch (e) {
    error.value = (e as ApiError).message ?? '更新衍生设定失败'
  } finally {
    reviewing.value = ''
  }
}

function selectWorld(id: string) {
  if (loadingEntries.value) return
  activeId.value = id
  notice.value = ''
  showConfig.value = false
  derivedStatus.value = ''
  derivedSource.value = ''
  derivedSession.value = ''
  void loadEntries()
}

async function loadWorldCards() {
  if (!activeId.value) {
    worldCards.value = []
    return
  }
  try {
    const res = await sikApi.list('', activeId.value)
    worldCards.value = res.items
  } catch {
    worldCards.value = []
  }
}

function toggleConfig() {
  showConfig.value = !showConfig.value
  if (showConfig.value) void loadWorldCards()
}

function toggleDemoCard(cardId: string) {
  const idx = cfgCards.value.indexOf(cardId)
  if (idx >= 0) cfgCards.value.splice(idx, 1)
  else if (cfgCards.value.length < 12) cfgCards.value.push(cardId)
}

async function saveConfig() {
  if (!activeId.value || configSaving.value) return
  configSaving.value = true
  error.value = ''
  notice.value = ''
  try {
    const res = await worldApi.update(activeId.value, {
      name: cfgName.value.trim(),
      default_scene: cfgScene.value.trim(),
      style: cfgStyle.value.trim(),
      demo_cards: [...cfgCards.value],
    })
    notice.value = `已保存世界「${res.world.name || activeId.value}」的配置`
    await loadWorlds(activeId.value)
  } catch (e) {
    error.value = (e as ApiError).message ?? '保存世界配置失败'
  } finally {
    configSaving.value = false
  }
}

function pickFile() {
  fileInput.value?.click()
}

async function onPickFile(ev: Event) {
  const input = ev.target as HTMLInputElement
  const files = [...(input.files ?? [])]
  input.value = ''
  if (!files.length || !activeId.value) return
  importing.value = true
  error.value = ''
  notice.value = ''
  const ok: string[] = []
  try {
    for (const f of files) {
      if (!f.name.toLowerCase().endsWith('.md')) {
        error.value = `只能导入 .md 文件：${f.name}`
        continue
      }
      try {
        const res = await worldApi.importMd(activeId.value, f, overwrite.value)
        ok.push(`${res.file}（${res.entry_count} 条）`)
      } catch (e) {
        error.value = `${f.name}：${(e as ApiError).message ?? '导入失败'}`
      }
    }
    if (ok.length) {
      notice.value = `已导入：${ok.join('、')}`
      await loadWorlds(activeId.value)
    }
  } finally {
    importing.value = false
  }
}

function pickZip() {
  zipInput.value?.click()
}

function zipSummary(res: ZipImportResult): string {
  const parts: string[] = []
  if (res.kind === 'world') {
    const verb = res.world_created ? '已新建' : '已更新'
    parts.push(
      `${verb}世界「${res.world?.name || res.world_id}」（${res.world_id}）`,
    )
    if (res.md_imported.length) parts.push(`世界书 ${res.md_imported.length} 篇`)
  }
  const okCards = res.cards.filter((c) => c.ok !== false).length
  const dup = res.cards.filter((c) => c.ok !== false && c.duplicate).length
  if (okCards) {
    parts.push(`${okCards} 张角色卡${dup ? `（其中 ${dup} 张已存在）` : ''}`)
  }
  if (res.skipped.length) parts.push(`跳过 ${res.skipped.length} 个文件`)
  return parts.join('，')
}

function onPickZip(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.zip')) {
    error.value = '只能导入 .zip 压缩包'
    return
  }
  error.value = ''
  notice.value = ''
  zipFile.value = file
  zipDialogOpen.value = true
}

function closeZipDialog() {
  zipDialogOpen.value = false
}

async function onZipImported(res: ZipImportResult) {
  zipDialogOpen.value = false
  zipFile.value = null
  if (res.errors?.length) {
    const shown = res.errors
      .slice(0, 3)
      .map((e) => `${e.file}：${e.message}`)
      .join('；')
    error.value =
      res.errors.length > 3 ? `${shown} 等 ${res.errors.length} 条问题` : shown
  }
  notice.value = zipSummary(res)
  const prefer = res.kind === 'world' ? res.world_id : activeId.value
  await loadWorlds(prefer || undefined)
}

async function createWorld() {
  if (creating.value) return
  const id = newId.value.trim()
  if (!/^[A-Za-z0-9_-]{1,40}$/.test(id)) {
    error.value = '世界 id 只能包含字母、数字、下划线或短横线（1–40 位）'
    return
  }
  creating.value = true
  error.value = ''
  try {
    const res = await worldApi.create(id, newName.value.trim())
    showCreate.value = false
    newId.value = ''
    newName.value = ''
    notice.value = `已新建世界：${res.world.name}`
    await loadWorlds(res.world.world_id)
  } catch (e) {
    error.value = (e as ApiError).message ?? '新建世界失败'
  } finally {
    creating.value = false
  }
}

function exportWorld() {
  if (!activeId.value) return
  const link = document.createElement('a')
  link.href = worldApi.exportUrl(activeId.value)
  link.download = `${activeId.value}.zip`
  document.body.appendChild(link)
  link.click()
  link.remove()
}

async function deleteWorld() {
  if (!activeId.value || deleting.value) return
  const wid = activeId.value
  const label = active.value?.name || wid
  deleting.value = true
  error.value = ''
  notice.value = ''
  try {
    const res = await worldApi.remove(wid)
    confirmDelete.value = false
    entries.value = []
    derived.value = []
    showConfig.value = false
    notice.value =
      `已删除世界「${label}」（会话 ${res.sessions_deleted} 个、角色卡 ${res.cards_deleted} 张、` +
      `衍生 ${res.derived_deleted} 条）`
    await loadWorlds()
  } catch (e) {
    error.value = (e as ApiError).message ?? '删除世界失败'
  } finally {
    deleting.value = false
  }
}

onMounted(() => {
  void loadWorlds()
})
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div class="head-left">
        <p class="eyebrow">WORLDBOOK</p>
        <h1 class="page-title">世界书</h1>
        <p class="page-sub">每个世界一个文件夹：世界观 md 与 cards/*.sik 同目录，可新建世界、导入 md 或 .zip（世界包 / 角色卡包）、导出世界包、翻阅条目与删除世界</p>
      </div>
      <div class="head-actions">
        <button class="btn btn-ghost" @click="showCreate = !showCreate">
          {{ showCreate ? '收起新建' : '＋ 新建世界' }}
        </button>
      </div>
    </header>

    <div v-if="showCreate" class="create-box">
      <label class="field">
        <span>世界 id（英文，用作文件夹名）</span>
        <input v-model="newId" class="input" placeholder="例如 silver-coast" maxlength="40" @keydown.enter="createWorld" />
      </label>
      <label class="field">
        <span>显示名（可留空）</span>
        <input v-model="newName" class="input" placeholder="例如 银海岸与潮汐王国" maxlength="60" @keydown.enter="createWorld" />
      </label>
      <button class="btn btn-primary" :disabled="creating" @click="createWorld">
        {{ creating ? '创建中…' : '创建' }}
      </button>
    </div>

    <div class="layout">
      <aside class="world-list">
        <button
          v-for="w in worlds"
          :key="w.world_id"
          class="world-item"
          :class="{ active: w.world_id === activeId }"
          @click="selectWorld(w.world_id)"
        >
          <strong>{{ w.name }}</strong>
          <span class="wid">{{ w.world_id }}</span>
          <span class="wmeta">{{ w.file_count }} 篇 · {{ w.entry_count }} 条 · {{ w.card_count }} 张卡</span>
        </button>
        <p v-if="loading" class="hint">读取中…</p>
        <p v-else-if="!worlds.length" class="hint">还没有世界书。点右上角「＋ 新建世界」或「导入 .zip」开始。</p>
      </aside>

      <section class="book">
        <div class="book-bar">
          <div class="book-title">
            <h2>{{ active?.name || activeId || '还没有世界' }}</h2>
            <span v-if="active" class="wid">{{ active.world_id }}</span>
          </div>
          <div class="book-actions">
            <button class="btn btn-ghost" :disabled="!activeId" @click="toggleConfig">
              {{ showConfig ? '收起配置' : '世界配置' }}
            </button>
            <label class="overwrite" title="同名 md 文件存在时是否覆盖">
              <input v-model="overwrite" type="checkbox" />
              覆盖同名文件
            </label>
            <input
              ref="fileInput"
              type="file"
              accept=".md"
              multiple
              class="hidden-file"
              @change="onPickFile"
            />
            <button class="btn btn-primary" :disabled="importing || !activeId" @click="pickFile">
              {{ importing ? '导入中…' : '导入 .md' }}
            </button>
            <input
              ref="zipInput"
              type="file"
              accept=".zip"
              class="hidden-file"
              @change="onPickZip"
            />
            <button class="btn btn-ghost" @click="pickZip">导入 .zip</button>
            <button class="btn btn-ghost" :disabled="!activeId" @click="exportWorld">
              导出 .zip
            </button>
            <button
              class="btn btn-danger btn-sm"
              :disabled="!activeId || deleting"
              @click="confirmDelete = true"
            >
              删除世界
            </button>
          </div>
        </div>

        <section v-if="showConfig && activeId" class="config-box">
          <div class="config-grid">
            <label class="field">
              <span>显示名</span>
              <input v-model="cfgName" class="input" placeholder="世界显示名" maxlength="60" />
            </label>
            <label class="field">
              <span>默认场景</span>
              <input
                v-model="cfgScene"
                class="input"
                placeholder="玩家不填场景时使用，例如 霜灯镇 · 三灯酒馆大堂"
                maxlength="120"
              />
            </label>
            <label class="field">
              <span>世界体裁 / 基调</span>
              <input v-model="cfgStyle" class="input" placeholder="例如 西幻 · 雪谷 · 低魔" maxlength="60" />
            </label>
          </div>
          <div class="cfg-cards">
            <span class="cfg-label">
              演示卡（新建会话勾「演示」时自动挂上的角色卡，已选 {{ cfgCards.length }} / 12）
            </span>
            <div class="cfg-card-list">
              <label
                v-for="card in worldCards"
                :key="card.card_id"
                class="cfg-card"
                :class="{ picked: cfgCards.includes(card.card_id) }"
              >
                <input
                  type="checkbox"
                  :checked="cfgCards.includes(card.card_id)"
                  @change="toggleDemoCard(card.card_id)"
                />
                <span>{{ card.name }}</span>
              </label>
              <p v-if="!worldCards.length" class="cfg-empty">这个世界还没有角色卡。</p>
            </div>
          </div>
          <div class="cfg-actions">
            <button class="btn btn-primary" :disabled="configSaving" @click="saveConfig">
              {{ configSaving ? '保存中…' : '保存配置' }}
            </button>
          </div>
        </section>

        <p v-if="error" class="err">{{ error }}</p>
        <p v-if="notice" class="ok">{{ notice }}</p>
        <p v-if="loadingEntries" class="hint">正在读取条目…</p>

        <div v-if="!loadingEntries && !entries.length && !derived.length" class="empty">
          <div class="empty-sigil">◇</div>
          <p v-if="!worlds.length">
            还没有任何世界。点右上角「＋ 新建世界」创建一个自己的世界，或者导入 .zip 世界包。
          </p>
          <p v-else>这个世界还是空的。导入一份 .md（`## 标题` 会被切成条目），或者直接写进世界目录。</p>
        </div>

        <template v-else>
          <section v-for="s in sections" :key="s.file" class="file-block">
            <header class="file-head">
              <h3>{{ s.file }}</h3>
              <span class="count">{{ s.rows.length }} 条</span>
            </header>
            <ul class="entries">
              <li v-for="e in s.rows" :key="e.entry_id" class="entry">
                <div class="entry-head">
                  <strong>{{ e.title }}</strong>
                  <span class="badge" :title="'常驻核心阈值 importance >= 4'">重要度 {{ e.importance }}</span>
                  <span v-for="t in e.tags" :key="t" class="tag">{{ t }}</span>
                </div>
                <p class="body">{{ e.body }}</p>
              </li>
            </ul>
          </section>

          <section v-if="derived.length" class="file-block derived-block">
            <header class="file-head">
              <h3>世界观衍生（从剧情里提炼）</h3>
              <span class="count">
                {{ filteredDerived.length === derived.length ? `${derived.length} 条` : `${filteredDerived.length} / ${derived.length} 条` }}
              </span>
            </header>
            <p class="derived-hint">
              每轮结束时从剧情里提炼出的新设定，只有「采纳」的才会进入核心上下文与检索；
              「写回 md」会把它变成世界书里的普通条目（写进 99-衍生设定.md）并从衍生列表移除；
              点「采纳 / 待审 / 忽略」可随时改判。
            </p>
            <div class="derived-filters">
              <label>
                状态
                <select v-model="derivedStatus" class="select">
                  <option value="">全部</option>
                  <option v-for="(label, key) in DERIVED_STATUS" :key="key" :value="key">
                    {{ label }}
                  </option>
                </select>
              </label>
              <label>
                来源
                <select v-model="derivedSource" class="select">
                  <option value="">全部</option>
                  <option v-for="(label, key) in DERIVED_SOURCES" :key="key" :value="key">
                    {{ label }}
                  </option>
                </select>
              </label>
              <label>
                会话
                <select v-model="derivedSession" class="select">
                  <option value="">全部</option>
                  <option v-for="s in derivedSessions" :key="s" :value="s">{{ s }}</option>
                </select>
              </label>
            </div>
            <p v-if="!filteredDerived.length" class="derived-hint">
              当前筛选条件下没有衍生条目。
            </p>
            <ul class="entries">
              <li v-for="d in filteredDerived" :key="d.wid" class="entry derived-entry">
                <div class="entry-head">
                  <strong>{{ d.parent_topic || '衍生设定' }}</strong>
                  <span class="badge" :class="'st-' + d.status">
                    {{ DERIVED_STATUS[d.status] || d.status }}
                  </span>
                  <span class="badge">{{ DERIVED_SOURCES[d.source] || d.source }}</span>
                  <span class="badge">重要度 {{ d.importance }}</span>
                  <span class="badge">置信 {{ Math.round((d.confidence || 0) * 100) }}%</span>
                  <span v-if="d.session_id" class="badge" :title="d.session_id">
                    会话 {{ d.session_id.slice(-6) }}
                  </span>
                  <span v-for="t in d.tags" :key="t" class="tag">{{ t }}</span>
                  <span class="derived-actions">
                    <button
                      v-if="d.status !== 'promoted'"
                      class="mini-btn"
                      :disabled="reviewing === d.wid"
                      @click="review(d, 'adopt')"
                    >采纳</button>
                    <button
                      v-if="d.status !== 'pending_review'"
                      class="mini-btn"
                      :disabled="reviewing === d.wid"
                      @click="review(d, 'pending')"
                    >待审</button>
                    <button
                      v-if="d.status !== 'rejected'"
                      class="mini-btn"
                      :disabled="reviewing === d.wid"
                      @click="review(d, 'reject')"
                    >忽略</button>
                    <button
                      class="mini-btn"
                      :disabled="reviewing === d.wid"
                      title="写进 99-衍生设定.md，成为普通世界书条目"
                      @click="writebackDerived(d)"
                    >写回 md</button>
                    <button
                      class="mini-btn danger"
                      :disabled="reviewing === d.wid"
                      @click="askDeleteDerived(d)"
                    >删除</button>
                  </span>
                </div>
                <p class="body">{{ d.summary }}</p>
              </li>
            </ul>
          </section>
        </template>
      </section>
    </div>

    <ConfirmDialog
      :open="confirmDelete"
      :title="`删除世界「${active?.name || activeId}」？`"
      desc="世界目录里的 md、角色卡、该世界的会话与衍生设定都会一起删除，不可恢复。"
      confirm-text="删除"
      danger
      @confirm="deleteWorld"
      @cancel="confirmDelete = false"
    />

    <ConfirmDialog
      :open="confirmDerived !== null"
      :title="`删除衍生设定「${confirmDerived?.parent_topic || '衍生设定'}」？`"
      desc="这条从剧情里提炼的设定会从衍生列表移除，不会写进世界书的 md，也不可恢复。"
      confirm-text="删除"
      danger
      @confirm="deleteDerived"
      @cancel="confirmDerived = null"
    />

    <ZipImportDialog
      :open="zipDialogOpen"
      :file="zipFile"
      :target-world="activeId || undefined"
      :initial-overwrite="overwrite"
      @close="closeZipDialog"
      @imported="onZipImported"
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

.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.create-box {
  display: flex;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 12px;
  padding: 14px 16px;
  margin-bottom: 18px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
}

.create-box .field {
  flex: 1 1 200px;
}

.layout {
  display: grid;
  grid-template-columns: 240px minmax(0, 1fr);
  gap: 22px;
  align-items: start;
}

.world-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.world-item {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 2px;
  padding: 10px 12px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  color: var(--text);
  font: inherit;
  text-align: left;
  cursor: pointer;
}

.world-item:hover {
  border-color: var(--line-strong);
}

.world-item.active {
  border-color: var(--accent-line);
  background: var(--accent-soft);
}

.world-item strong {
  font-family: var(--font-display);
  font-size: 15px;
  font-weight: 600;
}

.wid {
  font-size: 11px;
  color: var(--text-faint);
  letter-spacing: 0.04em;
}

.wmeta {
  font-size: 11px;
  color: var(--text-dim);
}

.book {
  min-width: 0;
}

.book-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line);
  margin-bottom: 12px;
}

.book-title {
  display: flex;
  align-items: baseline;
  gap: 10px;
}

.book-title h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 600;
}

.book-actions {
  display: flex;
  align-items: center;
  gap: 10px;
}

.overwrite {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-dim);
  cursor: pointer;
}

.hidden-file {
  display: none;
}

.config-box {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 14px 16px;
  margin-bottom: 14px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
}

.config-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 12px;
}

.cfg-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.cfg-label {
  font-size: 12px;
  color: var(--text-dim);
}

.cfg-card-list {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.cfg-card {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  font-size: 12px;
  color: var(--text-dim);
  cursor: pointer;
}

.cfg-card.picked {
  border-color: var(--accent-line);
  background: var(--accent-soft);
  color: var(--accent);
}

.cfg-empty {
  margin: 0;
  font-size: 12px;
  color: var(--text-faint);
}

.cfg-actions {
  display: flex;
  gap: 8px;
}

.empty {
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 56px 24px;
  border: 1px dashed var(--line-strong);
  border-radius: var(--r-lg);
  color: var(--text-dim);
  text-align: center;
  font-size: 13px;
  line-height: 1.9;
}

.empty-sigil {
  color: var(--accent);
  font-size: 16px;
  opacity: 0.8;
}

.file-block {
  margin-bottom: 20px;
}

.file-head {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-bottom: 8px;
}

.file-head h3 {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.04em;
  color: var(--text-dim);
}

.count {
  font-size: 11px;
  color: var(--text-faint);
}

.entries {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.entry {
  padding: 12px 14px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
}

.entry-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.entry-head strong {
  font-size: 14px;
}

.badge {
  padding: 1px 8px;
  font-size: 10px;
  color: var(--text-faint);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
}

.tag {
  padding: 1px 7px;
  font-size: 10px;
  color: var(--text-faint);
  background: var(--surface-2);
  border-radius: 999px;
}

.body {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.85;
  white-space: pre-wrap;
  word-break: break-word;
}

.derived-block {
  margin-top: 6px;
  padding-top: 14px;
  border-top: 1px dashed var(--line);
}

.derived-hint {
  margin: 0 0 10px;
  font-size: 12px;
  color: var(--text-faint);
  line-height: 1.7;
}

.derived-entry {
  border-color: var(--accent-line);
}

.derived-filters {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 16px;
  margin: 0 0 10px;
}

.derived-filters label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  color: var(--text-faint);
  white-space: nowrap;
}

.derived-filters .select {
  padding: 4px 8px;
  font-size: 12px;
  min-width: 96px;
}

.derived-actions {
  margin-left: auto;
  display: inline-flex;
  gap: 6px;
}

.mini-btn {
  padding: 2px 9px;
  font-size: 11px;
  color: var(--text-dim);
  background: var(--surface-2);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  cursor: pointer;
}

.mini-btn:hover:not(:disabled) {
  border-color: var(--accent-line);
  color: var(--accent);
}

.mini-btn.danger:hover:not(:disabled) {
  border-color: var(--danger);
  color: var(--danger);
}

.mini-btn:disabled {
  opacity: 0.5;
  cursor: default;
}

.badge.st-promoted {
  color: var(--accent);
  border-color: var(--accent-line);
}

.badge.st-rejected {
  opacity: 0.65;
}

@media (max-width: 900px) {
  .layout {
    grid-template-columns: 1fr;
  }
}
</style>
