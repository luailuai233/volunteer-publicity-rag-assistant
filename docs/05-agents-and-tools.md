# Agent、Skill 与业务工具

## LangGraph 五路流程

`app/agents/graph.py` 保留原有图结构：护栏 → 意图 → 复杂度路由，然后进入 `DIRECT`、`SINGLE`、`MULTI`、`AGENT` 或 `REFUSE`。静态知识检索和结构化业务工具严格分开。

- `DIRECT`：问候、能力介绍。
- `SINGLE`：单份宣传规范检索。
- `MULTI`：查询改写、混合检索、多跳补检与忠实度检查。
- `AGENT`：Planner 选择受 Skill 限制的真实注册工具，Executor 确定性执行。
- `REFUSE`：敏感信息披露、伪造事实/引语/授权、绕过审核、提示注入。

## Skill

`app/skills/definitions/` 只加载四个宣传 Skill：

| Skill | 用途 | 可见工具 |
|---|---|---|
| `activity_lookup` | 活动记录 | `search_activities`, `get_activity_detail`, `list_activity_assets` |
| `draft_tracking` | 稿件与发布状态 | `list_drafts`, `get_draft_status`, `get_publication_record` |
| `review_handling` | 审核查询与受确认写入 | `get_draft_status`, `list_review_tasks`, `get_review_task_detail`, `create_review_request`, `add_review_comment` |
| `asset_lookup` | 素材元数据 | `search_activities`, `get_activity_detail`, `list_activity_assets` |

`steps` 只是 Planner 提示，不是自动执行脚本。离线 `skill_to_plan` 只挑选满足当前请求的最小单个工具，不再按 `tools` 顺序把全部工具（尤其写工具）加入计划。

## 统一演示仓储

`PromoDemoRepository` 从 `demo_data/` 读取唯一基线，将确认后的变化写到 `data/local/promo_demo/`。工具和 LLM 都不能绕过仓储直接读写 JSON。不存在的 ID 返回明确“未找到”；所有成功结果带 `synthetic_demo_only` 与演示声明。

## 人工确认与幂等

1. Planner 仅在用户明确说“提交/发起审核”或“追加/添加备注”时保留写步骤。
2. 首次请求生成 `ActionProposal`，Executor 因存在 `pending_action` 而不执行。
3. `ChatService` 将 action 绑定到用户、会话和 15 分钟有效期。
4. 确认请求携带 `confirm_action_id`；Executor 再做风险权限检查。
5. `IdempotencyRepository` 以 action ID 和参数指纹保存结果；重复确认返回第一次结果。
6. JSON 仓储采用临时文件替换，避免半写入文件。

确认只允许执行原提案中的工具与参数，不能把一个 action ID 改作其他操作。`add_review_comment` 的仓储方法只写 `review_comments.json`，并在结果中明确审核状态与发布状态未改变。

## 数据和安全边界

这是本地虚构演示。没有真实公众号、学校、审批系统、学生信息或授权凭证。正式接入需要替换仓储并增加可信身份、组织级权限、审计保留、并发控制、正式资料版本及应急流程。
