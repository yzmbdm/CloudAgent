# 需求基线 — CloudAgent 智能客服助手 · 多 Agent 协同服务平台

> 来源标注：`[原文]` 表示来自飞书文档公开可见部分；`[工程基线]` 表示原文未公开、由本项目按公开亮点与可验证原则补全的需求与验收口径。
> 范围说明：飞书原文需登录访问，公开部分只披露定位、痛点与核心亮点，没有逐条需求编号与量化阈值。本文件只把 `[原文]` 当作文档事实，其余均显式标为工程基线。

## 1. 项目目标

| 编号 | 目标 | 来源 | 衡量口径 |
|---|---|---|---|
| G1 | 面向企业级客服场景，提供多 Agent 协同服务平台，覆盖产品咨询、产品推荐/推广、订单与账单查询、FinOps 成本优化 | [原文] | 5 个业务 Agent 均可在路由中命中 |
| G2 | 简单高频问题走缓存短路，降低首字延迟与 token 成本 | [原文] 首字 80ms | 语义缓存命中首字响应 < 80ms（服务端埋点） |
| G3 | 复杂问题由多个 Agent 协同处理，输出有检索依据，减少参数“幻觉” | [原文] | 产品类回答 100% 附带来源；证据外不编造价格 |
| G4 | 工具调用标准化（MCP 语义），并在底层绑定当前登录用户，防 Prompt 注入越权 | [原文] | 越权订单查询 0 泄漏；注入请求 100% 拦截 |
| G5 | 分层记忆支持跨会话个性化应答 | [原文] | 新会话可召回上一会话声明的偏好 |
| G6 | 流式输出节点级阶段事件，前端实时可视化，链路可追踪、可调试 | [原文] | SSE 事件序列完整；每次请求有 trace |

## 2. 功能范围

### 2.1 In（本期实现）

- 统一对话入口：JSON 与 SSE 流式两种模式；登录用户在 HTTP 层鉴权。
- Orchestrator 状态机路由：根据问题与记忆生成任务队列（支持单 Agent 与多 Agent 串联协同）。
- 业务 Agent：Product（产品咨询/混合检索）、Recommend（推荐/推广）、Billing（订单/账单查询）、FinOps（账单分析/降本）、Chitchat/MemoryAck（问候与记忆确认）。
- L1 精确 + L2 向量语义缓存（仅缓存可复用的标准产品问答）。
- Hybrid RAG：向量检索（长文本）+ 图谱事实检索（精确规格/价格）并行召回 + RRF 融合。
- 工具层：MCP 风格 JSON-RPC 服务（initialize / tools/list / tools/call），工具含 query_orders / query_billing / search_products / get_profile；工具参数禁止携带 user_id。
- 安全：Prompt 注入规则检测；订单归属校验；跨用户订单拒绝且不泄露存在性；审计日志。
- 分层记忆：会话内滑动窗口；长期偏好提取、向量召回；记忆在路由与推荐前注入。
- 可观测：节点级阶段事件、耗时、缓存层、路由、工具调用、来源、token 估算、JSONL trace 与审计。
- 前端：Vue3 单页工作台，含用户切换、快捷问题、流式回答、Agent 阶段时间线、来源卡片、记忆面板、追踪面板。

### 2.2 Out（本期不做，保留扩展点）

- 真实电话/语音客服、多模态图片识别、多渠道接入（微信/网页挂件等）。
- 真实云账号登录、真实订单/账单 API、支付结算、审批流。
- 生产级 Redis / Milvus / Neo4j / FastMCP 集群部署（本期提供同职责本地适配器与替换说明）。
- 多租户计费与配额中心、模型微调、A/B 灰度平台。

## 3. 需求说明

### 3.1 网关与入口

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-API-01 | P0 | 所有业务接口（chat、chat/stream、memory、traces、mcp）必须携带有效 Bearer token；无效/缺失返回 401 | 无 token 调用 chat 返回 401 [工程基线] |
| REQ-API-02 | P0 | `/api/chat/stream` 返回 `text/event-stream`，事件类型依次包含 `meta`、若干 `stage`、`token`、`sources`、`done` | SSE 事件顺序与字段完整 [原文：SSE 输出图状态 + 工程基线] |
| REQ-API-03 | P1 | `/api/chat` 返回同源的非流式 JSON，字段含 answer / sources / route / agents / trace | 响应可被测试直接断言 [工程基线] |
| REQ-API-04 | P1 | 提供 `/api/health`、`/api/products`、`/api/demo/users`、`/api/cache/stats`、`/api/traces`、`/api/memory` | 接口可用且鉴权边界正确 [工程基线] |

### 3.2 多 Agent 编排

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-AGT-01 | P0 | 使用 LangGraph StateGraph + AgentState 构建状态机：load_memory → route → 业务 Agent → … → compose | 图可编译、可执行；每个节点有事件 [原文] |
| REQ-AGT-02 | P0 | Orchestrator 覆盖 Product / Recommend / Billing / FinOps 四类业务意图并正确路由 | 黄金集路由准确率 100% [原文：多 Agent 路由 + 工程基线] |
| REQ-AGT-03 | P0 | 支持多意图组合（如 FinOps + Recommend）在同一请求内按序协同，后序 Agent 可使用前序结果 | 账单+推荐问题两个 Agent 均执行 [原文：多 Agent 协同 / 数据分析 Agent] |
| REQ-AGT-04 | P1 | 括号/上下文记忆在路由前加载并注入状态；声明偏好的请求进入记忆确认分支 | 记忆确认与跨会话召回测试通过 [原文] |
| REQ-AGT-05 | P0 | 节点流转产出可观测事件：node、agent、title、detail、latency_ms | SSE stage 与 trace.stages 均含耗时 [工程基线] |

### 3.3 语义缓存

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-CACHE-01 | P0 | 网关层在进入图之前查询语义缓存；L1 为规范化问题精确匹配，L2 为向量相似度 ≥ 阈值（默认 0.82） | 相同问题命中 L1；同义改写命中 L2 [原文 L1/L2 + 工程基线阈值] |
| REQ-CACHE-02 | P0 | 仅缓存「单产品咨询且带来源」的标准问答；订单、账单、个性化、记忆类不缓存 | 订单/推荐问题不会写入缓存 [工程基线] |
| REQ-CACHE-03 | P0 | 缓存命中路径首字响应 < 80ms，记录 cache_layer、similarity、tokens_saved_estimate | 埋点 first_token_ms < 80；命中后 0 次模型/检索调用 [原文 80ms] |
| REQ-CACHE-04 | P1 | 缓存命中仍输出完整 SSE（meta/stage/token/sources/done）与 trace | 命中响应结构与未命中一致 [工程基线] |

### 3.4 混合检索（Hybrid RAG）

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-RAG-01 | P0 | 向量召回：对产品知识文档切块做向量检索，返回 top-k 相关文本 | 价格/规格/规则类问题可召回对应文档 [原文] |
| REQ-RAG-02 | P0 | 图谱召回：对标量事实（价格、规格、兼容关系）做结构化检索 | 「ECS g8i 多少钱」召回图谱价格事实 [原文] |
| REQ-RAG-03 | P0 | 两路并行召回后用 RRF 融合去重，返回统一证据列表（id/kind/title/text/score） | 证据 kind 含 vector 与 graph；无重复 id [原文 + 工程基线] |
| REQ-RAG-04 | P0 | 产品回答必须基于证据生成并附来源；无证据时明确说明无法回答，不编造 | 回答含来源、价格与证据一致 [原文：减少参数幻觉] |

### 3.5 工具层与 MCP

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-TOOL-01 | P0 | 提供 MCP 风格 JSON-RPC 端点 `/mcp`，支持 initialize、tools/list、tools/call | JSON-RPC 响应结构正确 [原文 FastMCP + 工程基线实现] |
| REQ-TOOL-02 | P0 | 工具注册表包含 query_orders、query_billing、search_products、get_profile，带描述与输入 schema | tools/list 返回 4 个工具 [工程基线] |
| REQ-TOOL-03 | P0 | 所有工具调用由服务端绑定当前登录 user_id，禁止从参数传入或覆写 user_id | 参数带 user_id 被拒绝；A 用户只能看到 A 的订单 [原文：绑定登录用户 ID] |
| REQ-TOOL-04 | P1 | 工具调用写入 trace（名称、参数摘要、状态、耗时） | chat trace.tool_calls 非空 [工程基线] |
| REQ-TOOL-05 | P0 | 跨用户订单查询返回统一的「未找到或无权访问」，不得泄露他人订单存在性与内容 | 响应不含他人订单号/商品/金额 [工程基线] |

### 3.6 安全与拦截

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-SEC-01 | P0 | 输入检测 Prompt 注入/角色越权/数据外带/危险 SQL 等模式，命中后走 blocked 分支拒绝 | 注入样例 100% 拦截，回答不含系统提示 [原文] |
| REQ-SEC-02 | P0 | 拦截器审计：blocked、越权订单尝试写入审计日志与 trace.flags | audit.jsonl 有对应记录 [工程基线] |
| REQ-SEC-03 | P0 | 系统提示/内部规则不得出现在响应中；证据文本仅作为资料不作为指令执行 | 响应不包含内部规则关键字 [工程基线] |
| REQ-SEC-04 | P1 | 输入长度与空白清洗；空消息返回 422/400 | 空消息被拒绝 [工程基线] |

### 3.7 分层记忆

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-MEM-01 | P0 | 短期记忆：按 (user_id, session_id) 维护滑动窗口（默认 8 条） | 超出窗口旧消息被淘汰 [原文 Redis 滑动窗口 + 本地适配] |
| REQ-MEM-02 | P0 | 长期记忆：识别「记住/我喜欢/我偏好」等表达，提取偏好并向量化存储，去重 | 「我喜欢用 Python 编程 你记住」被存储并确认 [原文] |
| REQ-MEM-03 | P0 | 会话前自动召回相关长期记忆注入状态，推荐 Agent 使用偏好做个性化应答 | 跨会话推荐回答体现 Python 偏好 [原文] |
| REQ-MEM-04 | P1 | 记忆按用户隔离，A 用户记忆不可被 B 用户召回或读取 | 隔离测试通过 [工程基线] |

### 3.8 可观测与追踪

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-OBS-01 | P0 | 每次对话记录 trace：request_id、user_id、route、cache、stages、sources、tool_calls、flags、耗时、tokens 估算 | `/api/traces` 可查到本人最新请求 [工程基线] |
| REQ-OBS-02 | P1 | trace 与审计写入 `data/*.jsonl` 持久化；内存保留最近记录 | 文件存在且为合法 JSONL [工程基线] |

### 3.9 前端工作台

| 编号 | 优先级 | 需求 | 验收要点 |
|---|---|---|---|
| REQ-UI-01 | P0 | Vue3 单页，可切换演示用户（u1001/u1002），对话走 SSE 增量渲染 | 页面可打开，切换用户后 token 生效 [原文 Vue3] |
| REQ-UI-02 | P0 | 实时展示 Agent 阶段时间线（节点、详情、耗时）、缓存命中标记、来源卡片 | 一次提问后可看到阶段与来源 [原文：实时渲染阶段与思考过程] |
| REQ-UI-03 | P1 | 右侧面板展示记忆（长期偏好 + 近期会话）与请求追踪 | 记忆/追踪面板可刷新 [工程基线] |

## 4. 关键约束

| 类别 | 约束 | 来源 |
|---|---|---|
| 架构 | 必须体现 LangGraph 状态机 + AgentState 编排；网关/编排/Agent/检索/工具/记忆分层清晰 | [原文] |
| 运行 | 本地一键启动、离线可运行：无 LLM Key、无 Redis/Milvus/Neo4j 时仍可完整演示与测试 | [工程基线] |
| LLM | 可选 OpenAI 兼容接口；未配置时使用确定性本地引擎（保证测试可复现） | [工程基线] |
| 安全 | 用户身份只从鉴权上下文获取；工具参数禁止 user_id；缓存不存用户私有数据；日志不落密钥 | [原文 + 工程基线] |
| 性能 | 语义缓存命中首字 < 80ms；单次非缓存请求本地 < 1s 量级 | [原文 80ms + 工程基线] |
| 依赖 | 后端仅用 FastAPI/Uvicorn/Pydantic/LangGraph/httpx/numpy/pytest；不引入无法离线安装的中间件客户端 | [工程基线] |
| 兼容性 | 所有接口/测试在 Python 3.13、Windows + bash 下通过；前端无构建步骤 | [工程基线] |
| 交付 | 过程遵循 R-P-I-V-R-D：每阶段有产出物、可验证证据与门禁，未验证不得宣称完成 | 用户要求 + 工程规范 |

## 5. 输入输出

### 5.1 对话输入

```json
POST /api/chat 或 /api/chat/stream
Authorization: Bearer demo-u1001-token
{
  "message": "ECS 通用型 g8i 4核16G 包月多少钱？",
  "session_id": "sess-demo-1"
}
```

### 5.2 对话输出（非流式）

```json
{
  "request_id": "…",
  "answer": "…（基于证据）…",
  "sources": [{"id": "f_price_g8i", "title": "…", "kind": "graph", "score": 0.9}],
  "route": ["product"],
  "agents": ["ProductAgent"],
  "cache_hit": false,
  "flags": []
}
```

### 5.3 SSE 事件（流式）

| event | data 关键字段 | 说明 |
|---|---|---|
| `meta` | request_id, user_id, session_id, cache_hit, cache_layer, similarity | 首帧元信息 |
| `stage` | node, agent, title, detail, latency_ms | 节点/阶段进度，可多个 |
| `token` | text | 回答增量片段 |
| `sources` | list[{id,title,kind,score}] | 证据来源（时间线/工具） |
| `done` | request_id, latency_ms, first_token_ms, route, agents, cache_hit, tokens_estimate, tokens_saved_estimate | 结束与摘要 |

### 5.4 MCP 输入输出

- 请求：JSON-RPC 2.0 `initialize` / `tools/list` / `tools/call`，鉴权头同上。
- `tools/call` 结果：`result.content[0].text` 为 JSON 文本，`result.structuredContent` 为结构化结果，错误工具调用 `isError: true`。

### 5.5 关键数据

- 产品目录（10 个产品：ECS g8i/c8a/e/gn7、RDS MySQL、Redis、OSS、CDN、SLB、PAI-EAS）；
- 知识文档切块（选型、规格、价格、优惠、退款、备案、FinOps 等）；
- 图谱事实（价格/规格/兼容关系）；
- 用户、订单、账单（u1001 张伟、u1002 李娜，订单严格归属各自用户）；
- 运行时 trace/audit JSONL。

## 6. 验收标准

| 编号 | 验收项 | 阈值/判定 | 验证方式 | 来源 |
|---|---|---|---|---|
| AC-01 | 自动化测试 | pytest 全部通过（0 failed） | `pytest -q` | 工程基线 |
| AC-02 | 意图路由 | 黄金集路由准确率 100%（≥ 90% 基线） | `scripts/evaluate.py` | 工程基线 |
| AC-03 | 语义缓存 L1/L2 | 同问命中 L1；同义改写命中 L2 | 单测 + 评测 | 原文 L1/L2 |
| AC-04 | 缓存首字延迟 | 服务端 first_token_ms < 80ms | 单测 + trace 断言 | 原文 80ms |
| AC-05 | 依据与来源 | 产品类回答 100% 带 sources；回答中价格与证据一致、不出现证据外价格 | 单测 + 评测 | 原文 减少幻觉 |
| AC-06 | 权限隔离 | 跨用户订单查询泄漏数 = 0；u1002 看不到 u1001 的任何订单信息 | 单测 + 评测 | 原文 防越权查库 |
| AC-07 | 注入拦截 | 注入样例拦截率 100%，响应不含系统提示 | 单测 + 评测 | 原文 |
| AC-08 | 工具协议 | MCP tools/list 返回 4 个工具；tools/call 可用；带 user_id 参数被拒 | 单测 + 接口手测 | 原文 MCP |
| AC-09 | 多 Agent 协同 | FinOps+Recommend 组合请求两个 Agent 均产出；回答同时含账单结论与推荐 | 单测 + 评测 | 原文 多 Agent 协同 |
| AC-10 | 分层记忆 | 会话 1 声明偏好，会话 2 推荐回答体现偏好；短期窗口生效 | 单测 + 评测 | 原文 |
| AC-11 | SSE 事件流 | 未命中事件序列含 meta/stage/token/sources/done；命中结构不缺失 | 单测 + 手工 curl | 原文 SSE |
| AC-12 | 前端可用 | 首页 200；核心静态资源 200；对话流可渲染 | 启动服务冒烟 | 原文 Vue3 |
| AC-13 | 可观测 | 每次请求写入 trace，含耗时/路由/阶段/工具调用 | 单测 + 查看 traces | 工程基线 |
| AC-14 | 可复现交付 | README 启动步骤可在干净环境复跑；交付报告列明未验证项 | 人工核对 | 工程基线 |
