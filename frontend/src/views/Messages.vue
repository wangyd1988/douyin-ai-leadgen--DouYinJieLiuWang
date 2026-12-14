<template>
  <div class="messages">
    <!-- 左侧会话列表 -->
    <div class="card conv-panel">
      <div class="panel-head">
        <span>会话（{{ convs.length }}）</span>
        <div style="display:flex;gap:6px">
          <el-button size="small" :icon="Refresh" :loading="syncing" @click="sync">同步</el-button>
        </div>
      </div>
      <div class="conv-list scroll-y">
        <div v-if="!convs.length" class="empty-tip">
          暂无会话。请先在「账号管理」添加账号并激活，再点击同步。
        </div>
        <div v-for="c in convs" :key="c.conversation_id"
             class="conv-item" :class="{ active: current === c.conversation_id }"
             @click="openConv(c)">
          <el-avatar :size="36">{{ (c.participant_nickname || '?').slice(0, 1) }}</el-avatar>
          <div class="conv-main">
            <div class="conv-top">
              <span class="conv-name">{{ c.participant_nickname || c.participant_uid }}</span>
              <el-badge v-if="c.unread_count" :value="c.unread_count" class="conv-badge" />
            </div>
            <div class="conv-last">{{ c.last_message }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 右侧消息区 -->
    <div class="card msg-panel">
      <template v-if="current">
        <div class="panel-head">
          <span class="chat-title">{{ currentConv?.participant_nickname || current }}</span>
          <el-button size="small" :icon="Download" :loading="fetching" @click="fetchRemote">拉取最新</el-button>
        </div>
        <div class="msg-list scroll-y" ref="msgBox">
          <div v-for="m in msgs" :key="m.server_msg_id" class="msg-row" :class="{ mine: isMine(m) }">
            <div class="bubble">
              <div class="msg-text">{{ parseContent(m) }}</div>
            </div>
          </div>
          <div v-if="!msgs.length" class="empty-tip">暂无消息，点击「拉取最新」获取。</div>
        </div>
        <!-- 输入区 -->
        <div class="input-bar">
          <el-select v-if="cards.length" v-model="selectedCardId" clearable placeholder="附带卡片" style="width:150px">
            <el-option v-for="c in cards" :key="c.id" :label="c.title" :value="c.id" />
          </el-select>
          <el-input v-model="draft" placeholder="输入回复内容…（回车发送）"
                    :disabled="sending" @keyup.enter="send" />
          <el-button type="primary" :loading="sending" @click="send">发送</el-button>
        </div>
      </template>
      <el-empty v-else description="选择左侧会话查看消息" :image-size="80" />
    </div>
  </div>
</template>

<script setup>
import { ref, onMounted, nextTick } from 'vue'
import http from '@/api/client'
import { ElMessage } from 'element-plus'
import { Refresh, Download } from '@element-plus/icons-vue'

const convs = ref([])
const msgs = ref([])
const current = ref('')
const currentConv = ref(null)
const syncing = ref(false)
const fetching = ref(false)
const sending = ref(false)
const draft = ref('')
const cards = ref([])
const selectedCardId = ref(null)
const msgBox = ref(null)

async function load() {
  const r = await http.get('/messages/conversations')
  convs.value = r.items || []
}
async function sync() {
  syncing.value = true
  try {
    const r = await http.post('/messages/sync')
    if (r && r.ok === false) {
      ElMessage.warning(r.error || '同步被护栏拦截')
      return
    }
    await load()
    ElMessage.success('同步完成')
  } finally { syncing.value = false }
}
async function openConv(c) {
  current.value = c.conversation_id
  currentConv.value = c
  await loadMsgs()
  if (c.unread_count) {
    await http.post(`/messages/${c.conversation_id}/read`)
    c.unread_count = 0
  }
}
async function loadMsgs() {
  const r = await http.get(`/messages/${current.value}`)
  msgs.value = r.items || []
  await nextTick()
  if (msgBox.value) msgBox.value.scrollTop = msgBox.value.scrollHeight
}
async function fetchRemote() {
  fetching.value = true
  try {
    const r = await http.post(`/messages/${current.value}/fetch`)
    if (r && r.ok === false) {
      ElMessage.warning(r.error || '拉取被护栏拦截')
      return
    }
    await loadMsgs()
  } finally { fetching.value = false }
}
async function send() {
  if (!draft.value.trim() && !selectedCardId.value) return
  sending.value = true
  try {
    const r = await http.post(`/messages/${current.value}/send`, {
      conversation_id: current.value,
      content: draft.value,
      message_type: selectedCardId.value ? 'card' : 'text',
      card_id: selectedCardId.value || null,
    })
    if (r && r.ok === false) {
      ElMessage.error(r.error || '发送失败')
      return
    }
    draft.value = ''
    selectedCardId.value = null
    await loadMsgs()
  } finally { sending.value = false }
}
function parseContent(m) {
  return m.content_parsed || m.content || ''
}
function isMine(m) {
  return m.sender_uid === myUid.value
}
const myUid = ref('')
onMounted(async () => {
  await load()
  try {
    const cr = await http.get('/cards')
    cards.value = cr.items || []
  } catch {}
  try {
    const acc = await http.get('/auth/status')
    myUid.value = acc.uid || ''
  } catch { /* 忽略 */ }
})
</script>

<style scoped>
.messages { display: flex; gap: 14px; height: calc(100vh - 120px); }
.conv-panel { width: 320px; display: flex; flex-direction: column; padding: 0; }
.msg-panel { flex: 1; display: flex; flex-direction: column; padding: 0; }
.panel-head {
  display: flex; justify-content: space-between; align-items: center;
  padding: 12px 14px; border-bottom: 1px solid #ebeef5; flex-shrink: 0;
}
.conv-list { flex: 1; overflow-y: auto; }
.conv-item {
  display: flex; align-items: center; gap: 10px;
  padding: 10px 12px; cursor: pointer; border-bottom: 1px solid #f5f7fa;
}
.conv-item:hover { background: #f5f7fa; }
.conv-item.active { background: #ecf5ff; }
.conv-main { flex: 1; min-width: 0; }
.conv-top { display: flex; justify-content: space-between; align-items: center; }
.conv-name { font-size: 13px; font-weight: 500; }
.conv-last {
  font-size: 12px; color: #909399; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis;
}
.msg-list { flex: 1; padding: 16px; overflow-y: auto; }
.msg-row { display: flex; margin-bottom: 10px; }
.msg-row.mine { justify-content: flex-end; }
.bubble {
  max-width: 65%; padding: 8px 12px; border-radius: 8px;
  background: #f4f4f5; font-size: 13px; line-height: 1.5; word-break: break-word;
}
.msg-row.mine .bubble { background: #e1f3d8; }
.msg-text { white-space: pre-wrap; }
.input-bar { display: flex; gap: 8px; padding: 12px; border-top: 1px solid #ebeef5; }
.empty-tip { padding: 40px 20px; text-align: center; color: #909399; font-size: 13px; }
.chat-title { font-weight: 600; }
</style>
