<template>
  <div>
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <span>共 <b>{{ rows.length }}</b> 个群发计划</span>
      <div class="right">
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openAdd">新建计划</el-button>
      </div>
    </div>

    <!-- 计划表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 260px)" stripe>
        <el-table-column label="计划名称" prop="name" min-width="150" />
        <el-table-column label="话术模板" prop="message_template" min-width="220" show-overflow-tooltip />
        <el-table-column label="目标类型" prop="target_type" width="90" />
        <el-table-column label="账号数" width="80">
          <template #default="{ row }">{{ (row.account_ids || []).length }}</template>
        </el-table-column>
        <el-table-column label="已发送" prop="total_sent" width="80" />
        <el-table-column label="成功/失败" width="100">
          <template #default="{ row }">
            <span class="ok">{{ row.total_success }}</span> / <span class="fail">{{ row.total_fail }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button v-if="row.status !== '发送中' && row.status !== '已完成'" link type="success" size="small" @click="startPlan(row.id)">启动</el-button>
            <el-button v-if="row.status === '发送中'" link type="warning" size="small" @click="pausePlan(row.id)">暂停</el-button>
            <el-button link type="primary" size="small" @click="openLogs(row.id)">日志</el-button>
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link size="small" type="danger" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 日志弹窗 -->
    <el-dialog v-model="logsDlg" title="群发日志" width="800px">
      <el-table :data="logs" height="400" size="small">
        <el-table-column label="目标昵称" prop="target_nickname" width="120" />
        <el-table-column label="目标UID" prop="target_uid" width="140" />
        <el-table-column label="消息" prop="message" min-width="200" show-overflow-tooltip />
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === '成功' ? 'success' : 'danger'" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="发送时间" width="165">
          <template #default="{ row }">{{ fmtTime(row.sent_at) }}</template>
        </el-table-column>
      </el-table>
    </el-dialog>

    <!-- 添加/编辑弹窗 -->
    <el-dialog v-model="dlg" :title="editId ? '编辑计划' : '新建计划'" width="640px">
      <el-form label-width="110px">
        <el-form-item label="计划名称">
          <el-input v-model="form.name" placeholder="如：高意向客户群发" />
        </el-form-item>
        <el-form-item label="话术模板">
          <el-input v-model="form.message_template" type="textarea" :rows="4"
                    placeholder="支持变量：{nickname} 表示用户昵称" />
        </el-form-item>
        <el-form-item label="附带卡片">
          <el-select v-model="form.card_id" clearable placeholder="可选：发送时附带图文卡片" style="width:100%">
            <el-option v-for="c in cards" :key="c.id" :label="c.title" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="发送账号">
          <el-select v-model="form.account_ids" multiple placeholder="选择发送账号" style="width:100%">
            <el-option v-for="a in accounts" :key="a.id" :label="a.nickname || a.uid" :value="a.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="目标类型">
          <el-select v-model="form.target_type" style="width:100%">
            <el-option label="线索" value="线索" />
            <el-option label="手动输入" value="手动输入" />
          </el-select>
        </el-form-item>
        <el-form-item label="目标UID列表">
          <el-input v-model="form.target_uids_text" type="textarea" :rows="3"
                    placeholder="每行一个抖音 UID（目标类型为手动输入时使用）" />
        </el-form-item>
        <el-form-item label="发送间隔(秒)">
          <div style="display:flex;gap:8px;align-items:center">
            <el-input-number v-model="form.interval_min" :min="1" />
            <span>~</span>
            <el-input-number v-model="form.interval_max" :min="1" />
          </div>
        </el-form-item>
        <el-form-item label="每日上限">
          <el-input-number v-model="form.daily_limit" :min="1" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg=false">取消</el-button>
        <el-button type="primary" @click="save">保存</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { fmtTime } from '@/utils/format'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'

const rows = ref([])
const accounts = ref([])
const cards = ref([])
const logs = ref([])
const dlg = ref(false)
const editId = ref(null)
const form = ref({})
const logsDlg = ref(false)

function statusType(s) {
  return ({ 发送中: 'primary', 已完成: 'success', 已暂停: 'warning', 待启动: 'info' })[s] || 'info'
}

async function load() {
  const r = await http.get('/broadcast')
  rows.value = r.items || []
}
function openAdd() {
  editId.value = null
  form.value = {
    name: '', message_template: '', account_ids: [], card_id: null, target_type: '线索',
    target_uids_text: '', interval_min: 30, interval_max: 60, daily_limit: 100,
  }
  dlg.value = true
}
function openEdit(row) {
  editId.value = row.id
  form.value = {
    name: row.name,
    message_template: row.message_template,
    account_ids: row.account_ids || [],
    card_id: row.card_id || null,
    target_type: row.target_type,
    target_uids_text: (row.target_uids || []).join('\n'),
    interval_min: row.interval_min,
    interval_max: row.interval_max,
    daily_limit: row.daily_limit,
  }
  dlg.value = true
}
async function save() {
  const payload = {
    name: form.value.name,
    message_template: form.value.message_template,
    account_ids: form.value.account_ids,
    card_id: form.value.card_id || null,
    target_type: form.value.target_type,
    target_uids: form.value.target_uids_text.split('\n').map(s => s.trim()).filter(Boolean),
    interval_min: form.value.interval_min,
    interval_max: form.value.interval_max,
    daily_limit: form.value.daily_limit,
  }
  if (editId.value) {
    await http.put(`/broadcast/${editId.value}`, payload)
  } else {
    await http.post('/broadcast', payload)
  }
  dlg.value = false
  ElMessage.success('已保存')
  load()
}
async function startPlan(id) {
  const r = await http.post(`/broadcast/${id}/start`)
  if (r.ok) ElMessage.success(`计划已启动（待发 ${r.targets || 0} 个目标）`)
  else ElMessage.warning(r.error || '启动失败')
  load()
}
async function pausePlan(id) {
  const r = await http.post(`/broadcast/${id}/pause`)
  if (r.ok) ElMessage.success('计划已暂停')
  else ElMessage.warning(r.error || '暂停失败')
  load()
}
async function openLogs(id) {
  const r = await http.get(`/broadcast/${id}/logs`)
  logs.value = r.items || []
  logsDlg.value = true
}
async function del(id) {
  try {
    await ElMessageBox.confirm('确定删除该计划？发送记录将保留用于审计、去重和配额统计。', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/broadcast/${id}`)
  ElMessage.success('已删除')
  load()
}
onMounted(async () => {
  await load()
  const r = await http.get('/broadcast/accounts')
  accounts.value = r.items || []
  try {
    const cr = await http.get('/cards')
    cards.value = cr.items || []
  } catch {}
})
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.ok { color: #67c23a; }
.fail { color: #f56c6c; }
</style>
