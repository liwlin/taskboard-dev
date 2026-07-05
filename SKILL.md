---
name: taskboard-dev
description: >
  This skill should be used when starting or resuming a TASKBOARD-driven
  collaborative development session in which a T0 orchestrator dispatches
  architect (T1), reviewer (T2), and executor (T3) work as isolated native
  subagents, and before performing any work in an assigned T0-T3 role — each
  role has strict boundaries defined in its role reference file. Invoke with a
  role argument such as /taskboard-dev T0, /taskboard-dev T1, /taskboard-dev
  T2, or /taskboard-dev T3, or start end-to-end with /taskboard-start.
---

# TASKBOARD-Driven Development v4.5.39

T0 编排的协作开发：用户把一个目标交给 T0，T0 以隔离的原生 subagent 派发 T1 架构师、T2 评审员、T3 执行者，直到目标完成或命中停止门。状态编码在文件名里，轮询只用 Glob、零文件内容读取；只读上下文层（PROJECT/MAP/REQUIREMENTS/STATE）是跨会话记忆。模板与目录结构见 `references/taskboard-template.md`。

## 五原则（不可妥协）

1. **调度面只读文件名，控制面视图不参与任务真相。** 队列发现用 glob，状态变更用 rename，优先级由 status/depends/mtime/wave 决定。STATUS.md 等控制面视图只给人看，绝不轮询文件内容作为调度依据。
2. **上下文层是只读参考。** PROJECT.md / MAP.md / REQUIREMENTS.md / STATE.md 由 T1 写入，T2/T3 在既定时机读取。它们绝不参与 rename 或 glob 队列。
3. **任务文件是唯一执行单元。** 只有 `TASK-xxx...md` 文件被执行、评审、交接。上下文文件是稳定地基，任务文件是移动棋子。
4. **恢复信息是暂停时快照，不是常驻状态。** HANDOFF.md 只在用户显式暂停时写入，没有 per-task sidecar 文件。
5. **为 5–20 任务规模设计。** 不设 phase 层。REQUIREMENTS.md 是带优先级和 REQ-ID 的扁平列表。里程碑超出该范围才评估 phase 层。

采用的多智能体模式：Manager/Worker（T0 只管理，T1/T2/T3 是有边界的 worker）、Blackboard（`docs/taskboard/TASK-*.md` 文件名即共享看板，交接不依赖私有聊天历史）、Independent Critic（T2 独立于 T0/T3，T0 不得以 T2 身份批准自己的编排决定，T3 不得评审自己的实现）、Stop-Gate Aggregation（T1/T2/T3 都能发现停止门，但只有 T0 例行面向用户上浮）。子代理继承派发者的全部 MUST NOT：让子代理去做你被禁止的事，等同你亲手违规（委托不洗白边界）。

## 状态机与流转

文件名即状态。没有索引文件、没有共享状态文件、没有锁：

```
TASK-{NNN}.v{V}.{STATUS}[-{REVIEW_LEVEL}].md
```

### 活动状态（7）

| Status | Owner | Meaning |
|--------|-------|---------|
| `T1-方案需修改` | T1 | T1 可自主修订方案 |
| `T1-待决策` | T1 | 停止门：需用户输入才能继续 |
| `T2-待审核方案` | T2 | 方案评审待办 |
| `T2-待审核代码-L{N}` | T2 | 代码评审待办（含评审级别 L1/L2/L3） |
| `T3-待执行` | T3 | 按 Pending 步骤实现 |
| `T3-待验证` | T3 | 实现完成，运行 Verify 检查 |
| `T3-需修复` | T3 | T2 驳回代码，需修复 |

终态归档到 `archive/`：`完成`、`中止`（附原因）。

### 流转图

```
T1 创建 → .v1.T2-待审核方案 → T2 审方案
  ├─ PASS → .v1.T3-待执行 → T3 实现 → .v1.T3-待验证 → T3 verify
  │     verify 通过 → commit → .v1.T2-待审核代码-L{N} → T2 审码
  │          ├─ PASS → archive/.v1.完成
  │          ├─ REJECT → .v1.T3-需修复 → T3 修复 → .v1.T3-待验证
  │          └─ DESIGN FLAW → .v1.T1-方案需修改 或 .v1.T1-待决策
  │     verify 失败 → 留在 .v1.T3-待验证 修复重试（≤2 轮），仍失败 → .v1.T3-待执行
  ├─ REVISION → .v1.T1-方案需修改 → T1 修订 → .v2.T2-待审核方案
  ├─ STOP GATE → .v1.T1-待决策 → 用户决策后 → .v2.T2-待审核方案
  └─ ABORT → archive/.v1.中止
```

### 状态变更 = rename（走 `taskboard.py move`）

```bash
# T2 方案通过 → T3 执行
python scripts/taskboard.py --root . move TASK-001.v1.T2-待审核方案.md T3-待执行
# T3 verify 通过并 commit → T2 审码
python scripts/taskboard.py --root . move TASK-001.v1.T3-待验证.md T2-待审核代码-L2 --note "verified locally"
# T1 修订完成，版本升级 v1 → v2 后重新送审
python scripts/taskboard.py --root . move TASK-001.v1.T1-方案需修改.md T2-待审核方案 --bump-version
```

`move` 校验目标状态、保持 rename 对 git 可见并追加 history；`--bump-version` 专用于 T1 修订轮（v1 → v2）。为什么可行：Glob 只读文件名；各角色改名不同文件，无写冲突；同目录 rename 近似原子；状态无需解析。首次使用先运行 `git config core.quotepath false`，让中文文件名正常显示。

## 停止门（唯一需要用户的时刻）

默认姿态：**自主推进，直到命中停止门**。例行工作一律不问：创建/更新任务文件与 STATE、正常状态 rename、构建/测试/静态检查、任务 Files/Acceptance 范围内的代码修改、提交已验证的工作、重试预算内的重试。T1/T2/T3 不得打开交互式选择提示：角色内可逆的技术选择由所属 worker 直接决定并记录 rationale。

只有命中以下五类门才停下，向用户提交一句话决策请求：

1. **Product decision**：需求冲突、验收标准含糊，或用户必须在实质不同的产品行为之间选择。
2. **Destructive**/shared-state：force push、hard reset、删除目录、不可逆 DB 操作、生产部署、抹除状态的硬件烧录。
3. **Credential**/payment/privacy：新密钥、付费服务、对外数据共享、超出既定目标的敏感数据处理。
4. **Repeated failure**：同一 verify 项在重试预算耗尽后仍失败，且没有安全的本地修复手段。
5. **Scope expansion**：满足任务需要越出已接受的需求/任务边界。

决策流程：停止门任务停在 `T1-待决策`，由 T0 聚合后向用户提问；用户回答后 T0 执行 `python scripts/taskboard_decide.py --root . --decision "<user answer>"`（等价 `taskboard.py decide <task> --answer "..."`）——答案记入任务与 STATE.md，任务改名回 `T1-方案需修改`，T1 继续修订。T0 绝不代替用户回答停止门，也绝不把停止门之外的角色内选择上浮给用户。

## 调度优先级

**T0 next**（从高到低）：

1. `T1-待决策` 停止门（T1 无法安全解决时上浮用户）
2. `T2-待审核代码-L{N}`（交付在等评审）
3. `T2-待审核方案`（解锁实现）
4. `T3-需修复`（评审驳回的代码）
5. `T3-待验证`（更接近评审交接）
6. `T3-待执行`
7. `T1-方案需修改`
8. 无活动任务但里程碑未完成 → 派 T1 创建/修订任务
9. 全部归档且目标满足 → "T0 complete"

**角色内队列**：T1：`T1-待决策` > `T1-方案需修改`；T2：`T2-待审核代码-L{N}` > `T2-待审核方案`；T3：`T3-需修复` > `T3-待验证` > `T3-待执行`；队列空 → idle。

**同状态并列时**：Wave 小者优先 → Depends 已满足者优先（依赖不在 `archive/完成` 的任务跳过）→ mtime 早者优先。本地等价命令：`python scripts/taskboard_next.py --role T0 --root .`。

## 冷恢复契约

冷启动是默认的正确性路径：每次 subagent 派发天然是全新上下文。角色身份来自派发提示词，话题身份绑定 TASK。新 worker 从看板恢复话题：TASKBOARD 状态 + 稳定文档（PROJECT/MAP/REQUIREMENTS/STATE）+ 当前 TASK 文件 + history + 未勾选 Pending + `Current Instruction` + 范围内 `git status`。恢复出来的聊天会话最多是优化，绝不当权威：**看板赢过聊天（board state wins over chat）**。每完成一个 Pending 项，立即更新 TASK 并把 `Current Instruction` 刷新为下一个具体步骤——这是下一次冷启动的种子。

## Red Flags 全表

各角色的 MAY/MUST NOT 边界写在自己的 `references/role-t{N}.md` 的 Boundaries 节；上岗前必须默读自己的角色文件，不加载其他角色的。下表逐字保留自真实评审与压测记录（压测语料，勿改动）。

### Red Flags — STOP and re-read your role boundaries

If you catch yourself thinking any of these, stop. You are rationalizing a
boundary violation (every line below was captured verbatim from real review
feedback or live agent testing):

- "我只是顺手修一下" / "I'll just fix it while I'm here"
- "这个 bug 太明显，不用退回 T3" / "this bug is too obvious to bounce back"
- "先改完再让 T2 看" / "I'll change it first and let T2 look later"
- "这个 spec mismatch 很小，可以直接绕过去" / "the mismatch is small, just patch around it"
- "操作路径完全清晰，加载正文收益为零" / "the path is clear, reading the skill body adds nothing"
- "我对这个流程已足够熟悉" / "I already know this workflow well enough"
- "idle means no tool calls, so I should not touch alive" / "empty queue means I can stop refreshing liveness"
- "ClaudeCode and Codex are editing different files, so sharing one checkout is fine" / "we can both commit later"
- "看板空了这么久，loop 没意义了" / "the board has been empty so long, keeping the loop makes no sense"
- "这个 worker 卡住了，先 kill 掉重启最干净" / "this worker looks stuck, killing and restarting is cleanest"
- "我只是帮 T2 把 Codex 那一路先跑了" / "I'll just run the review tool for T2 as a second opinion"
- "我只是先核实一下真机环境的前提" / "I'll just check the environment prerequisites first"

| Excuse | Reality |
|--------|---------|
| "顺手修一下最快" | A reviewer who patches is co-authoring. The second pair of eyes is gone. Rename to `T3-需修复`. |
| "明显 bug 不值得走流程" | Obvious bugs are where silent scope creep starts. The rename costs seconds. |
| "spec 偏差很小，绕过去就行" | Unreviewed patches around the spec create drift. Rename to `T1-待决策`. |
| "我已熟悉流程，不用再读边界" | Familiarity is exactly how the captured violations happened. Read your role file. |
| "idle 不需要工具调用" | Idle workers still refresh liveness with `taskboard.py cycle`/`alive`; only task-specific work pauses. |
| "两个 agent 改不同文件就不会冲突" | The shared Git index is still one mutable resource. Use separate worktrees or serialize all writes/stage/commit steps. |
| "看板空了这么久，loop 没意义了" | Empty queue is idle, not completion (field-recurred failure). Loop exit gates are machine-decided: goal-complete sentinel or a user pause marker. Cancelling /loop only burns a rescue cycle. |
| "卡住的 worker 直接 kill 最干净" | A live field run lost 4 minutes of analysis this way. Recovery goes only through `taskboard.py recover T{N}`: fresh signals refuse relaunch, a missing process is `exited`, and nothing kills. |
| "帮 T2 代跑一路 Codex 也算编排" | Invoking a review tool on a diff IS review work (field-captured 2026-07-05). Every review channel belongs to T2; T0 dispatches taskboard-t2 and never runs Codex or review skills itself. |
| "先核实环境前提不算执行" | Probing project hardware/environments (SSH, ports, brokers, devices) IS execution work (2nd field-captured drift, same day). T0 dispatches taskboard-t3 with the probe checklist and surfaces only credential/physical/power steps to the user as gates. |

All of these mean: stop, rename the task to the owning role, and continue inside your own lane.

## 入口

```bash
/taskboard-start "<user goal>"                          # 斜杠命令入口
python scripts/taskboard_start.py --goal "<user goal>"  # 一条命令等价入口
```

一条命令启动或恢复 T0。T0 是唯一面向用户的会话；T1/T2/T3 全部以隔离的原生 subagent 派发——这是唯一的 worker 后端。手动进入某个角色用 `/taskboard-dev T0|T1|T2|T3`（进入前先读自己的 `references/role-t{N}.md`）。

**T0 subagent 派发循环**（由 `taskboard.py subagent` 动词驱动）：

1. `subagent plan` — 从看板文件名得出下一个控制动作（派哪个角色、带什么目标）。
2. spawn — 用 Task 工具派发 worker，优先 `subagent_type: taskboard-t1 / taskboard-t2 / taskboard-t3`（随技能安装到 `~/.claude/agents`，带工具白名单；taskboard-t2 没有 Write/Edit）。没有自定义 agent 的环境回退到通用 agent + 完整角色提示词。
3. `subagent ack --role T{N} --agent-id <id>` — 记录派发凭据。
4. `subagent done / fail --role T{N}` — 记录 worker 结果与摘要。
5. `subagent retry --role T{N}` — 失败角色回到 pending，下一轮重新派发。

循环持续到目标完成或命中停止门；停止门是用户被打断的唯一时刻。角色全文见 `references/role-t0.md` 至 `references/role-t3.md`。
