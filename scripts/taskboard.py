#!/usr/bin/env python3
"""Single TASKBOARD control-plane CLI.

This v4.5 facade keeps the existing v4.4 scripts working while giving T0 and
workers one compact command surface for deterministic board operations.
"""

from argparse import ArgumentParser
from pathlib import Path
import json
import os
import subprocess
import sys
import time
from typing import Optional

from taskboard_completion import report_completion
from taskboard_decide import record_decision
from taskboard_health import classify_liveness, report_health
from taskboard_loop import build_launch_probe, process_is_alive, validate_agent_preflight
from taskboard_next import ROLE_PRIORITY, STATUS_RE, discover_tasks, has_goal_complete_sentinel, select_task
from taskboard_sessions import read_session
from taskboard_stopgates import report_stop_gates
from taskboard_subagents import (
    subagent_ack_payload,
    subagent_next_payload,
    subagent_plan_payload,
    subagent_result_payload,
    subagent_retry_payload,
    subagent_status_payload,
)
from taskboard_t0 import DEFAULT_AGENT_TEMPLATE


VALID_ROLES = {"T0", "T1", "T2", "T3"}
VALID_STATUSES = {
    status
    for priorities in ROLE_PRIORITY.values()
    for _, status in priorities
}
VALID_STATUSES.update(
    {
        "T2-待审核代码-L1",
        "T2-待审核代码-L2",
        "T2-待审核代码-L3",
        "archive-完成",
        "archive-中止",
    }
)


def taskboard_dir(root: Path) -> Path:
    return root / "docs" / "taskboard"


def format_output(payload: dict[str, object], output_format: str) -> str:
    if output_format == "json":
        return json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return "\n".join(f"{key}={value}" for key, value in payload.items())


def next_payload(root: Path, role: str) -> dict[str, object]:
    selected_role, status, task, reason = select_task(role, root)
    return {
        "kind": "taskboard-next",
        "role": selected_role,
        "status": status,
        "task": task.path.name if task is not None else "none",
        "reason": reason,
    }


def status_payload(root: Path, stale_minutes: int, goal: Optional[str]) -> dict[str, object]:
    queue_health = report_health(root, stale_minutes, goal)
    return {
        "kind": "taskboard-status",
        "queue_health": queue_health,
        "stop_gates": report_stop_gates(root),
        "completion": report_completion(root),
        "next": queue_health.get("next", next_payload(root, "T0")),
    }


def stall_payload(root: Path, minutes: int, goal: Optional[str]) -> dict[str, object]:
    health = report_health(root, minutes, goal)
    stalled = health.get("stalled_tasks", [])
    stalled_list = stalled if isinstance(stalled, list) else []
    return {
        "kind": "taskboard-stall",
        "minutes": minutes,
        "stalled_count": len(stalled_list),
        "stalled_tasks": stalled_list,
        "actions": health.get("actions", []),
        "boundary": "taskboard stall is read-only; it does not execute worker tasks.",
    }


def alive_payload(root: Path, role: str) -> dict[str, object]:
    normalized_role = role.upper()
    if normalized_role not in VALID_ROLES:
        raise ValueError(f"invalid role: {role}")
    path = root / ".taskboard" / "alive" / normalized_role
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    return {
        "kind": "taskboard-alive",
        "role": normalized_role,
        "path": str(path),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def cycle_payload(root: Path, role: str, sleep_seconds: int, gate: bool = False) -> dict[str, object]:
    normalized_role = role.upper()
    if normalized_role not in {"T1", "T2", "T3"}:
        raise ValueError(f"invalid worker role: {role}")
    liveness = alive_payload(root, normalized_role)
    next_item = next_payload(root, normalized_role)
    if has_goal_complete_sentinel(root) and next_item.get("task") == "none":
        action = "exit-goal-complete"
        should_exit = True
    elif next_item.get("status") == "idle" and next_item.get("task") == "none":
        action = "idle-recheck"
        should_exit = False
    else:
        action = "work"
        should_exit = False
    payload: dict[str, object] = {
        "kind": "taskboard-worker-cycle",
        "role": normalized_role,
        "liveness": liveness,
        "next": next_item,
        "action": action,
        "should_exit": should_exit,
        "recheck_after_seconds": max(0, sleep_seconds),
        "next_cycle_command": (
            f'python "{Path(__file__).resolve()}" --root . cycle {normalized_role} '
            f"--sleep-seconds {max(0, sleep_seconds)}"
        ),
        "boundary": (
            "worker cycle is role-local; empty queue is not completion unless "
            "the goal-complete sentinel is present."
        ),
    }
    if gate and should_exit:
        # Machine-decidable exit gate for supervised launch loops: exit code 10
        # means the goal-complete sentinel is present and this role queue is empty.
        payload["_exit_code"] = 10
    return payload


def recover_payload(root: Path, role: str, stale_minutes: int) -> dict[str, object]:
    """Guarded worker recovery verdict. Never kills a process.

    Encodes the pre-recovery checks that were previously prose in role-t0.md:
    any fresh activity signal refuses recovery; an absent process is classified
    as exited (never as an identity mismatch); a stale-but-running worker gets a
    wait-and-recheck window before relaunch is allowed.
    """
    normalized_role = role.upper()
    if normalized_role not in {"T1", "T2", "T3"}:
        raise ValueError(f"invalid worker role: {role}")
    if stale_minutes < 0:
        raise ValueError("--stale-minutes must be >= 0")
    now = time.time()
    stale_seconds = stale_minutes * 60

    alive = classify_liveness(root, normalized_role, stale_minutes, now)
    session = read_session(root, normalized_role) or {}
    try:
        last_seen = float(session.get("last_seen", 0) or 0)
    except (TypeError, ValueError):
        last_seen = 0
    heartbeat_age_seconds = int(max(0, now - last_seen)) if last_seen else None
    pid = session.get("pid")

    task_age_seconds = None
    for task in discover_tasks(root):
        if task.role != normalized_role:
            continue
        age = int(max(0, now - task.path.stat().st_mtime))
        task_age_seconds = age if task_age_seconds is None else min(task_age_seconds, age)

    fresh_signals = []
    if alive.get("state") == "alive":
        fresh_signals.append("alive-marker")
    if heartbeat_age_seconds is not None and heartbeat_age_seconds < stale_seconds:
        fresh_signals.append("session-heartbeat")
    if task_age_seconds is not None and task_age_seconds < stale_seconds:
        fresh_signals.append("task-mtime")

    pid_state = "unknown"
    if pid is not None:
        pid_state = "running" if process_is_alive(pid) else "exited"

    if fresh_signals:
        state = "active"
        action = "reissue-target"
    elif pid_state == "running":
        state = "stale-but-running"
        action = "wait-then-recheck"
    else:
        state = "exited" if pid_state == "exited" else "stale"
        action = "relaunch"

    launch_script = root / ".taskboard" / "targets" / f"taskboard-{normalized_role}.launch.ps1"
    return {
        "kind": "taskboard-recover",
        "role": normalized_role,
        "state": state,
        "action": action,
        "relaunch_allowed": action == "relaunch",
        "fresh_signals": fresh_signals,
        "evidence": {
            "alive_state": alive.get("state"),
            "alive_age_minutes": alive.get("age_minutes"),
            "heartbeat_age_seconds": heartbeat_age_seconds,
            "task_age_seconds": task_age_seconds,
            "pid": pid,
            "pid_state": pid_state,
        },
        "stale_minutes": stale_minutes,
        "recheck_after_seconds": 30 if action == "wait-then-recheck" else 0,
        "launch_script": str(launch_script) if launch_script.exists() else "",
        "boundary": (
            "taskboard recover never kills a process: an absent process is state=exited, "
            "not an identity mismatch; recovery means relaunching the worker terminal. "
            "Hand-written Stop-Process/taskkill/Win32_Process matching is a red flag."
        ),
    }


def launch_probe_payload(
    root: Path,
    launcher: str,
    agent_template: str,
    agent_preflight_enabled: bool,
    agent_preflight_command: Optional[str],
) -> dict[str, object]:
    del root
    try:
        agent_preflight = validate_agent_preflight(
            agent_template,
            launcher != "none",
            launcher,
            agent_preflight_enabled,
            agent_preflight_command,
        )
    except ValueError as exc:
        agent_preflight = {
            "enabled": agent_preflight_enabled,
            "state": "config-error",
            "reason": "agent-preflight-config-error",
            "command": agent_preflight_command or agent_template or "",
            "error": str(exc),
        }
        return {
            "kind": "taskboard-launch-probe",
            "state": "config-error",
            "launcher": launcher,
            "agent_preflight": agent_preflight,
            "recommended_backend": "fix-config",
            "reason": "agent-preflight-config-error",
            "user_action": "Fix the T0 launcher or agent-template configuration before starting workers.",
            "boundary": (
                "T0 launch probe is read-only; fix T0 configuration, and do not ask "
                "the user to manage T1/T2/T3 directly."
            ),
        }

    return build_launch_probe(launcher, agent_preflight)


def parse_task_name(task_name: str) -> tuple[str, str, str]:
    match = STATUS_RE.match(task_name)
    if not match:
        raise ValueError(f"invalid TASKBOARD task name: {task_name}")
    task_id, version, status = match.groups()
    return task_id, version, status


def validate_status(status: str) -> None:
    if status not in VALID_STATUSES:
        raise ValueError(f"invalid status: {status}")


def move_target_name(task_name: str, new_status: str, bump_version: bool = False) -> str:
    task_id, version, _ = parse_task_name(task_name)
    if bump_version:
        version = str(int(version) + 1)
    if new_status.startswith("archive-"):
        archive_status = new_status.removeprefix("archive-")
        return f"{task_id}.v{version}.{archive_status}.md"
    return f"{task_id}.v{version}.{new_status}.md"


def move_target_path(root: Path, source: Path, task_name: str, new_status: str, bump_version: bool = False) -> Path:
    target_name = move_target_name(task_name, new_status, bump_version)
    if new_status.startswith("archive-"):
        return taskboard_dir(root) / "archive" / target_name
    return source.with_name(target_name)


def append_history(root: Path, task_id: str, old_name: str, new_name: str, note: str) -> Path:
    history_dir = taskboard_dir(root) / "history"
    history_dir.mkdir(parents=True, exist_ok=True)
    history = history_dir / f"{task_id}.history.md"
    entry = [
        "",
        f"## {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} taskboard move",
        "",
        f"- From: `{old_name}`",
        f"- To: `{new_name}`",
    ]
    if note.strip():
        entry.append(f"- Note: {note.strip()}")
    entry.append("")
    existing = history.read_text(encoding="utf-8") if history.exists() else f"# {task_id} history\n"
    history.write_text(existing.rstrip() + "\n".join(entry), encoding="utf-8")
    return history


def move_payload(root: Path, task_name: str, new_status: str, note: str = "", bump_version: bool = False) -> dict[str, object]:
    validate_status(new_status)
    task_id, _, old_status = parse_task_name(task_name)
    source = taskboard_dir(root) / task_name
    if not source.exists():
        raise ValueError(f"task not found: {task_name}")
    target = move_target_path(root, source, task_name, new_status, bump_version)
    target_name = target.name
    if target.exists():
        raise ValueError(f"move target already exists: {target_name}")

    target.parent.mkdir(parents=True, exist_ok=True)
    source.rename(target)
    now = time.time()
    os.utime(target, (now, now))
    history = append_history(root, task_id, task_name, target_name, note)
    return {
        "kind": "taskboard-move",
        "task_id": task_id,
        "from": task_name,
        "from_status": old_status,
        "to": target_name,
        "to_status": new_status,
        "version_bumped": bump_version,
        "history": str(history),
        "boundary": "taskboard move validates status, renames the task, appends history, and touches mtime.",
    }


def run_script_payload(root: Path, script_name: str, script_args: list[str]) -> tuple[int, dict[str, object]]:
    command = [
        sys.executable,
        str(Path(__file__).resolve().parent / script_name),
        "--root",
        str(root),
        "--format",
        "json",
        *script_args,
    ]
    result = subprocess.run(
        command,
        cwd=root,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        payload = {
            "kind": "taskboard-verify-subprocess",
            "state": "failed",
            "script": script_name,
            "returncode": result.returncode,
            "output": result.stdout,
        }
    return result.returncode, payload


def run_plain_script(root: Path, script_name: str, script_args: list[str]) -> tuple[int, dict[str, object]]:
    command = [
        sys.executable,
        str(Path(__file__).resolve().parent / script_name),
        *script_args,
    ]
    result = subprocess.run(
        command,
        cwd=root,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )
    return result.returncode, {
        "kind": "taskboard-verify-subprocess",
        "state": "passed" if result.returncode == 0 else "failed",
        "script": script_name,
        "returncode": result.returncode,
        "output": result.stdout.strip(),
    }


def verify_payload(root: Path, suite: str, args) -> dict[str, object]:
    if suite == "cold-resume":
        exit_code, payload = run_script_payload(root, "taskboard_cold_resume_acceptance.py", [])
    elif suite == "field":
        script_args = []
        for role in args.role:
            script_args.extend(["--role", role])
        exit_code, payload = run_script_payload(root, "taskboard_live_milestone_acceptance.py", script_args)
    elif suite == "subagent":
        script_args = []
        for role in args.role:
            script_args.extend(["--role", role])
        if args.require_real_agent_ids:
            script_args.append("--require-real-agent-ids")
        if args.require_spawn_evidence:
            script_args.append("--require-spawn-evidence")
        if args.require_result_evidence:
            script_args.append("--require-result-evidence")
        exit_code, payload = run_script_payload(root, "taskboard_subagent_acceptance.py", script_args)
    elif suite == "readiness":
        exit_code, payload = run_script_payload(root, "taskboard_framework_readiness.py", [])
    elif suite == "overnight":
        script_args = [args.overnight_command]
        if args.min_elapsed_seconds is not None:
            script_args.extend(["--min-elapsed-seconds", str(args.min_elapsed_seconds)])
        if args.run_id:
            script_args.extend(["--run-id", args.run_id])
        if args.force:
            script_args.append("--force")
        if args.goal:
            script_args.extend(["--goal", args.goal])
        exit_code, payload = run_script_payload(root, "taskboard_overnight_field_run.py", script_args)
    elif suite == "contract":
        exit_code, payload = run_plain_script(root, "verify_t0_contract.py", [])
    elif suite == "release":
        exit_code, payload = run_plain_script(root, "verify_release_consistency.py", [])
    else:
        raise ValueError(f"unknown verify suite: {suite}")

    return {
        "kind": "taskboard-verify",
        "suite": suite,
        "root": str(root),
        "state": "passed" if exit_code == 0 else "failed",
        "exit_code": exit_code,
        "payload": payload,
        "_exit_code": exit_code,
    }


def build_parser() -> ArgumentParser:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Project root containing docs/taskboard")
    parser.add_argument("--format", choices=("text", "json"), default="text")
    subparsers = parser.add_subparsers(dest="command", required=True)

    next_parser = subparsers.add_parser("next", help="Select the next task for a role")
    next_parser.add_argument("role", choices=sorted(ROLE_PRIORITY))

    status_parser = subparsers.add_parser("status", help="Show T0 board status")
    status_parser.add_argument("--stale-minutes", type=int, default=30)
    status_parser.add_argument("--goal")

    stall_parser = subparsers.add_parser("stall", help="Report stalled tasks")
    stall_parser.add_argument("--minutes", type=int, default=30)
    stall_parser.add_argument("--goal")

    alive_parser = subparsers.add_parser("alive", help="Touch a role liveness marker")
    alive_parser.add_argument("role")

    cycle_parser = subparsers.add_parser("cycle", help="Touch liveness and choose the worker's next loop action")
    cycle_parser.add_argument("role", choices=("T1", "T2", "T3"))
    cycle_parser.add_argument("--sleep-seconds", type=int, default=120)
    cycle_parser.add_argument(
        "--gate",
        action="store_true",
        help="Exit with code 10 when the goal-complete sentinel is present and this role queue is empty",
    )

    recover_parser = subparsers.add_parser(
        "recover",
        help="Guarded worker recovery verdict: refuse when active, classify exited pids, never kill",
    )
    recover_parser.add_argument("role", choices=("T1", "T2", "T3"))
    recover_parser.add_argument("--stale-minutes", type=int, default=10)

    launch_probe_parser = subparsers.add_parser("launch-probe", help="Probe T0 worker backend readiness")
    launch_probe_parser.add_argument("--launcher", default="windows-terminal")
    launch_probe_parser.add_argument("--agent-template", default=DEFAULT_AGENT_TEMPLATE)
    launch_probe_parser.add_argument("--agent-preflight-command")
    launch_probe_parser.add_argument("--no-agent-preflight", action="store_true")

    decide_parser = subparsers.add_parser("decide", help="Record a T0 stop-gate decision")
    decide_parser.add_argument("task")
    decide_parser.add_argument("--answer", required=True)
    decide_parser.add_argument("--resume-status", default="T1-方案需修改")

    move_parser = subparsers.add_parser("move", help="Validate and move a task to a new status")
    move_parser.add_argument("task")
    move_parser.add_argument("status")
    move_parser.add_argument("--note", default="")
    move_parser.add_argument(
        "--bump-version",
        action="store_true",
        help="Increment the task version during the rename (T1 revision rounds: v1 -> v2)",
    )

    verify_parser = subparsers.add_parser("verify", help="Run consolidated TASKBOARD verification suites")
    verify_subparsers = verify_parser.add_subparsers(dest="verify_suite", required=True)
    verify_subparsers.add_parser("cold-resume", help="Verify real cold-resume evidence")
    verify_subparsers.add_parser("field", help="Verify real milestone field-run evidence").add_argument(
        "--role",
        action="append",
        choices=("T1", "T2", "T3"),
        default=[],
        help="Required worker role; defaults to T1/T2/T3",
    )
    verify_subagent = verify_subparsers.add_parser("subagent", help="Verify native-subagent field evidence")
    verify_subagent.add_argument("--role", action="append", choices=("T1", "T2", "T3"), default=[])
    verify_subagent.add_argument("--require-real-agent-ids", action="store_true")
    verify_subagent.add_argument("--require-spawn-evidence", action="store_true")
    verify_subagent.add_argument("--require-result-evidence", action="store_true")
    verify_subparsers.add_parser("readiness", help="Summarize framework readiness gates")
    verify_overnight = verify_subparsers.add_parser("overnight", help="Run overnight field-run recorder")
    verify_overnight.add_argument("overnight_command", choices=("status", "start", "resume", "verify"), nargs="?", default="status")
    verify_overnight.add_argument("--min-elapsed-seconds", type=int)
    verify_overnight.add_argument("--run-id", default="")
    verify_overnight.add_argument("--force", action="store_true")
    verify_overnight.add_argument("--goal", default="")
    verify_subparsers.add_parser("contract", help="Run the T0 contract verifier")
    verify_subparsers.add_parser("release", help="Run release/install consistency verification")

    subagent_parser = subparsers.add_parser("subagent", help="Manage T0 native-subagent dispatch records")
    subagent_subparsers = subagent_parser.add_subparsers(dest="subagent_command", required=True)
    subagent_subparsers.add_parser("status", help="Show native-subagent dispatch status")
    subagent_subparsers.add_parser("next", help="Return the next pending native-subagent prompt")
    subagent_subparsers.add_parser("plan", help="Return the next T0 native-subagent control action")
    subagent_ack = subagent_subparsers.add_parser("ack", help="Record a native-subagent dispatch")
    subagent_ack.add_argument("--role", required=True)
    subagent_ack.add_argument("--agent-id", required=True)
    subagent_ack.add_argument("--spawn-tool", default="")
    subagent_ack.add_argument("--agent-nickname", default="")
    subagent_ack.add_argument("--note", default="")
    subagent_done = subagent_subparsers.add_parser("done", help="Record a completed native subagent")
    subagent_done.add_argument("--role", required=True)
    subagent_done.add_argument("--summary", default="")
    subagent_done.add_argument("--result-tool", default="")
    subagent_done.add_argument("--result-status", default="")
    subagent_fail = subagent_subparsers.add_parser("fail", help="Record a failed native subagent")
    subagent_fail.add_argument("--role", required=True)
    subagent_fail.add_argument("--summary", default="")
    subagent_fail.add_argument("--result-tool", default="")
    subagent_fail.add_argument("--result-status", default="")
    subagent_retry = subagent_subparsers.add_parser("retry", help="Return a failed native subagent role to pending")
    subagent_retry.add_argument("--role", required=True)
    subagent_retry.add_argument("--note", default="")
    return parser


def run(args) -> dict[str, object]:
    root = Path(args.root).resolve()
    if args.command == "next":
        return next_payload(root, args.role)
    if args.command == "status":
        return status_payload(root, args.stale_minutes, args.goal)
    if args.command == "stall":
        return stall_payload(root, args.minutes, args.goal)
    if args.command == "alive":
        return alive_payload(root, args.role)
    if args.command == "cycle":
        return cycle_payload(root, args.role, args.sleep_seconds, args.gate)
    if args.command == "recover":
        return recover_payload(root, args.role, args.stale_minutes)
    if args.command == "launch-probe":
        return launch_probe_payload(
            root,
            args.launcher,
            args.agent_template,
            not args.no_agent_preflight,
            args.agent_preflight_command,
        )
    if args.command == "decide":
        return record_decision(root, args.answer, args.task, args.resume_status)
    if args.command == "move":
        return move_payload(root, args.task, args.status, args.note, args.bump_version)
    if args.command == "verify":
        if args.verify_suite in {"field", "subagent"} and not args.role:
            args.role = ["T1", "T2", "T3"]
        return verify_payload(root, args.verify_suite, args)
    if args.command == "subagent":
        if args.subagent_command == "status":
            return subagent_status_payload(root)
        if args.subagent_command == "next":
            return subagent_next_payload(root)
        if args.subagent_command == "plan":
            return subagent_plan_payload(root)
        if args.subagent_command == "ack":
            return subagent_ack_payload(
                root,
                args.role,
                args.agent_id,
                args.note,
                args.spawn_tool,
                args.agent_nickname,
            )
        if args.subagent_command == "done":
            return subagent_result_payload(
                root,
                args.role,
                "completed",
                args.summary,
                args.result_tool,
                args.result_status,
            )
        if args.subagent_command == "fail":
            return subagent_result_payload(
                root,
                args.role,
                "failed",
                args.summary,
                args.result_tool,
                args.result_status,
            )
        if args.subagent_command == "retry":
            return subagent_retry_payload(root, args.role, args.note)
    raise ValueError(f"unknown command: {args.command}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        payload = run(args)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    exit_code = int(payload.pop("_exit_code", 0)) if "_exit_code" in payload else 0
    print(format_output(payload, args.format))
    return exit_code


if __name__ == "__main__":
    from taskboard_console import configure_utf8_output

    configure_utf8_output()
    raise SystemExit(main())
