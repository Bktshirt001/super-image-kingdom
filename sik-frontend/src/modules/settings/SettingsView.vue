<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { settingsApi, type EngineInfo, type LLMProfile } from '../../api/endpoints/settings'
import type { ApiError } from '../../api/http'

const form = ref<LLMProfile>({
  name: 'default',
  provider: 'openai_compat',
  base_url: 'https://api.deepseek.com/v1',
  api_key: '',
  model: 'deepseek-chat',
  supports_json_mode: true,
  max_tokens: 1024,
  temperature: 0.8,
})

const maskedKey = ref('')
const hasKey = ref(false)
const mode = ref('demo')
const loading = ref(false)
const saving = ref(false)
const testing = ref(false)
const error = ref('')
const notice = ref('')
const testResult = ref<{ ok: boolean; text: string } | null>(null)
const engine = ref<EngineInfo | null>(null)

async function load() {
  loading.value = true
  error.value = ''
  try {
    const [llm, eng] = await Promise.all([settingsApi.llm(), settingsApi.engine()])
    engine.value = eng
    hasKey.value = llm.has_key
    mode.value = llm.mode
    if (llm.profile) {
      maskedKey.value = llm.profile.api_key
      form.value = { ...form.value, ...llm.profile, api_key: '' }
    }
  } catch (e) {
    error.value = (e as ApiError).message ?? '读取设置失败'
  } finally {
    loading.value = false
  }
}

onMounted(load)

async function save() {
  if (saving.value) return
  saving.value = true
  error.value = ''
  notice.value = ''
  testResult.value = null
  try {
    const res = await settingsApi.saveLlm({ ...form.value, api_key: form.value.api_key.trim() })
    hasKey.value = res.has_key
    mode.value = res.mode
    maskedKey.value = res.api_key
    form.value.api_key = ''
    notice.value = '已保存'
  } catch (e) {
    error.value = (e as ApiError).message ?? '保存失败'
  } finally {
    saving.value = false
  }
}

async function test() {
  if (testing.value) return
  testing.value = true
  error.value = ''
  notice.value = ''
  testResult.value = null
  try {
    const res = await settingsApi.testLlm()
    testResult.value = res.ok
      ? { ok: true, text: `${res.provider} · ${res.model} 回复：${res.reply ?? '（空）'}` }
      : { ok: false, text: res.error || '测试失败' }
  } catch (e) {
    testResult.value = { ok: false, text: (e as ApiError).message ?? '测试失败' }
  } finally {
    testing.value = false
  }
}
</script>

<template>
  <div class="page">
    <header class="page-head">
      <div>
        <p class="eyebrow">SETTINGS</p>
        <h1 class="page-title">设置</h1>
        <p class="page-sub">模型服务与引擎参数</p>
      </div>
    </header>

    <p v-if="error" class="err">{{ error }}</p>

    <section class="panel">
      <div class="panel-head">
        <h2>模型服务</h2>
        <span class="mode-pill" :class="{ live: hasKey }">{{ hasKey ? '已配置 · 真实模型' : '演示模式 · 未配置密钥' }}</span>
      </div>
      <p class="panel-hint">
        API Key 只写入不回显：保存后再次打开只会看到打码后的密钥，留空表示沿用已保存的那把。
        DeepSeek 填 <code>https://api.deepseek.com/v1</code>，Ollama 填 <code>http://127.0.0.1:11434/v1</code>。
      </p>

      <div class="form-grid" :class="{ busy: loading }">
        <label class="field">
          <span>提供商</span>
          <select v-model="form.provider" class="select">
            <option value="openai_compat">OpenAI 兼容（openai_compat）</option>
            <option value="gemini">Gemini</option>
          </select>
        </label>

        <label class="field">
          <span>模型名</span>
          <input v-model="form.model" class="input" placeholder="deepseek-chat" />
        </label>

        <label class="field wide">
          <span>Base URL</span>
          <input v-model="form.base_url" class="input" placeholder="https://api.deepseek.com/v1" />
        </label>

        <label class="field wide">
          <span>API Key</span>
          <input
            v-model="form.api_key"
            class="input"
            type="password"
            autocomplete="off"
            :placeholder="hasKey ? `已保存 ${maskedKey}（留空保持不变）` : 'sk-...'"
          />
        </label>

        <label class="field">
          <span>max_tokens</span>
          <input v-model.number="form.max_tokens" class="input" type="number" min="64" max="8192" />
        </label>

        <label class="field">
          <span>temperature</span>
          <input
            v-model.number="form.temperature"
            class="input"
            type="number"
            min="0"
            max="2"
            step="0.05"
          />
        </label>

        <label class="check wide">
          <input v-model="form.supports_json_mode" type="checkbox" />
          <span>支持 JSON 模式（response_format = json_object）</span>
        </label>
      </div>

      <div class="row-actions">
        <button class="btn btn-primary" :disabled="saving || loading" @click="save">
          {{ saving ? '保存中…' : '保存' }}
        </button>
        <button class="btn btn-ghost" :disabled="testing || loading" @click="test">
          {{ testing ? '测试中…' : '测试连接' }}
        </button>
        <span v-if="notice" class="ok">{{ notice }}</span>
      </div>

      <p v-if="testResult" :class="testResult.ok ? 'ok result' : 'err result'">
        {{ testResult.ok ? '✓ ' : '✗ ' }}{{ testResult.text }}
      </p>
    </section>

    <section v-if="engine" class="panel">
      <div class="panel-head">
        <h2>引擎参数</h2>
        <span class="mode-pill">{{ engine.queue_backend }}</span>
      </div>
      <dl class="kv">
        <dt>热窗口</dt>
        <dd>{{ engine.hot_window_min }} 剧情分钟</dd>
        <dt>单轮预算</dt>
        <dd>{{ engine.turn_token_budget }} tokens</dd>
        <dt>语义检索</dt>
        <dd>{{ engine.embedding_model ? `embedding · ${engine.embedding_model}` : '未启用（设置 SIK_EMBEDDING_MODEL 后开启）' }}</dd>
        <dt>数据目录</dt>
        <dd class="mono">{{ engine.data_dir }}</dd>
        <dt>数据库</dt>
        <dd class="mono">{{ engine.db_path }}</dd>
      </dl>
    </section>
  </div>
</template>

<style scoped>
.panel {
  margin-bottom: 20px;
  padding: 22px 24px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
}

.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 10px;
}

.panel-head h2 {
  margin: 0;
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.mode-pill {
  padding: 2px 10px;
  font-size: 11px;
  letter-spacing: 0.06em;
  color: var(--text-faint);
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  white-space: nowrap;
}

.mode-pill.live {
  color: var(--accent);
  border-color: var(--accent-line);
  background: var(--accent-soft);
}

.panel-hint {
  margin: 0 0 16px;
  color: var(--text-faint);
  font-size: 12px;
  line-height: 1.8;
}

.panel-hint code {
  color: var(--text-dim);
  font-family: ui-monospace, Consolas, monospace;
  font-size: 11px;
}

.form-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.form-grid.busy {
  opacity: 0.6;
}

.field.wide,
.check.wide {
  grid-column: 1 / -1;
}

.check {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--text-dim);
}

.row-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  margin-top: 18px;
}

.result {
  margin: 12px 0 0;
}

.kv {
  display: grid;
  grid-template-columns: 110px 1fr;
  gap: 8px 16px;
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
}

.mono {
  font-family: ui-monospace, Consolas, monospace;
  font-size: 12px;
  word-break: break-all;
}
</style>
