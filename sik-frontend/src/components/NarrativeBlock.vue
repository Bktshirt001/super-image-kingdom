<script setup lang="ts">
defineProps<{ content: string }>()
</script>

<template>
  <p class="narrative">{{ content }}</p>
</template>

<style scoped>
.narrative {
  margin: 0;
  color: var(--text-dim);
  font-size: var(--fs-story);
  line-height: var(--lh-story);
  text-indent: 2em;
  letter-spacing: 0.01em;
}
</style>