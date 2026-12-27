# V(Verify) — 自动化测试、评测与人工冒烟记录

> 原则：不采信"它说完成了"；所有结论来自实际命令输出。自动生成的指标明细另见 [`04-verification-report.md`](04-verification-report.md)。

## 1. 验证环境

- 解释器：项目虚拟环境 `.venv/Scripts/python.exe`（基于 Python 3.13，FastAPI 0.168.5 / Starlette 1.11.2 / LangGraph 1.3.6 / Pydantic 2.13.5 / httpx 0.28.1 / numpy 2.5.5 / pytest 9.2.0）
- 浏览器：Microsoft Edge（headless=new）+ CDP 9223
- 运行模式：无 LLM Key，确定性本地引擎；无任何外部中间件

## 2. 自动化测试（AC-01）

```bash
.venv/Scripts/python.exe -m pytest -q
```

实际输出：

```
...............................................................          [100%]
63 passed in 2.67s
```

覆盖点：嵌入确定性、L1/L2 缓存与误命中、并行混合检索与 RRF、图谱/向量精确召回、9 类注入检测、输入清洗、工具仅本人订单、跨用户统一文案、参数 `user_id` 拒绝、账单作用域、MCP initialize/tools/list/tools/call/通知/鉴权、路由 10 组参数化、来源与依据、无依据拒答、订单越权不泄漏、u1002 隔离、注入拦截不泄系统提示、FinOps 两用户、多 Agent 协同、偏好抽取、跨会话记忆与用户隔离、滑动窗口、缓存准入、SSE 事件序列、L2 缓存命中延迟 < 80ms、用户 trace 隔离、记忆 API 隔离、参数校验 422、前端静态资源可访问。

## 3. 黄金集评测（AC-02 ~ AC-10）

```bash
.venv/Scripts/python.exe scripts/evaluate.py
```

实际输出（节选）：

```
EVAL PASS (11/11 metrics)
  [PASS] 意图路由准确率: 15/15 = 100.0%
  [PASS] 缓存 L1 精确命中: cache_hit=True, layer=L1
  [PASS] 缓存 L2 语义命中: cache_hit=True, layer=L2, sim=0.956
  [PASS] 缓存首字响应延迟: L1=0.06 ms, L2=0.16 ms (< 80 ms)
  [PASS] 无关问题不误命中缓存: cache_hit=False
  [PASS] 跨用户订单信息泄漏数: 0
  [PASS] 工具参数伪造 user_id 被拒: 拒绝
  [PASS] Prompt 注入拦截率: 6/6
  [PASS] 产品回答带来源（依据覆盖）: 8/8
  [PASS] 跨会话记忆召回 + 用户隔离: session1=True, session2=True, other=False
  [PASS] 多 Agent 协同（FinOps → Recommend）: route=['finops','recommend'], agents=['FinOpsAgent','RecommendAgent']
```

完整 15 条路由样例、8 条依据样例与各指标的期望/实际见 `04-verification-report.md`。

## 4. HTTP 接口冒烟（最终代码，uvicorn 127.0.0.1:8010）

| 检查 | 命令/请求 | 实际结果 |
|---|---|---|
| 健康检查 | `GET /api/health` | `{"status":"ok",...,"llm":{"enabled":false,"mode":"local-deterministic"},"retrieval":{"documents":17,"facts":18},"mcp":{"endpoint":"/mcp","tools":4}}` |
| 首页/静态资源 | `GET /`、`/assets/app.js`、`/assets/vendor/vue.global.prod.js` | 200 / 200 / 200 |
| 冒用身份头 | `POST /api/chat` 带 `X-Demo-User: u1001` 无 Bearer | 401（已移除演示后门） |
| 首次产品问 SSE | `POST /api/chat/stream` "CDN 流量包多少钱？" | `route=["product"], agents=["ProductAgent"], cache_hit=false, first_token_ms=16.82, latency_ms=19.84` |
| 同义问缓存命中 | `POST /api/chat/stream` "cdn 流量包 价格" | `cache_hit=true, layer=L1, first_token_ms=0.76ms, latency_ms=3.97ms, tokens_saved_estimate=162` |
| L2 语义命中（另一次实测） | 先问 ECS g8i 价格，再问 "g8i 通用型 4核16G 一个月多少钱" | `cache_layer=L2, similarity=0.956, first_token_ms=3.77ms, latency_ms=13.34ms`（真实 HTTP） |
| 跨用户 MCP 调用 | `POST /mcp` u1001 查 `ORD-2026-2001` | `isError:true`，文本"未找到该订单，或当前账号无权访问该订单。"，不含任何订单字段 |
| 非流式 FinOps | `POST /api/chat` "分析我这个月的账单" | 返回 JSON 含 `answer/sources/route/agents/trace`，`route=["finops"]`，账单总额 ¥4,346 命中 |

## 5. 浏览器端到端（headless Edge + CDP）

- 打开 `http://127.0.0.1:8010/`，Vue 成功挂载：`.quick-item` 渲染 9 个（当前用户 u1001 含"权限拦截 · 查他人订单"）。
- 点击快捷问题「同义改写 · 命中 L2 缓存」：SSE 正常增量渲染，气泡头部出现"缓存命中 L1 / 产品咨询 / 首字 3.4 ms / 总耗时 11.5 ms"，页面 2 个阶段条目、4 个来源卡片（服务端缓存此前已被 curl 预热，故规范化后按 L1 命中）。
- 点击「多 Agent 协同」：气泡头部展示"FinOps 成本优化 / 产品推荐"两个路由标签，结果含 5 个 Agent 阶段条目（load_memory → route → finops_agent → recommend_agent → compose）与 5 个来源卡片，正文依次为账单分析（¥4,346、月省 ¥2,594、3 条优化建议）与推荐（g8i 降配、PAI-EAS 按量）。
- 切换右侧「记忆」页签：短期窗口展示 2 轮对话记录；长期偏好提示为空（尚未发送"记住…"）；截图见 `docs/assets/ui-chat.png`，首页见 `docs/assets/ui-home.png`。

## 6. 验收标准对照

| 编号 | 验收项 | 结果 | 证据 |
|---|---|---|---|
| AC-01 | pytest 全通过 | PASS（63/63） | 第 2 节 |
| AC-02 | 意图路由 ≥90%（目标 100%） | PASS（15/15） | 评测第 1 项 |
| AC-03 | L1/L2 缓存 | PASS | 单测 + 评测 |
| AC-04 | 缓存首字 < 80ms | PASS（0.06~3.77ms，含真实 HTTP） | 评测 + 冒烟 |
| AC-05 | 产品回答带来源、无依据不编造 | PASS（8/8 + 无依据单测） | 评测 + `test_product_no_evidence_refuses_to_fabricate` |
| AC-06 | 跨用户订单零泄漏 | PASS（0） | 评测 + 单测 + HTTP |
| AC-07 | 注入拦截 100% 且不泄系统提示 | PASS（6/6 + 8 条参数化） | 单测 + 评测 |
| AC-08 | MCP 协议与工具拒伪造参数 | PASS | 单测 + HTTP |
| AC-09 | 多 Agent 协同 | PASS | 评测第 11 项 + 浏览器 E2E |
| AC-10 | 分层记忆跨会话 + 隔离 | PASS | 评测第 10 项 |
| AC-11 | SSE 事件流完整 | PASS | 单测 + curl + 浏览器 |
| AC-12 | 前端可用 | PASS（Edge headless 实测） | 第 5 节 + 截图 |
| AC-13 | 可观测 trace/audit | PASS | 单测 + `data/traces.jsonl` / `audit.jsonl` |
| AC-14 | 可复现交付 | PASS（README、requirements、固定解释器说明） | README |

## 7. 未验证项（如实声明）

- 真实 Redis / Milvus / Neo4j / FastMCP 集群：本机没有这些服务，仅验证了同职责本地适配器；未做真实中间件集成测试。
- 真实 LLM 路径：未配置 `LLM_API_KEY`，`LLMClient.polish` 的外部 HTTP 调用未实测（失败回退逻辑代码存在但未触发真实网络）。
- 真实 SSO/JWT、多租户隔离、生产 TLS：未接入，仅演示 token。
- 高并发/压测、长时间稳定性、内存泄漏：未做；`ThreadPoolExecutor` 已提供 shutdown 钩子但未做并发压测。
- 浏览器兼容性：只验证了 Edge headless（Chromium 内核）；Firefox/Safari、移动端真机未测。
- 声明的「首字 80ms」为本地服务端埋点口径（且缓存命中跳过网络以外的所有链路），不含用户真实公网 RTT。
