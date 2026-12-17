<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { importerApi, type ZipImportResult, type ZipImportTask } from '../api/endpoints/importer'
import type { ApiError } from '../api/http'
import { useEsc } from '../composables/useEsc'

const props = withDefaults(
  defineProps<{
    open: boolean
    file: File | null
    targetWorld?: string
    initialOverwrite?: boolean
  }>(),
  { targetWorld: undefined, initialOverwrite: false },
)

const emit = defineEmits<{
  (e: 'close'): void
  (e: 'imported', result: ZipImportResult): void
}>()

const task = ref<ZipImportTask | null>(null)
const localError = ref('')
const formWorldId = ref('')
const formOverwrite = ref(props.initialOverwrite)
let timer: number | null = null

const preview = computed(() => task.value?.preview ?? null)
const busy = computed(() => {
  const s = task.value?.status
  return s === 'queued' || s === 'running' || s === 'committing'
})
const committing = computed(() => task.value?.status === 'committing')

function stopPolling() {
  if (timer !== null) {
    window.clearTimeout(timer)
    timer = null
  }
}

function applyTask(t: ZipImportTask) {
  task.value = t
  if (t.status === 'ready' && t.preview && !formWorldId.value) {
    formWorldId.value = t.preview.world_id
    formOverwrite.value = t.preview.overwrite || props.initialOverwrite
  }
}

function schedulePoll() {
  stopPolling()
  const status = task.value?.status
  if (!status || !['queued', 'running', 'committing'].includes(status)) return
  timer = window.setTimeout(() => void poll(), 180)
}

async function poll() {
  const id = task.value?.task_id
  if (!id || !props.open) return
  try {
    const t = await importerApi.task(id)
    applyTask(t)
    schedulePoll()
  } catch (e) {
    localError.value = (e as ApiError).message ?? '查询导入任务失败'
  }
}

async function start() {
  stopPolling()
  task.value = null
  localError.value = ''
  formWorldId.value = ''
  formOverwrite.value = props.initialOverwrite
  const f = props.file
  if (!f) {
    localError.value = '没有选择文件'
    return
  }
  try {
    const t = await importerApi.previewZip(f, {
      target_world: props.targetWorld || undefined,
      overwrite: props.initialOverwrite,
    })
    applyTask(t)
    schedulePoll()
  } catch (e) {
    localError.value = (e as ApiError).message ?? 'zip 上传失败'
  }
}

async function confirmImport() {
  const t = task.value
  const p = preview.value
  if (!t || !p || busy.value) return
  const wid = p.kind === 'world' ? formWorldId.value.trim() : undefined
  if (p.kind === 'world') {
    if (!wid) {
      localError.value = '请填写世界 id'
      return
    }
    if (!/^[A-Za-z0-9_-]{1,40}$/.test(wid)) {
      localError.value = '世界 id 只能包含字母、数字、下划线或短横线（1–40 位）'
      return
    }
  }
  localError.value = ''
  try {
    const res = await importerApi.commitZip({
      task_id: t.task_id,
      world_id: wid,
      target_world: p.kind === 'cards' ? props.targetWorld || p.world_id : undefined,
      overwrite: formOverwrite.value,
    })
    applyTask(res)
    schedulePoll()
  } catch (e) {
    localError.value = (e as ApiError).message ?? '提交导入失败'
  }
}

function close() {
  if (committing.value) return
  stopPolling()
  emit('close')
}

useEsc(
  () => props.open,
  () => {
    if (!committing.value) emit('close')
  },
)

watch(
  () => props.open,
  (v) => {
    if (v) void start()
    else stopPolling()
  },
)

watch(
  () => task.value?.status,
  (s) => {
    if (s === 'done' && task.value?.result) {
      stopPolling()
      emit('imported', task.value.result)
    }
  },
)

onBeforeUnmount(stopPolling)
</script>

<template>
  <Teleport to="body">
    <Transition name="dlg">
      <div v-if="open" class="mask" @click.self="close">
        <div class="dialog zip-dialog" role="dialog" aria-modal="true">
          <div class="d-head">
            <h2>导入 .zip</h2>
            <button class="x" type="button" @click="close">✕</button>
          </div>
          <div class="d-body">
            <p v-if="file" class="zip-name">{{ file.name }}</p>
            <p v-if="localError" class="err">{{ localError }}</p>

            <div v-if="busy" class="progress">
              <div class="bar">
                <div class="fill" :style="{ width: Math.max(2, task?.progress ?? 0) + '%' }" />
              </div>
              <div class="stage">
                {{ task?.stage || '处理中…' }}
                <span v-if="task && task.files_total">
                  （{{ task.files_done }} / {{ task.files_total }}）
                </span>
              </div>
            </div>

            <p v-if="task?.status === 'failed'" class="err">
              {{ task.error || '导入失败' }}
            </p>

            <template v-if="preview">
              <p class="zip-summary">
                <span class="badge">{{ preview.kind === 'world' ? '世界包' : '角色卡包' }}</span>
                共 {{ preview.zip.file_count }} 个文件
                <span v-if="preview.zip.wrapper" class="dim">
                  ，已去掉外层文件夹「{{ preview.zip.wrapper }}」
                </span>
              </p>

              <template v-if="preview.kind === 'world'">
                <div class="grid2">
                  <label class="field">
                    <span>世界 id（可改）</span>
                    <input v-model="formWorldId" class="input" maxlength="40" />
                  </label>
                  <div class="field">
                    <span>世界名</span>
                    <div class="ro">{{ preview.world_name || '（未命名）' }}</div>
                  </div>
                </div>
                <p v-if="preview.world_exists" class="warn">
                  世界「{{ preview.world_id }}」已存在，覆盖导入会更新同名文件与配置。
                </p>
                <label class="check">
                  <input v-model="formOverwrite" type="checkbox" />
                  覆盖已存在的世界
                </label>
                <p v-if="preview.world_config" class="cfg">
                  默认场景：{{ preview.world_config.default_scene || '（未设置）' }} ·
                  体裁：{{ preview.world_config.style || '（未设置）' }}
                </p>
              </template>
              <template v-else>
                <p class="zip-target">
                  导入到世界：<strong>{{ preview.world_name }}</strong>（{{ preview.world_id }}）
                </p>
              </template>

              <div v-if="preview.md.length" class="section">
                <h4>世界书文件（{{ preview.md.length }}）</h4>
                <ul>
                  <li v-for="m in preview.md" :key="m.file">
                    <span class="fname">{{ m.name }}</span>
                    <span v-if="m.ok" class="dim"> · {{ m.entry_count ?? 0 }} 条设定</span>
                    <span v-else class="issue"> · {{ m.error || '无法读取' }}</span>
                  </li>
                </ul>
              </div>

              <div v-if="preview.cards.length" class="section">
                <h4>角色卡（{{ preview.cards.length }}）</h4>
                <ul>
                  <li v-for="c in preview.cards" :key="c.file">
                    <span class="fname">{{ c.name || c.file }}</span>
                    <span v-if="c.ok" class="dim">
                      · {{ c.format || 'card' }}
                      <template v-if="c.identity"> · {{ c.identity }}</template>
                      <template v-if="c.has_avatar"> · 有头像</template>
                    </span>
                    <span v-if="c.ok && c.duplicate" class="chip">已存在</span>
                    <span v-else-if="c.ok && c.moved_from" class="chip">
                      从「{{ c.moved_from }}」迁移
                    </span>
                    <span v-if="!c.ok" class="issue"> · {{ c.message || c.error || '无法导入' }}</span>
                  </li>
                </ul>
              </div>

              <div v-if="preview.skipped.length" class="section">
                <h4>跳过（{{ preview.skipped.length }}）</h4>
                <ul>
                  <li v-for="s in preview.skipped" :key="s.file">
                    <span class="fname">{{ s.file }}</span>
                    <span class="dim"> · {{ s.reason }}</span>
                  </li>
                </ul>
              </div>

              <div v-if="preview.errors.length" class="section err">
                <h4>问题（{{ preview.errors.length }}）</h4>
                <ul>
                  <li v-for="e in preview.errors" :key="e.file">
                    <span class="fname">{{ e.file }}</span>
                    <span class="issue"> · {{ e.message }}</span>
                  </li>
                </ul>
              </div>
            </template>
          </div>
          <div class="d-foot">
            <button class="btn btn-ghost" :disabled="busy" @click="close">取消</button>
            <button class="btn btn-primary" :disabled="!preview || busy" @click="confirmImport">
              {{ committing ? '导入中…' : task?.status === 'failed' && preview ? '重试导入' : '确认导入' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.zip-dialog {
  max-width: 660px;
}

.zip-name {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  word-break: break-all;
}

.err {
  margin: 0;
  color: var(--danger);
  font-size: 13px;
  line-height: 1.6;
}

.progress {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.progress .bar {
  height: 6px;
  border-radius: 999px;
  background: var(--surface-3);
  overflow: hidden;
}

.progress .fill {
  height: 100%;
  background: var(--accent);
  transition: width 0.18s ease;
}

.progress .stage {
  color: var(--text-dim);
  font-size: 12px;
}

.zip-summary {
  margin: 0;
  font-size: 13px;
  color: var(--text);
}

.badge {
  display: inline-block;
  margin-right: 8px;
  padding: 2px 8px;
  border-radius: 999px;
  border: 1px solid var(--line-strong);
  color: var(--accent);
  font-size: 12px;
}

.dim {
  color: var(--text-faint);
}

.grid2 {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.ro {
  padding: 9px 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--surface-2);
  font-size: 13px;
  color: var(--text);
  min-height: 36px;
}

.warn {
  margin: 0;
  color: var(--warning);
  font-size: 13px;
}

.check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--text-dim);
}

.cfg {
  margin: 0;
  color: var(--text-faint);
  font-size: 12px;
}

.zip-target {
  margin: 0;
  font-size: 13px;
  color: var(--text-dim);
}

.zip-target strong {
  color: var(--text);
}

.section h4 {
  margin: 0 0 6px;
  font-size: 12px;
  color: var(--text-dim);
  letter-spacing: 0.04em;
  font-weight: 500;
}

.section ul {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.section li {
  font-size: 13px;
  line-height: 1.6;
  color: var(--text);
}

.fname {
  color: var(--text);
}

.chip {
  display: inline-block;
  margin-left: 8px;
  padding: 1px 7px;
  border-radius: 999px;
  border: 1px solid var(--line-strong);
  color: var(--text-dim);
  font-size: 11px;
}

.issue {
  color: var(--danger);
}

.section.err h4 {
  color: var(--danger);
}
</style>
