<template>
  <div class="leads">
    <!-- 顶部筛选 -->
    <div class="card filter-bar">
      <el-radio-group v-model="level" @change="load">
        <el-radio-button label="全部">全部</el-radio-button>
        <el-radio-button label="高">🔥 高意向 ({{ cnt.高 }})</el-radio-button>
        <el-radio-button label="中">中意向 ({{ cnt.中 }})</el-radio-button>
        <el-radio-button label="低">低意向 ({{ cnt.低 }})</el-radio-button>
      </el-radio-group>
      <div class="right">
        <el-input v-model="q" placeholder="搜索昵称/评论" clearable style="width:200px" @keyup.enter="load" @clear="load" />
        <el-select v-model="status" placeholder="状态" clearable style="width:130px" @change="load">
          <el-option label="待处理" value="待处理" />
          <el-option label="已私信" value="已私信" />
          <el-option label="已忽略" value="已忽略" />
          <el-option label="黑名单" value="黑名单" />
        </el-select>
        <el-button :icon="Refresh" @click="load">刷新</el-button>
        <el-button :icon="Download" @click="exportXlsx">导出Excel</el-button>
      </div>
    </div>

    <!-- 批量操作条 -->
    <div class="card" v-if="sel.length" style="margin-bottom:12px;display:flex;align-items:center;gap:12px">
      <span>已选 <b>{{ sel.length }}</b> 条</span>
      <el-button type="primary" :icon="Promotion" @click="openDM">私信触达</el-button>
      <el-button @click="reanalyze(true)">重新AI打分</el-button>
      <el-button @click="setStat('已忽略')">标记已忽略</el-button>
      <el-button @click="setStat('黑名单')">加入黑名单</el-button>
    </div>

    <!-- 表格 -->
    <div class="card" style="padding:0">
      <el-table :data="rows" @selection-change="onSel" height="calc(100vh - 280px)" stripe>
        <el-table-column type="selection" width="42" />
        <el-table-column label="客户" width="170">
          <template #default="{ row }">
            <div class="user-cell">
              <el-avatar :size="32">{{ (row.nickname||'?').slice(0,1) }}</el-avatar>
              <div>
                <div class="nick">{{ row.nickname }}</div>
                <div class="dyid">{{ row.douyin_id || row.sec_uid.slice(0,10) }}</div>
              </div>
            </div>
          </template>
        </el-table-column>
        <el-table-column label="评论内容" min-width="220" show-overflow-tooltip>
          <template #default="{ row }"><span class="cmt">"{{ row.comment_text }}"</span></template>
        </el-table-column>
        <el-table-column label="意向分" width="130" sortable :sort-by="(r)=>r.intent_score">
          <template #default="{ row }">
            <el-progress :percentage="row.intent_score" :color="scoreColor(row.intent_score)" :stroke-width="8" />
          </template>
        </el-table-column>
        <el-table-column label="等级" width="80">
          <template #default="{ row }">
            <el-tag size="small" :class="'level-tag-'+levelKey(row.intent_level)" effect="dark" disable-transitions>
              {{ row.intent_level }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="AI判定理由" min-width="180" show-overflow-tooltip>
          <template #default="{ row }">
            <span>{{ row.ai_reason }}</span>
          </template>
        </el-table-column>
        <el-table-column label="来源视频" min-width="150" show-overflow-tooltip prop="source_video_title" />
        <el-table-column label="地区" width="70" prop="ip_region" />
        <el-table-column label="状态" width="80">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="判定方式" width="70">
          <template #default="{ row }">
            <el-tag size="small" :type="row.scored_by==='ai' ? 'success' : 'info'" effect="plain">
              {{ row.scored_by==='ai' ? 'AI' : '关键词' }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="230" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" size="small" @click="copyLead(row)">复制</el-button>
            <el-button link type="primary" size="small" @click="openHome(row)">主页</el-button>
            <el-button link type="primary" size="small" @click="oneDM(row)">私信</el-button>
            <el-dropdown @command="(c)=>rowCmd(c,row)" trigger="click">
              <el-button link size="small">更多<el-icon><ArrowDown/></el-icon></el-button>
              <template #dropdown>
                <el-dropdown-menu>
                  <el-dropdown-item command="ignore">标记已忽略</el-dropdown-item>
                  <el-dropdown-item command="block">加入黑名单</el-dropdown-item>
                  <el-dropdown-item command="reanalyze">重新AI打分</el-dropdown-item>
                </el-dropdown-menu>
              </template>
            </el-dropdown>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 私信确认弹窗 -->
    <el-dialog v-model="dmDlg" title="私信触达确认" width="640px">
      <el-alert type="error" :closable="false" show-icon
        title="⚠️ 即将真实发送抖音私信！不可撤回。将逐条发送，已发送过的自动去重，每条间隔随机延迟。" />
      <div class="hint" style="margin-top:8px">提示：抖音仅允许给互相关注/关注你的人发送，陌生账号通常无法送达（会如实记录为失败）。</div>
      <el-table :data="dmPreview" size="small" height="280" style="margin-top:12px">
        <el-table-column label="昵称" width="110" prop="nickname" />
        <el-table-column label="将发送内容" min-width="240">
          <template #default="{ row }">
            <el-tag v-if="row.generated" size="small" type="warning" effect="dark" style="margin-right:6px">AI</el-tag>
            <span>{{ row.message }}</span>
          </template>
        </el-table-column>
        <el-table-column label="是否发送" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.will_skip?'info':'success'">{{ row.will_skip?'跳过':'发送' }}</el-tag>
          </template>
        </el-table-column>
      </el-table>
      <template #footer>
        <el-button @click="dmDlg=false">取消</el-button>
        <el-button type="primary" :loading="sending" @click="confirmSend">
          确认真发
        </el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { ref, onMounted, computed } from 'vue'
import http from '@/api/client'
import { ElMessage, ElMessageBox } from 'element-plus'
import { Refresh, Download, Promotion, ArrowDown } from '@element-plus/icons-vue'

const rows = ref([])
const sel = ref([])
const level = ref('全部')
const status = ref('')
const q = ref('')
const cnt = ref({})
const dmDlg = ref(false)
const dmPreview = ref([])
const sending = ref(false)
let sendIds = []

async function load() {
  const params = { level: level.value, status: status.value, q: q.value }
  rows.value = await http.get('/leads', { params })
  const s = await http.get('/dashboard/stats')
  cnt.value = s.level_dist || {}
}
function onSel(v) { sel.value = v }
function levelKey(l) { return { 高: 'high', 中: 'mid', 低: 'low' }[l] || 'low' }
function scoreColor(s) { return s >= 70 ? '#f5392c' : s >= 45 ? '#f87b1e' : '#5e5ce6' }
function statusType(s) { return ({ 待处理: 'primary', 已私信: 'success', 已忽略: 'info', 黑名单: 'danger' })[s] || 'info' }

function copyLead(r) {
  navigator.clipboard.writeText(`${r.nickname}\n${r.comment_text}`)
  ElMessage.success('已复制')
}
function openHome(r) { window.open(`https://www.douyin.com/user/${r.sec_uid}`, '_blank') }

async function openDM() {
  sendIds = sel.value.map(x => x.id)
  await prepareDM()
}
async function oneDM(r) {
  sendIds = [r.id]
  await prepareDM()
}
async function prepareDM() {
  dmPreview.value = await http.post('/dm/preview', { lead_ids: sendIds })
  dmDlg.value = true
}
async function confirmSend() {
  sending.value = true
  try {
    // 回传 preview 文案，保证"发送即所见"（固定模板也避免随机化漂移；AI 模式复用生成结果）
    const messages = {}
    dmPreview.value.forEach(p => { messages[p.lead_id] = p.message })
    const r = await http.post('/dm/send', { lead_ids: sendIds, confirm: true, messages })
    ElMessage.success(`完成：成功 ${r.success}，失败 ${r.fail}，跳过 ${r.skipped}`)
    dmDlg.value = false
    load()
  } finally { sending.value = false }
}
async function reanalyze(selected) {
  const ids = selected ? sel.value.map(x => x.id) : []
  ElMessage.info('正在调用 AI 重新打分…')
  await http.post('/leads/reanalyze', { ids })
  ElMessage.success('打分完成')
  load()
}
async function setStat(stat) {
  for (const r of sel.value) {
    if (stat === '已忽略') await http.post(`/leads/${r.id}/ignore`)
    else await http.post(`/leads/${r.id}/block`)
  }
  ElMessage.success('已更新')
  load()
}
function rowCmd(c, r) {
  sel.value = [r]
  if (c === 'ignore') setStat('已忽略')
  else if (c === 'block') setStat('黑名单')
  else if (c === 'reanalyze') reanalyze(true)
}
function exportXlsx() {
  window.open(`/api/leads/export?level=${level.value}`, '_blank')
}
onMounted(load)
</script>

<style scoped>
.filter-bar { display: flex; justify-content: space-between; align-items: center; margin-bottom: 12px; }
.right { display: flex; gap: 8px; }
.user-cell { display: flex; align-items: center; gap: 8px; }
.nick { font-size: 13px; font-weight: 500; }
.dyid { font-size: 11px; color: #909399; }
.cmt { color: #555; }
</style>
