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
    { path: '/:pathMatch(.*)*', redirect: '/' },
  ],
})

router.afterEach((to) => {
  document.title = to.meta.title ? `${to.meta.title} · SIK` : 'SIK · Super Image Kingdom'
})

export default router