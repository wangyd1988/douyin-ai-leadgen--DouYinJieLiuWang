<template>
  <div>
    <div class="card filter">
      <el-input v-model="f.title_kw" placeholder="标题/描述关键词" style="width:180px" />
      <el-input v-model="f.author_kw" placeholder="作者关键词" style="width:150px" />
      <el-input-number v-model="f.min_digg" :min="0" placeholder="最低点赞" controls-position="right" style="width:130px" />
      <el-input-number v-model="f.min_comment" :min="0" placeholder="最低评论" controls-position="right" style="width:130px" />
      <el-input-number v-model="f.days" :min="0" placeholder="N天内" controls-position="right" style="width:110px" />
      <el-button type="primary" @click="runFilter">筛选</el-button>
      <el-button @click="loadAll">全部待筛选</el-button>
      <span class="cnt">共 {{ rows.length }} 条</span>
      <div style="flex:1"></div>
      <el-button :disabled="!sel.length" @click="toMonitor">转入监控库 ({{ sel.length }})</el-button>
      <el-button :disabled="!sel.length" @click="delSel">删除</el-button>
    </div>

    <div class="card" style="padding:0">
      <el-table :data="rows" @selection-change="onSel" height="calc(100vh - 250px)">
        <el-table-column type="selection" width="42" />
        <el-table-column label="作品" min-width="280">
          <template #default="{ row }">
            <div class="vtitle">{{ row.title }}</div>
            <div class="vmeta">@{{ row.author_nickname }} · {{ row.collect_keyword }} · {{ row.source }}</div>
          </template>
        </el-table-column>
        <el-table-column label="点赞" width="90" prop="digg_count" sortable />
        <el-table-column label="评论" width="90" prop="comment_count" sortable />
        <el-table-column label="发布时间" width="120">
          <template #default="{ row }">{{ fmt(row.create_time) }}</template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.status }}</el-tag></template>
        </el-table-column>
        <el-table-column label="操作" width="160" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="open(row)">打开</el-button>
            <el-button link type="primary" size="small" @click="monitorOne(row.id)">监控</el-button>
            <el-button link type="danger" size="small" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage, ElMessageBox } from 'element-plus'

const rows = ref([])
const sel = ref([])
const f = ref({ title_kw: '', author_kw: '', min_digg: null, min_comment: null, days: null })

async function loadAll() { rows.value = await http.get('/videos', { params: { status: '待筛选' } }) }
async function runFilter() { rows.value = await http.post('/videos/filter', f.value) }
function onSel(v) { sel.value = v }
function fmt(t) { return t ? new Date(t * 1000).toLocaleDateString() : '-' }
function open(r) { if (r.video_url) window.open(r.video_url, '_blank') }

async function toMonitor() {
  await http.post('/videos/to-monitor', { ids: sel.value.map(x => x.id) })
  ElMessage.success('已转入监控库'); loadAll()
}
async function monitorOne(id) { await http.post('/videos/to-monitor', { ids: [id] }); ElMessage.success('已监控'); loadAll() }
async function del(id) { await ElMessageBox.confirm('删除该作品？', '提示'); await http.delete(`/videos/${id}`); loadAll() }
async function delSel() {
  for (const r of sel.value) await http.delete(`/videos/${r.id}`)
  ElMessage.success('已删除'); loadAll()
}
onMounted(loadAll)
</script>

<style scoped>
.filter { display: flex; gap: 8px; align-items: center; margin-bottom: 12px; flex-wrap: wrap; }
.cnt { color:#909399; font-size:13px; }
.vtitle { font-size: 13px; } .vmeta { font-size: 12px; color:#909399; margin-top:2px; }
</style>
