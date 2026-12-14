# 代码优化笔记（2026-12-14 一轮）

范围：通用工程质量与合规护栏（API 输入边界、查询效率、安全护栏正确性、DB 索引、事件总线、前端打包体积、依赖/测试基础设施）。未修改任何平台风控绕过、抓取、私信发送、直播/粉丝群监控、代理相关代码，未向抖音发出任何请求。未 commit、未 push。

## 改了什么、为什么

### 前端打包体积
- `frontend/src/main.js`：由全量 `import * as ElIcons` + 全局注册全部图标，改为只具名导入并注册以字符串名引用的 19 个图标（MainLayout 菜单 16 个 + Dashboard 统计卡新增 3 个）；其余视图本就具名导入，不受影响。新增字符串图标时须同步注册表，`backend/tests` 有校验用例兜底。

### 安全护栏（`backend/app/services/safety_guard.py`）
- `_read_settings_map()` 只读 `safety_*` 设置（此前每次读整张 SystemSetting 表，包括 `ai_api_key` 等无关敏感设置）。
- `is_assist_only()` / `is_circuit_breaker_enabled()` / `check_dm_interval()` / 熔断冷却分钟改为单键读取，不再为一个布尔值读全部护栏设置。
- `get_safety_summary()`：设置表只读一次并复用于配置与冷却状态；今日/近 1 小时私信计数用条件聚合（每张表 1 条查询）且共用一个会话；采集计数同会话完成。此前 summary 内会重复读设置约 5 次、多次开会话查配额。
- `check_dm_quotas()`：配置只读一次、计数共用一个会话。
- 条件聚合正确处理凌晨跨日窗口（近 1 小时跨到昨日时不漏计），有用例覆盖。
- 返回结构不变，前端兼容。

### API 输入边界与 404
- `routers/leads.py`：`limit` 1–1000、`offset` 0–1,000,000、`q` ≤200 字、`level/status` ≤20 字、`group_id` ≥1（此前无边界，负数/超大值可直达 SQL）；`ignore/block/note` 对不存在的 id 返回 404（此前也返回 `{"ok": true}`）；`note` 改为 `LeadNoteIn` 校验模型（字符串、≤2000 字，此前未校验 dict）；清理未用 import。
- `routers/dashboard.py`：`logs` 的 `limit` 1–500；`stats` 同表多计数合并为条件聚合查询（Video 待筛选/监控中 1 条、Lead 总数/今日/高意向 1 条，此前每张卡片各查一次）；清理未用 import。返回结构不变。
- `routers/comments.py` / `routers/videos.py`：同类分页边界一并补齐；评论 `mark_competitor` 不存在返回 404 且 body 改为校验模型；清理未用 import。
- `schemas.py`：`IdsIn.ids`、`LeadReanalyzeIn.ids` 上限 1000 条；新增 `LeadNoteIn`。

### 事件总线（`backend/app/schemas.py` EventBus）
- 订阅队列满时丢最旧一条、保留最新日志（此前直接丢新日志，看板会停在旧消息上）。
- 订阅者列表加锁，`publish` 先快照再投递（此前声称线程安全但列表无锁）。

### DB 索引（`backend/app/db.py` `_migrate`，幂等 `CREATE INDEX IF NOT EXISTS`）
- 新增：`lead(status, intent_score, collected_at)`、`lead(group_id, intent_score)`、`lead(uid)`、`dmlog(lead_id, status)`、`broadcastlog(status, sent_at)`、`broadcastlog(target_uid, status)`、`video(collected_at)`，对应线索列表筛选排序、uid 去重/黑名单查询、护栏计数与采集配额计数。

### 配置与依赖
- `backend/app/config.py`：支持 `APP_DATA_DIR` / `DATABASE_URL` 环境变量覆盖数据目录与数据库（默认行为不变），使测试与冒烟可指向临时目录、绝不触碰真实 `backend/data/app.db`。README 配置表已同步。
- `backend/requirements.txt`：补齐代码实际 import 但此前缺失的 `beautifulsoup4`、`ecdsa`、`retry`——全新 venv 按旧 requirements 安装后 `uvicorn app.main:app` 会因缺 `bs4` 直接起不来（冒烟时实测复现，补齐后正常）。

### 测试基础设施
- 新增 `backend/tests/`（标准库 `unittest`，无新增测试依赖）：`helpers.py` 在 import `app.*` 前把数据目录/数据库指向一次性临时目录；17 个用例覆盖护栏设置过滤/钳制/计数/跨日窗口/配额拦截、leads/dashboard/comments/videos 的参数边界与 404 与校验、看板统计计数、事件总线丢旧保新、前端字符串图标注册表完整性、测试数据目录隔离。
- README 新增「测试」一节。

## 测试与构建结果

- 后端依赖：新建 `backend/.venv`（Python 3.12.3）`pip install -r requirements.txt` 成功。
- 单元/API 测试：`cd backend && .venv/bin/python -m unittest discover -s tests -v` → **17 个用例全部通过**（约 0.9s）。测试后 `backend/data/` 仍只有 `.gitkeep`，真实数据未被触碰。
- 后端冒烟（临时 `APP_DATA_DIR`，未启动任何连接抖音的流程）：`GET /api/health` → `{"ok":true,"deepseek":false}`；`GET /api/dashboard/stats` 正常返回完整结构；`GET /api/leads?limit=0` → 422；`POST /api/leads/9999/ignore` → 404。数据库文件只生成在临时目录。
- 前端构建（`npm install && npm run build`，改 `main.js` 前后各构建一次对比）：

  | 产物 | 优化前 | 优化后 | 变化 |
  |------|--------|--------|------|
  | `dist` 总体积 | 2,150,050 B | 2,012,412 B | **−137,638 B（−6.4%）** |
  | `element-plus` chunk | 1,076,122 B（gzip 339.17 kB） | 938,104 B（gzip 302.95 kB） | **−138,018 B（−12.8%）** |

  （入口 `index` chunk 因图标注册表微增约 0.4 kB，已计入总计。）

## 仍存在的风险 / 后续建议（本轮未解决）

1. **依赖无版本上限**：`requirements.txt` 只有下限。本轮实测装到 fastapi 0.168 / starlette 1.10 / pydantic 2.14（远高于下限），且出现 `httpx` 与 starlette TestClient 的弃用警告。建议给核心依赖加兼容上限或锁定文件（如 `pip freeze` 生成 lock / 使用 uv、pip-tools），升级时跑测试再放行。
2. **Element Plus 仍全量引入**：`app.use(ElementPlus)` + 全量 CSS（约 360 kB）是当前最大体积来源；按需引入组件（unplugin-vue-components / 手动 import）可再显著瘦身，但改动面大，建议单独一轮并逐页回归。ECharts chunk 约 420 kB 亦可按图表类型再拆。
3. **EventBus `publish` 仍同步写 DB**：高频日志时会阻塞调用线程；可改为后台队列批量落库，但需处理顺序与关机 flush，本轮只修了丢日志策略与线程安全。
4. **前端无 lint/test 脚本**：`package.json` 只有 dev/build/preview；建议加 ESLint 与组件/图标注册表校验脚本（目前由后端测试代为校验图标完整性）。
5. **`frontend/package-lock.json` 的 name 与 package.json 不一致**（lock 内仍是旧项目名），下次 `npm install` 会自动同步，提交时留意一并纳入。
6. **其余路由未做全面边界审计**：本轮只处理 leads/dashboard/comments/videos 与通用 schema；其他路由的 dict body、分页参数等同类问题建议后续逐个补齐并加用例。
7. **护栏设置无缓存**：每次判断仍查库（已缩小为只读 `safety_*`/单键）。如后续成为热点，可加短 TTL 缓存，但需注意设置页修改后的生效延迟与熔断状态一致性。
8. **索引只在 `init_db()` 的 `_migrate` 中创建**：若部署方式绕过 `init_db`，新索引不会生效；正常启动路径无此问题。
