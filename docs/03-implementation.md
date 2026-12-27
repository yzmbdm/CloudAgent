# I(Implement) — 实现记录

> 对应门禁：按 `docs/02-plan.md` 的文件清单与架构落地；每完成一层即跑最小验证，全部改动可回滚（新增目录，无历史代码）。

## 1. 实现范围

| 模块 | 文件 | 状态 |
|---|---|---|
| 配置与模型 | `app/config.py`、`app/models.py`、`app/auth.py` | 完成 |
| 演示数据 | `app/data/catalog.py`（2 用户 / 10 产品 / 17 知识切块 / 18 图谱事实 / 8 订单 / 2 账单） | 完成 |
| 向量与缓存 | `app/core/embedding.py`、`app/core/cache.py` | 完成 |
| 混合检索 | `app/core/retrieval.py`（并行召回 + RRF） | 完成 |
| 分层记忆 | `app/core/memory.py` | 完成 |
| 安全 | `app/core/security.py`（9 类注入规则、清洗、订单/月份提取、缓存准入） | 完成 |
| 工具与 MCP | `app/core/tools.py`（4 工具、JSON-RPC 2.0 子集） | 完成 |
| 可观测 | `app/core/tracing.py`（trace/audit JSONL） | 完成 |
| 可选 LLM | `app/core/llm.py`（未配置 Key 时自动回退本地确定性引擎） | 完成 |
| 多 Agent 编排 | `app/agents/state.py`、`nodes.py`、`graph.py`（LangGraph StateGraph） | 完成 |
| 服务层 | `app/service.py`（网关缓存前置、SSE、记忆写回、trace） | 完成 |
| Web 入口 | `app/main.py`（鉴权、对话/记忆/追踪/缓存/MCP/静态资源） | 完成 |
| 前端 | `frontend/index.html`、`app.js`、`styles.css`、`vendor/vue.global.prod.js` | 完成 |
| 测试 | `tests/` 5 个文件，63 项 | 完成 |
| 评测 | `scripts/evaluate.py`（11 项指标 + 明细） | 完成 |
| 工程文件 | `README.md`、`requirements.txt`、`.env.example`、`.gitignore` | 完成 |

## 2. 关键实现说明

### 2.1 LangGraph 状态机

- `AgentState` 为 TypedDict；`events / evidence / tool_calls / agent_outputs / flags` 使用 `Annotated[list, extend_list]` 追加 reducer，节点只返回增量，SSE 直接消费每次增量；`pending` 为普通覆盖字段，记录尚未执行的业务 Agent 队列。
- 边：`START → load_memory → route → (blocked|chitchat|memory_ack|product_agent|recommend_agent|billing_agent|finops_agent) → … → compose → END`。
- 多 Agent 协同：`route` 生成 `pending=["finops","recommend"]`，`finops_agent` 完成后 `_next_node` 取 `pending[0]` 进入 `recommend_agent`，后者读取前序 `agent_outputs` 中的账单结论，合成"先降配再替换推理"的建议。
- 流式：`graph.stream(state, stream_mode="values")` 每步快照对比 `events` 增量推送 `stage`，图结束后按 16 字分片推送 `token`。

### 2.2 语义缓存（网关前置）

- `normalize_for_cache`：统一计费同义词（多少钱/价格/收费→价格；一个月/每月→包月；包年/年付→包年），去除语气/疑问填充词（请问/一下/是多少/吗 等）。
- L1：规范化 key 精确匹配；L2：对规范化文本做 512 维哈希向量余弦，阈值 0.82，命中后提升为 L1。
- 准入：仅 `route == ["product"]` 且 `sources` 非空、无 flags、问题不含人称/私有词（我的/订单/账单/推荐/记住/我喜欢等）才写入；订单、账单、推荐、记忆类永不缓存。
- 命中路径不执行图、不检索、不调用 LLM，直接 `meta → stage(semantic_cache) → token… → sources → done`。
- 命中时记录 `first_token_ms`、`tokens_saved_estimate` 到 trace；流式路径将实际首字耗时写入 trace。

### 2.3 Hybrid RAG

- 向量路：17 篇知识切块（标题 + 正文）向量化，余弦 top-k，最低分 0.13。
- 图谱路：18 条三元组事实，`0.55 × 向量余弦 + 0.45 × token 覆盖率` 打分，最低分 0.20。
- 并行：`ThreadPoolExecutor(max_workers=2)` 同时执行两路 recall；RRF（k=60）融合去重；证据含 `id/kind/title/text/score/recalled_by/product_id`。
- 无证据分支：明确输出"没有找到足够依据，暂时无法给出可靠回答"，不编造价格，不写缓存。
- 阈值标定：合法问题最低相关分约 0.14（向量）/ 0.23（图谱），无关问题最高约 0.114 / 0.178，取 0.13 / 0.20 作为分界（见 V 阶段记录）。

### 2.4 工具与安全

- 工具签名统一为 `handler(user_id, arguments)`；`ToolRegistry.call(name, user_id, args)` 由服务端注入 user_id。
- 参数含 `user_id / uid / tenant_id / owner_id / account_id` 直接抛 `forbidden_argument` 并审计。
- `query_orders`：只遍历本人订单；传入不存在订单与传入他人订单返回**同一文案**（"未找到该订单，或当前账号无权访问该订单。"），内部 `denied` 仅用于审计，不对外暴露他人订单存在性。
- `query_billing`：仅本人账单；不传月份取最新月份。
- `/mcp` 支持 initialize / tools/list / tools/call / ping；通知（无 id）返回 202；方法不存在 -32601；JSON 解析失败 400/-32700。
- 注入检测 9 类正则（忽略指令、英文 ignore、系统提示词、角色劫持、越狱、数据外带、跨用户、SQL 注入、提权/改 user_id、密钥探测）。命中后不执行图检索/工具、不写记忆，直接 blocked 节点 + 审计。

### 2.5 分层记忆

- 短期：`dict[(user_id, session_id)] -> deque(maxlen=8)`，只存 user/assistant 文本摘要（assistant 截断 600 字）。
- 长期：偏好抽取三条正则（记住… / 我喜欢… / 我的偏好是…）+ "记住"兜底；按关键词归类（编程语言/预算/回答风格/角色背景/一般偏好）；去重后存向量。
- 召回：按 `cosine(query, fact)` 取该用户 top_k；上下文在 `load_memory` 注入 state，`recommend_agent` 在回答中显式使用；不同用户完全隔离。
- 安全：被拦截的请求不抽取偏好、不写记忆、不写短期窗口。

### 2.6 前端工作台

- Vue 3.5.13 以本地 `vue.global.prod.js` 引入，无构建步骤、无外部 CDN。
- `fetch` + `ReadableStream` 解析 SSE（支持 POST），按 `meta/stage/token/sources/done` 更新响应式消息对象。
- 界面：顶栏（运行模式、缓存阈值、用户切换）；左侧快捷提问；中间欢迎页/气泡/Agent 阶段时间线/来源卡片；右侧「链路追踪 / 记忆 / 历史请求」三个页签；响应式断点 1240 / 900。

### 2.7 可选项与降级

- LLM：`LLM_API_KEY` 为空时 `LLMClient.enabled=False`，`compose` 不调用外部接口；有 Key 时在润色失败/超时后回退草稿。
- 未安装的外部依赖（Redis/Milvus/Neo4j/FastMCP）不参与运行；对应能力由本地适配器承担（README 已如实标注）。

## 3. 与计划的偏差

| 项目 | 计划 | 实际 | 原因 |
|---|---|---|---|
| 图谱最低分 | 0.16（初值） | 0.20 | 标定发现无关问题图谱最高 0.178，需提高到 0.20 才能保证"无依据不编造" |
| 向量最低分 | 0.08（初值） | 0.13 | 同上：无关问题最高 0.114，合法最低 0.14 |
| 额外节点 | 计划未细化 | 增加 `memory_ack`、`chitchat` 两个直接分支 | 让记忆写入确认与能力介绍成为显式 Agent 阶段，SSE 更完整 |
| 测试数量 | 计划约 20+ | 实际 63 | 黄金集与边界条件参数化覆盖更充分 |

## 4. 关键命令

```bash
# 虚拟环境（项目根目录，VS Code 默认解释器）
.venv/Scripts/python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8010
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe scripts/evaluate.py
```
