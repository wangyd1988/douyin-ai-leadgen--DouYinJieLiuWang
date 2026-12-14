<template>
  <div>
    <!-- 分组管理 -->
    <div class="card">
      <div class="card-head"><span class="card-title">分组管理</span>
        <el-button type="primary" size="small" :icon="Plus" @click="grpDlg=true; grpForm={name:'',keywords_a:'',keywords_b:'',competitor_authors:''}">新建分组</el-button>
      </div>
      <div class="groups">
        <div class="gcard" v-for="g in groups" :key="g.id">
          <div class="gname">{{ g.name }}</div>
          <div class="gmeta">A强意向：{{ g.keywords_a || '—' }}</div>
          <div class="gmeta">B中等意向：{{ g.keywords_b || '—' }}</div>
          <div class="gacts"><el-button link size="small" @click="delGrp(g.id)">删除</el-button></div>
        </div>
      </div>
    </div>

    <!-- 监控作品 -->
    <div class="card" style="margin-top:14px;padding:0">
      <div style="padding:14px 16px 0" class="card-head">
        <span class="card-title">监控作品（{{ rows.length }}）</span>
        <el-button size="small" :icon="Refresh" @click="load">刷新</el-button>
      </div>
      <el-table :data="rows" height="340" style="margin-top:8px">
        <el-table-column label="作品" min-width="240">
          <template #default="{ row }"><div class="vtitle">{{ row.title }}</div>
            <div class="vmeta">@{{ row.author_nickname }} · {{ row.source }}</div></template>
        </el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }"><el-tag size="small" :type="row.status==='监控中'?'success':'info'">{{ row.status }}</el-tag></template>
        </el-table-column>
        <el-table-column label="评论数" width="80" prop="comment_count_db" />
        <el-table-column label="线索数" width="80" prop="lead_count" />
        <el-table-column label="监控轮次" width="90" prop="monitor_rounds" />
        <el-table-column label="最后挖掘" width="165">
          <template #default="{ row }">{{ fmtTime(row.last_mined_at) }}</template>
        </el-table-column>
        <el-table-column label="操作" width="230" fixed="right">
          <template #default="{ row }">
            <template v-if="row.status === '监控中'">
              <el-button link type="primary" size="small" :loading="mining[row.id]" @click="mine(row.id)">手动挖掘</el-button>
              <el-button link size="small" @click="pause(row.id)">暂停</el-button>
            </template>
            <el-button v-else link type="primary" size="small" @click="resume(row.id)">恢复</el-button>
            <el-button link size="small" type="danger" @click="del(row.id)">删除</el-button>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 智能计划 -->
    <div class="card" style="margin-top:14px">
      <div class="card-head"><span class="card-title">🤖 智能计划（Pro）</span>
        <el-button size="small" :icon="Plus" @click="planDlg=true">新建智能计划</el-button></div>
      <el-empty v-if="!plans.length" description="暂无智能计划。创建后系统将自动补充/暂停作品，实现 24h 无人值守。" :image-size="60" />
      <el-table v-else :data="plans" size="small">
        <el-table-column label="计划名称" prop="name" />
        <el-table-column label="状态" width="100"><template #default="{row}"><el-tag size="small" :type="row.enabled?'success':'info'">{{ row.enabled?'启用':'停用' }}</el-tag></template></el-table-column>
        <el-table-column label="操作" width="80"><template #default="{row}"><el-button link size="small" @click="delPlan(row.id)">删除</el-button></template></el-table-column>
      </el-table>
    </div>

    <!-- 分组弹窗 -->
    <el-dialog v-model="grpDlg" title="新建分组" width="520px">
      <el-form label-width="110px">
        <el-form-item label="分组名称"><el-input v-model="grpForm.name" /></el-form-item>
        <el-form-item label="强意向词A"><el-input v-model="grpForm.keywords_a" type="textarea" :rows="2" placeholder="| 分隔，如 多少钱|价格|求推荐" /></el-form-item>
        <el-form-item label="中等意向词B"><el-input v-model="grpForm.keywords_b" type="textarea" :rows="2" /></el-form-item>
        <el-form-item label="竞品作者"><el-input v-model="grpForm.competitor_authors" placeholder="| 分隔" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="grpDlg=false">取消</el-button><el-button type="primary" @click="saveGrp">保存</el-button></template>
    </el-dialog>

    <!-- 智能计划弹窗 -->
    <el-dialog v-model="planDlg" title="创建智能计划" width="560px">
      <el-form label-width="120px">
        <el-form-item label="计划名称"><el-input v-model="planForm.name" placeholder="如：竞品截流计划" /></el-form-item>
        <el-form-item label="采集关键词"><el-input v-model="planForm.kws" type="textarea" :rows="2" placeholder="一行一个" /></el-form-item>
        <el-form-item label="最低点赞"><el-input-number v-model="planForm.minDigg" :min="0" /></el-form-item>
        <el-form-item label="最低评论"><el-input-number v-model="planForm.minComment" :min="0" /></el-form-item>
        <el-form-item label="补充阈值"><el-input-number v-model="planForm.threshold" :min="1" /> <span class="hint">监控作品低于该数则自动补充</span></el-form-item>
        <el-form-item label="补充间隔(分)"><el-input-number v-model="planForm.interval" :min="1" /></el-form-item>
      </el-form>
      <template #footer><el-button @click="planDlg=false">取消</el-button><el-button type="primary" @click="savePlan">保存</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, reactive, onMounted } from 'vue'
import http from '@/api/client'
import { fmtTime } from '@/utils/format'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Plus, Refresh } from '@element-plus/icons-vue'

const groups = ref([])
const rows = ref([])
const plans = ref([])
const mining = reactive({})
const grpDlg = ref(false)
const grpForm = ref({})
const planDlg = ref(false)
const planForm = ref({ name:'', kws:'', minDigg:20, minComment:10, threshold:50, interval:60 })

async function load() {
  groups.value = await http.get('/groups')
  rows.value = await http.get('/monitor/videos')
  plans.value = await http.get('/smart-plans')
}
async function saveGrp() {
  await http.post('/groups', grpForm.value); grpDlg.value = false; ElMessage.success('已创建'); load()
}
async function delGrp(id) { await http.delete(`/groups/${id}`); load() }
async function mine(id) {
  mining[id] = true
  try {
    const r = await http.post(`/monitor/mine/${id}`, null, { timeout: 0 })
    ElMessage.success(`新评论 ${r.new_comments}，新线索 ${r.new_leads || 0}`)
    await load()
  } finally { mining[id] = false }
}
async function pause(id) { await http.post('/monitor/pause', { ids:[id] }); ElMessage.success('已暂停'); load() }
async function resume(id) { await http.post('/monitor/resume', { ids:[id] }); ElMessage.success('已恢复监控'); load() }
async function del(id) {
  try { await ElMessageBox.confirm('确定移出监控？移出后不再监控（评论/线索数据保留，可在数据库查看）。', '删除确认', { type:'warning', confirmButtonText:'移出', cancelButtonText:'取消' }) }
  catch { return }
  await http.delete(`/monitor/videos/${id}`); ElMessage.success('已移出监控'); load()
}
async function savePlan() {
  await http.post('/smart-plans', {
    name: planForm.value.name, enabled: true,
    source_config: { keywords: planForm.value.kws.split('\n').map(s=>s.trim()).filter(Boolean) },
    filter_config: { min_digg: planForm.value.minDigg, min_comment: planForm.value.minComment },
    replenish_rules: { threshold: planForm.value.threshold, interval: planForm.value.interval },
  })
  planDlg.value=false; ElMessage.success('已创建'); load()
}
async function delPlan(id) { await http.delete(`/smart-plans/${id}`); load() }
onMounted(load)
</script>

<style scoped>
.card-head { display:flex; justify-content:space-between; align-items:center; margin-bottom:10px; }
.card-title { font-weight:600; }
.groups { display:flex; gap:12px; flex-wrap:wrap; }
.gcard { border:1px solid #ebeef5; border-radius:8px; padding:12px 14px; min-width:230px; }
.gname { font-weight:600; } .gmeta { font-size:12px; color:#909399; margin-top:4px; }
.vtitle { font-size:13px; } .vmeta { font-size:12px; color:#909399; }
.hint { color:#909399; font-size:12px; margin-left:8px; }
</style>
