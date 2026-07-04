# taskboard-dev v4.5.39 Development Record

Date: 2026-07-04

## Purpose

Hotfix release for the four defects captured in the first subagent-backend
field run (docs/records/field-test-findings-2026-07.md). Every fix follows
TDD (failing test first) per docs/superpowers/plans/2026-07-04-taskboard-v5-
subagent-first.md Phase 1. This is also the planned final feature-complete
baseline before the v5.0 subagent-first subtraction branches off.

## Changes

1. **Heartbeat text-mode crash（实测发现 §三.1，P0）**
   `taskboard_sessions.py heartbeat` without `--format json` crashed with
   `KeyError: 'state'` because the probe-shaped `format_text` ran on heartbeat
   payloads — the exact command embedded in every generated worker prompt,
   and the likely root cause of the historic "T1 never wrote heartbeats"
   findings (P1-3/F). Added `format_heartbeat_text` and a command-aware
   dispatch in `main()`. Test: `test_heartbeat_text_output_does_not_crash`.
   Note: a parallel user session (task_f1330460) was addressing the same
   defect; pre-check confirmed it had not landed on main, so the fix shipped
   here.

2. **STATUS.md BOM（实测发现 §三.4，P2）**
   `write_status_file` now writes `utf-8-sig`; PS 5.1 `Get-Content` decodes
   BOM-less UTF-8 as the locale code page and garbled the Chinese goal line.
   Test asserts the BOM bytes.

3. **Absolute `--root` in generated role commands（实测发现 §三.2，P1）**
   `build_session` (and the recovery path in `taskboard_sessions.py`) now
   embeds the quoted absolute project root in the cycle/alive/heartbeat
   commands. Terminal launches were safe via `Set-Location`; subagent prompts
   had no such bootstrap, so a T0 whose cwd was not the project root
   dispatched workers onto the wrong board. Contract needles updated in the
   same commit. Test: `test_generated_commands_embed_absolute_root`.

4. **`move --bump-version`（实测发现 §三.5，P2）**
   The revision round previously required a manual `git mv` to v2 before
   `move`. `taskboard.py move <task> <status> --bump-version` now increments
   the version during the validated rename and reports `version_bumped`.
   Test: `test_move_bump_version_renames_v1_to_v2`.

## Verification

```text
python -m unittest                            -> 289 tests OK
python scripts/verify_t0_contract.py          -> passed
python scripts/verify_release_consistency.py  -> passed for v4.5.39
bash scripts/package.sh                       -> dist/taskboard-dev-v4.5.39.{tar.gz,zip}
```

## SHA256

- `taskboard-dev-v4.5.39.tar.gz`: `97aa24e11d3a0f9782ba32757bc885512937e48f56cf9eedcf21a1b08107975e`
- `taskboard-dev-v4.5.39.zip`: `18d5eefcad605204ae6f7ad80acb0c6b4ce14e84d6fe868e21bc64a293afb172`
