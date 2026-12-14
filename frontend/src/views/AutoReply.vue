<template>
  <div>
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <div style="display:flex;align-items:center;gap:10px">
        <span>共 <b>{{ rows.length }}</b> 条规则</span>
        <el-tag size="small" :type="polling ? 'success' : 'info'" effect="plain">
          轮询引擎：{{ polling ? '运行中' : '已停止' }}
        </el-tag>
      </div>
      <div class="right">
        <el-button v-if="!polling" type="success" plain @click="startPolling">启动轮询</el-button>
        <el-button v-else type="warning" plain @click="stopPolling">停止轮询</el-button>
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openAdd">新建规则</el-button>
      </div>
    </div>

    <!-- 规则表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 260px)" stripe>
        <el-table-column label="规则名称" prop="name" min-width="140" />
        <el-table-column label="类型" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.match_type === '正则' ? 'warning' : 'info'" effect="plain">{{ row.match_type }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="关键词" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <el-tag v-for="k in (row.keywords || []).slice(0, 5)" :key="k" size="small" style="margin-right:4px">{{ k }}</el-tag>
            <span v-if="(row.keywords || []).length > 5" class="sub">+{{ row.keywords.length - 5 }}</span>
          </template>
        </el-table-column>
        <el-table-column label="回复内容" prop="reply_content" min-width="200" show-overflow-tooltip />
        <el-table-column label="附带卡片" width="120" show-overflow-tooltip>
          <template #default="{ row }">{{ cardTitle(row.reply_card_id) }}</template>
        </el-table-column>
        <el-table-column label="启用" width="70">
          <template #default="{ row }">
            <el-switch v-model="row.enabled" @change="toggle(row)" />
          </template>
        </el-table-column>
        <el-table-column label="优先级" prop="priority" width="70" />
        <el-table-column label="命中次数" prop="hit_count" width="90" />
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link size="small" type="danger" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 规则匹配测试 -->
    <div class="card" style="margin-top:12px">
      <div style="font-weight:600;margin-bottom:8px">🧪 规则匹配测试</div>
      <div style="display:flex;gap:10px">
        <el-input v-model="testText" placeholder="输入模拟私信内容，如：你们这个多少钱？" @keyup.enter="runTest" />
        <el-button type="primary" @click="runTest">测试匹配</el-button>
      </div>
      <div v-if="testRes" style="margin-top:8px;font-size:13px">
        <el-tag v-if="testRes.matched" type="success" size="small">命中规则：{{ testRes.rule_name }}</el-tag>
        <el-tag v-else type="info" size="small">未命中任何启用规则</el-tag>
        <span v-if="testRes.matched" style="margin-left:8px;color:#606266">回复：{{ testRes.reply_content }}</span>
      </div>
    </div>

    <!-- 添加/编辑弹窗 -->
    <el-dialog v-model="dlg" :title="editId ? '编辑规则' : '新建规则'" width="560px">
      <el-form label-width="100px">
        <el-form-item label="规则名称">
          <el-input v-model="form.name" placeholder="如：价格咨询自动回复" />
        </el-form-item>
        <el-form-item label="匹配类型">
          <el-select v-model="form.match_type" style="width:100%">
            <el-option label="关键词" value="关键词" />
            <el-option label="正则" value="正则" />
          </el-select>
        </el-form-item>
        <el-form-item label="关键词/正则">
          <el-input v-model="form.keywordsText" type="textarea" :rows="3"
                    :placeholder="form.match_type === '正则' ? '正则表达式，如：多少[钱块]' : '多个关键词用 | 分隔，如：多少钱|价格|报价'" />
        </el-form-item>
        <el-form-item label="回复内容">
          <el-input v-model="form.reply_content" type="textarea" :rows="4"
                    placeholder="回复内容，支持变量：{nickname} 表示用户昵称" />
        </el-form-item>
        <el-form-item label="附带卡片">
          <el-select v-model="form.reply_card_id" clearable placeholder="可选：自动附带图文卡片" style="width:100%">
            <el-option v-for="c in cards" :key="c.id" :label="c.title" :value="c.id" />
          </el-select>
        </el-form-item>
        <el-form-item label="优先级">
          <el-input-number v-model="form.priority" :min="0" :max="100" />
        </el-form-item>
        <el-form-item label="启用">
          <el-switch v-model="form.enabled" />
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
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'

const rows = ref([])
const cards = ref([])
const dlg = ref(false)
const editId = ref(null)
const form = ref({})
const polling = ref(false)
const testText = ref('')
const testRes = ref(null)

function cardTitle(id) {
  if (!id) return '—'
  const c = cards.value.find(x => x.id === id)
  return c ? c.title : `#${id}`
}

async function load() {
  const r = await http.get('/auto-reply')
  rows.value = r.items || []
  try {
    const cr = await http.get('/cards')
    cards.value = cr.items || []
  } catch {}
  try {
    const st = await http.get('/auto-reply/status')
    polling.value = !!st.running
  } catch {}
}
async function startPolling() {
  const r = await http.post('/auto-reply/start')
  if (r && r.ok === false) {
    polling.value = false
    ElMessage.warning(r.error || '无法启动自动回复轮询')
    return
  }
  polling.value = true
  ElMessage.success('自动回复轮询已启动')
}
async function stopPolling() {
  await http.post('/auto-reply/stop')
  polling.value = false
  ElMessage.success('自动回复轮询已停止')
}
async function runTest() {
  if (!testText.value.trim()) return ElMessage.warning('请输入测试文本')
  testRes.value = await http.post('/auto-reply/test', { text: testText.value })
}
function openAdd() {
  editId.value = null
  form.value = { name: '', match_type: '关键词', keywordsText: '', reply_content: '', reply_card_id: null, enabled: true, priority: 0 }
  dlg.value = true
}
function openEdit(row) {
  editId.value = row.id
  form.value = {
    name: row.name,
    match_type: row.match_type,
    keywordsText: (row.keywords || []).join(' | '),
    reply_content: row.reply_content,
    reply_card_id: row.reply_card_id || null,
    enabled: row.enabled,
    priority: row.priority,
  }
  dlg.value = true
}
async function save() {
  const keywords = form.value.match_type === '正则'
    ? [form.value.keywordsText.trim()].filter(Boolean)
    : form.value.keywordsText.split('|').map(s => s.trim()).filter(Boolean)
  const payload = {
    name: form.value.name,
    match_type: form.value.match_type,
    keywords,
    reply_content: form.value.reply_content,
    reply_card_id: form.value.reply_card_id || null,
    enabled: form.value.enabled,
    priority: form.value.priority,
  }
  if (editId.value) {
    await http.put(`/auto-reply/${editId.value}`, payload)
  } else {
    await http.post('/auto-reply', payload)
  }
  dlg.value = false
  ElMessage.success('已保存')
  load()
}
async function toggle(row) {
  await http.put(`/auto-reply/${row.id}`, {
    name: row.name, match_type: row.match_type,
    keywords: row.keywords || [], reply_content: row.reply_content,
    reply_card_id: row.reply_card_id || null,
    enabled: row.enabled, priority: row.priority,
  })
  ElMessage.success(row.enabled ? '已启用' : '已停用')
}
async function del(id) {
  try {
    await ElMessageBox.confirm('确定删除该规则？', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/auto-reply/${id}`)
  ElMessage.success('已删除')
  load()
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.sub { font-size: 11px; color: #909399; }
</style>
