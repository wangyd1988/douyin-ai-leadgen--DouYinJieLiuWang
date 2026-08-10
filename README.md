# 抖音 AI 截流获客系统

> 基于「竞品评论区截流」思路的**通用**自动化获客系统：自动抓取抖音上指定话题 / 竞品视频的评论，用 **LLM（DeepSeek）识别潜在客户**，并完成**私信触达**，形成「采集 → 识别 → 触达 → 管理」的完整闭环。**行业无关**——产品名、关键词、识别提示词均可配置，适配任意 ToB / ToC 获客场景。

将传统截流软件的「关键词 A/B 匹配」升级为 **LLM 意图打分**（核心创新点）。全链路为**真实链路**：真实抖音登录态抓取、真实 DeepSeek 打分、真实私信送达，不含任何模拟数据。

参考产品：`docs/斗音智能截流获客系统功能介绍/`（通用行业截流软件）。

---

## ✨ 核心能力

| 模块 | 能力 |
|------|------|
| **多源采集** | 关键词搜索 / 视频链接 / 作者主页 三种入口，自动抓取作品与评论；纯 HTTP + a_bogus 签名后台抓取，仅链接采集与登录用无头浏览器 |
| **AI 意图识别** | DeepSeek 对每位评论者打分（0–100 + 高/中/低分级 + 判定理由 + 命中信号）；未配置 Key 或调用失败时**自动降级关键词兜底**，链路不中断 |
| **线索管理** | 按意向等级筛选、自动去重、一键重新打分；展示 AI 判定理由与命中信号，便于人工复核 |
| **私信触达** | 绕过抖音网页 IM 双重风控，纯 API 模板重放批量私信；预览 + 二次确认 + 去重 + 限频 + 话术随机化 + 全量日志 |
| **监控优化** | 对已监控作品持续挖掘新评论，增量产出线索，自动累计轮次 |
| **数据看板** | 实时统计卡片（线索量、意向分布、私信送达等）+ SSE 实时运行日志流 |
| **系统设置** | AI 模型/Key、识别阈值、私信话术、产品名、关键词分组可视化配置 |
| **定时调度** | APScheduler 每日自动采集 + 打分（可选开启） |

---

## 🧱 技术架构

| 层 | 技术选型 | 说明 |
|----|----------|------|
| 后端 | Python 3.9 · FastAPI · SQLModel · SQLite | 单进程异步服务，REST + SSE |
| 抖音抓取 | requests + a_bogus 纯算签名；Playwright（chromium） | 作者/搜索/评论走纯 HTTP；链接采集、扫码登录、验证码过码用浏览器 |
| 私信 | imapi.douyin.com 纯 API 模板重放 | 绕过 DOM 风控 `rmc-nocaptcha` 与新协议鉴权（见下） |
| AI | DeepSeek（deepseek-chat，OpenAI 兼容） | 意图打分 + 私信文案生成 |
| 前端 | Vue 3 · Vite · Element Plus · ECharts | 8 模块管理后台 |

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

**安全护栏（防误发 / 防封号）：** UI 二次确认 · 同账号去重 · 每轮上限 + 随机延迟 · 话术随机化 · 全量日志可追溯 · 模板预检与陈旧检测（缺/过期提示重抓）。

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

- ✅ 单账号、单机本地运行，完整闭环可演示；真实抓取 + 真实打分 + 真实私信送达
- 🟡 关键词搜索采集受抖音风控，已内置人工过码兜底
- ❌ 不含多账号轮换 / 代理 IP / 反风控对抗（任务不需要）
- **合规**：本系统为辅助获客 DEMO，须遵守抖音平台规则与相关法律法规合规使用
