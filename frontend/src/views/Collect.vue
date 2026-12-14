<template>
  <div class="collect">
    <div class="card">
      <el-tabs v-model="tab">
        <!-- 批量添加链接（推荐低风险） -->
        <el-tab-pane label="批量添加链接（推荐·低风险）" name="link">
          <el-alert type="success" :closable="false" show-icon style="margin-bottom:10px"
            title="推荐方式：精准输入竞品/高价值视频链接，请求量最小、风控概率最低。" />
          <el-input v-model="linkText" type="textarea" :rows="8" placeholder="一行一条抖音作品链接（分享链接或网页链接）" />
          <div style="margin-top:12px"><el-button type="primary" :icon="VideoPlay" :loading="loading" @click="startLink">定点采集</el-button></div>
        </el-tab-pane>

        <!-- 指定作者采集（推荐低风险） -->
        <el-tab-pane label="指定作者采集（推荐·低风险）" name="author">
          <div class="lbl">竞品/同行作者主页链接（一行一个）<span class="hint">从竞品账号主页复制链接，精准截流其客户，比关键词搜索更温和</span></div>
          <el-input v-model="authorText" type="textarea" :rows="6" placeholder="https://www.douyin.com/user/MS4..." />
          <div class="grid2">
            <div class="field"><label>每个作者采集</label>
              <el-select v-model="opt.perCount" style="width:200px">
                <el-option v-for="n in [5,10,15,20]" :key="n" :label="`${n} 个作品`" :value="n" />
              </el-select>
            </div>
          </div>
          <div style="margin-top:12px"><el-button type="primary" :icon="VideoPlay" :loading="loading" @click="startAuthor">开始采集</el-button></div>
        </el-tab-pane>

        <!-- 关键词批量采集 -->
        <el-tab-pane label="关键词搜索采集" name="kw">
          <div class="grid">
            <div class="left">
              <div class="lbl">关键词列表 <span class="hint">（一行一个；建议每次 ≤ 3 个，超限将由护栏自动截断）</span></div>
              <el-input v-model="kwText" type="textarea" :rows="8" placeholder="每行一个关键词&#10;如：你的产品名 / 行业词 / 竞品名 / 需求词" />
              <div class="kw-chips">
                <span>推荐：</span>
                <el-tag v-for="k in suggest" :key="k" size="small" effect="plain" class="chip" @click="addKw(k)">{{ k }}</el-tag>
              </div>
            </div>
            <div class="right">
              <div class="field"><label>每关键词采集</label>
                <el-select v-model="opt.perCount" style="width:100%">
                  <el-option v-for="n in [5,10,15,20]" :key="n" :label="`${n} 个作品`" :value="n" />
                </el-select>
              </div>
              <div class="field"><label>发布时间</label>
                <el-select v-model="opt.timeRange" style="width:100%">
                  <el-option label="不限" value="不限" /><el-option label="一天内" value="一天内" />
                  <el-option label="七天内" value="七天内" /><el-option label="半年内" value="半年内" />
                </el-select>
              </div>
              <div class="field"><label>视频时长</label>
                <el-select v-model="opt.duration" style="width:100%">
                  <el-option label="不限" value="不限" /><el-option label="1分钟以内" value="1分钟以内" />
                  <el-option label="1-5分钟" value="1-5分钟" />
                </el-select>
              </div>
              <div class="field"><label>排序方式</label>
                <el-select v-model="opt.sort" style="width:100%">
                  <el-option label="综合排序" value="综合排序" /><el-option label="最新发布" value="最新发布" />
                  <el-option label="最多点赞" value="最多点赞" />
                </el-select>
              </div>
              <el-alert type="warning" :closable="false" show-icon style="margin:6px 0"
                title="搜索接口易触发 2483 验证码，建议每次 1~2 个词、每词 5~10 个作品，并优先使用定点链接/指定作者。" />
              <el-button type="primary" :icon="VideoPlay" :loading="loading" size="large" @click="startKw" class="start-btn">开始采集</el-button>
            </div>
          </div>
        </el-tab-pane>
      </el-tabs>
    </div>

    <!-- 采集结果 -->
    <div class="card" v-if="result" style="margin-top:14px">
      <div class="card-title">采集结果</div>
      <el-alert v-if="result.circuit_broken || result.busy" type="warning" :closable="false" show-icon
        style="margin-top:10px" :title="result.stop_reason || '检测到风控信号，已触发安全熔断提前停止本轮采集'" />
      <el-descriptions :column="3" border size="small" style="margin-top:10px">
        <el-descriptions-item label="采集视频">{{ result.videos }}</el-descriptions-item>
        <el-descriptions-item label="抓取评论">{{ result.comments }}</el-descriptions-item>
        <el-descriptions-item label="新增线索">{{ result.new_leads }}</el-descriptions-item>
        <el-descriptions-item label="高意向">{{ result.high }}</el-descriptions-item>
        <el-descriptions-item label="中意向">{{ result.mid }}</el-descriptions-item>
      </el-descriptions>
      <el-button type="primary" style="margin-top:12px" @click="$router.push('/leads')">查看线索 →</el-button>
    </div>
  </div>
</template>

<script setup>
import { ref } from 'vue'
import http from '@/api/client'
import { ElMessage } from 'element-plus'
import { VideoPlay } from '@element-plus/icons-vue'

const tab = ref('link')
const loading = ref(false)
const result = ref(null)
const kwText = ref('')
const linkText = ref('')
const authorText = ref('')
const opt = ref({ perCount: 10, timeRange: '七天内', duration: '不限', sort: '综合排序' })
const suggest = []

function addKw(k) { if (!kwText.value.includes(k)) kwText.value = (kwText.value ? kwText.value + '\n' : '') + k }
function kws() { return kwText.value.split('\n').map(s => s.trim()).filter(Boolean) }

async function startKw() {
  const list = kws()
  if (!list.length) return ElMessage.warning('请输入关键词')
  loading.value = true; result.value = null
  try {
    result.value = await http.post('/collect/keyword', {
      keywords: list,
      per_count: opt.value.perCount,
      time_range: opt.value.timeRange,
      duration: opt.value.duration,
      sort: opt.value.sort,
    }, { timeout: 0 })
  } finally { loading.value = false }
}
async function startLink() {
  const urls = linkText.value.split('\n').map(s => s.trim()).filter(Boolean)
  if (!urls.length) return ElMessage.warning('请输入链接')
  loading.value = true; result.value = null
  try { result.value = await http.post('/collect/links', { urls }, { timeout: 0 }) }
  finally { loading.value = false }
}
async function startAuthor() {
  const urls = authorText.value.split('\n').map(s => s.trim()).filter(Boolean)
  if (!urls.length) return ElMessage.warning('请输入作者主页链接')
  loading.value = true; result.value = null
  try { result.value = await http.post('/collect/author', { author_urls: urls, per_count: opt.value.perCount }, { timeout: 0 }) }
  finally { loading.value = false }
}
</script>

<style scoped>
.lbl { font-weight: 600; margin-bottom: 8px; } .hint { color:#909399; font-weight:400; font-size:12px; }
.grid { display: grid; grid-template-columns: 1.4fr 1fr; gap: 20px; }
.grid2 { display:flex; gap:16px; }
.kw-chips { margin-top: 10px; font-size: 13px; color:#606266; }
.chip { margin: 2px 6px 2px 0; cursor: pointer; }
.field { margin-bottom: 14px; } .field label { display:block; font-size:13px; color:#606266; margin-bottom:6px; }
.start-btn { width: 100%; margin-top: 8px; }
.card-title { font-weight: 600; }
</style>
