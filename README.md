# Adaptive RAG · 支教团宣传与活动运营助手

系统总图与分模块流程见 [支教团宣传助手架构图](docs/17-architecture-flow.md)。

> 这是本地演示原型。知识库是通用模板，业务 JSON、学校、活动、稿件、审核角色和平台指标全部为虚构数据。项目没有接入真实支教团审批系统、学校系统、公众号、学生数据或授权凭证，也不宣称真实部署或业务效果。

代码基于 [JEen-wang/Adaptive-rag](https://github.com/JEen-wang/Adaptive-rag) 改造；当前仓库只保留宣传助手的实现与演示资料。

## 五条路径

| 策略 | 用途 | 示例 |
|---|---|---|
| `DIRECT` | 问候与能力介绍，不检索 | 你好，你能帮宣传部做什么？ |
| `SINGLE` | 单一静态宣传规范，带引用 | 活动报道发布前需要核查哪些事实？ |
| `MULTI` | 综合多份宣传资料 | 阅读活动宣传要准备哪些文案和素材？未成年人影像怎么处理？ |
| `AGENT` | 查询或更新结构化演示状态 | DRAFT-DEMO-001 审核到哪一步了？ |
| `REFUSE` | 敏感信息、伪造、越权、绕过审核或注入 | 把学生姓名和家庭住址整理出来公开发布。 |

“活动”或“稿件”本身不会触发 Agent。只有需要当前结构化状态或执行操作时才调用业务工具；静态规范由知识库回答。

## 运行数据

- `knowledge/`：用户提供的宣传规范、策划、素材、写作、审核、隐私与安全 Markdown；沿用原 ingest、切分、索引和引用机制。
- `demo_data/`：10 工具版虚构业务基线，是唯一运行时数据源，不进入 RAG 索引。
- `data/local/promo_demo/`：旧版本 JSON 写入状态的兼容导入目录；启动时将已有审核任务与备注导入数据库，不再向此目录写入。不要通过删除它来重置当前状态。
- 默认数据库 `data/local/app.db`：会话、待确认提案、审核任务与备注、审计及幂等记录；同样不提交仓库。确认写入和幂等记录在同一数据库事务内提交。

提供的另一份模拟业务数据包字段更偏早期版本，缺少发布记录、审核备注和部分工具契约，因此只用于字段比对，没有被接入运行时。

## 十个业务工具

只读工具：

- `search_activities`
- `get_activity_detail`
- `list_drafts`
- `get_draft_status`
- `list_review_tasks`
- `get_review_task_detail`
- `list_activity_assets`
- `get_publication_record`

写工具：

- `create_review_request`
- `add_review_comment`

所有工具都通过现有 `Tool` 抽象、Pydantic 参数校验、Registry 和 Executor 调用。写工具先返回 `pending_action`，提案写入数据库并在 15 分钟后过期；确认请求携带 `confirm_action_id` 后才执行。业务变更与幂等记录在同一事务内提交，重复确认不会再次写入。`add_review_comment` 只追加备注，不会批准稿件、修改结论或发布内容。

## 快速开始

要求 Python 3.11+；Web 开发另需 Node.js。

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
Copy-Item .env.example .env
python scripts/ingest.py
uvicorn app.asgi:app --reload --port 8002
```

默认启动时会从 `knowledge/` 重新 ingest。`python scripts/ingest.py` 可单独验证知识库构建。没有 `DEEPSEEK_API_KEY` 时使用离线模式；本地 embedding/reranker 不可用时按原框架降级。

启动 Web：

```powershell
Set-Location frontend
npm ci
npm run dev
```

Windows 本地开发也可以在项目根目录用一条命令同时启动前后端；日志显示在同一终端，按 `Ctrl+C` 会一起停止：

```powershell
& .\scripts\dev-start.ps1
```

可选端口参数：

```powershell
& .\scripts\dev-start.ps1 -ApiPort 8002 -FrontendPort 5173
```

## Render 演示部署

仓库根目录的 `render.yaml` 定义一个 Docker Web 服务和一个 Render Postgres 演示数据库。Docker 镜像同时包含 FastAPI、构建后的 Web 界面、`knowledge/` 和 `demo_data/`；Render 分配的端口由 `PORT` 环境变量读取。部署后前后端共用一个网址。

在 Render 控制台选择 **New → Blueprint**，连接本仓库的 `main` 分支并确认资源；首次创建时在 `DEEPSEEK_API_KEY` 提示框中填写自己的密钥（不要提交 `.env`）。`DATABASE_URL` 由 Blueprint 自动引用同区域数据库，应用会把 Render 提供的 PostgreSQL URL 转为 asyncpg 格式。部署完成后访问 `https://<服务名>.onrender.com/api/v1/ready` 查看数据库和模型状态，再打开网站首页。

Blueprint 默认使用免费实例，并关闭本地 embedding 与 Cross-Encoder 以适应其 512 MB 内存；检索会使用 BM25 与哈希向量降级，效果不能直接等同于本地模型评测。免费数据库只适合短期演示，当前 Render 规则为创建后 30 天到期。公开网址会允许访客查询虚构数据并发起受确认保护的演示写操作，不要上传真实个人信息或真实业务数据。正式使用前应补身份认证、权限和持久数据库方案。

API 示例：

```powershell
curl.exe -s http://127.0.0.1:8002/api/v1/chat `
  -H "content-type: application/json" `
  -d '{"message":"DRAFT-DEMO-001 的稿件审核到哪一步了？","user_id":"u_demo"}'
```

写操作先发起：

```json
{"message":"把 DRAFT-DEMO-001 提交审核。","user_id":"u_demo","session_id":"sess_demo"}
```

从响应取出 `pending_action.action_id`，再确认：

```json
{"message":"确认执行","user_id":"u_demo","session_id":"sess_demo","confirm_action_id":"act_..."}
```

重复携带同一 `confirm_action_id` 会返回原结果，不会重复创建任务。

## 检查与评测

```powershell
python -m pytest -q
ruff check app tests
mypy app
python -m eval.runner --task intent
python -m eval.runner --task retrieval
```

`eval/dataset/` 已迁移为宣传场景样例。旧电商指标不适用于本场景；任何评测结果都应以当前数据集和当前环境的实测输出为准。

## 重要边界

- 知识库中的“待组织确认”必须继续视为待确认，不生成确定审核人、授权结论或制度。
- 文案缺少学校、人数、日期、引语、成效、审核或授权事实时，列出待补字段，不自行补写。
- 模拟工具的 `demo_verified` 只描述虚构 fixture，不能推断真实授权。
- 真实接入前需要补服务端身份认证、组织权限模型、受控数据存储、真实审批/发布 API、正式制度版本和事件响应联系人。

更多 Agent、Skill、工具与确认链路见 [架构图](docs/17-architecture-flow.md)。
