<template>
  <div>
    <!-- 顶部操作栏 -->
    <div class="card filter-bar">
      <span>共 <b>{{ rows.length }}</b> 张卡片</span>
      <div class="right">
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button type="primary" :icon="Plus" @click="openAdd">新建卡片</el-button>
      </div>
    </div>

    <!-- 卡片表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 260px)" stripe>
        <el-table-column label="卡片" min-width="300">
          <template #default="{ row }">
            <div class="dmcard">
              <div class="dmcard-cover" v-if="row.cover_url">
                <img :src="row.cover_url" alt="cover" />
              </div>
              <div class="dmcard-body">
                <div class="dmcard-title">{{ row.title }}</div>
                <div class="dmcard-desc">{{ row.desc }}</div>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="链接" prop="link_url" min-width="180" show-overflow-tooltip />
        <el-table-column label="更新时间" width="165">
          <template #default="{ row }">{{ fmtTime(row.updated_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="200" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="openEdit(row)">编辑</el-button>
            <el-button link size="small" type="danger" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 添加/编辑弹窗 -->
    <el-dialog v-model="dlg" :title="editId ? '编辑卡片' : '新建卡片'" width="560px">
      <el-form label-width="90px">
        <el-form-item label="标题">
          <el-input v-model="form.title" placeholder="卡片标题" />
        </el-form-item>
        <el-form-item label="描述">
          <el-input v-model="form.desc" type="textarea" :rows="3" placeholder="卡片描述" />
        </el-form-item>
        <el-form-item label="封面URL">
          <el-input v-model="form.cover_url" placeholder="卡片封面图片 URL" />
        </el-form-item>
        <el-form-item label="链接URL">
          <el-input v-model="form.link_url" placeholder="卡片跳转链接" />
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
const dlg = ref(false)
const editId = ref(null)
const form = ref({})

async function load() {
  const r = await http.get('/cards')
  rows.value = r.items || []
}
function openAdd() {
  editId.value = null
  form.value = { title: '', desc: '', cover_url: '', link_url: '' }
  dlg.value = true
}
function openEdit(row) {
  editId.value = row.id
  form.value = { title: row.title, desc: row.desc, cover_url: row.cover_url, link_url: row.link_url }
  dlg.value = true
}
async function save() {
  if (editId.value) {
    await http.put(`/cards/${editId.value}`, form.value)
  } else {
    await http.post('/cards', form.value)
  }
  dlg.value = false
  ElMessage.success('已保存')
  load()
}
async function del(id) {
  try {
    await ElMessageBox.confirm('确定删除该卡片？', '删除确认', { type: 'warning' })
  } catch { return }
  await http.delete(`/cards/${id}`)
  ElMessage.success('已删除')
  load()
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.dmcard { display: flex; gap: 12px; align-items: flex-start; }
.dmcard-cover img { width: 60px; height: 60px; object-fit: cover; border-radius: 6px; }
.dmcard-title { font-weight: 600; font-size: 14px; }
.dmcard-desc { font-size: 12px; color: #909399; margin-top: 4px; }
</style>
