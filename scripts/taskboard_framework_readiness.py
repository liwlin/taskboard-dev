#!/usr/bin/env python3
"""Audit taskboard-dev readiness against the T0-managed automation goal."""

from argparse import ArgumentParser
from pathlib import Path
import json
import sys
from typing import Optional


BOUNDARY = (
    "T0 manager-only framework readiness audit: inspect repo evidence and remaining field gaps; "
    "do not execute T1/T2/T3 development, review, verification, or commit work."
)


def read_text(root: Path, relative: str) -> str:
    path = root / relative
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return ""


def path_exists(root: Path, relative: str) -> bool:
    return (root / relative).exists()


def contains(root: Path, relative: str, needle: str) -> bool:
    return needle in read_text(root, relative)


def read_json(root: Path, relative: str) -> dict[str, object]:
    path = root / relative
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def build_check(
    check_id: str,
    title: str,
    requirements: list[tuple[str, bool]],
    evidence: list[str],
    remediation: str,
) -> dict[str, object]:
    missing = [name for name, passed in requirements if not passed]
    return {
        "id": check_id,
        "title": title,
        "state": "passed" if not missing else "missing",
        "missing": missing,
        "evidence": evidence if not missing else [],
        "remediation": "" if not missing else remediation,
    }


def overnight_field_run_requirements(root: Path) -> list[tuple[str, bool]]:
    marker = read_json(root, ".taskboard/t0/overnight-field-run.json")
    resume = marker.get("resume", {})
    resume_payload = resume if isinstance(resume, dict) else {}
    verification = marker.get("verification", {})
    verification_payload = verification if isinstance(verification, dict) else {}
    elapsed = int(resume_payload.get("elapsed_seconds") or 0)
    minimum = int(resume_payload.get("min_elapsed_seconds") or 28800)
    return [
        ("taskboard_overnight_field_run.py exists", path_exists(root, "scripts/taskboard_overnight_field_run.py")),
        ("overnight field-run marker exists", bool(marker)),
        ("marker kind is taskboard-overnight-field-run", marker.get("kind") == "taskboard-overnight-field-run"),
        ("marker state is passed", marker.get("state") == "passed"),
        ("resume cold acceptance passed", resume_payload.get("cold_resume_acceptance_state") == "passed"),
        ("live milestone acceptance passed", verification_payload.get("live_milestone_acceptance_state") == "passed"),
        ("elapsed_seconds meets marker minimum", elapsed >= minimum),
    ]


def native_subagent_field_run_requirements(root: Path) -> list[tuple[str, bool]]:
    try:
        from taskboard_subagent_acceptance import collect_acceptance
    except ImportError:
        return [
            ("taskboard_subagent_acceptance.py exists", path_exists(root, "scripts/taskboard_subagent_acceptance.py")),
            ("native subagent acceptance can be imported", False),
            ("real native subagent acceptance passed", False),
        ]

    payload = collect_acceptance(
        root,
        ["T1", "T2", "T3"],
        require_real_agent_ids=True,
        require_spawn_evidence=True,
        require_result_evidence=True,
    )
    completed_roles = payload.get("completed_roles", [])
    completed = completed_roles if isinstance(completed_roles, list) else []
    failures = payload.get("failures", [])
    failure_list = failures if isinstance(failures, list) else []
    return [
        ("taskboard_subagent_acceptance.py exists", path_exists(root, "scripts/taskboard_subagent_acceptance.py")),
        ("native subagent fallback packet exists", bool(read_json(root, ".taskboard/t0/subagent-fallback.json"))),
        ("native subagent dispatch state exists", bool(read_json(root, ".taskboard/t0/subagents.json"))),
        ("T1/T2/T3 completed by recorded subagents", set(completed) >= {"T1", "T2", "T3"}),
        ("real native subagent acceptance passed", payload.get("state") == "passed" and not failure_list),
    ]


def collect_readiness(root: Path) -> dict[str, object]:
    root = root.resolve()
    checks = [
        build_check(
            "one-command-t0-entry",
            "User gives one goal to T0 through one command",
            [
                ("taskboard_start.py exists", path_exists(root, "scripts/taskboard_start.py")),
                ("README documents taskboard_start.py --goal", contains(root, "README.md", "taskboard_start.py --goal")),
                ("starter tests cover auto mode", contains(root, "tests/test_taskboard_start.py", "test_starter_auto_mode_runs_until_completion_by_default")),
            ],
            ["taskboard_start.py --goal", "auto_mode", "starter_mode"],
            "Restore taskboard_start.py, auto-mode tests, and user docs for the one-command T0 entry.",
        ),
        build_check(
            "t0-manager-only-boundary",
            "T0 is a manager and does not perform worker tasks",
            [
                ("role-t0 manager boundary exists", contains(root, "references/role-t0.md", "T0 is manager")),
                ("T0 contract verifier exists", path_exists(root, "scripts/verify_t0_contract.py")),
                ("unified contract verify entry exists", contains(root, "scripts/taskboard.py", 'suite == "contract"')),
            ],
            ["T0 manager-only", "verify_t0_contract.py", "taskboard.py verify contract"],
            "Restore role-t0 boundary text and the T0 contract verification entry.",
        ),
        build_check(
            "automatic-worker-management",
            "T0 manages T1/T2/T3 assignment, liveness, recovery, and progress",
            [
                ("loop supervisor exists", path_exists(root, "scripts/taskboard_loop.py")),
                ("session heartbeat exists", path_exists(root, "scripts/taskboard_sessions.py")),
                ("watchdog exists", path_exists(root, "scripts/taskboard_watchdog.py")),
                ("progress reports no user worker management", contains(root, "scripts/taskboard_progress.py", "No user action required")),
                ("assignment recovery tests exist", contains(root, "tests/test_taskboard_progress.py", "test_progress_surfaces_assignment_recovery_without_user_role_management")),
            ],
            ["taskboard_loop.py", "taskboard_sessions.py", "taskboard_watchdog.py", "No user action required"],
            "Restore T0 loop/session/watchdog/progress recovery behavior and tests.",
        ),
        build_check(
            "backend-selection-and-fallback",
            "T0 can choose terminal or native-subagent backend without user-managed workers",
            [
                ("launch probe exists", contains(root, "scripts/taskboard.py", "taskboard-launch-probe")),
                ("subagent fallback exists", path_exists(root, "scripts/taskboard_subagents.py")),
                ("subagent acceptance exists", path_exists(root, "scripts/taskboard_subagent_acceptance.py")),
                ("unified subagent verify entry exists", contains(root, "scripts/taskboard.py", 'suite == "subagent"')),
                ("backend docs exist", contains(root, "README.md", "launch_probe_recommended_backend")),
            ],
            ["taskboard-launch-probe", "taskboard_subagents.py", "taskboard.py verify subagent"],
            "Restore launch-probe and native-subagent fallback scripts, tests, and docs.",
        ),
        build_check(
            "cross-day-cold-resume",
            "Fresh next-day workers recover topic from board state",
            [
                ("progress readiness exists", contains(root, "scripts/taskboard_progress.py", "cold_resume_readiness")),
                ("field cold acceptance exists", path_exists(root, "scripts/taskboard_cold_resume_acceptance.py")),
                ("unified cold-resume verify entry exists", contains(root, "scripts/taskboard.py", 'suite == "cold-resume"')),
                ("cold acceptance tests exist", contains(root, "tests/test_taskboard_cold_resume_acceptance.py", "test_acceptance_passes_with_real_t0_progress_and_cold_resume_evidence")),
                ("docs explain board-first resume", contains(root, "README.md", "Cross-day cold resume")),
            ],
            ["taskboard.py verify cold-resume", "taskboard_cold_resume_acceptance.py", "cold_resume_readiness"],
            "Restore cold-resume progress readiness, field acceptance, and docs.",
        ),
        build_check(
            "field-acceptance-gates",
            "Real field claims are gated separately from smoke tests",
            [
                ("live milestone acceptance exists", path_exists(root, "scripts/taskboard_live_milestone_acceptance.py")),
                ("cold resume acceptance exists", path_exists(root, "scripts/taskboard_cold_resume_acceptance.py")),
                ("native subagent acceptance exists", path_exists(root, "scripts/taskboard_subagent_acceptance.py")),
                ("live acceptance rejects placeholders", contains(root, "tests/test_taskboard_live_milestone_acceptance.py", "test_acceptance_rejects_smoke_placeholders_and_checkout_conflict")),
            ],
            ["taskboard_live_milestone_acceptance.py", "taskboard_cold_resume_acceptance.py", "taskboard_subagent_acceptance.py"],
            "Restore real-evidence acceptance gates and placeholder rejection tests.",
        ),
        build_check(
            "release-and-installation-consistency",
            "Release package and installed skill stay consistent",
            [
                ("package includes cold acceptance", contains(root, "scripts/package.sh", "taskboard_cold_resume_acceptance.py")),
                ("package includes overnight field-run recorder", contains(root, "scripts/package.sh", "taskboard_overnight_field_run.py")),
                ("sync script exists", path_exists(root, "scripts/sync-local-skill.ps1")),
                ("release consistency verifier exists", path_exists(root, "scripts/verify_release_consistency.py")),
                ("T0 contract verifier exists", path_exists(root, "scripts/verify_t0_contract.py")),
            ],
            ["package.sh", "sync-local-skill.ps1", "verify_release_consistency.py", "verify_t0_contract.py"],
            "Restore package manifest, sync script, and release/T0 contract verifiers.",
        ),
        build_check(
            "real-overnight-field-run",
            "Actual overnight worker terminals are closed and reopened successfully",
            overnight_field_run_requirements(root),
            [
                "taskboard_overnight_field_run.py",
                ".taskboard/t0/overnight-field-run.json",
                "taskboard_cold_resume_acceptance.py",
                "taskboard_live_milestone_acceptance.py",
            ],
            (
                "Run a real project overnight test: start T0, let it assign a worker TASK, close/reopen "
                "worker terminals the next day, run taskboard_overnight_field_run.py resume, then complete "
                "the milestone and run taskboard_overnight_field_run.py verify."
            ),
        ),
        build_check(
            "real-native-subagent-field-run",
            "Actual T0-managed native subagents complete T1/T2/T3 with recorded receipts",
            native_subagent_field_run_requirements(root),
            [
                "taskboard_subagent_acceptance.py --require-real-agent-ids --require-spawn-evidence --require-result-evidence",
                ".taskboard/t0/subagent-fallback.json",
                ".taskboard/t0/subagents.json",
            ],
            (
                "Run a real native-subagent backend field test: let T0 generate a current-goal fallback packet, "
                "dispatch T1/T2/T3 through the client's native subagent tool, record ack/done receipts, then run "
                "taskboard_subagent_acceptance.py with real-agent, spawn, and result evidence requirements."
            ),
        ),
    ]
    remaining_gaps = []
    for check in checks:
        if check.get("state") == "passed":
            continue
        if check.get("id") == "real-overnight-field-run":
            remaining_gaps.append("real overnight field run")
            continue
        if check.get("id") == "real-native-subagent-field-run":
            remaining_gaps.append("real native-subagent field run")
            continue
        remaining_gaps.extend(str(missing) for missing in check.get("missing", []))
    passed_count = sum(1 for check in checks if check.get("state") == "passed")
    return {
        "kind": "taskboard-framework-readiness",
        "state": "ready" if not remaining_gaps else "field-verification-required",
        "goal_complete": not remaining_gaps,
        "root": str(root),
        "passed_count": passed_count,
        "check_count": len(checks),
        "remaining_gaps": remaining_gaps,
        "checks": checks,
        "boundary": BOUNDARY,
    }


def format_text(payload: dict[str, object]) -> str:
    lines = [
        f"state={payload['state']}",
        f"goal_complete={payload['goal_complete']}",
        f"passed_count={payload['passed_count']}",
        f"check_count={payload['check_count']}",
        f"boundary={payload['boundary']}",
    ]
    for gap in payload["remaining_gaps"]:
        lines.append(f"gap={gap}")
    for check in payload["checks"]:
        lines.append(f"check={check['id']} state={check['state']}")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Repository root to audit")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)

    payload = collect_readiness(Path(args.root))
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(format_text(payload))
    return 0


if __name__ == "__main__":
    from taskboard_console import configure_utf8_output

    configure_utf8_output()
    raise SystemExit(main())
