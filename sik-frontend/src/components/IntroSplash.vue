<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'

const emit = defineEmits<{ (e: 'done'): void }>()

const leaving = ref(false)
let finished = false
let timer: ReturnType<typeof setTimeout> | null = null
let outTimer: ReturnType<typeof setTimeout> | null = null

function finish() {
  if (finished) return
  finished = true
  if (timer) clearTimeout(timer)
  leaving.value = true
  outTimer = setTimeout(() => emit('done'), 460)
}

onMounted(() => {
  timer = setTimeout(finish, 2500)
})

onBeforeUnmount(() => {
  if (timer) clearTimeout(timer)
  if (outTimer) clearTimeout(outTimer)
})
</script>

<template>
  <Teleport to="body">
    <div class="splash" :class="{ leaving }" role="presentation" @click="finish">
      <div class="glow" />
      <div class="inner">
        <p class="kicker">A LONG-FORM ROLEPLAY ENGINE</p>
        <h1 class="title" aria-label="Super Image Kingdom">
          <span class="line"><span class="word">SUPER</span></span>
          <span class="line"><span class="word">IMAGE</span></span>
          <span class="line"><span class="word">KINGDOM</span></span>
        </h1>
        <div class="rule"><span /></div>
        <p class="sub">长线角色扮演引擎 · 世界会记住你</p>
      </div>
      <p class="skip">点击任意处跳过</p>
    </div>
  </Teleport>
</template>

<style scoped>
.splash {
  position: fixed;
  inset: 0;
  z-index: 120;
  display: flex;
  align-items: center;
  justify-content: center;
  background: radial-gradient(120% 90% at 50% 40%, #171a21 0%, #0a0c10 58%, #050608 100%);
  cursor: pointer;
  opacity: 1;
  transition: opacity 0.45s ease;
}

.splash.leaving {
  opacity: 0;
  pointer-events: none;
}

.glow {
  position: absolute;
  inset: 0;
  pointer-events: none;
  background: radial-gradient(58% 46% at 50% 46%, rgba(200, 162, 91, 0.13), transparent 72%);
}

.inner {
  position: relative;
  text-align: center;
  padding: 0 24px;
}

.kicker {
  margin: 0 0 20px;
  font-size: 11px;
  letter-spacing: 0.34em;
  text-indent: 0.34em;
  color: var(--text-faint);
  text-transform: uppercase;
  animation: fade-up 0.8s var(--ease-out) 0.08s both;
}

.title {
  margin: 0;
  font-family: var(--font-display);
  font-weight: 500;
  line-height: 1.04;
}

.line {
  display: block;
  overflow: hidden;
}

.word {
  display: inline-block;
  font-size: clamp(46px, 9vw, 92px);
  letter-spacing: 0.16em;
  text-indent: 0.16em;
  color: var(--text);
  animation: rise 1s var(--ease-out) both;
}

.line:nth-child(1) .word {
  animation-delay: 0.22s;
}

.line:nth-child(2) .word {
  animation-delay: 0.38s;
  color: var(--accent);
}

.line:nth-child(3) .word {
  animation-delay: 0.54s;
}

.rule {
  width: min(430px, 62vw);
  height: 1px;
  margin: 28px auto 18px;
  background: var(--line-strong);
  overflow: hidden;
}

.rule span {
  display: block;
  width: 100%;
  height: 100%;
  background: linear-gradient(90deg, transparent, var(--accent), transparent);
  transform: scaleX(0);
  animation: sweep 0.95s var(--ease-out) 0.86s forwards;
}

.sub {
  margin: 0;
  color: var(--text-dim);
  font-size: 13px;
  letter-spacing: 0.3em;
  text-indent: 0.3em;
  animation: fade-up 0.8s var(--ease-out) 1.05s both;
}

.skip {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 36px;
  margin: 0;
  text-align: center;
  color: var(--text-faint);
  font-size: 11px;
  letter-spacing: 0.2em;
  animation: fade-up 0.6s ease 1.7s both;
}

@keyframes rise {
  from {
    transform: translateY(105%);
    opacity: 0;
  }
  to {
    transform: translateY(0);
    opacity: 1;
  }
}

@keyframes fade-up {
  from {
    opacity: 0;
    transform: translateY(6px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

@keyframes sweep {
  to {
    transform: scaleX(1);
  }
}
</style>
