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
        <el-form-item label="挖掘二级评论"><el-switch v-model="s.reply_level2" /></el-form-item>
        <el-form-item label="评论去重"><el-switch v-model="s.dedup_comment" /></el-form-item>
        <el-form-item label="线索去重"><el-switch v-model="s.dedup_lead" /></el-form-item>
        <el-form-item><el-button type="primary" @click="save">保存</el-button></el-form-item>
      </el-form>
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted } from 'vue'
import http from '@/api/client'
import { ElMessage } from 'element-plus'

const s = ref({})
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
  s.value = await http.get('/settings')
  apiKey.value = ''   // 输入框留空，靠 placeholder 显示已配置掩码
  // el-input-number 需要数字，GET 返回的是字符串
  s.value.intent_threshold_high = Number(s.value.intent_threshold_high) || 70
  s.value.mine_first_count = Number(s.value.mine_first_count) || 30
  s.value.mine_more_count = Number(s.value.mine_more_count) || 50
}
async function save() {
  const settings = {
    collect_keywords: s.value.collect_keywords, competitor_authors: s.value.competitor_authors,
    dm_template: s.value.dm_template, mine_first_count: s.value.mine_first_count,
    mine_more_count: s.value.mine_more_count, reply_level2: s.value.reply_level2,
    dedup_comment: s.value.dedup_comment, dedup_lead: s.value.dedup_lead,
    product_name: s.value.product_name, intent_threshold_high: s.value.intent_threshold_high,
    intent_prompt: s.value.intent_prompt, dm_mode: s.value.dm_mode, dm_gen_prompt: s.value.dm_gen_prompt,
    ai_provider: s.value.ai_provider, ai_base_url: s.value.ai_base_url, ai_model: s.value.ai_model,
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
