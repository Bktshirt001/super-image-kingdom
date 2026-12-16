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
      path: '/cards',
      name: 'cards',
      component: () => import('../modules/cards/CardLibraryView.vue'),
      meta: { title: '角色卡' },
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
})

export default router
