<template>
  <div class="dash">
    <!-- 熔断冷却告警条 -->
    <el-alert v-if="stats.cooldown?.active" type="error" :closable="false" show-icon style="margin-bottom:14px"
      :title="`🛡️ 账号保护熔断冷却中（剩余约 ${stats.cooldown.remaining_minutes} 分钟）：${stats.cooldown.reason || '检测到风控信号'}。请在系统设置确认排查后再解除。`" />
    <!-- 统计卡片 -->
    <div class="cards">
      <div class="stat-card" v-for="c in cards" :key="c.label">
        <div class="stat-icon" :style="{ background: c.bg, color: c.color }">
          <el-icon><component :is="c.icon" /></el-icon>
        </div>
        <div>
          <div class="stat-val">{{ c.value }}</div>
          <div class="stat-label">{{ c.label }}</div>
        </div>
      </div>
    </div>

    <div class="row">
      <!-- 实时日志 -->
      <div class="card" style="flex:1.4">
        <div class="card-head">
          <span class="card-title">实时运行日志</span>
          <el-button link size="small" @click="loadLogs">刷新</el-button>
        </div>
        <div class="logs scroll-y" ref="logBox">
          <div v-for="(l, i) in logs" :key="i" class="log-line" :class="l.level">
            <span class="log-time">{{ l.time }}</span>
            <span class="log-msg">{{ l.message }}</span>
          </div>
          <div v-if="!logs.length" class="empty">暂无日志</div>
        </div>
      </div>

      <!-- 意向分布 -->
      <div class="card" style="flex:1">
        <div class="card-title">线索意向分布</div>
        <div ref="chartRef" style="height: 240px; margin-top: 8px"></div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, onBeforeUnmount, nextTick } from 'vue'
import * as echarts from 'echarts/core'
import { PieChart } from 'echarts/charts'
import { TooltipComponent, LegendComponent } from 'echarts/components'
import { CanvasRenderer } from 'echarts/renderers'
import http from '@/api/client'

echarts.use([PieChart, TooltipComponent, LegendComponent, CanvasRenderer])

const stats = ref({})
const logs = ref([])
const logBox = ref(null)
const chartRef = ref(null)
let chart = null
let es = null
let statsTimer = null

function scheduleLoadStats() {
  if (statsTimer) return
  statsTimer = setTimeout(() => {
    statsTimer = null
    loadStats()
  }, 2000)
}

const cards = ref([])
function buildCards() {
  const s = stats.value
  cards.value = [
    { label: `今日采集配额`, value: `${s.daily_scrape_used ?? 0}/${s.daily_scrape_cap ?? 50}`, icon: 'FolderOpened', color: '#5e5ce6', bg: '#eef1ff' },
    { label: '监控中作品', value: s.monitoring_videos ?? 0, icon: 'Monitor', color: '#2c9cff', bg: '#e6f4ff' },
    { label: '今日新增线索', value: s.today_leads ?? 0, icon: 'TrendCharts', color: '#f87b1e', bg: '#fff4e6' },
    { label: '线索总数', value: s.total_leads ?? 0, icon: 'Pointer', color: '#f5392c', bg: '#ffeceb' },
    { label: '高意向客户', value: s.high_leads ?? 0, icon: 'Star', color: '#e6469f', bg: '#ffe6f4' },
    { label: `今日私信配额 (${s.assist_only ? '辅助模式' : '真发'})`, value: `${s.daily_dm_used ?? 0}/${s.daily_dm_cap ?? 20}`, icon: 'Promotion', color: '#19b15e', bg: '#e6f8ee' },
  ]
}

async function loadStats() {
  stats.value = await http.get('/dashboard/stats')
  buildCards()
  renderChart()
}
async function loadLogs() {
  logs.value = await http.get('/dashboard/logs')
  await nextTick()
  if (logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight
}
function renderChart() {
  const d = stats.value.level_dist || { 高: 0, 中: 0, 低: 0, 否: 0 }
  if (!chart && chartRef.value) chart = echarts.init(chartRef.value)
  chart && chart.setOption({
    tooltip: { trigger: 'item' },
    legend: { bottom: 0, icon: 'circle' },
    series: [{
      type: 'pie', radius: ['45%', '70%'], center: ['50%', '42%'],
      label: { formatter: '{b}\n{c}' },
      data: [
        { name: '高意向', value: d['高'] || 0, itemStyle: { color: '#f5392c' } },
        { name: '中意向', value: d['中'] || 0, itemStyle: { color: '#f87b1e' } },
        { name: '低意向', value: d['低'] || 0, itemStyle: { color: '#5e5ce6' } },
        { name: '否', value: d['否'] || 0, itemStyle: { color: '#c0c1cc' } },
      ],
    }],
  })
}
function openSSE() {
  es = new EventSource('/api/dashboard/stream')
  es.addEventListener('log', (e) => {
    try {
      const d = JSON.parse(e.data)
      logs.value.push(d)
      if (logs.value.length > 200) logs.value.shift()
      scheduleLoadStats()
      nextTick(() => { if (logBox.value) logBox.value.scrollTop = logBox.value.scrollHeight })
    } catch {}
  })
}

function onResize() { chart && chart.resize() }
onMounted(() => { loadStats(); loadLogs(); openSSE(); window.addEventListener('resize', onResize) })
onBeforeUnmount(() => {
  window.removeEventListener('resize', onResize)
  if (statsTimer) { clearTimeout(statsTimer); statsTimer = null }
  es && es.close(); chart && chart.dispose()
})
</script>

<style scoped>
.cards { display: grid; grid-template-columns: repeat(3, 1fr); gap: 14px; margin-bottom: 16px; }
.stat-card { background: #fff; border-radius: 10px; padding: 16px; display: flex; align-items: center; gap: 14px; box-shadow: 0 1px 4px rgba(0,0,0,.04); }
.stat-icon { width: 46px; height: 46px; border-radius: 10px; display: flex; align-items: center; justify-content: center; font-size: 22px; }
.stat-val { font-size: 26px; font-weight: 700; line-height: 1; }
.stat-label { color: #909399; font-size: 13px; margin-top: 6px; }
.row { display: flex; gap: 14px; }
.card-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 10px; }
.card-title { font-weight: 600; }
.logs { height: 320px; background: #1e1f2e; border-radius: 8px; padding: 12px; font-family: ui-monospace, Menlo, monospace; font-size: 12.5px; }
.log-line { padding: 3px 0; color: #cfd0de; line-height: 1.6; }
.log-time { color: #6c6e88; margin-right: 8px; }
.log-line.warn .log-msg { color: #ffb84d; }
.log-line.error .log-msg { color: #ff6b6b; }
.log-line.info .log-msg { color: #9dd0ff; }
.empty { color: #6c6e88; text-align: center; padding: 40px 0; }
</style>
