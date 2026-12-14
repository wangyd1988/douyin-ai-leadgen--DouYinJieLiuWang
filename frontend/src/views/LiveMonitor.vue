<template>
  <div>
    <el-alert type="info" :closable="false" show-icon style="margin-bottom:12px"
      title="🛡️ 合规挂机保护：默认最多同时监控 1 个直播间，单次最长运行 60 分钟后自动停止，非作息时段禁止启动，遇 401/403/风控自动熔断冷却。" />
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <span>共 <b>{{ rows.length }}</b> 个直播间监控</span>
      <div class="right">
        <el-button :icon="Download" @click="exportLeads">导出线索</el-button>
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openAdd">添加直播间</el-button>
      </div>
    </div>

    <!-- 直播间表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 260px)" stripe>
        <el-table-column label="直播间" min-width="220">
          <template #default="{ row }">
            <div class="room-title">{{ row.anchor_name || row.web_rid || row.room_id }}</div>
            <div class="room-sub">room_id: {{ row.room_id }}</div>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="总消息数" prop="total_messages" width="100" />
        <el-table-column label="总线索数" prop="total_leads" width="100" />
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.status !== '监控中'" link type="primary" size="small" @click="startMonitor(row.room_id)">启动监控</el-button>
            <el-button v-else link type="danger" size="small" @click="stopMonitor(row.room_id)">停止</el-button>
            <el-button link type="danger" size="small" @click="delRoom(row.room_id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 线索预览 -->
    <div class="card" style="margin-top:12px" v-if="rows.length">
      <div class="section-title">📋 最新直播线索</div>
      <el-table :data="leads" height="300" size="small">
        <el-table-column label="直播间" prop="room_id" width="120" />
        <el-table-column label="用户昵称" prop="user_nickname" width="140" />
        <el-table-column label="用户UID" prop="user_uid" width="160" />
        <el-table-column label="消息内容" prop="message" min-width="200" show-overflow-tooltip />
        <el-table-column label="消息类型" prop="message_type" width="90" />
        <el-table-column label="命中关键词" prop="hit_keyword" width="120" />
        <el-table-column label="状态" prop="status" width="80" />
      </el-table>
    </div>

    <!-- 添加直播间弹窗 -->
    <el-dialog v-model="addDlg" title="添加直播间监控" width="560px">
      <el-form label-width="120px">
        <el-form-item label="room_id">
          <el-input v-model="addForm.room_id" placeholder="直播间 room_id" />
        </el-form-item>
        <el-form-item label="web_rid">
          <el-input v-model="addForm.web_rid" placeholder="直播间 web_rid（从直播间 URL 提取）" />
        </el-form-item>
        <el-form-item label="主播名">
          <el-input v-model="addForm.anchor_name" placeholder="主播名称" />
        </el-form-item>
        <el-form-item label="anchor_sec_uid">
          <el-input v-model="addForm.anchor_sec_uid" placeholder="主播 sec_uid（可选）" />
        </el-form-item>
        <el-form-item label="filter_config">
          <el-input v-model="addForm.filter_config" type="textarea" :rows="3" placeholder='{"keywords": [...], "blacklist": [...]}' />
        </el-form-item>
        <el-form-item label="use_global_filter">
          <el-switch v-model="addForm.use_global_filter" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addDlg=false">取消</el-button>
        <el-button type="primary" @click="add">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, Download } from '@element-plus/icons-vue'

const rows = ref([])
const leads = ref([])
const addDlg = ref(false)
const addForm = ref({})

function statusType(s) {
  return ({ 监控中: 'success', 连接断开: 'danger', 已停止: 'info' })[s] || 'info'
}

async function load() {
  const r = await http.get('/live-rooms')
  rows.value = r.items || []
  // 加载最新线索
  const lr = await http.get('/live-rooms/-/leads')
  leads.value = lr.items || []
}
function openAdd() {
  addForm.value = {
    room_id: '', web_rid: '', anchor_name: '', anchor_sec_uid: '',
    filter_config: '{}', use_global_filter: true,
  }
  addDlg.value = true
}
async function add() {
  let filterConfig = {}
  try {
    filterConfig = JSON.parse(addForm.value.filter_config || '{}')
  } catch {
    return ElMessage.error('filter_config 必须是合法的 JSON 格式')
  }
  const payload = {
    room_id: addForm.value.room_id,
    web_rid: addForm.value.web_rid,
    anchor_name: addForm.value.anchor_name,
    anchor_sec_uid: addForm.value.anchor_sec_uid,
    filter_config: filterConfig,
    use_global_filter: addForm.value.use_global_filter,
  }
  await http.post('/live-rooms', payload)
  addDlg.value = false
  ElMessage.success('已添加')
  load()
}
async function startMonitor(roomId) {
  const r = await http.post(`/live-rooms/${roomId}/start`)
  if (r.ok) ElMessage.success('监控已启动')
  else ElMessage.warning(r.error || '启动失败')
  load()
}
async function stopMonitor(roomId) {
  await http.post(`/live-rooms/${roomId}/stop`)
  ElMessage.success('监控已停止')
  load()
}
async function delRoom(roomId) {
  try {
    await ElMessageBox.confirm('确定删除该直播间监控配置？', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/live-rooms/${roomId}`)
  ElMessage.success('已删除')
  load()
}
function exportLeads() {
  window.open('/api/export/live-leads', '_blank')
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.room-title { font-weight: 600; }
.room-sub { font-size: 12px; color: #909399; }
.section-title { font-weight: 600; margin-bottom: 10px; }
</style>
