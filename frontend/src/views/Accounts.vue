<template>
  <div>
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <span>共 <b>{{ rows.length }}</b> 个账号</span>
      <div class="right">
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openAdd">添加账号</el-button>
      </div>
    </div>

    <!-- 账号表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 260px)" stripe>
        <el-table-column label="账号" min-width="180">
          <template #default="{ row }">
            <div class="user-cell">
              <el-avatar :size="34">{{ (row.nickname || row.uid).slice(0, 1) }}</el-avatar>
              <div>
                <div class="nick">{{ row.nickname || '—' }}</div>
                <div class="sub">{{ row.short_id || row.douyin_id || row.uid }}</div>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="UID" prop="uid" min-width="160" show-overflow-tooltip />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="备注" prop="remark" min-width="140" show-overflow-tooltip />
        <el-table-column label="最后活跃" width="165">
          <template #default="{ row }">{{ fmtTime(row.last_active_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :loading="checking[row.id]" @click="check(row.id)">检查</el-button>
            <el-button link type="primary" size="small" @click="activate(row.id)">激活</el-button>
            <el-button link size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link size="small" type="danger" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 添加/编辑弹窗 -->
    <el-dialog v-model="dlg" :title="editId ? '编辑账号' : '添加账号'" width="560px">
      <el-form label-width="100px">
        <el-form-item label="账号昵称">
          <el-input v-model="form.nickname" placeholder="账号昵称" />
        </el-form-item>
        <el-form-item label="账号UID">
          <el-input v-model="form.uid" placeholder="账号 uid" />
        </el-form-item>
        <el-form-item label="sec_uid">
          <el-input v-model="form.sec_uid" placeholder="账号 sec_uid（可选）" />
        </el-form-item>
        <el-form-item label="short_id">
          <el-input v-model="form.short_id" placeholder="账号 short_id（可选）" />
        </el-form-item>
        <el-form-item label="douyin_id">
          <el-input v-model="form.douyin_id" placeholder="账号 douyin_id（可选）" />
        </el-form-item>
        <el-form-item label="cookies">
          <el-input v-model="form.cookies" type="textarea" :rows="6"
                    :placeholder="editId && form.has_cookies ? '已配置 Cookie（留空保持原值，粘贴新内容则覆盖）' : '账号 cookies（JSON 格式）'" />
        </el-form-item>
        <el-form-item label="状态">
          <el-input v-model="form.status" placeholder="正常" />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.remark" placeholder="备注信息" />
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
import { ref, reactive, onMounted } from 'vue'
import http from '@/api/client'
import { fmtTime } from '@/utils/format'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'

const rows = ref([])
const dlg = ref(false)
const editId = ref(null)
const form = ref({})
const checking = reactive({})

function statusType(s) {
  return ({ 正常: 'success', 过期: 'warning', 异常: 'danger', 禁用: 'info' })[s] || 'info'
}

async function load() {
  const r = await http.get('/accounts')
  rows.value = r.items || []
}
function openAdd() {
  editId.value = null
  form.value = { uid: '', sec_uid: '', short_id: '', douyin_id: '', nickname: '', cookies: '', status: '正常', remark: '' }
  dlg.value = true
}
function openEdit(row) {
  editId.value = row.id
  form.value = { ...row }
  dlg.value = true
}
async function save() {
  if (editId.value) {
    await http.put(`/accounts/${editId.value}`, form.value)
  } else {
    await http.post('/accounts', form.value)
  }
  dlg.value = false
  ElMessage.success('已保存')
  load()
}
async function check(id) {
  checking[id] = true
  try {
    const r = await http.post(`/accounts/${id}/check`)
    ElMessage[r.ok ? 'success' : 'error'](r.ok ? 'Cookie 有效' : `检查失败：${r.message || r.error || '未知错误'}`)
    load()
  } finally {
    checking[id] = false
  }
}
async function activate(id) {
  const r = await http.post(`/accounts/${id}/activate`)
  if (r.ok) ElMessage.success('已激活该账号')
}
async function del(id) {
  try {
    await ElMessageBox.confirm('确定删除该账号？删除后不可恢复。', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/accounts/${id}`)
  ElMessage.success('已删除')
  load()
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.user-cell { display: flex; align-items: center; gap: 8px; }
.nick { font-size: 13px; font-weight: 500; }
.sub { font-size: 11px; color: #909399; }
</style>
