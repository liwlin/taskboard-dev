# taskboard-dev v4.5.39 用户手册

T0 管理的 TASKBOARD 驱动开发工作流：用户只对 T0 下达目标，T0 通过原生隔离子代理派发 T1 架构师、T2 审核者、T3 执行者，任务状态只存在于 `docs/taskboard/TASK-*.md` 文件名中。默认原则是"能自动做就自动做"，只有真正的停止门才需要人确认。本手册只覆盖用户需要的四件事：启动、回答停止门、冷恢复、故障排查。角色内部纪律见 `SKILL.md` 与 `references/role-t*.md`。

---

## 1. 快速开始

### 你要做的事

给 T0 一个目标，其余交给它。Claude Code 中：

```text
/taskboard-start "<user goal>"
```

或直接运行一条命令入口：

```bash
python scripts/taskboard_start.py --goal "<user goal>"
```

安装后在任意项目根运行时，把脚本路径换成 skill 安装目录，例如：

```powershell
python "$env:USERPROFILE\.claude\skills\taskboard-dev\scripts\taskboard_start.py" --root . --goal "<user goal>"
```

### 启动后发生什么

1. T0 保存目标到 `.taskboard/t0/goal.json`，初始化或恢复 `docs/taskboard/`。
2. 队列为空且目标未完成时，T0 创建一个 `T1-方案需修改` intake TASK，把目标交给 T1 拆解；T0 自己不预填需求、架构、优先级或验收标准。
3. T0 进入 subagent 派发循环：`subagent plan` 决定下一个角色 → 用 `subagent_type: taskboard-t1/t2/t3` spawn 原生子代理 → `ack` 记录派发 → 子代理完成后 `done` / `fail` 落账 → 失败角色 `retry` 重新排队。
4. 直到所有 TASK 归档、`docs/STATE.md` 写入 goal-complete 哨兵、completion audit 通过，T0 才向你汇报完成。

### 你会看到什么

- `.taskboard/t0/STATUS.md`：几行人类可读进度（目标 / 状态 / 下一派发 / 队列计数 / 待办用户动作）。这是生成的视图，不是任务状态。
- 进度摘要随时可查：`python scripts/taskboard_progress.py --root .`。
- 唯一需要你回应的事件：停止门（见下节）。其余时间不需要你操作，也不要求你管理 T1/T2/T3。

## 2. 停止门答疑

### 什么是停止门

停止门是 agent 必须停下来等用户决策的点。除此之外的一切——创建任务、改代码、跑验证、提交、状态流转、失败重试——都自动执行。停止门恰好五类：

| 类别 | 触发条件 |
|------|----------|
| 产品决策（Product decision） | 需求冲突、验收标准模糊、需要用户选择产品行为 |
| 破坏性操作（Destructive） | force push、hard reset、删除目录、不可逆 DB 操作、生产 deploy |
| 凭据/付费/隐私（Credential） | 新增 secret、启用付费服务、外传数据、扩大敏感数据处理范围 |
| 重复失败（Repeated failure） | 同一 Verify 项超过重试预算仍失败 |
| 范围扩张（Scope expansion） | 完成任务必须越过已接受的需求/任务边界 |

### 如何回答

停止门在看板上表现为 `T1-待决策` TASK。T0 会汇总其中的 Gate / Question / Options / Recommended 并停下来等待（`taskboard_start.py` 退出码 3）。查看与回答：

```bash
python scripts/taskboard_stopgates.py --root .
python scripts/taskboard_decide.py --root . --decision "<你的回答>"
```

多个停止门待决时用 `--task <TASK 文件名>` 指定；也可以用等价的 decide 动词 `python scripts/taskboard.py --root . decide <task> --answer "<你的回答>"`，或直接复制 progress 输出中的 `decision_command`。记录答案后任务自动回到 `T1-方案需修改`，T1 按你的决策继续修订，T0 恢复派发。你只回答 T0 汇总的问题，不需要查看或管理 T1/T2/T3。

## 3. 冷恢复操作

### 原则：看板赢过聊天

冷启动是默认的正确性路径。TASK 文件名、`history/`、稳定文档是唯一任务真相；恢复出来的聊天上下文如果与看板状态冲突，一律以看板为准。`claude --resume` 只是同角色、同 TASK、同版本下的优化，绝不权威。

### 第二天怎么恢复

只恢复 T0，先看进度摘要：

```bash
python scripts/taskboard_progress.py --root .
```

progress 输出中的 `resume_command` 就是恢复 T0 的完整命令（保留上次 auto / dry-check 与 interval 配置）；直接执行它，或重新运行 `/taskboard-start`（目标已保存在 `.taskboard/t0/goal.json`，无需重复输入）。T0 会从看板文件名、`.taskboard/t0/` 控制面文件、TASK 的 unchecked Pending / `Current Instruction` / History / Files 和 scoped `git status` 恢复现场，继续 subagent 派发。

- Ctrl-C 中断（退出码 130）也走同一路径：中断报告已持久化到 `.taskboard/t0/latest.json` 和 `events.jsonl`，即使终端输出丢失，progress 仍能重建 `resume_command`。
- `STATUS.md` 是生成的 lens：恢复时它可能过期，读它只为了解上次进度，不作为恢复依据。
- 验证冷恢复证据是否齐全：`python scripts/taskboard.py --root . verify cold-resume`（只读检查，通过表示具备冷启动恢复证据，不表示 milestone 已完成）。

## 4. 故障排查

| 症状 | 原因 | 处理 |
|------|------|------|
| `state=needs-goal`，退出码 4 | 没有传入目标且 `.taskboard/t0/goal.json` 无保存目标 | 给 T0 一个目标：`/taskboard-start "<goal>"` 或加 `--goal` 重跑入口 |
| `state=stop-gate`，退出码 3，看板长时间不动 | 停止门在等你的回答 | 见第 2 节，用 `taskboard_decide.py` 记录决策后 T0 自动继续 |
| 某个 TASK 长时间停在同一状态 | 子代理失败或结果没有落账 | `python scripts/taskboard.py --root . stall --minutes 30` 查看 stalled TASK；`subagent status` 查看 failed/active 角色，`subagent retry --role T{N}` 重新排队，T0 下一轮 plan 会重新派发 |
| `checkout_owner_state=conflict` | 另一个顶层 agent（如 Codex）正持有同一 Git checkout | 等待对方完成，或把对方移到单独 `git worktree`；不要手动接管 T1/T2/T3 |
| `state=config-error`，退出码 2 | T0 启动参数无效 | 按输出的 `error` 文本修正命令行参数后重跑入口 |
| 控制台中文乱码 | 绕过脚本入口直接调用内部模块 | 使用脚本入口；它们统一经内置 `taskboard_console.py` 输出 UTF-8 |

原则不变：所有故障的处理动作都指向 T0 控制面（改配置、答停止门、重跑入口）；任何时候都不需要用户直接指挥 T1/T2/T3。
