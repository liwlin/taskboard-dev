# DEVELOPMENT-RECORD v5.0.0 — subagent-first

2026-07-05. The largest subtraction in the project's history: native isolated
subagents become the ONLY worker backend; the entire terminal-worker machinery
is deleted. Plan: `docs/superpowers/plans/2026-07-04-taskboard-v5-subagent-first.md`.
The terminal architecture is permanently archived at tags `v4.5.38` / `v4.5.39`.

## 1. Deletion inventory (Task 6)

- Modules deleted: `taskboard_sessions.py`, `taskboard_watchdog.py`,
  `taskboard_overnight_field_run.py` (+ their test files).
- Verb surface deleted: `taskboard.py launch-probe` / `recover`;
  `--launcher` / `--agent-template` / terminal / inline modes; launch
  execution, launch lease, agent preflight, fallback launchers, assignment
  lease/ack tracking, session probe, process liveness (`process_is_alive`).
- Payload keys deleted: `session_probe`, `assignment*`,
  `planned/requested/executed_commands`, `suppressed_launches`,
  `fallback_launch_attempts`, `launch_probe`, `manual_launch_files`,
  `supervisor_launch_command`.
- Stall detection is mtime-only (`redispatch-role`); checkout-owner abandoned
  detection is lease-expiry only. Tests 265 → 200 at the subtraction commit.

## 2. Size ledger (before → after, lines)

| File | v4.5.39 | v5.0.0 |
|---|---|---|
| SKILL.md | 777 | 168 |
| references/role-t0.md | 272 | 145 |
| README.md | 466 | 68 |
| USER-MANUAL.md | 1213 | 98 |
| references/taskboard-template.md | 410 | 333 |
| scripts/verify_t0_contract.py | 1060 | 88 (997 → 30 assertions, five fixed classes) |
| scripts/*.py | 21 | 18 |

Size budgets are enforced by `verify_release_consistency.py` (SIZE_BUDGETS);
doc bloat now fails the release gate. The Red Flags corpus survived
byte-identical and gained two field-captured rows.

## 3. New in v5 (beyond the subtraction)

- Role agents with tool allowlists: `agents/taskboard-t1/t2/t3.md` installed
  to `~/.claude/agents`; taskboard-t2 has no Write/Edit. Dispatch prefers
  `subagent_type: taskboard-t{n}`.
- T2 mandatory cross-review: own adversarial pass + Codex (Bash: codex CLI)
  + superpowers:requesting-code-review, with an explicit degradation ladder
  (one rung at a time, never silently; silent degradation = review failure).
- Per-role workload sizing with role-specific parallelism levers: T1 sizes
  for parallel decomposition (disjoint Files, honest Depends/Wave), T0 fills
  the pipeline (safe-combination matrix), T2 schedules channels, T3 keeps the
  split/solo check. Self-spawn judgment for read-only children under the
  anti-laundering rule: children inherit every MUST NOT of their dispatcher.
- Dispatch life-cycle reliability trio (field-hardened): stop-before-retry
  (`stop_before_redispatch.prior_agent_id` in the retry payload), stale
  receipt rejection (`subagent done/fail --agent-id`), orphan surfacing
  (`dispatched_without_result` + `orphan_guidance` in plan). Plus ignition
  watch and the T0 context-budget watch (proactive HANDOFF at ~75-80%).

## 4. Field validation (2026-07-05, real project)

Full record: `field-test-findings-2026-07.md` (updates 1-14). A real
hardware milestone (web slider → physical servo lamp, UNIHIKER M10 + SIoT)
ran the complete pipeline with real agents: T1 design → T2 design review →
stop gate (Product decision, answered by the user) → T3 implementation →
dual-channel L2 code review (Codex invoked by T2 itself) → archive. The run
absorbed two power losses, one ignition failure, one zombie dual-writer
(board self-healed), and two user-corrected T0 boundary drifts - with zero
data loss and zero wrong verdicts. Authenticity gate PASSED with all
switches: `verify subagent --require-real-agent-ids --require-spawn-evidence
--require-result-evidence` → required=completed=[T1,T2,T3], failures=[].
16 findings recorded; every code-level finding is fixed in this release.
The planned scoreboard leftover-pipeline regression was superseded by this
strictly richer live-project validation.

## 5. Migration guide (v4.5.x → v5.0.0)

1. **Terminal workers are gone.** If you need the terminal backend, stay on
   tag `v4.5.38` or `v4.5.39` (or install those Releases); the main line no
   longer maintains it. Deleted verbs: `launch-probe`, `recover` (recovery
   is now `subagent fail` → `retry`, with stop-before-retry).
2. **Start a fresh session after upgrading.** Old sessions carry stale role
   knowledge (deleted verbs) AND cached agent definitions; both were
   observed live. In-place sync never retrofits a running session.
3. **Budget session limits for long milestones.** Account-level session
   limits are a real failure surface for the subagent backend; the designed
   response is the HANDOFF pause at a clean checkpoint plus cold resume in a
   fresh session - routine operation, not an incident. Long milestones are
   EXPECTED to span multiple T0 sessions.
4. **Never place a board in a cleanable directory** (e.g. Windows %TEMP%):
   the board's persistence promise is bounded by where it lives.

## 6. Gates at release

`python -m unittest` (192 tests), `python scripts/verify_t0_contract.py`,
`python scripts/verify_release_consistency.py` - all green. Package hashes
recorded below at packaging time.

Package SHA256:
- taskboard-dev-v5.0.0.tar.gz `4934911671a657eb725f55bb55741db199b9857a8ab90ba5155d518b38437edf`
- taskboard-dev-v5.0.0.zip `f34e44d27c861a681a30d2a1dcd990aaec7ab39eb9e7d591621bbc39dc051a60`
