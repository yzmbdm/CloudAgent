# R(Read) — 阅读链接、建立上下文

## 1. 输入

- 飞书 Wiki 链接：`https://dqej47nflyz.feishu.cn/wiki/Y3HvwOEXRiV1jQklORicXxmJnLb`
- 目标章节：**项目2 CloudAgent 智能客服助手 —— 多 Agent 协同服务平台**
- 工作区：`C:/Users/Lenovo/Desktop/项目2`（开始时为空目录）

## 2. 链接可访问性记录

| 尝试 | 结果 |
|---|---|
| WebFetch 原始链接 | 302 跳转到 `accounts.feishu.cn/accounts/page/login?...`，需登录 |
| WebFetch 登录跳转地址 | 只返回《AI应用开发项目实战知识库-详解版》的首页开头部分（标题、痛点、三套核心项目列表） |
| curl 直接抓取 | 返回登录页 HTML（HTTP 200，最终 URL 为 accounts.feishu.cn 登录页），无正文 |
| WebSearch 公开镜像检索 | 检索到同一文档的公开转载（GitHub `suevip1/AgentDoc` 中的《AI应用开发项目实战知识库-详解版》Markdown），拿到 CloudAgent 章节公开可见的完整介绍、痛点与 7 条核心亮点 |

**结论**：飞书原文档需要登录，公开部分只包含项目定位、痛点、核心亮点与演示截图说明；付费/登录后的项目源码、详细需求书、原版验收表并未公开。因此：

- 下文第 3 节是**公开可见原文信息的提取**；
- 文档未公开的「需求说明、关键约束、输入输出、验收标准」逐条内容，在 `docs/01-requirements.md` 中按公开亮点、工程常识与可验证原则**显式补全为工程基线**，并标注来源为「工程基线」，不冒充原文。

## 3. 从链接/公开镜像提取的内容

### 3.1 项目定位

> CloudAgent 智能客服助手 —— 多 Agent 协同服务平台。CloudAgent 就是围绕企业级客服场景设计的一套多 Agent 协同服务平台。它不是简单问答，而是从真实客服业务出发，考虑了问题路由、缓存、检索、图谱、工具调用、权限控制、记忆和流式展示等一整套能力。

### 3.2 业务痛点（原文所列）

1. 简单问题也要走完整推理链路，响应慢、成本高；
2. 不同业务问题混在一起，处理链路混乱；
3. 用户问题涉及订单、产品、规则等多个维度时，单一 Agent 很难稳定处理；
4. 缺少检索、缓存、工具调用、安全权限等企业场景必须考虑的能力。

### 3.3 核心亮点（原文 7 条）

| # | 原文亮点 | 提取出的能力要求 |
|---|---|---|
| 1 | 基于 LangGraph + AgentState 构建状态机路由多 Agent 协同编排，覆盖 Orchestrator、Product、Billing、Recommend、FinOps 多个 Agent | LangGraph StateGraph；状态对象 AgentState；Orchestrator 路由；至少 5 个业务 Agent |
| 2 | 在 FastAPI 网关层前置 Milvus 向量查询，构建 L1/L2 双层语义缓存，拦截高频标准问题，首字响应缩至 80ms，节省 token | FastAPI 前置缓存；L1 精确/L2 语义；首字响应目标 80ms；缓存命中节省 token |
| 3 | 构建 Milvus（长文本）+ Neo4j（图谱）的混合检索（Hybrid RAG），并行召回模糊概念与精确规格数据，减少复杂云架构选型场景下的参数“幻觉” | 向量 + 图谱双路并行召回；融合排序；答案有依据、抑制参数幻觉 |
| 4 | 采用 FastMCP 协议重构底层服务调用，将查库、调外网 API 等异构能力标准化为独立 Server，封装为 MCP 工具进行调用 | 工具层标准化、可注册、可发现、可调用（MCP 协议语义） |
| 5 | 设计具拦截器，在 LangGraph 节点流转底层绑定当前登录用户 ID，防止 Prompt 注入导致的越权查库攻击 | 鉴权绑定 user_id；防 Prompt 注入；防越权查库/查订单 |
| 6 | 实现 Redis 滑动窗口（短期）+ Milvus 向量化提取（长期）的分层记忆体系，会话前自动融合记忆注入 Orchestrator 路由，支持长周期复杂对话中的跨会话认知与个性化应答 | 短期滑动窗口；长期偏好向量记忆；会话前融合注入路由与推荐 |
| 7 | 后端使用 FastAPI + SSE 输出流式图状态，前端基于 Vue3 实时渲染多 Agent 协同的中间阶段与思考过程，全面提升复杂决策链的可观测性与调试效率 | SSE 节点级事件流；Vue3 前端实时展示 Agent 阶段；可观测/可调试 |

### 3.4 演示功能清单（截图标题）

首页；产品推荐 Agent；产品推广 Agent；双检索（图谱 + 向量）产品咨询 Agent；链接 MCP 数据查询订单 Agent；数据分析 Agent（Agent 协同操作）；Redis 短期记忆；偏好长期记忆（跨会话）。

## 4. 工作区与环境阅读结果

- 工作区初始为空（仅存在 `.workbuddy` 内建目录），无历史代码可复用。
- 可用运行时：
  - Python 3.13（`D:/dev/python/python3.13.0/python.exe`）：FastAPI 0.168.5、Uvicorn 0.58.0、Starlette 1.11.2、Pydantic 2.13.5、LangGraph 1.3.6、httpx 0.28.1、numpy 2.5.5、pytest 9.2.0；
  - Node.js 22.23.4 + npm 10.9.9；Vue 3.5.13 已下载为本地 `frontend/vendor/vue.global.prod.js`。
- 环境缺口与应对：
  - PyPI 默认源经代理不可达，已改用阿里云镜像安装 FastAPI/LangGraph；
  - 本机未运行 Redis / Milvus / Neo4j / FastMCP 服务，也未安装对应 Python 客户端；
  - 因此本项目采用「协议/接口同构 + 本地可运行适配器」：向量索引、图谱索引、滑动窗口记忆、语义缓存、MCP JSON-RPC 服务均在进程内实现，启动零外部依赖；接口按 Milvus / Neo4j / Redis / FastMCP 的职责划分，后续可无缝替换为真实中间件（在计划与 README 中注明）。

## 5. 阅读阶段结论（进入 P 阶段的门禁）

- 已明确项目是什么、解决什么问题、必须体现哪 7 项能力；
- 已明确公开资料没有给出逐条需求与验收量化值，将在需求基线中显式区分「公开原文」与「工程基线」，避免伪造原文；
- 已明确环境约束：离线可运行、零外部服务、演示数据自包含、LLM 可选（无 Key 时走确定性本地引擎）。
