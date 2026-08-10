<template>
  <div class="layout">
    <!-- 左侧深色导航 -->
    <aside class="sidebar">
      <div class="logo">
        <div class="logo-icon">🎯</div>
        <div class="logo-text">
          <div class="t1">抖音AI截流</div>
        </div>
      </div>
      <nav class="menu">
        <router-link
          v-for="m in menus" :key="m.path" :to="m.path"
          class="menu-item" :class="{ active: route.path === m.path }">
          <el-icon><component :is="m.icon" /></el-icon>
          <span>{{ m.title }}</span>
        </router-link>
      </nav>
      <div class="sidebar-foot">本地演示版 · 数据存于本地</div>
    </aside>

    <!-- 右侧主区 -->
    <div class="main">
      <header class="topbar">
        <div>
          <div class="page-title">{{ route.meta.title }}</div>
          <div class="page-sub">{{ subtitle }}</div>
        </div>
        <div class="topbar-right">
          <el-tag :type="loginStatus === '已登录' ? 'success' : (loginStatus === '未登录' ? 'info' : 'warning')" effect="light">
            抖音：{{ loginStatus }}
          </el-tag>
          <el-button :icon="Refresh" size="small" @click="checkLogin" :loading="checking">校验登录</el-button>
          <el-button type="primary" :icon="Iphone" size="small" @click="doLogin">扫码登录</el-button>
        </div>
      </header>

      <section class="content scroll-y">
        <router-view />
      </section>
    </div>

    <el-dialog v-model="loginDlg" title="抖音扫码登录" width="420px">
      <p style="margin-top:0">已为你打开浏览器，请在弹出的抖音登录页<strong>扫码登录</strong>。</p>
      <p>登录成功后登录态会自动保存，后续真实抓取/私信会复用该登录态。</p>
      <p style="color:#909399;font-size:13px">提示：仅在本机运行，账号信息不会上传任何服务器。</p>
      <template #footer>
        <el-button @click="loginDlg = false">我已扫码，关闭</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, computed, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import http from '@/api/client'
import { ElMessage } from 'element-plus'
import { Refresh, Iphone } from '@element-plus/icons-vue'

const route = useRoute()
const menus = [
  { path: '/dashboard', title: '数据看板', icon: 'DataLine' },
  { path: '/collect', title: '预添加作品', icon: 'Plus' },
  { path: '/filter', title: '筛选作品', icon: 'Filter' },
  { path: '/monitor', title: '监控优化', icon: 'Monitor' },
  { path: '/leads', title: '线索管理', icon: 'Pointer' },
  { path: '/comments', title: '评论管理', icon: 'ChatDotRound' },
  { path: '/settings', title: '系统设置', icon: 'Setting' },
]
const subtitle = computed(() => ({
  dashboard: '实时查看采集、线索与系统运行状态',
  collect: '通过关键词、链接或指定作者采集作品',
  filter: '多维度筛选作品，只监控高价值作品',
  monitor: '管理监控作品与智能计划',
  leads: 'AI 识别的意向客户，支持私信触达',
  comments: '全部采集评论留存与分析',
  settings: '挖掘深度、去重、话术、DeepSeek 配置',
}[route.name] || ''))

const loginStatus = ref('检测中…')
const checking = ref(false)
const loginDlg = ref(false)

async function refreshStatus() {
  try {
    const r = await http.get('/auth/status')
    loginStatus.value = r.logged_in ? '已登录' : (r.storage_exists ? '登录态失效' : '未登录')
  } catch { loginStatus.value = '未知' }
}
async function checkLogin() {
  checking.value = true
  try {
    const r = await http.get('/auth/status', { params: { deep: true } })
    loginStatus.value = r.logged_in ? '已登录' : (r.storage_exists ? '登录态失效' : '未登录')
    ElMessage.success(loginStatus.value)
  } finally { checking.value = false }
}
async function doLogin() {
  await http.post('/auth/login')
  loginDlg.value = true
  ElMessage.success('已打开浏览器，请扫码登录')
}

onMounted(refreshStatus)
</script>

<style scoped>
.layout { display: flex; height: 100vh; }
.sidebar {
  width: 210px; background: var(--sidebar-bg); color: #c8c9d8;
  display: flex; flex-direction: column; flex-shrink: 0;
}
.logo { display: flex; align-items: center; gap: 10px; padding: 18px 16px; }
.logo-icon { font-size: 26px; }
.logo-text .t1 { color: #fff; font-size: 15px; font-weight: 600; }
.menu { flex: 1; padding: 8px 10px; display: flex; flex-direction: column; gap: 2px; }
.menu-item {
  display: flex; align-items: center; gap: 10px; padding: 11px 14px;
  border-radius: 8px; color: #b7b9cc; text-decoration: none; font-size: 14px;
  transition: all .15s;
}
.menu-item:hover { background: var(--sidebar-active); color: #fff; }
.menu-item.active { background: var(--primary); color: #fff; }
.menu-item .el-icon { font-size: 17px; }
.sidebar-foot { padding: 14px 16px; font-size: 11px; color: #5a5c75; }
.main { flex: 1; display: flex; flex-direction: column; min-width: 0; }
.topbar {
  height: 64px; background: #fff; display: flex; align-items: center;
  justify-content: space-between; padding: 0 22px; box-shadow: 0 1px 3px rgba(0,0,0,.04);
}
.topbar-right { display: flex; align-items: center; gap: 10px; }
.content { flex: 1; padding: 20px; }
</style>
