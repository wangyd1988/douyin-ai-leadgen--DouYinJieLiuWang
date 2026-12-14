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
      { path: 'messages', name: 'messages', component: () => import('@/views/Messages.vue'), meta: { title: '消息管理' } },
      { path: 'accounts', name: 'accounts', component: () => import('@/views/Accounts.vue'), meta: { title: '账号管理' } },
      { path: 'proxy', name: 'proxy', component: () => import('@/views/Proxy.vue'), meta: { title: '代理管理' } },
      { path: 'auto-reply', name: 'auto-reply', component: () => import('@/views/AutoReply.vue'), meta: { title: '自动回复' } },
      { path: 'cards', name: 'cards', component: () => import('@/views/Cards.vue'), meta: { title: '卡片管理' } },
      { path: 'broadcast', name: 'broadcast', component: () => import('@/views/Broadcast.vue'), meta: { title: '广播管理' } },
      { path: 'sensitive-words', name: 'sensitive-words', component: () => import('@/views/SensitiveWords.vue'), meta: { title: '敏感词管理' } },
      { path: 'live-monitor', name: 'live-monitor', component: () => import('@/views/LiveMonitor.vue'), meta: { title: '直播监控' } },
      { path: 'fan-group', name: 'fan-group', component: () => import('@/views/FanGroup.vue'), meta: { title: '粉丝群监控' } },
      { path: 'settings', name: 'settings', component: () => import('@/views/Settings.vue'), meta: { title: '系统设置' } },
    ],
  },
]

export default createRouter({ history: createWebHistory(), routes })
