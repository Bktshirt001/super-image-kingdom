<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { worldApi, type WorldRow } from '../api/endpoints/world'
import { sikApi, type SikCardMeta } from '../api/endpoints/sik'
import { sessionApi, type SessionRow } from '../api/endpoints/session'
import type { ApiError } from '../api/http'
import { useEsc } from '../composables/useEsc'

const props = defineProps<{ open: boolean; initialWorldId?: string }>()
const emit = defineEmits<{ (e: 'close'): void; (e: 'created', row: SessionRow): void }>()

useEsc(
  () => props.open,
  () => emit('close'),
)

const title = ref('未命名冒险')
const worldId = ref('')
const selected = ref<string[]>([])
const worlds = ref<WorldRow[]>([])
const cards = ref<SikCardMeta[]>([])
const loading = ref(false)
const submitting = ref(false)
const error = ref('')

const currentWorld = computed(() => worlds.value.find((w) => w.world_id === worldId.value))
/** 只能挑当前世界的卡：客户端筛选，避免切世界时反复请求 */
const worldCards = computed(() => cards.value.filter((c) => c.world_id === worldId.value))

watch(worldId, () => {
  selected.value = []
})

watch(
  () => props.open,
  (open) => {
    if (!open) return
    title.value = '未命名冒险'
    worldId.value = props.initialWorldId || ''
    selected.value = []
    error.value = ''
    void loadOptions()
  },
)

async function loadOptions() {
  loading.value = true
  try {
    const [w, c] = await Promise.all([worldApi.list(), sikApi.list()])
    worlds.value = w.items
    cards.value = c.items
    if (!worlds.value.some((x) => x.world_id === worldId.value)) {
      worldId.value = worlds.value[0]?.world_id ?? ''
    }
    selected.value = []
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取世界书与角色卡失败'
  } finally {
    loading.value = false
  }
}

function toggle(cardId: string) {
  const i = selected.value.indexOf(cardId)
  if (i >= 0) selected.value.splice(i, 1)
  else selected.value.push(cardId)
}

async function submit() {
  if (submitting.value) return
  if (!worldId.value) {
    error.value = '还没有可用的世界，请先到「世界书」页新建世界或导入 .zip 世界包'
    return
  }
  submitting.value = true
  error.value = ''
  try {
    const row = await sessionApi.create({
      title: title.value.trim() || '未命名冒险',
      world_id: worldId.value,
      cards: selected.value,
    })
    emit('created', row)
  } catch (e) {
    error.value = (e as ApiError).message ?? '创建失败'
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <Teleport to="body">
    <Transition name="dlg">
      <div v-if="open" class="mask" @click.self="emit('close')">
        <div class="dialog" role="dialog" aria-modal="true">
          <header class="d-head">
            <h2>开启新的故事</h2>
            <button class="x" aria-label="关闭" @click="emit('close')">✕</button>
          </header>

          <div class="d-body">
            <label class="field">
              <span>标题</span>
              <input v-model="title" class="input" maxlength="60" placeholder="给这段故事起个名字" />
            </label>

            <label class="field">
              <span>世界书</span>
              <select v-model="worldId" class="select" :disabled="loading || !worlds.length">
                <option v-if="!worlds.length" value="">还没有世界书</option>
                <option v-for="w in worlds" :key="w.world_id" :value="w.world_id">
                  {{ w.name }} · {{ w.world_id }}（{{ w.card_count ?? 0 }} 张卡）
                </option>
              </select>
              <small v-if="!loading && !worlds.length" class="hint">
                还没有可用的世界。去「世界书」页新建世界，或导入 .zip 世界包，再回来开局。
              </small>
              <small v-else-if="currentWorld" class="hint">
                {{ currentWorld.file_count }} 个文件 · {{ currentWorld.entry_count }} 条设定 ·
                {{ currentWorld.core_count }} 条常驻上下文 · {{ currentWorld.card_count ?? 0 }} 张卡
              </small>
            </label>

            <div class="field">
              <span>
                登场角色卡
                <em v-if="worldCards.length">（已选 {{ selected.length }} / {{ worldCards.length }}）</em>
              </span>
              <p v-if="loading" class="hint">正在读取角色卡…</p>
              <p v-else-if="!worldCards.length" class="hint">
                这个世界还没有角色卡。去「角色卡」页把 .sik 导入到这个世界，再回来开局。
              </p>
              <div v-else class="pick-grid">
                <button
                  v-for="c in worldCards"
                  :key="c.card_id"
                  type="button"
                  class="pick"
                  :class="{ on: selected.includes(c.card_id) }"
                  @click="toggle(c.card_id)"
                >
                  <strong>{{ c.name }}</strong>
                  <span class="pick-tags">
                    <span v-for="t in (c.tags || []).slice(0, 3)" :key="t" class="tag">{{ t }}</span>
                  </span>
                </button>
              </div>
              <small class="hint">
                带「主角」标签的卡会成为你的角色；其余卡的设定会进入本会话的角色池。
              </small>
            </div>

            <p v-if="error" class="err">{{ error }}</p>
          </div>

          <footer class="d-foot">
            <button class="btn btn-ghost" @click="emit('close')">取消</button>
            <button
              class="btn btn-primary"
              :disabled="submitting || loading || !worldId"
              @click="submit"
            >
              {{ submitting ? '创建中…' : '开始故事' }}
            </button>
          </footer>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.pick-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
  gap: 8px;
}

.pick {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 6px;
  padding: 10px 12px;
  text-align: left;
  font: inherit;
  color: var(--text-dim);
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  cursor: pointer;
  transition:
    border-color 0.18s ease,
    background 0.18s ease,
    color 0.18s ease;
}

.pick:hover {
  border-color: var(--line-strong);
  color: var(--text);
}

.pick.on {
  border-color: var(--accent);
  color: var(--text);
  background: var(--accent-soft);
}

.pick strong {
  font-size: 13px;
  font-weight: 600;
  letter-spacing: 0.03em;
}

.pick-tags {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

.tag {
  padding: 1px 6px;
  font-size: 10px;
  color: var(--text-faint);
  border: 1px solid var(--line);
  border-radius: 999px;
}
</style>
