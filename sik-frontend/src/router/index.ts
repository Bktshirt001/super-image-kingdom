import { createRouter, createWebHistory } from 'vue-router'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: '/',
      name: 'sessions',
      component: () => import('../modules/sessions/SessionListView.vue'),
      meta: { title: '会话' },
    },
    {
      path: '/session/:id',
      name: 'play',
      component: () => import('../modules/play/PlayView.vue'),
      meta: { title: '剧情' },
    },
    {
      path: '/session/:id/timeline',
      name: 'timeline',
      component: () => import('../modules/timeline/TimelineView.vue'),
      meta: { title: '时间轴' },
    },
    {
      path: '/session/:id/events',
      name: 'memory',
      component: () => import('../modules/memory/MemoryView.vue'),
      meta: { title: '记忆' },
    },
    {
      path: '/cards',
      name: 'cards',
      component: () => import('../modules/cards/CardLibraryView.vue'),
      meta: { title: '角色卡' },
    },
    {
      path: '/worlds',
      name: 'worlds',
      component: () => import('../modules/worlds/WorldBookView.vue'),
      meta: { title: '世界书' },
    },
    {
      path: '/settings',
      name: 'settings',
      component: () => import('../modules/settings/SettingsView.vue'),
      meta: { title: '设置' },
    },
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · Super Image Kingdom` : 'Super Image Kingdom'
  sessionStorage.removeItem('sik.chunkReload')
})

// 前端每次构建都会换 chunk 文件名并清掉旧产物：如果页面是在旧构建下打开的，
// 点进某个路由时会拿不到旧 chunk。此时自动刷新一次即可拿到新入口，避免「点会话没反应」。
router.onError((error) => {
  const message = String((error as Error)?.message ?? error)
  const isChunkMiss = /Failed to fetch dynamically imported module|Importing a module script failed|Loading chunk/i.test(message)
  if (!isChunkMiss || sessionStorage.getItem('sik.chunkReload') === '1') return
  sessionStorage.setItem('sik.chunkReload', '1')
  window.location.reload()
})

export default router
