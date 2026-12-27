# P(Plan) — 架构、文件、风险与验证计划

## 1. 目标与不做的事

**目标**：实现一个本地可运行、可测试、可演示的 CloudAgent 多 Agent 智能客服平台，覆盖公开文档列出的 7 项核心亮点，并满足 `docs/01-requirements.md` 的 P0/P1 需求。

**不做**：真实第三方登录/支付、真实云厂商 API、真实 Redis/Milvus/Neo4j 集群、语音/图片多模态、生产级多租户（在范围外明确列出）。

## 2. 总体架构

```
Vue3 工作台 (frontend/)
      │  POST /api/chat/stream (Bearer token)
      ▼
FastAPI 网关 (app/main.py)
      │  auth → sanitize → Prompt 注入检测 → 语义缓存 L1/L2（命中直接 SSE 返回）
      ▼
ChatService (app/service.py) ──► TraceStore / AuditLog (data/*.jsonl)
      ▼
LangGraph StateGraph (app/agents/graph.py)
  load_memory ─► route(Orchestrator) ─┬─► product_agent  ──(HybridRetriever)──► MilvusAdapter + Neo4jAdapter
                                      ├─► recommend_agent ──(记忆 + 证据)──────► 产品推荐/推广
                                      ├─► billing_agent ──MCP ToolRegistry────► query_orders / query_billing
                                      ├─► finops_agent  ──MCP ToolRegistry────► query_billing + 降本分析
                                      ├─► memory_ack / chitchat
                                      └─► blocked(安全拦截)
                                              │ pending 为空
                                              ▼
                                          compose ─► answer + sources
```

### 2.1 技术选型与职责映射

| 公开亮点中的组件 | 本项目实现 | 说明 |
|---|---|---|
| LangGraph + AgentState | `langgraph.graph.StateGraph` + `AgentState(TypedDict)` | 真实 LangGraph 1.3.6，状态机条件路由；多任务 pending 队列实现多 Agent 串联 |
| FastAPI 网关 + SSE | FastAPI + `StreamingResponse`（`text/event-stream`） | 逐节点推送 `stage`，逐片推送 `token` |
| Milvus 向量存储 | `core/retrieval.VectorIndex`（numpy 余弦检索） | 由 `core/embedding.py` 生成 512 维哈希 n-gram 向量；接口与向量库一致，可替换真实 Milvus |
| Neo4j 图谱 | `core/retrieval.GraphIndex`（三元组事实打分检索） | 存储价格/规格/兼容关系等精确事实，与向量路并行召回后 RRF 融合 |
| 语义缓存 L1/L2 | `core/cache.SemanticCache` | L1 规范化精确匹配；L2 向量余弦 ≥ 0.82；仅缓存标准产品问答 |
| Redis 滑动窗口 | `core/memory.ShortTermMemory`（deque maxlen=8） | 按 (user_id, session_id) 隔离，可替换 Redis List |
| Milvus 长期记忆 | `core/memory.LongTermMemory`（向量召回偏好） | 偏好抽取 + 去重 + 向量相似召回，按用户隔离 |
| FastMCP 工具 | `core/tools.ToolRegistry` + `POST /mcp` JSON-RPC 2.0 | 实现 initialize/tools/list/tools/call；工具签名只接收业务参数，user_id 由会话注入 |
| 用户绑定拦截器 | `core/security` + 工具层强制绑定 | 鉴权解出 user_id → 传入 state → 所有工具只接受该 user_id；参数出现 user_id 直接拒绝 |
| Vue3 前端 | Vue 3.5.13 本地文件 + 原生 CSS/JS，无构建步骤 | SSE 增量渲染、Agent 时间线、来源、记忆与追踪面板 |
| LLM | `core/llm.LLMClient`（OpenAI 兼容，可选） | 无 Key 时使用确定性本地引擎（模板 + 证据）；有 Key 时可润色但保留来源约束 |

### 2.2 本地适配器设计说明（重要假设）

1. 本机无 Milvus/Neo4j/Redis/MCP 服务，且离线安装受限；为保证“能跑起来、能演示、能测试”，以上组件均提供**进程内同职责实现**，不伪装为真实中间件。
2. 向量维度 512、哈希 n-gram 嵌入为确定性实现，不依赖外部 embedding 模型；对演示规模（< 100 文档）足够，不作为生产语义检索质量承诺。
3. 所有适配器均有清晰边界类/函数，生产替换只需实现同名接口（README 中给出替换指引）。

## 3. 数据设计

- **演示用户**：`u1001` 张伟（运维工程师，token `demo-u1001-token`）、`u1002` 李娜（产品经理，token `demo-u1002-token`）。
- **产品目录**（10 个）：ECS g8i / c8a / e / gn7、RDS MySQL 高可用版、Redis 社区版、OSS 标准存储、CDN 流量包、SLB 应用型、PAI-EAS。
- **知识文档**：约 17 个切块（选型/规格/价格/优惠/退款/备案/架构/FinOps/Python 运维等）。
- **图谱事实**：约 18 条三元组（价格、规格、显存、兼容搭配、退款规则、备案条件、FinOps 经验）。
- **订单**：`u1001` 拥有 ORD-2026-1001~1004、ORD-2026-0908；`u1002` 拥有 ORD-2026-2001~2003。
- **账单**：2026-11 两用户账单，u1001 总支出 ¥4,346，识别 3 个优化点预计月省 ¥2,744；u1002 总支出 ¥582，结构健康。
- **定价/事实全部集中在 `app/data/catalog.py`**，回答与校验不硬编码价格（Agent 从证据/工具输出读取）。

## 4. 文件清单（计划 → 实际一致）

```
app/
  config.py            Settings（env 读取、阈值、目录）
  models.py            Pydantic 请求/响应模型
  auth.py              演示用户与 token → user
  data/catalog.py      产品/文档/图谱/订单/账单演示数据
  core/embedding.py    确定性嵌入 + 余弦
  core/cache.py        L1/L2 语义缓存
  core/retrieval.py    VectorIndex + GraphIndex + HybridRetriever(RRF)
  core/memory.py       短期滑动窗口 + 长期偏好记忆
  core/security.py     注入检测、脱敏、订单号提取
  core/tools.py        MCP 工具注册表 + JSON-RPC 处理
  core/tracing.py      TraceStore + AuditLog + token 估算
  core/llm.py          可选 LLM 适配
  agents/state.py      AgentState
  agents/nodes.py      各节点实现（含路由/Agent/合成）
  agents/graph.py      构建并编译 LangGraph
  service.py           ChatService（缓存前置、流式编排、记忆写回、trace）
  main.py              create_app / 路由 / 静态资源
frontend/
  index.html app.js styles.css vendor/vue.global.prod.js
tests/                 pytest 用例（缓存/检索/安全/工具/编排/API/延迟）
scripts/evaluate.py    黄金集评测（路由/缓存/防泄漏/依据/记忆）
docs/                  R-P-I-V-R-D 各阶段文档 + 需求基线 + 验收报告
data/                  运行期 traces.jsonl / audit.jsonl（自动创建）
```

## 5. 风险与应对

| 风险 | 影响 | 应对 |
|---|---|---|
| 飞书原文需登录，详细需求不可得 | 需求可能偏离原版 | 显式区分 `[原文]` 与 `[工程基线]`；完整覆盖公开 7 亮点；README 说明可替换项 |
| 本地无 Milvus/Neo4j/Redis | 不能展示真实中间件 | 同职责本地适配器 + 接口隔离 + 替换说明；文档如实标注 |
| 哈希嵌入语义相似度不稳定 | L2 缓存误命中/漏命中 | 阈值 0.82 可配置；仅同领域标准问句入缓存；通过同义改写测试标定后固定 |
| 多意图路由/递归 | 路由错或图递归超限 | 规则确定性路由；pending 队列逐个消费；recursion_limit=30 |
| Prompt 注入绕过 | 越权/泄露 | 多层防御：输入规则拦截 + 工具层身份绑定 + 参数拒绝 user_id + 订单归属校验 + 统一错误文案防枚举 |
| 跨用户订单错误信息泄露 | 信息泄露 | 不存在与无权统一返回同一文案，审计记录内部原因 |
| 缓存污染（把订单/个性化回答缓存） | 串数据 | 仅 route==["product"] 且无敏感/人称关键词且带来源才写缓存 |
| Windows 环境/解释器混用 | 启动失败 | 文档固定解释器路径；`requirements.txt`；启动脚本说明 |
| 测试访问真实 LLM/网络 | 不可复现 | 默认关闭 LLM；测试全部离线确定性 |

## 6. 验证方案

1. **单元/集成测试**：`pytest -q`，覆盖 AC-01 ~ AC-11、AC-13。
2. **黄金集评测**：`python scripts/evaluate.py`，输出 JSON 与 Markdown 报告到 `docs/03-verification-report.md`（路由准确率、缓存命中、首字延迟、防泄漏、来源覆盖、注入拦截、记忆召回）。
3. **接口冒烟**：启动 Uvicorn 后 curl `/api/health`、`/`、`/api/chat/stream`（含缓存命中/未命中）、`/mcp`。
4. **前端冒烟**：检查页面/静态资源 200 与关键 DOM 元素存在；不依赖外部 CDN。
5. **人工审查**：对 diff/关键文件做安全与边界条件审查（R 阶段）。

## 7. 回滚方案

- 本项目为新增目录，无历史代码；回滚 = 停止服务并删除新增文件或 `git checkout` 到上一提交（若已初始化仓库）。
- 运行期数据仅在 `data/`（trace/audit），删除不影响代码。
- 决策点（默认按本计划执行，不阻塞交付）：① 外部中间件用本地适配器；② 无 LLM Key 用确定性引擎；③ 演示数据自造且自包含；④ 验收阈值在原文未公开处采用工程基线。
