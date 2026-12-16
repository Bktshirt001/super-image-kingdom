<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import ConfirmDialog from '../../components/ConfirmDialog.vue'
import { sikApi, type SikCard, type SikCardMeta } from '../../api/endpoints/sik'
import { worldApi, type WorldRow } from '../../api/endpoints/world'
import type { ApiError } from '../../api/http'
import { useEsc } from '../../composables/useEsc'

const items = ref<SikCardMeta[]>([])
const worlds = ref<WorldRow[]>([])
const importWorld = ref('')
const details = ref<Record<string, SikCard>>({})
const loading = ref(false)
const error = ref('')
const importing = ref(false)
const detail = ref<SikCard | null>(null)
const pendingDelete = ref<SikCardMeta | null>(null)
const deleting = ref(false)
const fileInput = ref<HTMLInputElement | null>(null)

const activeCount = computed(() => items.value.length)

/** 按世界分组：世界顺序跟世界列表一致，未登记的世界归到末尾 */
const sections = computed(() => {
  const byWorld = new Map<string, SikCardMeta[]>()
  for (const c of items.value) {
    const wid = c.world_id || 'demo'
    const bucket = byWorld.get(wid)
    if (bucket) bucket.push(c)
    else byWorld.set(wid, [c])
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

useEsc(
  () => !!detail.value,
  () => {
    detail.value = null
  },
)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [res, w] = await Promise.all([sikApi.list(), worldApi.list()])
    items.value = res.items
    worlds.value = w.items
    if (!worlds.value.some((x) => x.world_id === importWorld.value)) {
      // 默认导入到「已经有卡的世界」，没有就退回第一个世界
      importWorld.value =
        worlds.value.find((x) => (x.card_count ?? 0) > 0)?.world_id ??
        worlds.value[0]?.world_id ??
        'demo'
    }
    const loaded: Record<string, SikCard> = {}
    await Promise.all(
      items.value.map(async (m) => {
        try {
          const d = await sikApi.get(m.card_id)
          loaded[m.card_id] = d.card
        } catch {
          /* 单张卡读不出来不影响列表 */
        }
      }),
    )
    details.value = loaded
  } catch (e) {
    error.value = (e as ApiError).message ?? '加载角色卡失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

function pickFile() {
  fileInput.value?.click()
}

async function onPickFile(ev: Event) {
  const input = ev.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file) return
  if (!file.name.toLowerCase().endsWith('.sik')) {
    error.value = '只能导入 .sik 文件'
    return
  }
  importing.value = true
  error.value = ''
  try {
    await sikApi.importFile(file, importWorld.value)
    await load()
  } catch (e) {
    error.value = (e as ApiError).message ?? '导入失败'
  } finally {
    importing.value = false
  }
}

function openCard(card: SikCardMeta) {
  detail.value = details.value[card.card_id] ?? null
  if (!detail.value) {
    void sikApi
      .get(card.card_id)
      .then((d) => {
        details.value = { ...details.value, [card.card_id]: d.card }
        detail.value = d.card
      })
      .catch((e: ApiError) => {
        error.value = e.message ?? '读取角色卡失败'
      })
  }
}

function exportCard(cardId: string) {
  const a = document.createElement('a')
  a.href = `/api/sik/${encodeURIComponent(cardId)}/export`
  a.download = `${cardId}.sik`
  document.body.appendChild(a)
  a.click()
  a.remove()
}

function askDelete(card: SikCardMeta) {
  pendingDelete.value = card
}

function askDeleteFromDetail() {
  const id = detail.value?.meta.card_id
  const found = items.value.find((x) => x.card_id === id)
  if (found) pendingDelete.value = found
}

async function confirmDelete() {
  const target = pendingDelete.value
  if (!target || deleting.value) return
  deleting.value = true
  error.value = ''
  try {
    await sikApi.remove(target.card_id)
    if (detail.value?.meta.card_id === target.card_id) detail.value = null
    pendingDelete.value = null
    await load()
  } catch (e) {
    error.value = (e as ApiError).message ?? '删除失败'
  } finally {
    deleting.value = false
  }
}

function text(value: unknown) {
  if (Array.isArray(value)) return value.join('；')
  return value == null ? '' : String(value)
}

function talkLevel(n: number) {
  if (n >= 2) return `${n}（很健谈）`
  if (n === 1) return '1（愿意搭话）'
  if (n === 0) return '0（一般）'
  if (n === -1) return '-1（寡言）'
  return `${n}（几乎不主动开口）`
}

function rows(card: SikCard) {
  return [
    ['别名', card.meta.aliases],
    ['身份', card.profile.identity],
    ['外貌', card.profile.appearance],
    ['性格', card.profile.personality],
    ['说话方式', card.profile.speech_style],
    ['与玩家关系', card.profile.relation_to_user],
    ['初登场', card.profile.first_scene],
    ['健谈度', talkLevel(card.profile.talkativeness ?? 0)],
    ['关键细节', card.profile.key_details],
  ]
    .map(([k, v]) => [k, text(v)])
    .filter(([, v]) => !!v)
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <p class="eyebrow">CHARACTERS</p>
        <h1 class="page-title">角色卡</h1>
        <p class="page-sub">
          {{ activeCount }} 张角色卡 · 按世界分文件夹：data/worlds/&lt;世界&gt;/cards/*.sik
        </p>
      </div>
      <div class="head-actions">
        <select v-model="importWorld" class="select world-select" title="导入到哪个世界">
          <option v-for="w in worlds" :key="w.world_id" :value="w.world_id">
            {{ w.name }} · {{ w.world_id }}
          </option>
        </select>
        <input
          ref="fileInput"
          type="file"
          accept=".sik"
          class="hidden-file"
          @change="onPickFile"
        />
        <button class="btn btn-primary" :disabled="importing" @click="pickFile">
          {{ importing ? '导入中…' : '导入 .sik' }}
        </button>
      </div>
    </header>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="loading && !items.length" class="hint loading">正在读取角色卡…</p>

    <div v-else-if="!items.length" class="empty">
      <div class="empty-sigil">◇</div>
      <p>卡库是空的。把一份 .sik 卡片文件拖进来，或者在右上角点「导入 .sik」。</p>
    </div>

    <template v-else>
      <section v-for="g in sections" :key="g.world_id" class="group">
        <header class="group-head">
          <div class="group-title">
            <h2>{{ g.name }}</h2>
            <span class="group-id">{{ g.world_id }}</span>
            <span class="group-count">worlds/{{ g.world_id }}/cards/ · {{ g.rows.length }} 张</span>
          </div>
        </header>
        <ul class="grid">
          <li v-for="c in g.rows" :key="c.card_id" class="card" @click="openCard(c)">
            <div class="avatar">{{ c.name.slice(0, 1) }}</div>
            <div class="c-main">
              <h2>{{ c.name }}</h2>
              <p class="identity">{{ details[c.card_id]?.profile.identity || '—' }}</p>
              <div class="tags">
                <span v-for="t in (c.tags || []).slice(0, 4)" :key="t" class="tag">{{ t }}</span>
              </div>
            </div>
            <span class="card-actions">
              <button class="btn btn-ghost btn-sm" title="下载这张 .sik 卡" @click.stop="exportCard(c.card_id)">
                导出
              </button>
              <button class="btn btn-danger btn-sm" @click.stop="askDelete(c)">删除</button>
            </span>
          </li>
        </ul>
      </section>
    </template>

    <Teleport to="body">
      <Transition name="dlg">
        <div v-if="detail" class="mask" @click.self="detail = null">
          <div class="dialog" role="dialog" aria-modal="true">
            <header class="d-head">
              <h2>{{ detail.meta.name }}</h2>
              <button class="x" aria-label="关闭" @click="detail = null">✕</button>
            </header>
            <div class="d-body">
              <p class="id-line">
                <span>{{ detail.meta.card_id }}</span>
                <span v-if="detail.meta.fingerprint">
                  指纹 {{ detail.meta.fingerprint.slice(0, 16) }}…
                </span>
                <span v-if="detail.meta.tags?.length">{{ detail.meta.tags.join(' / ') }}</span>
              </p>

              <dl class="kv">
                <template v-for="[k, v] in rows(detail)" :key="k">
                  <dt>{{ k }}</dt>
                  <dd>{{ v }}</dd>
                </template>
              </dl>

              <section v-if="detail.opening?.first_mes" class="block">
                <h3>开场白</h3>
                <p class="quote">{{ detail.opening.first_mes }}</p>
              </section>

              <section v-if="detail.opening?.mes_example" class="block">
                <h3>对话示例</h3>
                <p class="quote">{{ detail.opening.mes_example }}</p>
              </section>

              <section v-if="detail.lore?.length" class="block">
                <h3>设定条目</h3>
                <div v-for="(l, i) in detail.lore" :key="i" class="lore">
                  <strong>{{ l.title }}</strong>
                  <span class="keys">{{ (l.keys || []).join(' · ') }}</span>
                  <p>{{ l.content }}</p>
                </div>
              </section>
            </div>
            <footer class="d-foot">
              <button class="btn btn-ghost" @click="exportCard(detail.meta.card_id)">导出 .sik</button>
              <button class="btn btn-danger" @click="askDeleteFromDetail">删除这张卡</button>
              <button class="btn btn-ghost" @click="detail = null">关闭</button>
            </footer>
          </div>
        </div>
      </Transition>
    </Teleport>

    <ConfirmDialog
      :open="!!pendingDelete"
      :title="`删除「${pendingDelete?.name ?? ''}」？`"
      desc="卡片文件与登记记录会一起删除，已创建存档里的角色状态不受影响。"
      confirm-text="删除"
      danger
      @confirm="confirmDelete"
      @cancel="pendingDelete = null"
    />
  </div>
</template>

<style scoped>
.head-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.world-select {
  width: 190px;
}

.group {
  margin-bottom: 26px;
}

.group:last-child {
  margin-bottom: 0;
}

.group-head {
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

.group-title h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 22px;
  font-weight: 600;
  letter-spacing: 0.03em;
  color: var(--text);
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

.hidden-file {
  display: none;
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
  gap: 12px;
}

.card {
  position: relative;
  display: flex;
  gap: 14px;
  padding: 18px 18px 16px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  cursor: pointer;
  transition:
    border-color 0.2s ease,
    transform 0.2s var(--ease-out);
}

.card:hover {
  border-color: var(--accent-line);
  transform: translateY(-2px);
}

.avatar {
  flex: 0 0 42px;
  width: 42px;
  height: 42px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  background: var(--surface-3);
  border: 1px solid var(--accent-line);
  color: var(--accent);
  font-family: var(--font-display);
  font-size: 18px;
}

.c-main {
  min-width: 0;
  flex: 1;
}

.card h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 19px;
  font-weight: 600;
  letter-spacing: 0.03em;
}

.identity {
  margin: 4px 0 8px;
  color: var(--text-dim);
  font-size: 12px;
  line-height: 1.6;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tag {
  padding: 1px 7px;
  font-size: 10px;
  color: var(--text-faint);
  border: 1px solid var(--line);
  border-radius: 999px;
}

.del {
  position: absolute;
  top: 12px;
  right: 12px;
}

.card-actions {
  position: absolute;
  top: 12px;
  right: 12px;
  display: flex;
  gap: 6px;
}

.id-line {
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  margin: 0;
  color: var(--text-faint);
  font-size: 11px;
  letter-spacing: 0.04em;
}

.kv {
  display: grid;
  grid-template-columns: 92px 1fr;
  gap: 6px 14px;
  margin: 0;
}

.kv dt {
  color: var(--text-faint);
  font-size: 12px;
  letter-spacing: 0.06em;
}

.kv dd {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.7;
}

.block h3 {
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 500;
  letter-spacing: 0.14em;
  color: var(--text-faint);
}

.quote {
  margin: 0;
  padding: 10px 14px;
  border-left: 2px solid var(--accent-line);
  background: var(--surface-2);
  border-radius: 0 var(--r-sm) var(--r-sm) 0;
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.8;
  white-space: pre-wrap;
}

.lore {
  padding: 10px 0;
  border-top: 1px solid var(--line);
  font-size: 13px;
}

.lore strong {
  font-weight: 600;
  color: var(--text);
}

.lore .keys {
  margin-left: 8px;
  color: var(--text-faint);
  font-size: 11px;
}

.lore p {
  margin: 6px 0 0;
  color: var(--text-dim);
  line-height: 1.7;
  white-space: pre-wrap;
}
</style>
