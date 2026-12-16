<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { RouterLink, RouterView, useRoute } from 'vue-router'
import IntroSplash from './components/IntroSplash.vue'

const route = useRoute()
const introVisible = ref(false)

const navItems = [
  { key: 'sessions', label: '会话', to: '/' },
  { key: 'cards', label: '角色卡', to: '/cards' },
  { key: 'worlds', label: '世界书', to: '/worlds' },
  { key: 'settings', label: '设置', to: '/settings' },
]

function isActive(key: string) {
  const path = route.path
  if (key === 'sessions') return path === '/' || path.startsWith('/session')
  return path.startsWith(`/${key}`)
}

onMounted(() => {
  if (!sessionStorage.getItem('sik.intro')) introVisible.value = true
})

function onIntroDone() {
  sessionStorage.setItem('sik.intro', '1')
  introVisible.value = false
}
</script>

<template>
  <div class="app">
    <header class="topbar">
      <RouterLink to="/" class="brand">
        <span class="sigil" aria-hidden="true">
          <svg viewBox="0 0 24 24" width="15" height="15">
            <path d="M12 2 L22 12 L12 22 L2 12 Z" fill="none" stroke="currentColor" stroke-width="1.6" />
            <path d="M12 7 L17 12 L12 17 L7 12 Z" fill="currentColor" opacity="0.6" />
          </svg>
        </span>
        <span class="brand-text">
          <strong>Super Image Kingdom</strong>
          <em>长线角色扮演引擎</em>
        </span>
      </RouterLink>

      <nav class="nav">
        <RouterLink
          v-for="item in navItems"
          :key="item.key"
          :to="item.to"
          class="nav-link"
          :class="{ active: isActive(item.key) }"
        >
          {{ item.label }}
        </RouterLink>
      </nav>
    </header>

    <main class="shell">
      <RouterView v-slot="{ Component }">
        <Transition name="page" mode="out-in">
          <component :is="Component" :key="route.path" />
        </Transition>
      </RouterView>
    </main>

    <IntroSplash v-if="introVisible" @done="onIntroDone" />
  </div>
</template>

<style scoped>
.app {
  height: 100%;
  display: flex;
  flex-direction: column;
}

.topbar {
  flex: 0 0 var(--topbar-h);
  display: flex;
  align-items: center;
  gap: 36px;
  padding: 0 28px;
  border-bottom: 1px solid var(--line);
  background: color-mix(in srgb, var(--bg) 82%, transparent);
  backdrop-filter: blur(14px);
  position: relative;
  z-index: 20;
}

.brand {
  display: inline-flex;
  align-items: center;
  gap: 11px;
  text-decoration: none;
  color: var(--text);
}

.sigil {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  color: var(--accent);
  border: 1px solid var(--accent-line);
  border-radius: 8px;
  background: var(--accent-soft);
}

.brand-text {
  display: flex;
  flex-direction: column;
  line-height: 1.2;
}

.brand-text strong {
  font-family: var(--font-display);
  font-size: 16px;
  font-weight: 600;
  letter-spacing: 0.06em;
}

.brand-text em {
  font-style: normal;
  font-size: 10px;
  letter-spacing: 0.18em;
  color: var(--text-faint);
}

.nav {
  display: flex;
  align-items: center;
  gap: 6px;
}

.nav-link {
  position: relative;
  padding: 7px 12px;
  border-radius: var(--r-sm);
  text-decoration: none;
  color: var(--text-dim);
  font-size: 13px;
  letter-spacing: 0.08em;
  transition: color 0.18s ease, background 0.18s ease;
}

.nav-link:hover {
  color: var(--text);
  background: var(--surface-1);
}

.nav-link.active {
  color: var(--accent);
}

.nav-link.active::after {
  content: '';
  position: absolute;
  left: 12px;
  right: 12px;
  bottom: 1px;
  height: 1px;
  background: var(--accent);
}

.shell {
  flex: 1 1 auto;
  min-height: 0;
  position: relative;
  overflow: hidden;
}
</style>
