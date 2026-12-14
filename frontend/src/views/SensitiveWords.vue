<template>
  <div>
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <span>共 <b>{{ rows.length }}</b> 个敏感词</span>
      <div class="right">
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button @click="initDefaults">初始化预置词</el-button>
        <el-button :icon="Plus" type="primary" @click="openAdd">添加敏感词</el-button>
      </div>
    </div>

    <!-- 敏感词表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 320px)" stripe>
        <el-table-column label="敏感词" prop="word" min-width="150" />
        <el-table-column label="级别" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="row.level === '拦截' ? 'danger' : 'warning'" effect="plain">{{ row.level }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="替换内容" prop="replacement" width="100" />
        <el-table-column label="是否启用" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.enabled ? 'success' : 'info'" effect="plain">{{ row.enabled ? '启用' : '禁用' }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="命中次数" prop="hit_count" width="90" />
        <el-table-column label="操作" width="160" fixed="right">
          <template #default="{ row, $index }">
            <el-button link type="primary" size="small" @click="openEdit(row, $index)">编辑</el-button>
            <el-button link type="danger" size="small" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 文本检测区 -->
    <div class="card" style="margin-top:12px">
      <div class="section-title">🔍 文本检测</div>
      <div style="display:flex;gap:12px;align-items:flex-start">
        <el-input v-model="checkText" type="textarea" :rows="3" placeholder="输入要检测的文本…" style="flex:1" />
        <el-button type="primary" @click="check">检测</el-button>
      </div>
      <div v-if="checkResult" class="check-result" :class="checkResult.safe ? 'safe' : 'unsafe'">
        {{ checkResult.safe ? '✅ 文本安全' : `⚠️ 命中敏感词：${checkResult.hits.join('、')}` }}
      </div>
    </div>

    <!-- 添加敏感词弹窗 -->
    <el-dialog v-model="addDlg" title="添加敏感词" width="520px">
      <el-form label-width="90px">
        <el-form-item label="敏感词">
          <el-input v-model="addForm.word" placeholder="敏感词" />
        </el-form-item>
        <el-form-item label="级别">
          <el-select v-model="addForm.level" style="width:100%">
            <el-option label="拦截" value="拦截" />
            <el-option label="替换" value="替换" />
          </el-select>
        </el-form-item>
        <el-form-item label="替换内容">
          <el-input v-model="addForm.replacement" placeholder="***" />
        </el-form-item>
        <el-form-item label="是否启用">
          <el-switch v-model="addForm.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="addDlg=false">取消</el-button>
        <el-button type="primary" @click="add">保存</el-button>
      </template>
    </el-dialog>

    <!-- 编辑敏感词弹窗 -->
    <el-dialog v-model="editDlg" title="编辑敏感词" width="520px">
      <el-form label-width="90px">
        <el-form-item label="敏感词">
          <el-input v-model="editForm.word" />
        </el-form-item>
        <el-form-item label="级别">
          <el-select v-model="editForm.level" style="width:100%">
            <el-option label="拦截" value="拦截" />
            <el-option label="替换" value="替换" />
          </el-select>
        </el-form-item>
        <el-form-item label="替换内容">
          <el-input v-model="editForm.replacement" />
        </el-form-item>
        <el-form-item label="是否启用">
          <el-switch v-model="editForm.enabled" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="editDlg=false">取消</el-button>
        <el-button type="primary" @click="saveEdit">保存</el-button>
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
const addDlg = ref(false)
const editDlg = ref(false)
const addForm = ref({})
const editForm = ref({})
const checkText = ref('')
const checkResult = ref(null)

async function load() {
  const r = await http.get('/sensitive-words')
  rows.value = r.items || []
}
function openAdd() {
  addForm.value = { word: '', level: '拦截', replacement: '***', enabled: true }
  addDlg.value = true
}
async function add() {
  if (!(addForm.value.word || '').trim()) {
    ElMessage.warning('敏感词不能为空')
    return
  }
  await http.post('/sensitive-words', addForm.value)
  addDlg.value = false
  ElMessage.success('已添加')
  load()
}
async function initDefaults() {
  const r = await http.post('/sensitive-words/init-defaults')
  ElMessage.success(r.message || `已导入 ${r.added || 0} 条预置敏感词`)
  load()
}
function openEdit(row) {
  editForm.value = { ...row }
  editDlg.value = true
}
async function saveEdit() {
  await http.put(`/sensitive-words/${editForm.value.id}`, editForm.value)
  editDlg.value = false
  ElMessage.success('已更新')
  load()
}
async function del(id) {
  try {
    await ElMessageBox.confirm('确定删除该敏感词？', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/sensitive-words/${id}`)
  ElMessage.success('已删除')
  load()
}
async function check() {
  if (!checkText.value.trim()) {
    ElMessage.warning('请输入要检测的文本')
    return
  }
  checkResult.value = await http.post('/sensitive-words/check', { text: checkText.value })
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.section-title { font-weight: 600; margin-bottom: 10px; }
.check-result { margin-top: 10px; padding: 10px; border-radius: 6px; font-size: 14px; }
.check-result.safe { background: #f0f9eb; color: #67c23a; }
.check-result.unsafe { background: #fef0f0; color: #f56c6c; }
</style>
