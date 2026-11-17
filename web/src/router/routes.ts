import type { RouteRecordRaw } from 'vue-router'

export const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    children: [
      { path: '', name: 'setup', component: () => import('@/pages/SetupPage.vue') },
      { path: 'reports', name: 'reports', component: () => import('@/pages/ReportsPage.vue') },
      {
        path: 'reports/:id',
        name: 'report',
        component: () => import('@/pages/ReportPage.vue'),
        props: true,
      },
    ],
  },
  {
    // The live interview is full screen: no tabs, nothing to tap by accident.
    path: '/session/:id',
    name: 'session',
    component: () => import('@/pages/SessionPage.vue'),
    props: true,
  },
  { path: '/:catchAll(.*)*', redirect: '/' },
]
