import type { RouteRecordRaw } from 'vue-router'

declare module 'vue-router' {
  interface RouteMeta {
    parent?: 'interviews' | 'resumes'
    title?: 'navigation.interviews' | 'navigation.resumes' | 'navigation.report' | 'navigation.settings'
  }
}

export const routes: RouteRecordRaw[] = [
  { path: '/ticket', name: 'ticket', meta: { public: true }, component: () => import('@/pages/TicketPage.vue') },
  { path: '/telegram-denied', name: 'telegram-denied', meta: { public: true }, component: () => import('@/pages/TelegramDeniedPage.vue') },
  ...(import.meta.env.VITE_TELEGRAM_DEBUG === true ? [{ path: '/dev/media', name: 'dev-media', meta: { public: true }, component: () => import('@/pages/DevMediaPage.vue') }] : []),
  {
    path: '/login',
    name: 'login',
    meta: { public: true },
    component: () => import('@/pages/AuthPage.vue'),
  },
  {
    path: '/forgot-password',
    name: 'forgot-password',
    meta: { public: true },
    component: () => import('@/pages/PasswordRecoveryPage.vue'),
  },
  {
    path: '/reset-password',
    name: 'reset-password',
    meta: { public: true },
    component: () => import('@/pages/PasswordRecoveryPage.vue'),
  },
  {
    path: '/confirm',
    name: 'confirm',
    meta: { public: true },
    component: () => import('@/pages/AuthPage.vue'),
  },
  {
    path: '/',
    component: () => import('@/layouts/MainLayout.vue'),
    children: [
      {
        path: '',
        name: 'interviews',
        meta: { title: 'navigation.interviews' },
        component: () => import('@/pages/InterviewsPage.vue'),
      },
      {
        path: 'cv',
        name: 'resumes',
        meta: { title: 'navigation.resumes' },
        component: () => import('@/pages/ResumesPage.vue'),
      },
      {
        path: 'cv/:id',
        name: 'cv',
        meta: { title: 'navigation.resumes', parent: 'resumes' },
        component: () => import('@/pages/CvPage.vue'),
        props: true,
      },
      {
        path: 'settings',
        name: 'settings',
        meta: { title: 'navigation.settings' },
        component: () => import('@/pages/SettingsPage.vue'),
      },
      { path: 'reports', redirect: { name: 'interviews' } },
      {
        path: 'reports/:id',
        name: 'report',
        meta: { title: 'navigation.report', parent: 'interviews' },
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
  { path: '/:catchAll(.*)*', redirect: { name: 'interviews' } },
]
