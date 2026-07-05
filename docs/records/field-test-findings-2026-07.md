# 实战测试记录：v4.5.38 subagent 后端首次全流程验证（2026-07-03/04）

> 运行者：Claude（本会话扮演 T0），使用**已安装**的 v4.5.38 技能
> （`~/.claude/skills/taskboard-dev/`）。测试项目：`F:\Git\taskboard-field-test\scoreboard`
> （竞赛评分 CLI，目标一句话下达）。这是 subagent 后端第一次端到端实战，
> 也是 v4.5.38 发布后的第一次真实使用。

## 一、结果概览

| 阶段 | 真实数据 |
|------|---------|
| 控制面启动（dry-run） | 148–264ms，exit 0，goal 自动分类 simple→subagent，一次调用产出 packet/targets/STATUS.md/events |
| T1 建板（第 2 轮） | 7.0 分钟，20 次工具调用，≈9.5 万 token：4 个 TASK 卡 + spec/plan + 完整上下文层，commit `485dbb5` |
| T2 设计审核 | 4.7 分钟，23 次调用，≈9.5 万 token：4 审 3 过 1 退，**抓住真实设计缺陷**（示例数据三队同分与验收预期矛盾），报告 + history 齐全，commit `a5198a1` |
| T3 执行 | 8.6 分钟，56 次调用，≈11.2 万 token：TDD 实现 3 模块 23 个测试全绿，逐任务提交 `d25ba44`/`6809c19`/`3528624`（+看板记录 `9d3ca36`），状态流转全带证据 |
| T1 修订轮 | 用户主动停止（见 §三.7），中断现场被看板+git 完整保留 |
| 合计（3.5 轮） | ≈20.3 分钟纯代理工时，≈30.1 万 token，产品提交 6 个；T0 侧每轮机器操作 3 条 CLI（plan/ack/done），用户操作 0 |

**关键对照**：subagent 后端全程只在每个代理启动时读一次协议（≈30 万 token 总消耗）；
terminal 后端按 `/loop 2m` 契约每 worker 每小时重注入协议约 30 次（估算 ≈30 万 token/小时/worker）。
同量工作，token 结构完全不同——这是 subagent-first 的最强实证。

## 二、正面验证（v4.5.38 机制在实战中的表现）

1. **独立 T2 审核通道产生了真实价值**：设计阶段拦下 TASK-004 示例数据矛盾
   （Alpha=Bravo=Charlie=60 与"Alpha/Charlie 并列第 2"的验收预期冲突），
   在任何代码写出来之前。证据门（规划技能 fallback 理由）4/4 检查通过。
2. **回执链全程可审计**：spawn/result receipt 带真实 agent id、prompt_hash、
   summary_hash；`subagent retry` 对已完成角色同样有效（旧 attempt 归档），
   多轮迭代（T1 修订轮）被回执模型覆盖——此前对"线性 T1→T2→T3 语义"的担忧不成立。
3. **`recover` 判定在真实中断后正确**：T1 修订代理被用户 kill 后，
   `taskboard.py recover T1` 依据 task-mtime 新鲜度返回 `active/reissue-target`，
   拒绝重拉、零杀进程——P1-10 类误杀在机制层面不再可能。
4. **中断现场可完整重建**：被杀代理留下 v2 改名（RM）+ 未提交 plan 修订 + history
   追加；看板文件名 + scoped git status 足以让下一个冷启动 T1 从断点继续，
   无需任何聊天上下文。
5. **角色边界零违规**：T3 明确不碰 T1 手里的 TASK-004、不替 T1 修方案；
   T2 只写报告不改代码；T1 修订不写实现。三个角色的纪律在 subagent
   隔离下全部成立。

## 三、新发现（按严重度）

1. **P0（已另行修复中）`taskboard_sessions.py heartbeat` 默认 text 输出崩溃**：
   `KeyError: 'state'`（format_text 按 probe 载荷取键）。生成的 worker 提示词
   嵌入的恰是无 `--format json` 的这条命令——**极可能是历次实战"T1 整场未写
   心跳"（P1-3）与心跳不可靠（F）的真正根因**。本次实测用 `--format json`
   变通后心跳全程正常。
2. **P1 subagent 提示词的 `--root .` 依赖继承 cwd**：terminal 模式有
   `Set-Location` 兜底，subagent 提示词没有——T0 若不在项目根运行（worktree、
   云端会话），worker 会静默落在错误看板上。应像心跳命令一样嵌入绝对 `--root`。
3. **P1 账号级会话限额是 subagent 后端的真实故障面**：第 1 轮 T1 在 8 分钟/31
   次调用后被 session limit 终止（当日限额窗口耗尽）。回执模型（fail→retry）
   处理得当，但文档未提示这类中断；长 milestone 应预算限额窗口。
4. **P2 STATUS.md 无 BOM UTF-8 在 PowerShell 5.1 默认 `Get-Content` 下乱码**：
   "用户瞄一眼状态文件"的体验在 Windows 上打折。写入改 `utf-8-sig` 即可。
5. **P2 `move` 动词无法升版本号**：T1 修订被迫手工 `git mv` 到 v2 再走 move，
   T0 还得在提示词里解释这个变通。值得加 `move --bump-version` 或 `revise` 动词。
6. **P2 测试项目选址教训（运行方失误，非框架缺陷）**：第 1 轮看板放在
   Windows %TEMP%，等待限额重置期间被系统临时清理掏空（.git/HEAD、全部 docs
   被删）。看板的持久化承诺以其所在磁盘位置为上限——文档应提醒勿把看板放进
   可清理目录。
7. **观察：用户中止即数据**：修订轮被用户手动停止后，框架各层（receipts、
   看板、git、recover）的状态一致性全部保持——"任何一层被打断都能从文件系统
   重建"的设计承诺此次成立。

## 四、结论

subagent 后端首次全流程实战**通过**：T1→T2（退回）→T3→T1 修订的真实迭代跑通，
产品产出真实（6 commits、23 tests 全绿），审核通道抓到真缺陷，中断恢复符合设计。
与 terminal 后端相比少了全部心跳/存活/kill 故障面，token 结构优一个数量级。
遗留：TASK-004 v2 待 T2 复审、TASK-001..003 待 T2 审码、终局 sentinel 未写
（用户主动停止，非框架故障）；`verify subagent` 的完整验收待流水线收口后补跑。

## 2026-07-05 v5 power-loss cold-resume field check (LeLamp project)

Unplanned real crash: the test machine lost power mid-milestone while T0 had
dispatched T1 (taskboard-t1 custom agent) for TASK-023.v1.T1-方案需修改.md.
After reboot, read-only inspection via taskboard_progress.py:

Verified good:
- goal.json / queue / dispatch ledger / stop-gate state fully reconstructed
  from disk; resume_command generated; no goal re-entry needed.
- cold_resume_readiness honestly reported the crash telltale: Current
  Instruction and unchecked Pending present, History entry missing (T1 died
  before its first history write).
- Custom agent dispatch (subagent_type taskboard-t1) had been recorded with a
  real agent id before the crash — the receipt chain survived.

Findings:
1. Orphan-dispatch blind spot: with T1 in status=dispatched and no result
   receipt, `subagent plan` returns dispatch-next -> T2 instead of an
   orphan-recovery action. A disciplined T0 recovers via
   `subagent fail --role T1` + `retry`, but the plan verb should detect
   dispatched-without-result on an earlier recovery_order role and return a
   recover action. Hardening candidate before v5.0.0.
2. Cosmetic mojibake in cold_resume_readiness task field when the target
   project's git lacks `core.quotepath false` (escaped Chinese filenames leak
   through the scoped git status path). Display-only; other payload fields
   render correctly.

### 2026-07-05 update: post-reboot recovery observed live

- Orphan recovery executed correctly by the field T0: board-first
  verification found T1's pre-crash output fully landed (design spec,
  implementation plan, MAP/PROJECT/REQUIREMENTS/STATE updates); zero design
  rework. T0 recorded `subagent fail --role T1` with an honest summary and
  proceeded to retry. Finding 1 (plan orphan blind spot) downgraded to
  enhancement: T0 role discipline held and did not dispatch T2 prematurely.
- New finding 3: stale-verb residue after in-place skill upgrade. The resumed
  conversation predated the v5 sync, so its context still contained the
  deleted v4.5 `recover` verb; T0 tried it, got the CLI error, and
  self-corrected to `subagent fail -> retry`. Lesson for release notes /
  migration guide: after upgrading the installed skill, start a fresh
  session; old sessions carry stale role knowledge.
- Pending observation: T1's design spec flagged a genuine Product-decision
  stop gate (explicit enable switch for web-driven physical servo,
  classroom anti-mistouch). TASK-024 (T1-待决策) creation was interrupted by
  the power loss; expected flow after T1 retry is board-mediated stop-gate
  surfacing — will be v5's first real field stop gate.

### 2026-07-05 update 2: async spawn ignition failure + zombie-writer hazard

- Finding 4 (ignition failure): after the power-loss restart, the first T1
  re-dispatch registered (ack) but never ignited - 0-byte output file, no
  transcript writes for 161s, zero board progress, no completion/failure
  notification. The field T0 diagnosed it correctly WITHOUT reading the
  transcript, via three independent evidence lines (board mtime vs dispatch
  time, output-file write probe by timestamp only, missing receipts), and
  explicitly cited the "bookkeeping is not liveness evidence" discipline
  before running the sanctioned fail->retry reset. Hardening candidate:
  add one role-t0 guidance line - if the board shows no sign of life within
  N minutes after ack, treat as stalled and fail->retry without waiting for
  a user prompt.
- Finding 5 (zombie-writer hazard): the client UI then listed two
  taskboard-t1 background agents (the presumed-dead first dispatch plus the
  fresh one). If the first was merely slow, two T1 writers share one
  checkout. Defenses that held on paper: per-agent-id receipts with retry
  archiving old attempts (late receipts from archived attempts must be
  rejected as stale), and move-verb rename validation failing loudly on
  double renames. Recommended user action recorded: dismiss the zombie
  agent in the client UI; T0 must not kill processes.
- Positive validation: the doc-layer discipline transferred to a field
  Opus session unprompted (transcript-free liveness probing, evidence-chain
  reasoning, sanctioned recovery path). The behavioral contract survives
  contact with a session it never trained with.

### 2026-07-05 update 3: findings 4+5 chained into one causal incident

Live escalation: the attempt declared ignition-failed at 161s ignited LATE
(~4 min after dispatch) and ran as a zombie writer alongside the current
attempt (ledger: archived a6947bcb... vs active a2e079db... "T1-resume-2",
both visible as running client agents, zombie at ~64k tokens).

Ledger-as-truth held: the active record identified which agent to keep;
user action = stop the archived-attempt agent via the client UI.

Root-fix decision for v5.0.0 (supersedes the probe-threshold idea):
**stop-before-retry** - before `subagent retry` re-dispatch, T0 must first
terminate the prior client agent object via the client's task-stop facility
(cancelling your own dispatch is not process-killing a worker). This makes
the zombie dual-writer state unreachable regardless of ignition latency.
Plus: reject late receipts from archived attempt ids (ledger check).

### 2026-07-05 update 4: first real stop gate + finding-5 outcome + T2 debut

- Stop gate debut (Product decision, TASK-024 safety gating): PASS. T1
  escalated the spec's §7 decision, T0 surfaced exactly one question with
  T1's recommendation attached, user answered (Option A, no enable switch),
  decide recorded the answer into TASK-024 + STATE and the task left the
  decision queue. Full five-class gate loop validated in the field.
  Finding 6 (minor UX): `decide` expects the bare TASK filename, not a
  path - the field T0 passed a path first and had to self-correct after
  one error; help text could say "filename (resolved under docs/taskboard/)".
  Also one `Invalid tool parameters` fallback when T0 tried a structured
  question tool - degraded gracefully to plain-text question.
- Finding 5 outcome (dual-writer materialized, board self-healed): the
  zombie T1 landed authoritative files first; the active T1 then performed
  reconciliation - detected the predecessor's output, deleted its own 4
  duplicate T1-方案需修改 task files, fixed stale spec/TASK references.
  Both T1s converged on one correct board; no lasting damage. Self-healing
  worked because duplicates are filename-visible (glob), T1 writes are
  doc-layer only, and the cold-start contract made the second T1 read the
  board before acting. Cost: ~15 min + one reconciliation round, i.e.
  recoverable-by-luck, not unreachable-by-design. stop-before-retry stays
  mandatory for v5.0.0.
- In flight: first no-Write/Edit T2 review dispatched
  (subagent_type=taskboard-t2, TASK-025 firmware design) under a 97%
  session-limit ceiling - if the session cuts mid-review, expected path is
  cold resume after reset; un-landed review work is simply re-dispatched.

### 2026-07-05 update 5: finding 7 - role-agent whitelists omitted the Skill tool

User observation "T2 didn't invoke Codex" unpacked into two layers:
- Not a violation for the current item: TASK-025 is a DESIGN review
  (T2-待审核方案); the Codex/independent-tool default binds to L2/L3 CODE
  reviews. The dispatch prompt sanctioned "manual adversarial checklist"
  for design review, which the field T2 executed (anchor-by-anchor source
  cross-check). The real Codex checkpoint arrives at the first
  T2-待审核代码-L2 after T3 implements.
- Real bug caught live: taskboard-t1/t2 tool allowlists omitted `Skill`,
  so the dispatch prompt's own first instruction (load /taskboard-dev T{N})
  errored ("Skill exists but is not enabled in this context") and T1's
  mandated planning skills (superpowers:brainstorming / writing-plans) plus
  T2's skill-based review default were physically unreachable - silently
  degraded to permanent fallback. The worker's improvised recovery (Read
  the skill files directly) was correct and equivalent. Fixed: `Skill`
  added to taskboard-t1 and taskboard-t2 tools frontmatter. Local install
  should be re-synced AFTER the current milestone (mid-test upgrade lesson,
  finding 3). Verify next field round that the frontmatter tool name is
  honored by the client.

### 2026-07-05 update 6: T2 debut PASS, HANDOFF pause protocol, second power loss

- T2 no-Write/Edit debut COMPLETE: TASK-025 design review PASS, moved to
  T3-待执行 via move. Verdict quality high and falsifiable - gating landed
  exactly on Option A, safety floor (max_speed hard cap + per-joint soft
  clamps) non-bypassable, protocol untouched, all source anchors verified,
  no design flaws. Conclusions landed through move + review notes only; no
  boundary-crossing writes observed. The dispatch prompt's concrete review
  criteria visibly drove the verdict structure.
- HANDOFF pause protocol first field exercise: on hitting the session
  limit at a clean checkpoint, T0 chose not to start the large T3
  implementation, wrote a 42-line HANDOFF (goal, recorded decisions incl.
  STATE D23, per-task board table, 4-step resume plan, user to-dos), and
  paused. Sensible extension of the pause-snapshot contract from
  user-initiated to quota-initiated pauses.
- Second power loss during the pause window: T0's first move was board +
  HANDOFF integrity verification ("taskboard is file-based, power loss
  loses nothing") - crash recovery has degraded from incident response to
  routine procedure. Remaining checkpoints: T3 implementation, first
  T2-待审核代码-L2 (the Codex independent-review checkpoint), real-device
  verification (USB blocker), verify subagent authenticity gate.

### 2026-07-05 update 7: T3 dispatched; finding-7 scope confirmed; cross-role knowledge propagation

- Finding 7 scope confirmed in the field: taskboard-t3 (full toolset)
  loaded the Skill tool successfully ("Successfully loaded skill") - the
  startup-gate breakage was strictly the t1/t2 allowlist omission, already
  fixed at e292df2.
- Cross-role knowledge propagation observed: T2's design-review remarks
  (four-key int() validation, do-not-touch _last_msg_time to protect the
  book_follow watchdog, log debouncing at 20Hz) appeared verbatim as "T2
  提示" constraints inside T3's implementation brief. Workers share no chat
  history; T0 aggregated reviewer knowledge through the board and
  re-injected it into the next dispatch - the blackboard handoff model
  carrying actionable constraints, not platitudes.
- Environmental adaptation by the field T0 after the second power loss:
  correct stall-semantics reading ("stalled = no worker running, not
  damage"), proactive commit-early instruction to T3 (crash-safe
  increments on a flaky-power machine), and a physical-safety warning to
  the user for the upcoming real-device phase (stable PSU for servos,
  avoid shared circuits). Scheduling policy learned from the environment.

### 2026-07-05 update 8: user boundary enforcement + stop-own-task capability proven

- T3 delivered TASK-025 surgically (3 files / 36 lines, py_compile +
  logic self-check, 7 malformed-packet classes ignored without crash,
  commit f072f42, no push) - dispatch constraints held line by line.
  TASK-025 entered T2-待审核代码-L2.
- Manager-boundary violation caught by the USER in real time: T0 started
  running the Codex code review itself (borrowed reviewer work). User:
  "调用 codex 应该是 t2 的工作，不是你的工作". T0 accepted, STOPPED its own
  overreaching Codex task (confirmed killed), re-dispatched properly
  (T2 runs Codex itself via Bash + own adversarial checklist, T2 owns
  reconciliation and verdict), and left a structured correction note.
  Under the new mandatory cross-review contract this is the only correct
  form; the earlier "A-modified" variant (T0 runs the Codex pass as
  material) is demoted to last-resort fallback for environments where
  codex CLI is unreachable from the T2 subagent.
- Bonus evidence: T0 stopping its own spawned agent proves the client
  task-stop facility works for the dispatcher - the stop-before-retry
  root fix (findings 4+5) is field-feasible, not hypothetical.
- In flight: first L2 code review under the mandatory cross-review
  contract (fresh taskboard-t2 with Skill whitelist + new contract).
  Acceptance watch: Codex channel self-invoked, superpowers channel run
  or fallback-recorded, reconciliation record in history, single verdict
  via move.

### 2026-07-05 update 9: L2 cross-review executing; agent definitions cache at session start

- L2 dispatch prompt operationalized the mandatory cross-review contract:
  exact Codex command recipe embedded (one Bash call, codex-companion.mjs,
  review-only safety constraints inside the task text), seven shared
  review criteria for both channels, severity grading, verdict paths with
  evidence requirements, and an explicit anti-rubber-stamp clause ("ALSO
  do your own independent adversarial read - don't just rubber-stamp
  Codex"). T2 is executing both channels itself in parallel (own
  adversarial source-anchor read + Codex via Bash) - Plan B in its
  intended form.
- Finding 8 (new): agent definitions are loaded and cached at session
  start. The freshly spawned T2 still hit "No such tool available: Skill"
  despite the fixed definition being synced to ~/.claude/agents mid-
  session - the running session's agent registry does not reload. The
  whitelist fix takes effect only in a new session. Extends finding 3:
  the migration-guide rule "start a fresh session after upgrading"
  covers agent definitions as well as skill docs. This round stays
  contract-compliant: the superpowers channel is genuinely unreachable,
  and the dispatch prompt mandates recording the fallback reason.

### 2026-07-05 update 10: L2 dual-channel PASS + finding 9 - verify facade interface drift

- L2 code review verdict: PASS through the correct process. Codex (as
  T2's own tool, invoked by T2) cleared f072f42 with zero blocking/medium
  /minor stoppers; T2's independent adversarial re-check passed all 7
  gate criteria + py_compile, surfacing 2 non-blocking minor notes of its
  own (log wording, cache-clear under book_follow - expected) - proof the
  own-pass was not a rubber stamp. TASK-025 archived 完成. The field T0
  also persisted the user-enforced review-ownership boundary into its own
  auto-memory (cross-session retention of the correction).
- Finding 9 (caught by running the real acceptance gate): verify facade
  interface drift - `taskboard.py verify subagent|field` forwarded
  repeated `--role X` args, but the acceptance scripts accept
  `--require-completed` / `--require-roles` (comma-separated). Every real
  acceptance invocation died on an argparse usage error while 187 unit
  tests stayed green (no test exercised the forwarding path). Fixed:
  facade now maps roles to each script's real interface; two regression
  tests added asserting the verbs reach the acceptance scripts and never
  return usage errors (189 tests green).

### 2026-07-05 update 11: authenticity gate PASSED on the live board

After the finding-9 fix, `verify subagent --require-real-agent-ids
--require-spawn-evidence --require-result-evidence` ran against the
LeLamp board and PASSED: required=completed=[T1,T2,T3], failures=[].
The full receipt chain - spanning two power losses, one orphan
fail->retry reset, one zombie reconciliation, and the dual-channel L2
code review - satisfies the strictest evidence switches. This is the
Task-10-grade acceptance result for the v5 framework on a real project;
remaining LeLamp work (TASK-026 real-device verification, TASK-027
publish) is hardware-gated project work, not framework validation.

### 2026-07-05 update 12: second T0 boundary drift - environment probing as execution work

- Second live boundary drift, same family as update 8: T0 personally ran
  the real-device environment probes (SSH to M10, servo port checks,
  broker port test, topology planning) - which IS the execution work of
  TASK-026, owned by T3. The USER caught it again ("刚才测试的工作，是由
  T0做了是吗"); T0 confessed ("第二次越界漂移"), re-homed the work
  correctly (T2 reviews the verification plan first, then T3 executes
  with its full toolset), and produced an excellent human-vs-T3 taxonomy:
  only credential entry (SSH key install), physical actions (start
  SIoT.bat), and power stability genuinely require the user - exactly
  the stop-gate design intent.
- Pattern across the whole field run: 2/2 boundary incidents are T0
  self-insertion under helpful pressure; the three allowlisted workers
  have zero boundary violations. The unwhitelisted main-session T0 is
  the drift point; the defense layer is corpus + explicit boundary lines
  + user enforcement. Captured: new Red Flags row ("先核实环境前提不算
  执行") and a generalized role-t0 boundary line (probing/operating
  project hardware IS execution work).

### 2026-07-05 update 13: finding 8 revised + hardware-in-loop review pattern validated

- Finding 8 REVISED (honest counter-observation): a later taskboard-t2
  spawn in the same main session loaded the Skill tool successfully,
  while the earlier post-sync spawn had failed with "not enabled in this
  context". Agent-definition caching semantics are inconsistent /
  client-version-dependent, not a clean session-start cache as first
  stated. Practical guidance unchanged: start a fresh session after
  upgrades to be safe; the whitelist fix is now confirmed live for T2.
- Drift-fruit recycling pattern: the knowledge produced by T0's
  boundary-violating environment probe (RNDIS broker topology, the
  three user-only prerequisites) was converted into T2's review
  criteria for TASK-026 ("plan must specify the config change or it is
  an executability defect"; "user steps must be listed as prerequisite
  Pending items - they are stop gates") rather than acted on directly.
  Knowledge recovered, authority re-homed.
- Hardware-in-loop review criteria (first full exercise of the
  test-plan-as-task pattern): procedure executability, explicit broker
  topology, safety preconditions, decidable acceptance, complete
  environment prerequisites with user steps flagged as gates, correct
  depends/wave/REQ mapping - a reusable template for reviewing
  real-device verification plans.

### 2026-07-05 update 14: cluster-A reliability trio + cluster-B nits FIXED

All remaining open findings fixed in one systematic pass:
- Findings 4+5+1 (async dispatch life-cycle cluster, one root cause: the
  control plane can only infer client-agent liveness indirectly) fixed as
  a trio: (a) stop-before-retry - `subagent retry` payload now carries
  `stop_before_redispatch.prior_agent_id` with a MANDATORY stop
  instruction; (b) stale-receipt gate - `subagent done/fail` accept
  `--agent-id` and the ledger rejects ids belonging to archived attempts
  ("stale receipt rejected") and unknown ids; the loop's native-receipt
  path forwards agent_id through the same gate; (c) orphan awareness -
  `subagent plan` surfaces `dispatched_without_result` +
  `orphan_guidance` (board-evidence liveness, stop-then-fail+retry)
  without changing the plan state machine (fill-the-pipeline concurrency
  stays sanctioned). role-t0 gains a "Dispatch life-cycle reliability"
  block: ignition watch (~5 min board-silence after ack = stalled),
  stop-before-retry, receipt identity, orphan-guidance heed.
- Finding 2 fixed: progress cold-resume scoped git status now runs with
  `-c core.quotepath=false` (no more escaped Chinese task names).
- Finding 6 fixed: `decide`/`move` task argument documents bare-filename
  resolution and the not-found error explains it.
- Three regression tests added (stale receipt, stop-before-redispatch
  payload, orphan surfacing): 192 tests green, contract passed, release
  consistency passed. Remaining ledger items are migration-guide notes
  (fresh session after upgrade incl. agent definitions; session-limit
  budgeting; board placement) scheduled for DEVELOPMENT-RECORD-v5.0.0.
