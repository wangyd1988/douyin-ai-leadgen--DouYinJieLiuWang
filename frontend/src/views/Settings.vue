<template>
  <div class="settings">
    <div class="card">
      <div class="card-title">AI 引擎</div>
      <el-form label-width="90px" style="margin-top:12px">
        <el-form-item label="厂商">
          <el-select v-model="s.ai_provider" @change="onVendorChange" style="width:200px">
            <el-option v-for="v in vendors" :key="v.id" :label="v.label" :value="v.id" />
          </el-select>
          <el-tag :type="s.ai_has_key ? 'success':'warning'" size="small" effect="dark" style="margin-left:10px">
            {{ s.ai_has_key ? 'Key 已配置 '+s.ai_api_key_masked : '未配置 Key' }}
          </el-tag>
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="apiKey" type="password" show-password style="max-width:420px"
            :placeholder="s.ai_has_key ? '已配置（'+s.ai_api_key_masked+'），重新输入以修改' : '粘贴你的 API Key'" />
        </el-form-item>
        <el-form-item label="Base URL">
          <el-input v-model="s.ai_base_url" style="max-width:420px" placeholder="https://api.deepseek.com/v1" />
          <span class="hint">OpenAI 兼容接口地址</span>
        </el-form-item>
        <el-form-item label="模型">
          <el-select v-model="s.ai_model" filterable allow-create default-first-option
            style="width:280px" placeholder="点右侧拉取，或手动输入模型名">
            <el-option v-for="m in modelOptions" :key="m" :label="m" :value="m" />
          </el-select>
          <el-button :loading="fetchingModels" @click="fetchModels" style="margin-left:8px">拉取模型</el-button>
          <span class="hint" v-if="modelHint">{{ modelHint }}</span>
        </el-form-item>
        <el-form-item>
          <el-button type="primary" @click="save">保存配置</el-button>
          <el-button :loading="testing" @click="aiTest">测试 AI 打分链路</el-button>
          <span class="hint" v-if="aiResult">样例「{{ aiResult.sample }}」→ 意向分 <b>{{ aiResult.result?.intent_score }}</b> / {{ aiResult.result?.intent_level }}（{{ aiResult.result?.scored_by==='ai' ? 'AI' : '关键词' }}）</span>
        </el-form-item>
        <el-form-item label=""><span class="hint">私信护栏：每轮上限 {{ s.dm_max_per_run }} 条 / 间隔 {{ s.dm_delay_min }}–{{ s.dm_delay_max }} 秒（在 .env 配置）</span></el-form-item>
      </el-form>
      <el-form label-width="120px" style="margin-top:16px">
        <el-form-item label="产品 / 行业">
          <el-input v-model="s.product_name" style="max-width:300px" placeholder="如：你的产品名 / 品牌 / 服务" />
          <span class="hint">用于意图识别与 AI 私信；提示词里 {'{product}'} 会替换为它</span>
        </el-form-item>
        <el-form-item label="高意向阈值">
          <el-input-number v-model="s.intent_threshold_high" :min="0" :max="100" />
          <span class="hint">≥ 此分判为高意向</span>
        </el-form-item>
        <el-collapse style="margin-top:4px">
          <el-collapse-item title="高级：完整意图识别提示词（支持 {product} 占位符）">
            <el-input v-model="s.intent_prompt" type="textarea" :rows="12" />
            <div style="margin-top:8px;display:flex;gap:10px;align-items:center">
              <el-button size="small" @click="restorePrompt">恢复默认</el-button>
              <span class="hint">改完点下方「保存设置」生效</span>
            </div>
          </el-collapse-item>
        </el-collapse>
        <el-form-item style="margin-top:10px"><el-button type="primary" @click="save">保存设置</el-button></el-form-item>
      </el-form>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-title">采集与话术</div>
      <el-form label-width="120px" style="margin-top:12px">
        <el-form-item label="采集关键词"><el-input v-model="s.collect_keywords" type="textarea" :rows="3" placeholder="一行一个" /></el-form-item>
        <el-form-item label="竞品作者"><el-input v-model="s.competitor_authors" type="textarea" :rows="2" placeholder="一行一个" /></el-form-item>
        <el-form-item label="私信话术模板"><el-input v-model="s.dm_template" type="textarea" :rows="3" />
          <span class="hint">可用 {'{nickname}'} 占位</span></el-form-item>
        <el-form-item label="私信模式">
          <el-radio-group v-model="s.dm_mode">
            <el-radio-button label="固定模板">固定模板</el-radio-button>
            <el-radio-button label="AI生成">AI 生成（按评论个性化）</el-radio-button>
          </el-radio-group>
          <span class="hint">AI 模式按线索评论 + 下方提示词生成；失败自动回退固定模板</span>
        </el-form-item>
        <el-form-item label="私信生成提示词" v-if="s.dm_mode==='AI生成'"><el-input v-model="s.dm_gen_prompt" type="textarea" :rows="4" />
          <span class="hint">占位符：{'{product}'} {'{nickname}'} {'{comment}'}</span></el-form-item>
        <el-form-item><el-button type="primary" @click="save">保存设置</el-button></el-form-item>
      </el-form>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-title">挖掘与去重</div>
      <el-form label-width="160px" style="margin-top:12px" inline>
        <el-form-item label="首次挖掘评论数"><el-input-number v-model="s.mine_first_count" :min="1" /></el-form-item>
        <el-form-item label="后续挖掘评论数"><el-input-number v-model="s.mine_more_count" :min="1" /></el-form-item>
        <el-form-item label="挖掘二级评论">
          <el-switch v-model="s.reply_level2" />
          <span class="hint" style="margin-left:8px">建议关闭，开启后请求量会放大数倍</span>
        </el-form-item>
        <el-form-item label="评论去重"><el-switch v-model="s.dedup_comment" /></el-form-item>
        <el-form-item label="线索去重"><el-switch v-model="s.dedup_lead" /></el-form-item>
        <el-form-item><el-button type="primary" @click="save">保存</el-button></el-form-item>
      </el-form>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-title">高意向线索 Webhook 通知（可选）</div>
      <el-form label-width="120px" style="margin-top:12px">
        <el-form-item label="钉钉 Webhook"><el-input v-model="s.notify_dingtalk_webhook" placeholder="https://oapi.dingtalk.com/robot/send?access_token=..." /></el-form-item>
        <el-form-item label="飞书 Webhook"><el-input v-model="s.notify_feishu_webhook" placeholder="https://open.feishu.cn/open-apis/bot/v2/hook/..." /></el-form-item>
        <el-form-item label="企业微信 Webhook"><el-input v-model="s.notify_wecom_webhook" placeholder="https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=..." /></el-form-item>
        <el-form-item><el-button type="primary" @click="save">保存通知配置</el-button></el-form-item>
      </el-form>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-title">🛡️ 账号安全护栏与合规保护</div>
      <el-alert v-if="s.safety_outbound_review_required" type="error" :closable="false" show-icon
        title="有发送记录正在处理或待人工核实，已暂停其他外发。解除冷却不会清除这些记录，请勿重试。" />
      <el-alert v-if="s.safety_cooldown?.active" type="error" :closable="false" show-icon style="margin-top:10px"
        :title="s.safety_cooldown.manual_stop ? s.safety_cooldown.reason : `当前处于风控熔断冷却保护期（剩余约 ${s.safety_cooldown.remaining_minutes} 分钟，原因：${s.safety_cooldown.reason || '检测到风控信号'}）`">
        <template #default>
          <el-button size="small" type="danger" plain style="margin-top:6px" @click="clearCooldown">确认已排查，手动解除冷却</el-button>
        </template>
      </el-alert>
      <el-form label-width="170px" style="margin-top:12px">
        <el-form-item label="AI 辅助 + 人工触达模式">
          <el-switch v-model="s.safety_assist_only" @change="onAssistToggle" />
          <span class="hint" style="margin-left:10px">推荐开启：仅生成 AI 话术草稿供复制/人工触达，拦截全自动批量私信/群发/自动回复</span>
        </el-form-item>
        <el-form-item label="遇风控自动熔断">
          <el-switch v-model="s.safety_circuit_breaker" />
          <span class="hint" style="margin-left:10px">推荐开启：遇到风控词或连续失败达阈值立刻中止并进入冷却期</span>
        </el-form-item>
        <el-form-item label="作息时段保护">
          <div style="display:flex;align-items:center;gap:8px">
            <el-switch v-model="s.safety_active_hours_only" />
            <el-input-number v-model="s.safety_active_hour_start" :min="0" :max="23" size="small" style="width:95px" />
            <span>:00 ~</span>
            <el-input-number v-model="s.safety_active_hour_end" :min="1" :max="24" size="small" style="width:95px" />
            <span>:00</span>
          </div>
          <span class="hint" style="margin-left:10px">避免深夜/凌晨运行自动任务</span>
        </el-form-item>
        <el-form-item label="熔断冷却 & 连续失败">
          <div style="display:flex;align-items:center;gap:8px">
            <span>冷却</span>
            <el-input-number v-model="s.safety_cooldown_minutes" :min="1" :max="1440" />
            <span>分钟 · 连续失败</span>
            <el-input-number v-model="s.safety_max_consecutive_fails" :min="1" :max="10" />
            <span>次即熔断</span>
          </div>
        </el-form-item>
        <el-form-item label="私信日/时硬上限">
          <div style="display:flex;align-items:center;gap:8px">
            <span>每日 ≤</span>
            <el-input-number v-model="s.safety_daily_dm_cap" :min="1" :max="30" />
            <span>条 · 每小时 ≤</span>
            <el-input-number v-model="s.safety_hourly_dm_cap" :min="1" :max="30" />
            <span>条 · 间隔 ≥</span>
            <el-input-number v-model="s.safety_min_dm_interval_sec" :min="30" :max="600" />
            <span>秒</span>
          </div>
          <span class="hint" style="margin-left:10px">今日 {{ s.safety_daily_dm_used ?? 0 }}/{{ s.safety_daily_dm_cap ?? 10 }} · 近1h {{ s.safety_hourly_dm_used ?? 0 }}/{{ s.safety_hourly_dm_cap ?? 5 }}</span>
        </el-form-item>
        <el-form-item label="全局单日采集硬上限">
          <el-input-number v-model="s.safety_daily_scrape_cap" :min="1" :max="200" />
          <span class="hint" style="margin-left:10px">今日已采 {{ s.safety_daily_scrape_used ?? 0 }} / {{ s.safety_daily_scrape_cap ?? 30 }} 个作品（建议 ≤ 30）</span>
        </el-form-item>
        <el-form-item label="单次采集保护上限">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span>词/作者 ≤</span>
            <el-input-number v-model="s.safety_max_keywords_per_run" :min="1" :max="10" />
            <span>· 链接 ≤</span>
            <el-input-number v-model="s.safety_max_links_per_run" :min="1" :max="30" />
            <span>· 每词作品 ≤</span>
            <el-input-number v-model="s.safety_max_videos_per_keyword" :min="1" :max="50" />
          </div>
        </el-form-item>
        <el-form-item label="挂机监控保护">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span>全局最大并发</span>
            <el-input-number v-model="s.safety_max_monitors" :min="1" :max="5" />
            <span>个（直播间+粉丝群合并，当前 {{ s.safety_active_monitors ?? 0 }}）· 单次最长</span>
            <el-input-number v-model="s.safety_max_monitor_minutes" :min="5" :max="480" />
            <span>分钟 / 到夜间作息边界自动停止</span>
          </div>
        </el-form-item>
        <el-form-item label="自动回复轮询保护">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <span>轮询间隔 ≥</span>
            <el-input-number v-model="s.safety_auto_reply_poll_sec" :min="30" :max="600" />
            <span>秒 · 单轮最多查</span>
            <el-input-number v-model="s.safety_max_convs_per_poll" :min="1" :max="10" />
            <span>个未读会话</span>
          </div>
        </el-form-item>
        <el-form-item label="跳过无数字 UID 目标">
          <el-switch :model-value="true" disabled />
          <span class="hint" style="margin-left:10px">无法在本地确认接收人时，禁止自动外发。</span>
        </el-form-item>
        <el-form-item label="采集礼貌间隔(秒)">
          <div style="display:flex;align-items:center;gap:8px">
            <el-input-number v-model="s.safety_scrape_delay_min" :min="0" :max="60" :step="0.5" />
            <span>~</span>
            <el-input-number v-model="s.safety_scrape_delay_max" :min="0" :max="120" :step="0.5" />
          </div>
          <span class="hint" style="margin-left:10px">多视频连续抓取评论间的随机停顿，降低频控概率</span>
        </el-form-item>
        <el-form-item><el-button type="primary" @click="save">保存安全护栏</el-button></el-form-item>
      </el-form>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage, ElMessageBox } from 'element-plus'

const s = ref({})
const loaded = ref(false)
const testing = ref(false)
const aiResult = ref(null)
const apiKey = ref('')
const modelOptions = ref([])
const modelHint = ref('')
const fetchingModels = ref(false)
const vendors = [
  { id: 'deepseek', label: 'DeepSeek', base_url: 'https://api.deepseek.com/v1' },
  { id: 'openai', label: 'OpenAI', base_url: 'https://api.openai.com/v1' },
  { id: 'glm', label: '智谱 GLM', base_url: 'https://open.bigmodel.cn/api/paas/v4' },
  { id: 'qwen', label: '通义千问', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1' },
  { id: 'kimi', label: 'Moonshot Kimi', base_url: 'https://api.moonshot.cn/v1' },
  { id: 'custom', label: '自定义', base_url: '' },
]

function onVendorChange() {
  const v = vendors.find(x => x.id === s.value.ai_provider)
  if (v && v.base_url) s.value.ai_base_url = v.base_url
  modelOptions.value = []
  modelHint.value = ''
}
async function fetchModels() {
  fetchingModels.value = true
  modelHint.value = ''
  try {
    const r = await http.post('/ai/models', {
      provider: s.value.ai_provider,
      base_url: s.value.ai_base_url,
      api_key: apiKey.value || undefined,   // 有刚输入的 key 就用它，否则后端用已存
    })
    if (r.models && r.models.length) {
      modelOptions.value = r.models
      if (!r.models.includes(s.value.ai_model)) s.value.ai_model = r.models[0]
      modelHint.value = `拉取到 ${r.models.length} 个模型`
    } else {
      modelHint.value = r.error || '未拉取到模型（可手动输入）'
    }
  } catch (e) { modelHint.value = '拉取失败（可手动输入模型名）' }
  finally { fetchingModels.value = false }
}

async function load() {
  loaded.value = false
  s.value = await http.get('/settings')
  apiKey.value = ''   // 输入框留空，靠 placeholder 显示已配置掩码
  // el-input-number 需要数字，GET 返回的是字符串
  s.value.intent_threshold_high = Number(s.value.intent_threshold_high) || 70
  s.value.mine_first_count = Number(s.value.mine_first_count) || 20
  s.value.mine_more_count = Number(s.value.mine_more_count) || 30
  s.value.safety_daily_dm_cap = Number(s.value.safety_daily_dm_cap) || 10
  s.value.safety_hourly_dm_cap = Number(s.value.safety_hourly_dm_cap) || 5
  s.value.safety_min_dm_interval_sec = Number(s.value.safety_min_dm_interval_sec ?? 60)
  s.value.safety_max_consecutive_fails = Number(s.value.safety_max_consecutive_fails) || 2
  s.value.safety_active_hour_start = Number(s.value.safety_active_hour_start ?? 8)
  s.value.safety_active_hour_end = Number(s.value.safety_active_hour_end ?? 22)
  s.value.safety_daily_scrape_cap = Number(s.value.safety_daily_scrape_cap) || 30
  s.value.safety_cooldown_minutes = Number(s.value.safety_cooldown_minutes) || 30
  s.value.safety_max_monitors = Number(s.value.safety_max_monitors) || 1
  s.value.safety_max_monitor_minutes = Number(s.value.safety_max_monitor_minutes) || 60
  s.value.safety_max_keywords_per_run = Number(s.value.safety_max_keywords_per_run) || 3
  s.value.safety_max_links_per_run = Number(s.value.safety_max_links_per_run) || 10
  s.value.safety_max_videos_per_keyword = Number(s.value.safety_max_videos_per_keyword) || 20
  s.value.safety_auto_reply_poll_sec = Number(s.value.safety_auto_reply_poll_sec) || 60
  s.value.safety_max_convs_per_poll = Number(s.value.safety_max_convs_per_poll) || 5
  s.value.safety_scrape_delay_min = Number(s.value.safety_scrape_delay_min ?? 3)
  s.value.safety_scrape_delay_max = Number(s.value.safety_scrape_delay_max ?? 6)
  loaded.value = true
}
async function onAssistToggle(val) {
  if (val === false) {
    try {
      await ElMessageBox.confirm(
        '关闭「AI 辅助 + 人工触达模式」后，将允许系统自动发送私信/群发/自动回复。陌生人高频私信属于平台高风险行为，可能导致限流或封号。请确认仅在合规测试或低频受控场景下使用！',
        '高风险操作确认',
        { type: 'warning', confirmButtonText: '我了解风险，允许关闭', cancelButtonText: '保持辅助模式' }
      )
    } catch {
      s.value.safety_assist_only = true
    }
  }
}
async function clearCooldown() {
  try {
    await ElMessageBox.confirm(
      '建议等待熔断冷却期自然结束。在风控窗口内强行解除冷却并继续抓取/发信，可能加重限流风险。确认已排查并手动解除？',
      '解除冷却确认',
      { type: 'warning', confirmButtonText: '确认解除', cancelButtonText: '继续冷却' }
    )
  } catch { return }
  const result = await http.post('/safety/clear-cooldown')
  await load()
  if (result?.ok !== true || s.value.safety_cooldown?.active !== false) {
    return ElMessage.error('未确认解除熔断，请核实安全状态')
  }
  ElMessage.success('已解除熔断冷却期')
}
async function save() {
  if (!loaded.value) return ElMessage.error('尚未读取安全设置，禁止保存')
  const settings = {
    collect_keywords: s.value.collect_keywords, competitor_authors: s.value.competitor_authors,
    dm_template: s.value.dm_template, mine_first_count: s.value.mine_first_count,
    mine_more_count: s.value.mine_more_count, reply_level2: s.value.reply_level2,
    dedup_comment: s.value.dedup_comment, dedup_lead: s.value.dedup_lead,
    product_name: s.value.product_name, intent_threshold_high: s.value.intent_threshold_high,
    intent_prompt: s.value.intent_prompt, dm_mode: s.value.dm_mode, dm_gen_prompt: s.value.dm_gen_prompt,
    ai_provider: s.value.ai_provider, ai_base_url: s.value.ai_base_url, ai_model: s.value.ai_model,
    notify_dingtalk_webhook: s.value.notify_dingtalk_webhook || '',
    notify_feishu_webhook: s.value.notify_feishu_webhook || '',
    notify_wecom_webhook: s.value.notify_wecom_webhook || '',
    safety_assist_only: !!s.value.safety_assist_only,
    safety_circuit_breaker: !!s.value.safety_circuit_breaker,
    safety_active_hours_only: !!s.value.safety_active_hours_only,
    safety_active_hour_start: s.value.safety_active_hour_start,
    safety_active_hour_end: s.value.safety_active_hour_end,
    safety_daily_dm_cap: s.value.safety_daily_dm_cap,
    safety_hourly_dm_cap: s.value.safety_hourly_dm_cap,
    safety_min_dm_interval_sec: s.value.safety_min_dm_interval_sec,
    safety_max_consecutive_fails: s.value.safety_max_consecutive_fails,
    safety_daily_scrape_cap: s.value.safety_daily_scrape_cap,
    safety_cooldown_minutes: s.value.safety_cooldown_minutes,
    safety_max_monitors: s.value.safety_max_monitors,
    safety_max_monitor_minutes: s.value.safety_max_monitor_minutes,
    safety_max_keywords_per_run: s.value.safety_max_keywords_per_run,
    safety_max_links_per_run: s.value.safety_max_links_per_run,
    safety_max_videos_per_keyword: s.value.safety_max_videos_per_keyword,
    safety_auto_reply_poll_sec: s.value.safety_auto_reply_poll_sec,
    safety_max_convs_per_poll: s.value.safety_max_convs_per_poll,
    safety_scrape_delay_min: s.value.safety_scrape_delay_min,
    safety_scrape_delay_max: s.value.safety_scrape_delay_max,
  }
  if (apiKey.value) settings.ai_api_key = apiKey.value   // 只在用户输入新 key 时回传
  await http.put('/settings', { settings })
  ElMessage.success('已保存')
  await load()
}
async function restorePrompt() {
  const d = await http.get('/ai/prompt-default')
  s.value.intent_prompt = d.intent_prompt
  ElMessage.success('已恢复默认提示词（需点「保存设置」生效）')
}
async function aiTest() {
  testing.value = true
  try { aiResult.value = await http.post('/ai/test'); ElMessage.success('AI 测试完成') }
  finally { testing.value = false }
}
onMounted(load)
</script>

<style scoped>
.card-title { font-weight:600; }
.hint { color:#909399; font-size:12px; }
</style>
