# 校园规章段落操作演示

在新数据库中运行 `python3 -m service --db state/demo.sqlite3 demo`。输出包含逐步的动作名和结构化结果。下表按顺序列出动作与每步预期响应。

| 步骤 | 动作 | 预期响应字段 |
| --- | --- | --- |
| 1 | `bootstrap_policy_site` | role |
| 2 | `register_reader` | principal |
| 3 | `stage_policy` | sections, version |
| 4 | `publish_policy` | publication |
| 5 | `open_conversation` | opened |
| 6 | `ask_policy` | status, turn |
| 7 | `ask_policy` | status, turn |
| 8 | `withdraw_policy` | publication |
| 9 | `cite_conversation_turn` | status, citations |
| 10 | `stage_policy` | sections, version |
| 11 | `publish_policy` | version, publication |
| 12 | `ask_policy` | status, turn, answer |
| 13 | `visible_policies` | documents |
