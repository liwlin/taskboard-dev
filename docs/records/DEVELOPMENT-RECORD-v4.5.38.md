# taskboard-dev v4.5.38 Development Record

Date: 2026-07-03
Driver: user goal "优化 taskboard-dev 这个 skill，让它能真实提高效率并落地" (make the
skill genuinely improve efficiency and land in daily use), with the development
process documented in detail.

## 1. Diagnosis method

A two-phase multi-agent workflow ran before any code change:

- **Understand** — four parallel readers over (a) the four role reference files
  plus taskboard-template.md, (b) all control-plane scripts, (c) git history
  v4.5.4→v4.5.37 plus README/USER-MANUAL/plan docs, and (d) tests/pressure plus
  the unit-test surface. Each reader graded every outstanding field finding
  (FIXED / PARTIAL / UNFIXED) with file:line evidence.
- **Diagnose** — three independent judges over the combined evidence:
  用户操作成本 (which changes cut illegitimate user operations most),
  运行时强制 (which text rules can become tool-enforced mechanisms, per
  principle P4), and 认知/上下文成本 (doc size as a per-launch token tax).

Convergent verdict: the framework is near gold standard when a milestone runs
on a clean fixed version (field run 3), and the remaining landing blockers are
runtime-enforcement gaps, not missing prose. The failures that kept recurring
(P0-9, P1-10, F, P1-13) were all governed by text rules that intent-level
pressure tests passed and real runtimes violated — exactly the split
tests/pressure/README.md already warns about.

## 2. Changes (one commit per fix; all mechanisms, not prose)

### 2.1 Goal intake from board state (P1-13) — commit 2ad49de

`create_goal_intake_task` no longer requires `previous_goal != new_goal`; a
saved goal with an empty active queue and no goal-complete sentinel now
creates the T1 intake TASK, so same-string resubmission and the
goal.json-written-first ordering both bootstrap T1. Guards: active tasks or a
completion sentinel suppress intake; the existing marker keeps it idempotent;
subagent in-flight flows are unaffected (verified by the receipt tests).

Bonus root-cause find: the intake task body contains the words "stop gate",
and `task_has_stop_gate` matched on substrings — every post-intake supervisor
iteration halted on a phantom user decision. Intake-kind tasks are now
excluded unless genuinely escalated to `T1-待决策`
(tests/test_taskboard_stopgates.py covers both directions).

### 2.2 Machine-gated worker restart loop (P0-9) — commit 5d4667b

Field evidence: /loop lifetime entrusted to worker discipline fails at runtime
(T2 cancelled its own /loop after ~20 min of empty board in runs 2 and 3).
The generated per-role `.launch.ps1` and the user-owned `launch-role.ps1` now
restart the agent in a `while` loop whose only exits are machine-decidable:

- `taskboard.py cycle T{N} --gate` exit code 10 (goal-complete sentinel +
  empty queue);
- a user pause marker at `.taskboard/pause/T{N}`;
- three consecutive fast exits, recorded to
  `.taskboard/t0/launch-fault-T{N}.json` (auth-failure restart-storm cap).

Liveness marker and session heartbeat refresh at the top of every round.
`TASKBOARD_AGENT_CMD` / `TASKBOARD_RESTART_DELAY_SECONDS` overrides make the
loop testable: three runtime-level tests execute the generated PowerShell
against a stub agent and assert gate exit, restart-then-fault-cap, and pause
handling. This is the framework's first runtime-level verification of the
worker-loop rule (previously intent-level only).

### 2.3 Resident T0 supervisor tab — commit 51d62e5

Rescue previously depended on whoever noticed a stale heartbeat — in practice
the user. Terminal-backend dispatch now writes
`taskboard-T0-supervisor.launch.ps1` and reports it as
`supervisor_launch_command` (kept out of `launch_commands` so nothing
launches it recursively). The tab keeps `taskboard_start.py` resident so
heartbeat probing, target reissue, and stale-worker relaunch run by machine.
`taskboard_start.py` gained terminal-state exit codes (0 complete, 2 config
error, 3 stop gate, 4 needs goal, 130 interrupt) so the wrapper stays resident
across stop gates (60s recheck until the user records a decision) and breaks
cleanly otherwise. Runtime tests drive the script with stub supervisors.

### 2.4 Guarded recover verb + kill-safe liveness probe (P1-10, P2-14) — commit b505b31

Two kill-safety fixes:

- **`process_is_alive` was itself a killer on Windows.** It used
  `os.kill(pid, 0)`, and on Windows any signal other than CTRL_C/CTRL_BREAK
  calls `TerminateProcess` — the checkout-owner conflict path probed the PEER
  ORCHESTRATOR's pid, terminating it. A regression test proved the old probe
  kills a live child (`poll()` returned an exit code right after the probe).
  Liveness is now a read-only ctypes `OpenProcess`/`GetExitCodeProcess` query.
- **`taskboard.py recover T{N}`** encodes the role-t0.md pre-recovery prose as
  the only legal code path: any fresh alive/heartbeat/task-mtime signal →
  `active` / reissue-target (relaunch refused); dead pid → `exited` (never an
  identity mismatch — fixes the P2-14 misclassification); stale-but-running
  pid → wait-then-recheck. Nothing ever kills. role-t0.md mandates the verb;
  hand-written Stop-Process/taskkill/Win32_Process matching is a named red
  flag; verify_t0_contract gates the wording.

### 2.5 UTF-8 output + bundled absolute paths (P2-6, F residuals) — commit c57babc

All 19 CLI entrypoints reconfigure stdout/stderr to UTF-8 via the new
`taskboard_console` helper (installed with the bundle); script-side
`subprocess.run` captures decode UTF-8 with replacement. Verified end to end:
the same command that printed `T1-�������޸�` through a pipe now prints
`T3-待执行`. Separately, every runtime-emitted command (next_cycle_command,
session-manifest health checks, decision/resume commands, subagent and
overnight hints) now uses bundled absolute script paths — the repo-relative
`python scripts/...` forms do not exist in target projects and were the
residual trigger for heartbeat finding F. verify_t0_contract gained
not-contains gates so relative emissions cannot return.

### 2.6 Progress without asking — commit 05977bd

Status questions and nudges were the largest block of illegitimate user
operations in the field metrics. Every supervisor iteration now overwrites
`.taskboard/t0/STATUS.md` with a six-line human view (goal, state, next
dispatch, queue counts, per-worker liveness, pending user action), labeled as
a generated lens so TASKBOARD filenames stay the only task state. The new
`--progress` flag prints one status line per iteration to stderr and the
generated supervisor tab enables it.

### 2.7 /taskboard-start slash entries (P2-5) — commit d0bc72d

The first thing a field user typed was `/taskboard_start` → Unknown command.
The bundle now ships `commands/taskboard-start.md` plus the underscore alias;
`sync-local-skill.ps1` installs them into `~/.claude/commands` (parameterized
for tests); the T0 ready confirmation prints the one-command entry.

### 2.8 Docs and pressure scenarios — commit 2a91fce

SKILL.md Red Flags gained the two field-captured rationalizations ("看板空了
这么久，loop 没意义了" and "先 kill 再说") with their machine-enforced
realities. tests/pressure gained `T0-kill-precheck.md` (recorded field FAIL as
baseline), and `worker-loop.md` now logs the 06-12/13 runtime recurrences and
the runtime fix. BACKLOG-v4.4.md no longer claims development is paused.

## 3. Verification

```text
python -m unittest                      -> 286 tests OK
python scripts/verify_t0_contract.py    -> passed
python scripts/verify_release_consistency.py -> passed for v4.5.38
bash scripts/package.sh                 -> dist/taskboard-dev-v4.5.38.{tar.gz,zip}
```

Packaging note: `command -v python3` in Git Bash resolved to the Windows
Store alias shim, which exits without running — package.sh now verifies a
python candidate actually executes before using it for the zip fallback.

SHA256:

- `taskboard-dev-v4.5.38.tar.gz`: `104993e0b255e52a2672c6c2f2596151de4b65002f4dd9f5d7727a0afaf739fa`
- `taskboard-dev-v4.5.38.zip`: `edcdd3b7d6ccc944e917d029ed918b6c2f88371ec78d762e0340f5f6384da3a3`

Runtime-level evidence (new): supervised worker loop and supervisor tab
scripts executed for real under stub agents; kill-probe regression test
proves the probe no longer terminates the probed process. RED evidence for
each fix is the recorded field failure (field-test-findings-2026-06.md) or a
reproduced failing test in this session (phantom stop gate; os.kill probe;
same-goal empty-board no-intake).

Pending: intent-level reruns of worker-loop and T0-kill-precheck were blocked
by subagent session limits on 2026-07-03; per tests/pressure/README.md the
runtime-level tests are the binding evidence for process-lifetime rules, but
the intent-level entries should be recorded at the next opportunity. A real
field run on v4.5.38 is the final acceptance (gold standard: user operations
≤2 per milestone, zero mechanism-debugging turns).

## 4. Field-findings scoreboard after this round

| Finding | Before | After |
|---------|--------|-------|
| P0-9 worker cancels own /loop | text rules only, recurring | machine-gated restart loop + resident supervisor rescue + runtime tests |
| P1-10 T0 kills active worker | prose pre-check, recurring | guarded `recover` verb (never kills) + red flag + contract gate |
| P2-14 exited process read as identity mismatch | ad-hoc PowerShell | `recover` classifies dead pid as `exited`; probe is read-only |
| F heartbeat bootstrap paths | generator fixed, runtime emissions leaked relative paths | all runtime emissions absolute + not-contains contract gates |
| P1-13 intake trigger string-compare | unfixed | board-state predicate + regression tests |
| P2-5 /taskboard_start unknown command | docs only | installed slash entries + ready-line prints entry |
| P2-6 GBK garbled console | PS1-only | UTF-8 stdout in all entrypoints + UTF-8 subprocess captures, verified |
| (new) phantom stop gate after goal intake | undiagnosed | intake-kind tasks excluded from stop-gate scan |
| (new) liveness probe kills on Windows | undiagnosed | ctypes read-only probe + regression test |

## 5. Known remaining work (next rounds)

- Doc-surface slimming per the 认知成本 diagnosis: SKILL.md ~780 lines is
  re-injected by every `/loop 2m` iteration; role-t0.md inlines 40–50 schema
  field names; doctrine is triplicated across SKILL.md / role-t0.md /
  taskboard-template.md. Needs its own pressure-tested pass plus size budgets
  in verify_release_consistency.
- Worker role files carry no loop/heartbeat/cold-resume rules of their own
  (workers get them only via generated target files); decide whether that is
  by design or a gap.
- role file headers still say "(v4.4)"; template retitles pending the doc pass.
- Intent-level pressure reruns for worker-loop and T0-kill-precheck.
- One real field run on v4.5.38 to close the loop.
