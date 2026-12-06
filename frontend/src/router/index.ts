import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import EvidenceView from '@/views/EvidenceView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    // 固定路由先于 /:moduleKey，避免 evidence 被当成普通模块。
    { path: '/evidence', name: 'evidence', component: EvidenceView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
