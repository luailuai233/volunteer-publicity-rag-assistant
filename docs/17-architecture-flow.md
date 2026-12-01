# 支教团宣传与活动运营助手：架构图

本页按当前代码绘制。系统是基于 [JEen-wang/Adaptive-rag](https://github.com/JEen-wang/Adaptive-rag) 改造的**本地演示原型**：`knowledge/` 是通用宣传指导，`demo_data/` 是虚构业务数据；它没有连接真实支教团审批系统、学校、公众号或学生数据。图中实线为实际调用，标有“可选”的节点仅在对应配置可用时启用。

## 1. 整体架构

```mermaid
flowchart LR
    U["用户"] --> WEB["React / Vite 工作台"]
    WEB --> API["FastAPI：/api/v1/chat/stream"]
    API --> SERVICE["ChatService：限流、会话、请求上下文"]
    SERVICE --> GRAPH["LangGraph 五路状态机"]
    GRAPH --> RAG["SINGLE / MULTI：知识检索"]
    GRAPH --> AGENT["AGENT：Planner → Executor"]
    GRAPH --> ANSWER["回答、来源、忠实度检查"]
    RAG --> KB["knowledge/ Markdown；BM25 + 向量索引"]
    AGENT --> REG["Tool Registry：8 个只读 + 2 个写工具"]
    REG --> DEMO["PromoDemoRepository：demo_data/ 基线 + 数据库新增记录"]
    SERVICE --> DB["SQLite 默认：会话、待确认提案、模拟写入和幂等记录"]
    DEMO --> DB
    GRAPH --> MODEL["DeepSeek 可选；未配置时离线降级"]
    SERVICE --> OBS["结构化日志、Prometheus 指标"]
    ANSWER --> API
```

**两条数据边界：**知识库回答“发布前应核查什么”；业务工具回答“某篇演示稿件现在是什么状态”。业务 JSON 不进入知识索引，模型不直接修改模拟数据。审核任务或备注与幂等记录在同一数据库事务中提交。

代码入口：[工作台](../frontend/src/hooks/useChat.ts)、[API](../app/api/routes/chat.py)、[服务](../app/services/chat_service.py)、[图](../app/agents/graph.py)、[容器](../app/services/container.py)。

## 2. 启动、配置与依赖

```mermaid
flowchart TD
    START["启动 app.asgi:app"] --> SETTINGS["读取 Settings / .env"]
    SETTINGS --> CONTAINER["build_container"]
    CONTAINER --> DB["初始化 SQLite 或 PostgreSQL；建立 SessionFactory"]
    DB --> IMPORT["导入旧版 JSON 新增记录；清理过期待确认提案"]
    CONTAINER --> CACHE["Redis 可用则使用 Redis；否则进程内缓存和限流"]
    CONTAINER --> INGEST["读取 knowledge/ 并构建检索索引"]
    CONTAINER --> MODEL["有 DEEPSEEK_API_KEY：DeepSeek；否则 OfflineLLMProvider"]
    INGEST --> VECTOR["Qdrant 配置且可用：Qdrant；否则内存向量库"]
    CONTAINER --> TOOLS["注册宣传工具；请求到达 Planner 时按需加载 Skill"]
    IMPORT --> READY["ChatService 编译一次 LangGraph；服务就绪"]
    CACHE --> READY
    VECTOR --> READY
    MODEL --> READY
    TOOLS --> READY
```

本地向量模型和 Cross-Encoder 是另外两项可选依赖；能否真正加载，应看 `/api/v1/capabilities`，不能只看 `.env` 中是否写了 `true`。当前本地 MCP 目录为空；没有配置远程 MCP 时，不会连接外部业务系统。配置与组合见 [settings.py](../app/config/settings.py)、[container.py](../app/services/container.py)。

## 3. 单次请求与五路路由

```mermaid
flowchart TD
    REQUEST["ChatRequest：问题、用户、会话、可选确认 ID"] --> GUARD["输入护栏：注入、敏感信息和伪造请求"]
    GUARD -->|拦截| REFUSE["REFUSE：拒绝回答"]
    GUARD -->|通过| INTENT["意图识别：LLM / 规则；高置信覆盖层"]
    INTENT --> ROUTER["AdaptiveRouter：LLM + 确定性规则兜底"]
    ROUTER -->|DIRECT| DIRECT["问候、简单能力介绍；固定回答"]
    ROUTER -->|SINGLE| SINGLE["单一知识问题；检索与精排"]
    ROUTER -->|MULTI| MULTI["跨资料问题；改写、多路检索和证据判断"]
    ROUTER -->|AGENT| AGENT["结构化状态或明确操作；Planner / Executor"]
    ROUTER -->|REFUSE| REFUSE
    DIRECT --> OUT["生成 / 组装回答"]
    SINGLE --> OUT
    MULTI --> OUT
    AGENT --> OUT
    REFUSE --> MEMORY["会话记忆处理"]
    OUT --> FAITH["按路径进行忠实度检查"]
    FAITH --> MEMORY
    MEMORY --> RESPONSE["ChatResponse：strategy、answer、citations、pending_action"]
```

`SINGLE` 和 `MULTI` 进入同一个检索节点，但节点内部选择不同检索流程。`DIRECT` 当前使用确定性固定回答。确认请求带有 `confirm_action_id` 时，路由强制进入 `AGENT`，并由已保存的操作提案生成计划。静态指导不应因为出现“活动”或“稿件”两个词就进入 `AGENT`。对应 [graph.py](../app/agents/graph.py)、[intent.py](../app/agents/nodes/intent.py)、[adaptive.py](../app/retrieval/adaptive.py)。

## 4. 知识库构建与 SINGLE / MULTI 检索

```mermaid
flowchart LR
    MD["knowledge/ 宣传 Markdown"] --> PARSE["解析、清洗、切片；稳定文档/切片 ID"]
    PARSE --> BM25["BM25 词面索引"]
    PARSE --> EMBED["本地或远程 Embedding；不可用时 hash 降级"]
    EMBED --> VSTORE["内存向量库 / 可选 Qdrant"]
    Q["用户知识问题"] --> STRATEGY{"检索路径"}
    STRATEGY -->|SINGLE| REWRITE["查询改写；原问和建议问法"]
    STRATEGY -->|MULTI| LOOP["Self-RAG：分问题、多次检索、证据判断；最多配置跳数"]
    REWRITE --> HYBRID["HybridRetriever"]
    LOOP --> HYBRID
    BM25 --> HYBRID
    VSTORE --> HYBRID
    HYBRID --> FUSE["RRF 融合；hash 后端跳过稠密侧"]
    FUSE --> RERANK["Cross-Encoder 精排；不可用时词法回退"]
    RERANK --> EVIDENCE["证据切片与 Citation"]
```

知识索引在服务启动时按当前文档重新构建；独立评测进程使用内存索引。`demo_data/*.json` 不作为文档入库。见 [ingest.py](../app/retrieval/ingest.py)、[retrieval.py](../app/agents/nodes/retrieval.py)、[hybrid.py](../app/retrieval/hybrid.py)、[self_rag.py](../app/retrieval/self_rag.py)。

## 5. Agent、Skill、工具与人工确认

```mermaid
flowchart TD
    AGENT["AGENT 请求"] --> SKILL["匹配 4 个 Skill：活动 / 稿件 / 审核 / 素材"]
    SKILL --> PLANNER["Planner：仅看允许的工具；LLM 给计划，失败用安全兜底"]
    PLANNER --> FILTER["过滤未明确要求的写操作；参数整理"]
    FILTER --> RISK{"计划中有写工具？"}
    RISK -->|否| EXEC["Executor：Registry、Pydantic 参数校验、权限"]
    RISK -->|是且未确认| PENDING["返回 pending_action；数据库保存 15 分钟"]
    PENDING --> PENDING_DB["数据库：绑定用户和会话；15 分钟过期"]
    PENDING_DB --> USER["用户检查操作内容并确认"]
    USER --> CONFIRM["同一 user_id、session_id、confirm_action_id"]
    CONFIRM --> CHECK["核对待确认提案和写权限"]
    CHECK --> IDEM["数据库幂等键 + 参数指纹"]
    IDEM -->|已执行| OLD["返回原结果，不重复写入"]
    IDEM -->|首次执行| EXEC
    EXEC --> READ["8 个只读工具"]
    EXEC --> WRITE["2 个写工具：创建审核任务 / 追加备注"]
    READ --> REPO["PromoDemoRepository"]
    WRITE --> REPO
    REPO --> BASE["demo_data/ 虚构基线 JSON"]
    REPO --> STATE["数据库：新审核任务和备注"]
    WRITE --> TX["业务行与幂等行同一事务提交；失败则一起回滚"]
    REPO --> RESULT["ToolResult：明确标注演示数据或未找到"]
```

只读工具为 `search_activities`、`get_activity_detail`、`list_drafts`、`get_draft_status`、`list_review_tasks`、`get_review_task_detail`、`list_activity_assets`、`get_publication_record`。写工具为 `create_review_request` 和 `add_review_comment`。Skill 只约束 Planner 可见工具并提供流程提示，不能独自执行写入。用户明确给出的唯一业务编号由 Planner 的确定性代码填入工具参数，工具仍负责格式校验和“未找到”处理；`add_review_comment` 不能批准稿件或发布内容。见 [loader.py](../app/skills/loader.py)、[planner.py](../app/agents/nodes/planner.py)、[executor.py](../app/agents/nodes/executor.py)、[factory.py](../app/tools/factory.py)、[promo_demo_repository.py](../app/repositories/promo_demo_repository.py)。

## 6. 回答、引用、忠实度与会话

```mermaid
flowchart TD
    INPUT["检索切片或 ToolResult"] --> GENERATE{"回答来源"}
    GENERATE -->|DIRECT| FIXED["确定性问候回答"]
    GENERATE -->|待确认| ACTION["操作摘要；不执行写入"]
    GENERATE -->|SINGLE / MULTI / 只读 AGENT| LLM["DeepSeek 组织回答；不可用时抽取式降级"]
    FIXED --> JUDGE{"是否需要忠实度检查？"}
    ACTION --> JUDGE
    LLM --> JUDGE
    JUDGE -->|需要且裁判可用| CHECK["对照证据与工具输出"]
    CHECK -->|不支持| CORRECT["重写一次；必要时抽取式回退"]
    JUDGE -->|跳过或裁判不可用| FINAL["保留回答并记录状态"]
    CHECK -->|支持| FINAL
    CORRECT --> FINAL
    FINAL --> MEMORY["Token 预算与会话压缩"]
    MEMORY --> CLEAN["清除正文中的原始切片编号；来源放 citations"]
    CLEAN --> API["返回答案、来源、路径、待确认操作、耗时"]
```

业务状态以确定性工具返回值为依据；模型负责组织表述。忠实度裁判不可用时，代码会记录失败并保留已生成回答，**不能因此声称该回答已通过事实核查**。见 [generate.py](../app/agents/nodes/generate.py)、[faithfulness.py](../app/agents/nodes/faithfulness.py)、[chat_service.py](../app/services/chat_service.py)。

## 7. 观测与评测

```mermaid
flowchart LR
    RUN["FastAPI / LangGraph 运行"] --> LOG["trace_id、结构化日志"]
    RUN --> METRIC["Prometheus：请求、路由、工具、耗时、token"]
    DATA["eval/dataset：意图 60、检索 32、E2E 26"] --> RUNNER["eval.runner：独立评测进程"]
    RUNNER --> INTENT["意图：规则 / 模型 / 覆盖层"]
    RUNNER --> RET["检索：P@1、R@3、MRR"]
    RUNNER --> GEN["生成：关键词、裁判忠实度及不可用次数"]
    RUNNER --> E2E["E2E：路径、拒答、引用、待确认、延迟"]
    INTENT --> REPORT["eval/reports/ 时间戳 JSON"]
    RET --> REPORT
    GEN --> REPORT
    E2E --> REPORT
```

评测不会自动确认写操作；完整的“提出 → 确认 → 写入 → 重复确认”由集成测试覆盖，也可按 [评测指南](../eval/README.md)手工验证。报告位于本地 `eval/reports/`，默认不提交 Git；以下数值是 2026-12-01 在演示数据集与当前模型配置下实跑得到的快照，不能外推为真实业务效果。

## 当前验证边界与待修项

- **路由：**60 题模型加覆盖层意图准确率为 57/60（95.0%），还有 3 个错例；26 题模型端到端路径为 26/26，拒答标记判定为 26/26。意图标签与最终路径不是同一个指标。
- **检索：**32 题使用本地 BGE 稠密模型和 Cross-Encoder；混合检索加精排的 Precision@1 为 26/32（81.25%），平均 Recall@3 为 92.71%。仍有 6 题首位文档未命中。
- **端到端：**26 题中有引用要求的 6 题均返回引用；要求指定文档的 2 题仅 1 题覆盖全部金标来源。关键词命中为 13/14。首次模型评测的工具路径代理指标为 9/10，其中审核详情因模型漏填 `review_id` 失败；修复 Planner 后，已用真实模型单独重试该题并成功读到演示审核状态。
- **生成裁判：**本次 32 题重跑遇到模型输出坏 JSON，首次运行中断；评测器已改为重试并逐题记录失败，但再次运行时模型接口反复重试、长时间没有完成，已主动停止。**没有可报告的新一轮生成忠实度指标。**此前同日的完整报告属于修改前快照，不能用于证明当前代码已达到某个忠实度或“零幻觉”水平。
- **业务写入：**待确认提案、确认后的模拟业务变更及幂等记录保存在数据库；业务变更与幂等记录共用请求事务。旧版 JSON 写入状态在启动时导入。当前仍是本地演示，不具备真实审批系统所需的多实例并发、授权和运维保障。
- **评测口径：**E2E 的 `tool_path_hit` 主要检查演示标识，不逐一核对实际工具调用；报告不保存完整回答正文。需要人工复核错例和来源。现有数据集仍是人工设计的小样本，不能外推真实业务效果。

原仓库其他教学文档仍有电商专属示例和历史指标；**本页以当前代码和支教场景为准**，旧电商分数不可用于当前项目。
