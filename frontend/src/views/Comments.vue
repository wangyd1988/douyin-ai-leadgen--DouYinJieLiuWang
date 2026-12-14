<template>
  <div>
    <div class="card filter">
      <el-input v-model="q" placeholder="搜索评论/昵称" style="width:220px" clearable @keyup.enter="resetAndLoad" @clear="resetAndLoad" />
      <el-button :icon="Refresh" @click="load">刷新</el-button>
      <el-button :icon="Download" @click="exportXlsx">导出Excel</el-button>
      <span class="cnt">共 {{ total }} 条评论</span>
    </div>
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 280px)">
        <el-table-column label="评论内容" min-width="260">
          <template #default="{ row }"><span class="cmt">"{{ row.text }}"</span>
            <el-tag v-if="row.is_competitor" size="small" type="warning" style="margin-left:6px">同行</el-tag></template>
        </el-table-column>
        <el-table-column label="用户" width="120" prop="nickname" />
        <el-table-column label="来源视频" min-width="160" prop="video_title" show-overflow-tooltip />
        <el-table-column label="地区" width="70" prop="ip_region" />
        <el-table-column label="点赞" width="70" prop="digg_count" />
        <el-table-column label="采集时间" width="140">
          <template #default="{ row }">{{ fmt(row.collected_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="100" fixed="right">
          <template #default="{ row }">
            <el-button link size="small" @click="markComp(row)">{{ row.is_competitor?'取消同行':'标记同行' }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="pager">
        <el-pagination
          v-model:current-page="page"
          v-model:page-size="pageSize"
          :page-sizes="[20, 50, 100, 200]"
          :total="total"
          layout="total, sizes, prev, pager, next"
          @current-change="load"
          @size-change="resetAndLoad"
        />
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage } from 'element-plus'
import { Refresh, Download } from '@element-plus/icons-vue'

const rows = ref([])
const total = ref(0)
const page = ref(1)
const pageSize = ref(50)
const q = ref('')
function resetAndLoad() { page.value = 1; load() }
async function load() {
  const r = await http.get('/comments', {
    params: { q: q.value, paged: true, limit: pageSize.value, offset: (page.value - 1) * pageSize.value },
  })
  rows.value = r.items || []
  total.value = r.total || 0
}
function fmt(t) { return t ? new Date(t).toLocaleString('zh-CN', { hour12:false }) : '-' }
function exportXlsx() { window.open(`/api/comments/export?q=${encodeURIComponent(q.value)}`, '_blank') }
async function markComp(r) {
  await http.post(`/comments/${r.id}/competitor`, { is_competitor: !r.is_competitor })
  ElMessage.success('已更新'); load()
}
onMounted(load)
</script>

<style scoped>
.filter { display:flex; gap:8px; align-items:center; margin-bottom:12px; }
.cnt { color:#909399; font-size:13px; } .cmt { color:#555; }
.pager { display: flex; justify-content: flex-end; padding: 10px 14px; border-top: 1px solid #f0f2f5; }
</style>
