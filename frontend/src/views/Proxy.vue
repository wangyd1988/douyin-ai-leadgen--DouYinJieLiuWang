<template>
  <div>
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <div style="display:flex;align-items:center;gap:12px">
        <span>共 <b>{{ rows.length }}</b> 个代理 · <el-tag size="small" type="success" effect="plain">可用 {{ availableCount }}</el-tag></span>
        <el-switch v-model="poolEnabled" active-text="全局启用代理池" inactive-text="直连" @change="togglePool" />
      </div>
      <div class="right">
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button :icon="Check" :loading="checkingAll" @click="checkAll">全部检测</el-button>
        <el-button type="primary" :icon="Plus" @click="openAdd">添加代理</el-button>
      </div>
    </div>

    <!-- 代理表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 260px)" stripe>
        <el-table-column label="名称" prop="name" min-width="120" />
        <el-table-column label="协议" width="80">
          <template #default="{ row }">
            <el-tag size="small" effect="plain">{{ row.protocol }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="地址" min-width="200">
          <template #default="{ row }">
            <span class="mono">{{ row.host }}:{{ row.port }}</span>
          </template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="延迟" width="90">
          <template #default="{ row }">{{ row.latency_ms ? `${row.latency_ms}ms` : '—' }}</template>
        </el-table-column>
        <el-table-column label="备注" prop="note" min-width="120" />
        <el-table-column label="操作" width="260" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" :loading="checking[row.id]" @click="check(row.id)">检测</el-button>
            <el-button link size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link size="small" type="danger" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 添加/编辑弹窗 -->
    <el-dialog v-model="dlg" :title="editId ? '编辑代理' : '添加代理'" width="520px">
      <el-form label-width="90px">
        <el-form-item label="名称">
          <el-input v-model="form.name" placeholder="代理名称" />
        </el-form-item>
        <el-form-item label="协议">
          <el-select v-model="form.protocol" style="width:100%">
            <el-option label="socks5" value="socks5" />
            <el-option label="http" value="http" />
          </el-select>
        </el-form-item>
        <el-form-item label="主机">
          <el-input v-model="form.host" placeholder="IP 或域名" />
        </el-form-item>
        <el-form-item label="端口">
          <el-input-number v-model="form.port" :min="1" :max="65535" style="width:100%" />
        </el-form-item>
        <el-form-item label="用户名">
          <el-input v-model="form.username" placeholder="用户名（可选）" />
        </el-form-item>
        <el-form-item label="密码">
          <el-input v-model="form.password" type="password"
                    :placeholder="editId && form.has_password ? '已配置密码（留空保持不变）' : '密码（可选）'" show-password />
        </el-form-item>
        <el-form-item label="备注">
          <el-input v-model="form.note" placeholder="备注信息" />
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
import { ref, reactive, computed, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh, Check } from '@element-plus/icons-vue'

const rows = ref([])
const dlg = ref(false)
const editId = ref(null)
const form = ref({})
const checking = reactive({})
const checkingAll = ref(false)
const poolEnabled = ref(false)

const availableCount = computed(() => rows.value.filter(r => r.status === '可用').length)

function statusType(s) {
  return ({ 可用: 'success', 不可用: 'danger', 未检测: 'info' })[s] || 'info'
}

async function load() {
  const r = await http.get('/proxy')
  rows.value = r.items || []
  try {
    const cfg = await http.get('/proxy/config')
    poolEnabled.value = !!cfg.enabled
  } catch {}
}
async function togglePool(val) {
  if (val) {
    try {
      await ElMessageBox.confirm(
        '注意：将同一个抖音账号 Cookie 在多个机房/共享代理 IP 之间频繁切换，更容易触发异地登录风控。一般本地单账号使用建议保持「直连」，确认开启全局代理池吗？',
        '代理池风险提示',
        { type: 'warning', confirmButtonText: '确认开启', cancelButtonText: '保持直连' }
      )
    } catch {
      poolEnabled.value = false
      return
    }
  }
  await http.put('/proxy/config', { enabled: val })
  ElMessage.success(val ? '已开启代理池（采集/私信将轮换可用代理）' : '已切换为本地直连')
}
function openAdd() {
  editId.value = null
  form.value = { name: '', protocol: 'socks5', host: '', port: 1080, username: '', password: '', note: '' }
  dlg.value = true
}
function openEdit(row) {
  editId.value = row.id
  form.value = { ...row }
  dlg.value = true
}
async function save() {
  if (editId.value) {
    await http.put(`/proxy/${editId.value}`, form.value)
  } else {
    await http.post('/proxy', form.value)
  }
  dlg.value = false
  ElMessage.success('已保存')
  load()
}
async function check(id) {
  checking[id] = true
  try {
    const r = await http.post(`/proxy/${id}/check`)
    ElMessage[r.ok ? 'success' : 'error'](r.ok ? `可用，延迟 ${r.latency_ms}ms` : '不可用')
    load()
  } finally {
    checking[id] = false
  }
}
async function checkAll() {
  checkingAll.value = true
  try {
    const r = await http.post('/proxy/check-all')
    ElMessage.success(`检测完成：可用 ${r.available}，不可用 ${r.unavailable}`)
    load()
  } finally {
    checkingAll.value = false
  }
}
async function del(id) {
  try {
    await ElMessageBox.confirm('确定删除该代理？', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/proxy/${id}`)
  ElMessage.success('已删除')
  load()
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.mono { font-family: monospace; }
</style>
