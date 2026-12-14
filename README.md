# 抖音 AI 截流获客系统

> 基于「竞品评论区截流」思路的**通用**自动化获客系统：自动抓取抖音上指定话题 / 竞品视频的评论，用 **LLM（DeepSeek）识别潜在客户**，并完成**私信触达**，形成「采集 → 识别 → 触达 → 管理」的完整闭环。**行业无关**——产品名、关键词、识别提示词均可配置，适配任意 ToB / ToC 获客场景。

将传统截流软件的「关键词 A/B 匹配」升级为 **LLM 意图打分**（核心创新点）。全链路为**真实链路**：真实抖音登录态抓取、真实 DeepSeek 打分、真实私信送达，不含任何模拟数据。

参考产品：`docs/斗音智能截流获客系统功能介绍/`（通用行业截流软件）。

---

## ✨ 核心能力（16 模块管理后台）

| 模块 | 能力 |
|------|------|
| **数据看板** | 实时统计卡片（待筛选/监控中/今日新增线索/高意向/私信送达等）+ 意向分布饼图 + 线程安全 SSE 实时日志流 |
| **多源采集 & 筛选** | 关键词搜索（支持排序/发布时间/视频时长筛选）/ 视频链接 / 作者主页三种入口，支持二级评论抓取与多维度筛选转入监控 |
| **AI 意图识别** | 支持 DeepSeek / OpenAI / 智谱 / 通义 / Kimi / 自定义 OpenAI 兼容模型；按评论打分（0–100 + 分级 + 理由 + 信号），`is_scored` 标记避免重复计费，未配置 Key 时自动降级关键词兜底 |
| **线索 & 评论管理** | 分页筛选、自动去重、一键重新打分、AI 判定理由展示、流式 Excel 导出 |
| **私信触达 & 群发广播** | 绕过抖音网页 IM DOM 风控，纯 API 模板重放私信；支持单发/预览二次确认、后台异步群发计划（可即时暂停/断点续发）、附带图文卡片与敏感词拦截/替换护栏 |
| **消息管理 & 自动回复** | 会话同步与双向消息查看、卡片发送；支持关键词/正则自动回复规则、防自身消息死循环轮询引擎与规则匹配测试 |
| **实时截流监控** | 直播间 WebSocket 弹幕/进场监控（黑名单过滤）+ 粉丝群监控，实时捕获高意向线索并支持 Excel 导出 |
| **账号池 & 代理池** | 多账号 Cookie 管理/检测/激活（脱敏存储与返回）；HTTP/SOCKS5 代理池测速、全局开关与采集/私信/消息自动轮换注入 |
| **卡片 & 敏感词管理** | 私信图文卡片 CRUD 并接入自动回复/广播/消息发送；拦截/替换两级敏感词词库、命中统计与预置风控词初始化 |
| **系统设置 & 定时通知** | AI 厂商/模型拉取、意图/私信提示词可视化配置、挖掘深度与去重开关、钉钉/飞书/企微高意向线索 Webhook 通知、APScheduler 每日定时任务 |

---

## 🧱 技术架构

| 层 | 技术选型 | 说明 |
|----|----------|------|
| 后端 | Python 3.9+ · FastAPI · SQLModel · SQLite (WAL) | 单进程异步服务，REST + SSE + SPA 托管 |
| 抖音抓取 | requests (`PySocks`) + a_bogus 纯算签名；Playwright（chromium） | 作者/搜索/评论走纯 HTTP（可选代理池）；链接采集、扫码登录、验证码过码用浏览器 |
| 私信 & 监控 | `imapi.douyin.com` 纯 API 模板重放；`websockets` 实时监控 | 绕过 DOM 风控 `rmc-nocaptcha`；支持群发、自动回复、直播与粉丝群监控 |
| AI | DeepSeek 等 OpenAI 兼容模型 | 意图打分 + 个性化私信文案生成 |
| 前端 | Vue 3 · Vite · Element Plus · ECharts | 16 模块管理后台 |

**数据流：**

```
采集入口 ──► 抓取作品/评论 ──► AI 打分 ──► 入库线索 ──┐
   ▲                                                  ├─► 私信触达 ──► 发送日志
   └──────── 定时调度 / 监控增量 ◄────────────────────┘
```

---

## 🚀 快速开始

### 1. 后端
```bash
cd backend
python3 -m venv .venv
.venv/bin/pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt
.venv/bin/playwright install chromium          # 国内慢可加：PLAYWRIGHT_DOWNLOAD_HOST=https://cdn.npmmirror.com/binaries/playwright
cp .env.example .env                           # 填入 DEEPSEEK_API_KEY（不填则降级关键词打分）
.venv/bin/uvicorn app.main:app --reload --port 8000
```

### 2. 前端
```bash
cd frontend
npm install --registry=https://registry.npmmirror.com
npm run dev                                    # http://127.0.0.1:5173
```

### 3. 登录抖音（首次必需）
启动后在前端右上角点「**扫码登录**」，用抖音 App 扫码。登录态保存到 `backend/data/storage_state.json`，之后即可真实抓取与私信。

> **关键词搜索采集**可能触发抖音验证码：系统会弹出可见浏览器等待人工过码（最多 90s），过码后自动继续。

---

## ⚙️ 配置说明（`backend/.env`）

| 变量 | 说明 | 默认 |
|------|------|------|
| `DEEPSEEK_API_KEY` | DeepSeek API Key；留空则用关键词兜底打分 | — |
| `DM_MAX_PER_RUN` | 单次私信任务上限 | 10 |
| `DM_DELAY_MIN` / `DM_DELAY_MAX` | 两条私信随机间隔（秒） | 30 / 90 |
| `MAX_COMMENTS_PER_VIDEO` | 单视频最大抓取评论数 | 50 |
| `ENABLE_SCHEDULER` | 是否启用每日定时采集 | false |
| `APP_DATA_DIR` | 运行数据目录（数据库等），测试/冒烟时指向临时目录避免触碰真实数据 | `backend/data` |
| `DATABASE_URL` | 数据库连接串覆盖（优先于 `APP_DATA_DIR` 推导的 sqlite 路径） | `sqlite:///backend/data/app.db` |

---

## 🧪 测试

后端正式测试位于 `backend/tests/`（标准库 `unittest`，无额外测试依赖），使用隔离的临时数据库，不触碰 `backend/data/app.db`：

```bash
cd backend
.venv/bin/python -m unittest discover -s tests -v
```

前端构建：`cd frontend && npm install && npm run build`。

---

## 🔌 核心 API（完整文档见 `/docs`）

| 方法 | 路径 | 说明 |
|------|------|------|
| POST | `/api/collect/keyword` | 关键词采集（一键到线索） |
| POST | `/api/collect/links` · `/api/collect/author` | 视频链接 / 作者主页采集 |
| GET  | `/api/leads` | 线索列表（支持意向等级筛选） |
| POST | `/api/leads/reanalyze` | 重新 AI 打分 |
| POST | `/api/dm/preview` · `/api/dm/send` | 私信预览 / 真发（带护栏） |
| GET  | `/api/dm/template-status` | 私信模板就绪状态 |
| GET  | `/api/dashboard/stats` · `/api/dashboard/stream` | 看板统计 / SSE 实时日志 |
| POST | `/api/auth/login` · GET `/api/auth/status` | 抖音扫码登录 / 登录态查询 |
| POST | `/api/ai/test` | 测试 AI 打分链路 |

---

## 🛡️ 私信链路与安全护栏

抖音网页 IM 设有两道防线：① 浏览器聊天面板被无感风控 `rmc-nocaptcha` 阻断（自动化无法输入）；② `imapi` 接口要求新协议鉴权（`auth_type=1` + security-sdk 现场签名的 `identity_security_token`，无法离线伪造）。本系统采用**模板重放**路线绕过二者：

- 每个 token 窗口在真人浏览器手发 1 条消息，抓取 `send` 模板（含 `bd-ticket` + `identity_security_token`，**会话级恒定、跨目标可复用**）；此后批量发送全部纯 API（`create` 造会话 → 改会话/内容重放 `send`）。
- **已在真实陌生人上验证 `message=OK` 送达**；诚实边界是抖音 IM 接口有**频控**，密集操作会被拒，故配保守 cadence。

**本地防误发与拒绝联系保护**

- 默认开启「AI 辅助 + 人工触达」：阻止批量私信、广播和自动回复。手动会话消息也受黑名单、熔断、时段、配额和间隔限制。上述入口共用单进程互斥锁，重叠请求直接拒绝，不排队、不重试。
- 每次操作前在本地复核接收人和黑名单。自动外发必须有可确认的数字 UID；会话须唯一归属当前账号，自动回复还须核对来信人。已交给外部系统的操作无法撤回，之后的成功回写和「标记已忽略」均不会解除黑名单。
- 熔断期限和原因一起保存。读取失败时停止，保存失败时锁定并尝试写入独立停机标记；若标记也无法写入，仅当前进程能保持停机，须先排查存储故障，勿直接重启。普通设置保存不能解除熔断。
- 先提交「待人工核实」记录，再进入发送步骤。预记失败不发送；超时、取消、结果不明或成功回写失败时，未结记录占用日/小时配额并阻止所有后续外发，重启、删除广播计划、解除冷却均不会解锁。请先停止任务，核对原始发送记录与实际结果；未确认前保留记录，不要重试。本版本没有自动核销或一键放行入口。
- 删除广播计划仅解除日志关联。自动外发按接收人跨渠道去重，手动会话也会拦截同一接收人内容前 200 字相同的重复消息。新会话记录保存实际接收人标识；旧库启动时补充 `dmlog.target_uid` 列，不猜测旧会话号对应的用户。旧日志仍计入配额，历史身份缺失需人工核对。

实现历程与协议逆向细节见 [`docs/私信自动化实现历程.md`](docs/私信自动化实现历程.md)。

---

## 📂 目录结构

```
qun_he/
├── backend/
│   ├── app/
│   │   ├── main.py                 # FastAPI 入口
│   │   ├── config.py / db.py / models.py / schemas.py
│   │   ├── routers/                # auth/collect/videos/monitor/leads/comments/dashboard/dm/settings
│   │   ├── services/               # douyin_scraper/intent_ai/dm_sender/dm_api/pipeline/scheduler/llm
│   │   ├── dysp/                   # 抖音签名栈（a_bogus / bd-ticket / protobuf）
│   │   └── prompts/                # 意图识别 prompt
│   ├── scripts/                    # 抓包/模板捕获/调试脚本
│   ├── data/                       # 运行产物（已 gitignore，仅保留 .gitkeep）
│   └── requirements.txt
├── frontend/
│   └── src/{layout,views,api,router}
└── docs/                           # 参考文档 + DEMO 脚本
```

---

## ⚠️ 范围与边界

- ✅ 单机本地运行，完整闭环可演示；支持多账号池、HTTP/SOCKS5 代理池、敏感词护栏、Webhook 通知与 Excel 导出
- 🟡 关键词搜索与实时监控受抖音风控/协议变更约束（搜索已内置人工过码兜底；直播/粉丝群 WebSocket 需有效登录态）
- **合规**：本系统为辅助获客工具，须遵守抖音平台规则与相关法律法规合规使用
