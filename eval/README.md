# 支教团宣传助手评测操作指南

当前知识库和业务数据都是演示资料。2026-12-01 已运行意图、检索和端到端评测；生成评测重跑未完成，不能报告新的生成质量成绩。实测摘要与限制见 [架构页的验证边界](../docs/17-architecture-flow.md#当前验证边界与待修项)。旧电商成绩不适用于本场景。

## 一、评什么

| 任务 | 数据集 | 样本数 | 重点 |
| --- | --- | ---: | --- |
| 意图 | `publicity_intent.jsonl` | 60 | 问候、知识、业务查询、写请求、拒答 |
| 检索 | `publicity_rag_eval.jsonl` | 32 | 单文档和跨文档召回 |
| 生成 | 复用检索集 | 32 | 要点覆盖、忠实度、自纠错 |
| 端到端 | `publicity_e2e_eval.jsonl` | 26 | 五路、引用、工具、待确认与延迟 |

检索金标是文档名，评测脚本将切片归并为文档。多文档题的 Recall@3 分母是所有相关文档的数量。关键词命中只是粗略代理指标，不等于完整正确性。

## 二、环境准备（PowerShell）

在项目根目录操作，不要打印或分享 API Key。每项任务会写 `eval/reports/<任务>_<UTC时间>.json`，并覆盖 `latest.json`，所以保留时间戳文件。

先打开 `eval/dataset/` 中的三个 JSONL，了解每行的 `query` 和金标。检索集的 `relevant_doc_ids` 对应 `knowledge/` 的 Markdown 文件名；端到端集的 `expected_strategy`、`expect_keywords`、`expect_source_doc_ids`、`expect_pending_action` 是不同检查项。这里都是人工设计的演示题，尚不是组织真实流量样本。

```powershell
cd D:\agent\Adaptive-rag
& .\.venv\Scripts\python.exe --version
& .\.venv\Scripts\python.exe -m pip show sentence-transformers
```

先查询正在运行的后端能力，记录模型和检索后端：

```powershell
Invoke-RestMethod http://127.0.0.1:8002/api/v1/capabilities |
  ConvertTo-Json -Depth 5
```

评测脚本单独启动进程并在内存里建索引；它会读取当前 `.env`。要做纯 BM25/词面重排对照，可以仅在当前终端临时设置：

```powershell
$env:LOCAL_EMBEDDING_ENABLED = "false"
$env:CROSS_ENCODER_ENABLED = "false"
```

要评本地 BGE 和 Cross-Encoder，请安装 `.[rerank]`、等权重下载完成，然后新开终端，不设上述临时变量。无需配置 Qdrant。

此前 `retrieval_20261129T081718Z.json` 是扩充前的 10 题 hash 基线。现在要取得 32 题的语义检索报告，在**新的 PowerShell 窗口**运行以下命令。`--require-dense` 会在本地/远程语义向量不可用、只能使用 hash 时停止，不会生成容易误读的成绩：

```powershell
cd D:\agent\Adaptive-rag
& .\.venv\Scripts\python.exe -m pip show sentence-transformers
& .\.venv\Scripts\python.exe -m eval.runner --task retrieval --require-dense
```

完成后核对新报告的 `retrieval.n` 为 `32`、`retrieval.dataset` 为 `eval/dataset/publicity_rag_eval.jsonl`、`dense_backend` 为实际模型名称而非 `hash-vector`。`cross_encoder_available=false` 表示精排模型仍未加载，不能报告其增益。此命令只评检索，不调用 DeepSeek 对话模型；首次加载权重可能等待较久。

## 三、先做不调用大模型的评测

```powershell
& .\.venv\Scripts\python.exe -m eval.runner --task intent
& .\.venv\Scripts\python.exe -m eval.runner --task retrieval
& .\.venv\Scripts\python.exe -m eval.runner --task e2e
```

逐条执行，每条结束后查看对应时间戳报告：

```powershell
Get-ChildItem .\eval\reports\*.json | Sort-Object LastWriteTime -Descending | Select-Object -First 8 Name,LastWriteTime
$report = Get-Content .\eval\reports\latest.json -Raw -Encoding UTF8 | ConvertFrom-Json
$report | ConvertTo-Json -Depth 10
```

`latest.json` 只保存最近一项任务。要看前一项结果，请把上面路径换成相应的时间戳文件。

1. 意图：看 `intent_rules.n`、`accuracy`、`per_label`。覆盖层的 `uncovered` 是主动不处理的题数，不能把覆盖层单独 accuracy 当最终准确率。
2. 检索：先看 `dense_backend` 和 `cross_encoder_available`，再比较各系统的 P@1、R@3、Hit@3、MRR。hash 向量不代表语义召回；只有 `cross_encoder_available=true` 才能报告 Cross-Encoder 增益。
3. 端到端：不加 `--llm` 强制离线模式。看汇总的路由、拒答、引用、来源、待确认和延迟，再看 `cases` 找具体错例。此任务只提出待确认操作，不发送确认；待确认提案会保存在测试数据库中，不写入业务状态。

## 四、再评真实大模型

确认 `.env` 的密钥、网络和额度后，按以下顺序单独执行：

```powershell
& .\.venv\Scripts\python.exe -m eval.runner --task intent --llm
& .\.venv\Scripts\python.exe -m eval.runner --task e2e --llm
& .\.venv\Scripts\python.exe -m eval.runner --task generation --llm
```

当前意图对照是同一个现行 Prompt 的“无覆盖层”和“加覆盖层”，不是原电商文档的历史 v1/v2/v3。生成评测每题至少两次生成和两次裁判，32 条可能产生上百次付费请求，请预留时间和额度。三组结果分别是无检索、RAG、RAG 加自纠错。裁判与生成使用同一模型，忠实度可能偏乐观；`checker_unavailable` 是裁判失败，不能算作证实的幻觉。裁判遇到不可解析 JSON 时现在会缩短证据窗口并重试一次；这会增加该类题的模型调用，实际成功率须由你重测后判断。

如果中途遇到 429、网络错误、空 JSON 或模型加载失败，记录异常，不把不完整报告当作最终成绩。生成评测现在对坏 JSON 重试一次；仍失败时在报告的 `generation_failures` 中列出题号，`completed` 是参与分数计算的题数，关键词命中率以此为分母。若进程未完成、没有生成报告，不推断结果。不要直接运行 `--task all --llm` 作为第一次尝试。

## 五、人工确认与幂等：手工单独验证

自动 E2E 不确认写操作。手工验证会写入当前 API 配置的数据库；建议先停止 API，在项目根目录的第一个 PowerShell 终端设置独立数据库并重启 API：

```powershell
$env:DATABASE_URL = 'sqlite+aiosqlite:///./data/local/publicity_manual_eval.db'
$env:PROMO_DEMO_STATE_DIR = 'data/local/publicity_manual_eval_legacy_empty'
& .\.venv\Scripts\python.exe -m uvicorn app.asgi:app --port 8002
```

在项目根目录的第二个 PowerShell 终端执行请求。不要把包含现有业务状态的数据库直接用于可丢弃的评测：

```powershell
$uri = 'http://127.0.0.1:8002/api/v1/chat'
$request = @{ message='给 REVIEW-DEMO-001 追加备注：评测专用备注'; user_id='eval_user'; session_id='eval_session' } | ConvertTo-Json
$proposal = Invoke-RestMethod $uri -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($request))
$proposal | ConvertTo-Json -Depth 10
$actionId = $proposal.pending_action.action_id
```

确认前检查 `$actionId` 不为空，并单独查询任务详情，记下备注数。然后发送确认两次：

```powershell
$confirm = @{ message='确认执行'; user_id='eval_user'; session_id='eval_session'; confirm_action_id=$actionId } | ConvertTo-Json
$first = Invoke-RestMethod $uri -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($confirm))
$repeat = Invoke-RestMethod $uri -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($confirm))
$first | ConvertTo-Json -Depth 10
$repeat | ConvertTo-Json -Depth 10
$detail = @{ message='查看 REVIEW-DEMO-001 的审核详情'; user_id='eval_user'; session_id='eval_session' } | ConvertTo-Json
Invoke-RestMethod $uri -Method Post -ContentType 'application/json; charset=utf-8' -Body ([Text.Encoding]::UTF8.GetBytes($detail)) | ConvertTo-Json -Depth 10
```

1. 问“给 REVIEW-DEMO-001 追加备注：评测专用备注”。记下 `pending_action.action_id`；确认前备注数应不变。
2. 用相同 `user_id`、`session_id` 及 `confirm_action_id` 确认；备注数应加一。
3. 重复同一确认；备注数不得再次增加。
4. 查询 `REVIEW-DEMO-001`，确认备注可查，审核结论和发布状态未改变。

这一步会修改独立测试数据库中的模拟状态。确认后可以停止 API 并保留该数据库供检查；无需覆盖 JSON。`PROMO_DEMO_STATE_DIR` 仅用于导入旧版状态，使用独立测试库时也应避免指向含旧写入状态的目录。人工还应检查答案是否编造事实、把“待组织确认”说成组织正式制度、或在正文插入来源编号。

## 六、记录结果

每轮记录：数据集文件及条数、代码版本或文件哈希、模型名、embedding 与 reranker 实际后端、`--llm` 与否、执行时间、失败数、报告路径和错例。改 Prompt、知识库或工具后用同一口径重测。不要在看过答案后随意改金标追求高分。

旧电商指标与本场景不可比较。当前实测只覆盖演示数据集，具体报告由评测命令写入本地 `eval/reports/`，默认不提交 Git。
