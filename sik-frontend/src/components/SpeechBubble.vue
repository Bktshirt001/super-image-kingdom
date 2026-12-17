<script setup lang="ts">
import { computed, ref, watch } from 'vue'

const props = defineProps<{
  name: string
  text: string
  action?: string | null
  avatar?: string | null
  /** 玩家自己的发言：右对齐、去掉头像、用强调色气泡 */
  self?: boolean
}>()

const initial = computed(() => props.name.trim().slice(0, 1) || '？')
/** 头像加载失败（卡没有头像或图片损坏）时回落到首字圆标 */
const broken = ref(false)
watch(
  () => props.avatar,
  () => {
    broken.value = false
  },
)
</script>

<template>
  <div class="speech">
    <p v-if="action" class="action-box">
      <span v-if="!props.self" class="action-name">{{ name }}</span>
      <span class="action-text">{{ action }}</span>
    </p>
    <div class="row" :class="{ self: props.self }">
      <div v-if="!props.self" class="avatar">
        <img v-if="avatar && !broken" :src="avatar" :alt="name" @error="broken = true" />
        <span v-else>{{ initial }}</span>
      </div>
      <div class="body">
        <div class="meta">
          <span class="name">{{ props.self ? '我' : name }}</span>
        </div>
        <div class="bubble">{{ text }}</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.speech {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.action-box {
  align-self: center;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  align-items: baseline;
  gap: 6px;
  max-width: min(680px, 86%);
  margin: 0 auto;
  padding: 5px 14px;
  border-radius: 12px;
  border: 1px solid var(--line);
  background: var(--surface-1);
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.65;
  text-align: center;
  white-space: pre-wrap;
  word-break: break-word;
}

.action-text {
  text-align: center;
}

.action-name {
  color: var(--accent);
}
.row {
  display: flex;
  gap: 10px;
  align-items: flex-start;
}

/* 玩家气泡贴右边：整行右对齐（justify-content）+ 气泡自身用 margin-left:auto 兜底，
   两种写法都生效，不依赖父级是哪种 flex 方向。 */
.row.self {
  justify-content: flex-end;
}

.row.self .body {
  margin-left: auto;
  max-width: min(680px, 78%);
  text-align: right;
}

.avatar {
  flex: 0 0 34px;
  width: 34px;
  height: 34px;
  border-radius: 50%;
  overflow: hidden;
  background: var(--surface-3);
  border: 1px solid var(--line-strong);
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--accent);
  font-size: 14px;
  user-select: none;
}

.avatar img {
  width: 100%;
  height: 100%;
  object-fit: cover;
}

.body {
  min-width: 0;
  max-width: min(680px, 82%);
}

.row.self .body {
  max-width: min(680px, 78%);
  text-align: right;
}

.meta {
  display: flex;
  align-items: baseline;
  gap: 8px;
  margin-bottom: 4px;
}

.row.self .meta {
  justify-content: flex-end;
}

.name {
  font-size: 12px;
  color: var(--accent);
}

.bubble {
  position: relative;
  padding: 9px 13px;
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 4px var(--r-md) var(--r-md) var(--r-md);
  font-size: var(--fs-story);
  line-height: var(--lh-story);
  color: var(--text);
  white-space: pre-wrap;
  word-break: break-word;
  text-align: left;
}

.row.self .bubble {
  background: var(--accent-soft);
  border-color: rgba(200, 162, 91, 0.34);
  border-radius: var(--r-md) 4px var(--r-md) var(--r-md);
}
</style>
