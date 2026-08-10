<template>
  <div>
    <div class="card filter">
      <el-input v-model="q" placeholder="搜索评论/昵称" style="width:220px" clearable @keyup.enter="load" @clear="load" />
      <el-button :icon="Refresh" @click="load">刷新</el-button>
      <el-button :icon="Download" @click="exportXlsx">导出Excel</el-button>
      <span class="cnt">共 {{ rows.length }} 条评论</span>
    </div>
    <div class="card" style="padding:0">
      <el-table :data="rows" height="calc(100vh - 230px)">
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
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage } from 'element-plus'
import { Refresh, Download } from '@element-plus/icons-vue'

const rows = ref([])
const q = ref('')
async function load() { rows.value = await http.get('/comments', { params: { q: q.value } }) }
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
</style>
