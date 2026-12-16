<script setup lang="ts">
import { onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useSessionStore } from '../../stores/session'

const router = useRouter()
const store = useSessionStore()

onMounted(() => store.load())

async function createAndOpen(demo: boolean) {
  const row = demo ? await store.createDemo() : await store.createBlank()
  router.push(`/session/${row.session_id}`)
}
</script>

<template>
  <div class="page">
    <header class="head">
      <div>
        <h1>Super Image Kingdom</h1>
        <p class="sub">长线角色扮演引擎 · 最小可运行版本</p>
      </div>
      <div class="actions">
        <button class="primary" @click="createAndOpen(true)">新建演示会话</button>
        <button class="ghost" @click="createAndOpen(false)">空白会话</button>
      </div>
    </header>

    <p v-if="store.error" class="error">{{ store.error }}</p>
    <p v-if="store.loading" class="hint">加载中……</p>
    <p v-else-if="!store.items.length" class="empty">
      还没有会话。点「新建演示会话」，会预置酒馆老板、香料商人、佣兵三个人物。
    </p>

    <ul v-else class="list">
      <li v-for="s in store.items" :key="s.session_id" class="item" @click="router.push(`/session/${s.session_id}`)">
        <div class="title">{{ s.title }}</div>
        <div class="meta">
          <span>第 {{ Math.floor(s.story_min / 1440) + 1 }} 天</span>
          <span>{{ s.branch_id }}</span>
          <span>{{ s.state === 'running' ? '生成中' : '空闲' }}</span>
        </div>
        <button class="del" @click.stop="store.remove(s.session_id)">删除</button>
      </li>
    </ul>
  </div>
</template>

<style scoped>
.page {
  max-width: 880px;
  margin: 0 auto;
  padding: 48px 24px 80px;
}
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-end;
  gap: 24px;
  margin-bottom: 32px;
  border-bottom: 1px solid var(--line);
  padding-bottom: 20px;
}
h1 {
  margin: 0;
  font-size: 24px;
  letter-spacing: 0.04em;
  color: var(--text);
}
.sub {
  margin: 6px 0 0;
  color: var(--text-faint);
  font-size: 12px;
}
.actions {
  display: flex;
  gap: 10px;
}
button {
  cursor: pointer;
  font: inherit;
  font-size: 13px;
  border-radius: var(--r-sm);
  padding: 7px 14px;
  transition: 0.15s;
}
.primary {
  background: var(--accent);
  color: #14161a;
  border: 1px solid var(--accent);
}
.primary:hover {
  filter: brightness(1.08);
}
.ghost {
  background: transparent;
  color: var(--text-dim);
  border: 1px solid var(--line-strong);
}
.ghost:hover {
  color: var(--text);
  border-color: var(--accent);
}
.list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.item {
  position: relative;
  padding: 14px 16px;
  background: var(--surface-1);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  cursor: pointer;
}
.item:hover {
  border-color: var(--line-strong);
  background: var(--surface-2);
}
.title {
  font-size: 15px;
  margin-bottom: 4px;
}
.meta {
  display: flex;
  gap: 14px;
  font-size: 12px;
  color: var(--text-faint);
}
.del {
  position: absolute;
  right: 12px;
  top: 12px;
  background: transparent;
  border: none;
  color: var(--text-faint);
  font-size: 12px;
  padding: 2px 6px;
}
.del:hover {
  color: var(--danger);
}
.empty,
.hint {
  color: var(--text-dim);
  font-size: 14px;
  padding: 40px 0;
  text-align: center;
}
.error {
  color: var(--danger);
  font-size: 13px;
}
</style>