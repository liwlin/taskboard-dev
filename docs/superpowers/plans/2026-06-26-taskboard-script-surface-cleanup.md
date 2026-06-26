# Taskboard Script Surface Cleanup Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reduce `scripts/` from a broad set of user-visible entry points to a smaller practical surface centered on real field-run usage.

**Architecture:** Keep the runtime control plane intact. Remove standalone demo/smoke entry points that primarily prove the framework to itself, and route remaining acceptance/readiness checks through `taskboard.py verify ...` so users and agents do not need to remember many script names.

**Tech Stack:** Python CLI scripts, PowerShell sync script, Bash package script, unittest.

---

### Cleanup Scope

**Delete standalone low-value entry points:**
- `scripts/taskboard_demo.py`
- `scripts/taskboard_e2e_smoke.py`
- `scripts/taskboard_cold_resume_smoke.py`
- `scripts/taskboard_t0_boundary_smoke.py`
- `scripts/taskboard_subagent_smoke.py`

**Keep core runtime entry points:**
- `scripts/taskboard.py`
- `scripts/taskboard_start.py`
- `scripts/taskboard_t0.py`
- `scripts/taskboard_loop.py`
- `scripts/taskboard_sessions.py`
- `scripts/taskboard_progress.py`

**Keep acceptance/readiness logic for now, but expose it through `taskboard.py verify`:**
- `cold-resume`
- `field`
- `overnight`
- `subagent`
- `readiness`
- `contract`
- `release`

### Execution Steps

- [x] Add `taskboard.py verify <suite>` dispatch for retained acceptance/readiness checks.
- [x] Remove deleted scripts from `scripts/package.sh`.
- [x] Delete direct tests for removed smoke/demo scripts.
- [x] Update contract verifier and readiness checks so they no longer require removed smoke/demo files.
- [x] Update README, USER-MANUAL, role-t0, and taskboard-template to document `taskboard.py verify ...` instead of standalone smoke/demo scripts.
- [x] Run targeted tests and release consistency checks.
- [x] Commit the cleanup as one narrow change.
