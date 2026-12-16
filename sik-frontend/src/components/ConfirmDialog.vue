<script setup lang="ts">
import { useEsc } from '../composables/useEsc'

const props = defineProps<{
  open: boolean
  title: string
  desc?: string
  confirmText?: string
  danger?: boolean
}>()

const emit = defineEmits<{ (e: 'confirm'): void; (e: 'cancel'): void }>()

useEsc(
  () => props.open,
  () => emit('cancel'),
)
</script>

<template>
  <Teleport to="body">
    <Transition name="dlg">
      <div v-if="open" class="mask" @click.self="emit('cancel')">
        <div class="dialog small" role="alertdialog" aria-modal="true">
          <div class="d-body">
            <h3>{{ title }}</h3>
            <p v-if="desc" class="desc">{{ desc }}</p>
          </div>
          <div class="d-foot">
            <button class="btn btn-ghost" @click="emit('cancel')">取消</button>
            <button
              class="btn"
              :class="danger ? 'btn-danger' : 'btn-primary'"
              @click="emit('confirm')"
            >
              {{ confirmText ?? '确定' }}
            </button>
          </div>
        </div>
      </div>
    </Transition>
  </Teleport>
</template>

<style scoped>
.dialog.small {
  max-width: 420px;
}

.dialog .d-body {
  gap: 10px;
}

h3 {
  margin: 2px 0 0;
  font-family: var(--font-display);
  font-size: 20px;
  font-weight: 600;
  letter-spacing: 0.03em;
}

.desc {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  line-height: 1.75;
}
</style>
