import { createRouter, createWebHistory } from 'vue-router'
import MainLayout from '@/layout/MainLayout.vue'

const routes = [
  {
    path: '/', component: MainLayout,
    children: [
      { path: '', redirect: '/dashboard' },
      { path: 'dashboard', name: 'dashboard', component: () => import('@/views/Dashboard.vue'), meta: { title: '数据看板' } },
      { path: 'collect', name: 'collect', component: () => import('@/views/Collect.vue'), meta: { title: '预添加作品' } },
      { path: 'filter', name: 'filter', component: () => import('@/views/FilterWorks.vue'), meta: { title: '筛选作品' } },
      { path: 'monitor', name: 'monitor', component: () => import('@/views/Monitor.vue'), meta: { title: '监控优化' } },
      { path: 'leads', name: 'leads', component: () => import('@/views/Leads.vue'), meta: { title: '线索管理' } },
      { path: 'comments', name: 'comments', component: () => import('@/views/Comments.vue'), meta: { title: '评论管理' } },
      { path: 'settings', name: 'settings', component: () => import('@/views/Settings.vue'), meta: { title: '系统设置' } },
    ],
  },
]

export default createRouter({ history: createWebHistory(), routes })
