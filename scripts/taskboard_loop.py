#!/usr/bin/env python3
"""Run the T0 supervisor loop without doing worker tasks."""

from argparse import ArgumentParser
from pathlib import Path
import os
import json
import socket
import sys
import time
from typing import Optional

from taskboard_health import report_health
from taskboard_stopgates import report_stop_gates
from taskboard_subagents import subagent_ack_payload, subagent_plan_payload, subagent_result_payload
from taskboard_t0 import (
    build_backend,
    build_subagent_prompts,
    default_target_dir,
    dispatch,
    read_goal,
    write_runtime_goal,
)


T0_BOUNDARY = (
    "T0 supervisor-only: combine queue health and dispatch; dispatch isolated "
    "T1/T2/T3 subagents when work is available, but do not perform design, review, "
    "implementation, verification, or commit work in T0."
)


def default_checkout_owner_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "checkout-owner.json"


def default_checkout_owner_id() -> str:
    return f"taskboard-t0:{socket.gethostname()}:{os.getpid()}"


def load_native_receipt_json(raw: Optional[str], label: str) -> Optional[dict[str, object]]:
    if raw is None or raw == "":
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid {label} JSON: {exc}") from exc
    if not isinstance(payload, dict):
        raise ValueError(f"{label} JSON must be an object")
    return payload


def load_native_receipt_file(path: Optional[str], label: str) -> Optional[dict[str, object]]:
    if not path:
        return None
    receipt_path = Path(path).resolve()
    try:
        raw = receipt_path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise ValueError(f"cannot read {label} file: {receipt_path}: {exc}") from exc
    return load_native_receipt_json(raw, label)


def choose_native_receipt(
    raw_json: Optional[str],
    file_path: Optional[str],
    label: str,
    json_flag: str,
    file_flag: str,
) -> Optional[dict[str, object]]:
    if raw_json and file_path:
        raise ValueError(f"use either {json_flag} or {file_flag}, not both")
    return load_native_receipt_json(raw_json, label) or load_native_receipt_file(file_path, label)


def read_checkout_owner(root: Path) -> dict[str, object]:
    path = default_checkout_owner_file(root)
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def acquire_checkout_owner(
    root: Path,
    owner_id: str,
    lease_seconds: int,
    current_time: float,
) -> dict[str, object]:
    path = default_checkout_owner_file(root)
    existing = read_checkout_owner(root)
    existing_owner = str(existing.get("owner_id") or "")
    previous_state = "missing"
    if existing_owner:
        try:
            updated_at_epoch = float(existing.get("updated_at_epoch") or 0)
        except (TypeError, ValueError):
            updated_at_epoch = 0
        try:
            existing_lease = int(existing.get("lease_seconds") or lease_seconds)
        except (TypeError, ValueError):
            existing_lease = lease_seconds
        age_seconds = int(max(0, current_time - updated_at_epoch)) if updated_at_epoch else lease_seconds + 1
        if existing_owner == owner_id:
            previous_state = "same-owner"
        elif age_seconds >= existing_lease:
            previous_state = "expired"
        else:
            return {
                "kind": "taskboard-checkout-owner",
                "state": "conflict",
                "owner_id": existing_owner,
                "requested_owner_id": owner_id,
                "age_seconds": age_seconds,
                "remaining_seconds": int(max(0, existing_lease - age_seconds)),
                "path": str(path),
                "boundary": (
                    "Another top-level agent owns this checkout. T0 must not "
                    "dispatch worker writers in the same Git checkout; wait or use a worktree."
                ),
            }

    payload = {
        "kind": "taskboard-checkout-owner",
        "version": 1,
        "state": "acquired",
        "previous_state": previous_state,
        "owner_id": owner_id,
        "pid": os.getpid(),
        "host": socket.gethostname(),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(current_time)),
        "updated_at_epoch": current_time,
        "lease_seconds": lease_seconds,
        "path": str(path),
        "boundary": (
            "T0 owns worker dispatch for this checkout only; this marker is "
            "not TASKBOARD task state and does not authorize T0 to do worker tasks."
        ),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return payload


def build_subagent_fallback(
    dispatch_plan: dict[str, object],
    source_sessions: list[dict[str, str]],
    reason: str,
) -> dict[str, object]:
    sessions = source_sessions
    if not sessions:
        raw_sessions = dispatch_plan.get("managed_sessions", [])
        sessions = [item for item in raw_sessions if isinstance(item, dict)] if isinstance(raw_sessions, list) else []
    if not sessions:
        return {}

    manifest = dispatch_plan.get("session_manifest", {})
    raw_recovery_order = manifest.get("recovery_order", []) if isinstance(manifest, dict) else []
    recovery_order = [str(role) for role in raw_recovery_order if str(role)]
    return {
        "kind": "taskboard-subagent-fallback",
        "reason": reason,
        "backend": build_backend("subagent"),
        "subagent_prompts": build_subagent_prompts(sessions, recovery_order),
        "boundary": (
            "T0 may dispatch these prompts to native isolated subagents; "
            "do not share T0 or worker chat context."
        ),
    }


def build_actions(
    queue_health: dict[str, object],
    dispatch_plan: dict[str, object],
    completion_audit: Optional[dict[str, object]] = None,
    subagent_fallback: Optional[dict[str, object]] = None,
    checkout_owner: Optional[dict[str, object]] = None,
) -> list[str]:
    actions: list[str] = []
    if checkout_owner and checkout_owner.get("state") == "conflict":
        actions.append(
            "checkout ownership conflict: wait for the current checkout owner to finish "
            "or move the peer top-level agent to a separate git worktree before dispatching workers."
        )
    if completion_audit and not completion_audit.get("completion_ready"):
        actions.append(str(completion_audit.get("user_action") or "Do not summarize completion yet."))
    elif completion_audit and dispatch_plan.get("state") == "complete":
        return [str(completion_audit.get("user_action") or "summarize completion to the user")]

    if dispatch_plan.get("state") == "complete":
        return ["summarize completion to the user"]

    actions.extend(str(action) for action in queue_health.get("actions", []))

    if dispatch_plan.get("state") == "needs-goal":
        actions.append("ask user for one T0 goal")
    elif dispatch_plan.get("state") == "dispatch":
        role = dispatch_plan.get("next_role")
        actions.append(f"keep taskboard-{role} active from the T0 dispatch plan")

    if subagent_fallback:
        actions.append(
            "native subagent dispatch prompts are ready for T1/T2/T3; "
            "T0 dispatches subagent_prompts instead of asking the user to manage workers."
        )

    deduped: list[str] = []
    for action in actions:
        if action not in deduped:
            deduped.append(action)
    return deduped


def build_stop_gate_actions(stop_gate_report: dict[str, object]) -> list[str]:
    stop_gates = stop_gate_report.get("stop_gates", [])
    first_gate = stop_gates[0] if isinstance(stop_gates, list) and stop_gates else {}
    question = str(first_gate.get("question") or "Review the T0 stop gate.") if isinstance(first_gate, dict) else ""
    task = str(first_gate.get("task") or "none") if isinstance(first_gate, dict) else "none"
    return [
        f"ask user through T0 stop gate for {task}: {question}",
        "pause T1/T2/T3 dispatch until the T0 stop gate is answered",
    ]


def build_decision_command(root: Path, first_stop_gate: dict[str, object]) -> str:
    task = str(first_stop_gate.get("task") or "")
    if not task:
        return ""
    decide_script = Path(__file__).resolve().parent / "taskboard_decide.py"
    return (
        f'python "{decide_script}" --root "{root}" '
        f'--task {task} --decision "<user answer>"'
    )


def run_once(
    root: Path,
    goal: Optional[str],
    stale_minutes: int,
    target_dir: Optional[Path],
    checkout_owner_id: Optional[str] = None,
    checkout_owner_lease_seconds: int = 1800,
    native_spawn_result: Optional[dict[str, object]] = None,
    native_result_receipt: Optional[dict[str, object]] = None,
) -> dict[str, object]:
    queue_health = report_health(root, stale_minutes, goal)
    stop_gate_report = report_stop_gates(root)
    stop_gate_count = int(stop_gate_report.get("stop_gate_count") or 0)
    # A pending stop gate pauses dispatch side effects: no role target refresh.
    dispatch_plan = dispatch(root, goal, "auto", None if stop_gate_count else target_dir)
    if stop_gate_count:
        stop_gates = stop_gate_report.get("stop_gates", [])
        first_gate = stop_gates[0] if isinstance(stop_gates, list) and stop_gates else {}
        decision_command = build_decision_command(root, first_gate if isinstance(first_gate, dict) else {})
        return {
            "state": "stop-gate",
            "goal": goal or "",
            "boundary": T0_BOUNDARY,
            "queue_health": queue_health,
            "dispatch": dispatch_plan,
            "stop_gate_report": stop_gate_report,
            "decision_command": decision_command,
            "actions": build_stop_gate_actions(stop_gate_report),
        }

    current_time = time.time()
    checkout_owner = acquire_checkout_owner(
        root,
        checkout_owner_id or default_checkout_owner_id(),
        checkout_owner_lease_seconds,
        current_time,
    )
    subagent_fallback: dict[str, object] = {}
    if dispatch_plan.get("state") == "dispatch":
        policy = dispatch_plan.get("backend_policy", {})
        policy_payload = policy if isinstance(policy, dict) else {}
        fallback_reason = (
            "auto-simple-goal"
            if policy_payload.get("reason") == "simple-goal"
            else "native-subagent-backend"
        )
        subagent_fallback = build_subagent_fallback(dispatch_plan, [], fallback_reason)
    completion_audit = dispatch_plan.get("completion_audit")
    completion_audit_payload = completion_audit if isinstance(completion_audit, dict) else None

    state = "attention"
    if dispatch_plan.get("state") == "needs-goal":
        state = "needs-goal"
    elif dispatch_plan.get("state") == "complete":
        state = "idle"
    elif checkout_owner.get("state") == "conflict":
        state = "attention"
    elif queue_health.get("state") in {"empty"}:
        state = "idle"
    elif queue_health.get("state") != "attention":
        state = "active"

    payload = {
        "state": state,
        "goal": goal or "",
        "boundary": T0_BOUNDARY,
        "queue_health": queue_health,
        "dispatch": dispatch_plan,
        "stop_gate_report": stop_gate_report,
        "actions": build_actions(
            queue_health,
            dispatch_plan,
            completion_audit_payload,
            subagent_fallback,
            checkout_owner,
        ),
        "subagent_fallback": subagent_fallback,
        "subagent_fallback_packet": {},
        "checkout_owner": checkout_owner,
    }
    if subagent_fallback:
        payload["subagent_fallback_packet"] = write_subagent_fallback_packet(root, goal, subagent_fallback)
    payload["subagent_control"] = build_subagent_loop_control(
        root,
        native_spawn_result,
        native_result_receipt,
    )
    if completion_audit_payload is not None:
        payload["completion_audit"] = completion_audit_payload
    return payload


def default_state_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "latest.json"


def default_event_log_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "events.jsonl"


def default_subagent_fallback_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "subagent-fallback.json"


def build_subagent_loop_control(
    root: Path,
    native_spawn_result: Optional[dict[str, object]] = None,
    native_result_receipt: Optional[dict[str, object]] = None,
) -> dict[str, object]:
    if isinstance(native_result_receipt, dict) and native_result_receipt:
        role = str(native_result_receipt.get("role") or "").upper()
        native_status = str(native_result_receipt.get("native_status") or native_result_receipt.get("result_status") or "")
        status = "failed" if native_status.lower() in {"failed", "failure", "error"} else "completed"
        result = subagent_result_payload(
            root,
            role,
            status,
            str(native_result_receipt.get("summary") or ""),
            str(native_result_receipt.get("result_tool") or ""),
            str(native_result_receipt.get("result_status") or native_status),
            receipt_agent_id=str(native_result_receipt.get("agent_id") or ""),
        )
        next_plan = subagent_plan_payload(root)
        return {
            "kind": "taskboard-subagent-loop-control",
            "state": "result-recorded",
            "action": "recorded-native-result",
            "role": role,
            "prompt_hash": "",
            "native_spawn": {},
            "subagent_plan": {},
            "subagent_ack": {},
            "subagent_result": result,
            "subagent_next_plan": next_plan,
            "boundary": (
                "T0 loop recorded a native-subagent result receipt from the outer "
                "runtime; this is control-plane evidence, not worker memory."
            ),
        }

    plan = subagent_plan_payload(root)
    control = {
        "kind": "taskboard-subagent-loop-control",
        "state": str(plan.get("state") or ""),
        "action": str(plan.get("action") or ""),
        "role": str(plan.get("role") or ""),
        "prompt_hash": str(plan.get("prompt_hash") or ""),
        "native_spawn": plan.get("native_spawn", {}),
        "subagent_plan": plan,
        "subagent_ack": {},
        "subagent_result": {},
        "subagent_next_plan": {},
        "boundary": (
            "T0 loop owns native-subagent dispatch control. It may emit a spawn "
            "plan or record an injected native spawn receipt, but it must not "
            "fabricate agent ids or perform worker responsibilities."
        ),
    }
    if (
        str(plan.get("state") or "") != "dispatch-next"
        or not isinstance(native_spawn_result, dict)
        or not native_spawn_result
    ):
        return control

    role = str(plan.get("role") or "")
    result_role = str(native_spawn_result.get("role") or role).upper()
    if result_role != role:
        control["state"] = "spawn-receipt-mismatch"
        control["action"] = "reject-native-spawn-receipt"
        control["error"] = f"native spawn receipt role {result_role} does not match planned role {role}"
        return control

    ack = subagent_ack_payload(
        root,
        role,
        str(native_spawn_result.get("agent_id") or ""),
        str(native_spawn_result.get("note") or "spawned by T0 loop bridge"),
        str(native_spawn_result.get("spawn_tool") or ""),
        str(native_spawn_result.get("agent_nickname") or ""),
    )
    next_plan = subagent_plan_payload(root)
    control["state"] = "dispatched"
    control["action"] = "recorded-native-spawn"
    control["subagent_ack"] = ack
    control["subagent_next_plan"] = next_plan
    return control


def write_state_snapshot(
    state_file: Path,
    root: Path,
    goal: Optional[str],
    results: list[dict[str, object]],
    stop_on_complete: bool,
) -> None:
    if not results:
        return

    snapshot = {
        "kind": "taskboard-t0-supervisor-state",
        "version": 1,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(root),
        "goal": goal or "",
        "iteration_count": len(results),
        "stop_on_complete": stop_on_complete,
        "boundary": T0_BOUNDARY,
        "latest": results[-1],
    }
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps(snapshot, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")


def write_subagent_fallback_packet(
    root: Path,
    goal: Optional[str],
    subagent_fallback: dict[str, object],
) -> dict[str, object]:
    if not subagent_fallback:
        return {}
    prompts = subagent_fallback.get("subagent_prompts", [])
    prompt_list = prompts if isinstance(prompts, list) else []
    packet = {
        "kind": "taskboard-subagent-fallback-packet",
        "version": 1,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(root),
        "goal": goal or "",
        "subagent_fallback": subagent_fallback,
        "subagent_prompt_count": len(prompt_list),
        "subagent_prompt_roles": [
            str(item.get("role") or "")
            for item in prompt_list
            if isinstance(item, dict) and item.get("role")
        ],
        "boundary": (
            "T0 dispatch packet for isolated native subagents; "
            "do not treat this as TASKBOARD state or worker memory."
        ),
    }
    path = default_subagent_fallback_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(packet, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    return {"path": str(path), "prompt_count": packet["subagent_prompt_count"]}


def build_resume_config(
    stale_minutes: int,
    interval_seconds: int,
    target_dir: Optional[Path],
) -> dict[str, object]:
    payload: dict[str, object] = {
        "stale_minutes": stale_minutes,
        "interval_seconds": interval_seconds,
        "target_files_enabled": target_dir is not None,
    }
    if target_dir is not None:
        payload["target_dir"] = str(target_dir)
    return payload


def quote_cli_value(value: object) -> str:
    text = str(value)
    return '"' + text.replace('"', '\\"') + '"'


def build_t0_resume_command(
    root: Path,
    goal: str,
    resume_config: dict[str, object],
) -> str:
    if not goal:
        return ""
    start_script = Path(__file__).resolve().parent / "taskboard_start.py"
    parts = ["python", quote_cli_value(start_script), "--root", quote_cli_value(root), "--auto"]
    numeric_options = (
        ("stale_minutes", "--stale-minutes", 30),
        ("interval_seconds", "--interval-seconds", 300),
    )
    for key, option, default in numeric_options:
        value = resume_config.get(key)
        if value is not None:
            try:
                normalized = int(value)
            except (TypeError, ValueError):
                normalized = default
            if normalized != default:
                parts.extend([option, str(value)])
    target_dir = str(resume_config.get("target_dir") or "")
    default_target_dir_path = str(root / ".taskboard" / "targets")
    if target_dir and target_dir != default_target_dir_path:
        parts.extend(["--target-dir", quote_cli_value(target_dir)])
    if resume_config.get("target_files_enabled") is False:
        parts.append("--no-target-files")
    return " ".join(parts)


def build_interruption_payload(
    root: Path,
    goal: str,
    stale_minutes: int,
    interval_seconds: int,
    target_dir: Optional[Path],
) -> dict[str, object]:
    resume_config = build_resume_config(stale_minutes, interval_seconds, target_dir)
    return {
        "kind": "taskboard-t0-interruption",
        "state": "interrupted",
        "goal": goal,
        "boundary": (
            "T0 interruption report: user-facing resume guidance only; "
            "T0 does not ask the user to manage T1/T2/T3."
        ),
        "resume_config": resume_config,
        "resume_command": build_t0_resume_command(root, goal, resume_config),
        "user_action": "Resume T0 with resume_command; do not manage T1/T2/T3 directly.",
        "dispatch": {"state": "interrupted", "next_role": "T0", "task": "none"},
        "queue_health": {"state": "unknown", "active_count": 0},
        "stop_gate_report": {"stop_gate_count": 0, "stop_gates": []},
        "actions": ["resume T0 from the persisted interruption command"],
    }


def build_config_error_payload(
    root: Path,
    goal: str,
    error: str,
    stale_minutes: int,
    interval_seconds: int,
    target_dir: Optional[Path],
) -> dict[str, object]:
    return {
        "kind": "taskboard-t0-config-error",
        "state": "config-error",
        "goal": goal,
        "error": error,
        "boundary": (
            "T0 configuration error report: fix the T0 supervisor configuration; "
            "do not ask the user to manage T1/T2/T3 directly."
        ),
        "resume_config": build_resume_config(stale_minutes, interval_seconds, target_dir),
        "resume_command": "",
        "user_action": "T0 configuration failed; fix the T0 supervisor configuration before resuming.",
        "dispatch": {"state": "config-error", "next_role": "T0", "task": "none"},
        "queue_health": {"state": "unknown", "active_count": 0},
        "stop_gate_report": {"stop_gate_count": 0, "stop_gates": []},
        "actions": ["fix T0 supervisor configuration"],
    }


def next_event_index(event_log_file: Path) -> int:
    if not event_log_file.exists():
        return 1
    try:
        with event_log_file.open("r", encoding="utf-8-sig") as handle:
            return sum(1 for line in handle if line.strip()) + 1
    except OSError:
        return 1


def append_event_log(
    event_log_file: Path,
    root: Path,
    goal: Optional[str],
    iteration: int,
    payload: dict[str, object],
) -> None:
    dispatch = payload.get("dispatch", {})
    dispatch_payload = dispatch if isinstance(dispatch, dict) else {}
    queue_health = payload.get("queue_health", {})
    queue_payload = queue_health if isinstance(queue_health, dict) else {}
    actions = payload.get("actions", [])
    action_list = actions if isinstance(actions, list) else []
    stop_gate_report = payload.get("stop_gate_report", {})
    stop_gate_payload = stop_gate_report if isinstance(stop_gate_report, dict) else {}
    completion_audit = payload.get("completion_audit", {})
    completion_payload = completion_audit if isinstance(completion_audit, dict) else {}
    completion_missing = completion_payload.get("missing_evidence", [])
    completion_missing_list = (
        [str(item) for item in completion_missing] if isinstance(completion_missing, list) else []
    )
    auto_mode = payload.get("auto_mode")
    starter_mode = payload.get("starter_mode")
    resume_config = payload.get("resume_config", {})
    resume_config_payload = resume_config if isinstance(resume_config, dict) else {}
    subagent_fallback = payload.get("subagent_fallback", {})
    subagent_fallback_payload = subagent_fallback if isinstance(subagent_fallback, dict) else {}
    subagent_prompts = subagent_fallback_payload.get("subagent_prompts", [])
    subagent_prompt_list = subagent_prompts if isinstance(subagent_prompts, list) else []
    subagent_packet = payload.get("subagent_fallback_packet", {})
    subagent_packet_payload = subagent_packet if isinstance(subagent_packet, dict) else {}
    subagent_control = payload.get("subagent_control", {})
    subagent_control_payload = subagent_control if isinstance(subagent_control, dict) else {}
    checkout_owner = payload.get("checkout_owner", {})
    checkout_owner_payload = checkout_owner if isinstance(checkout_owner, dict) else {}
    event = {
        "kind": "taskboard-t0-supervisor-event",
        "version": 1,
        "event_index": next_event_index(event_log_file),
        "iteration": iteration,
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "root": str(root),
        "goal": goal or "",
        "state": str(payload.get("state") or ""),
        "next_role": str(dispatch_payload.get("next_role") or ""),
        "task": str(dispatch_payload.get("task") or "none"),
        "dispatch_state": str(dispatch_payload.get("state") or ""),
        "queue_state": str(queue_payload.get("state") or ""),
        "action_count": len(action_list),
        "checkout_owner_state": str(checkout_owner_payload.get("state") or ""),
        "checkout_owner_id": str(checkout_owner_payload.get("owner_id") or ""),
        "checkout_owner_requested_id": str(checkout_owner_payload.get("requested_owner_id") or ""),
        "checkout_owner_remaining_seconds": int(checkout_owner_payload.get("remaining_seconds") or 0),
        "subagent_fallback_available": bool(subagent_fallback_payload),
        "subagent_fallback_kind": str(subagent_fallback_payload.get("kind") or ""),
        "subagent_fallback_reason": str(subagent_fallback_payload.get("reason") or ""),
        "subagent_fallback_packet_file": str(subagent_packet_payload.get("path") or ""),
        "subagent_prompt_count": len(subagent_prompt_list),
        "subagent_prompt_roles": [
            str(item.get("role") or "")
            for item in subagent_prompt_list
            if isinstance(item, dict) and item.get("role")
        ],
        "subagent_control_state": str(subagent_control_payload.get("state") or ""),
        "subagent_control_action": str(subagent_control_payload.get("action") or ""),
        "subagent_control_role": str(subagent_control_payload.get("role") or ""),
        "subagent_control_prompt_hash": str(subagent_control_payload.get("prompt_hash") or ""),
        "stop_gate_count": int(stop_gate_payload.get("stop_gate_count") or 0),
        "completion_ready": bool(completion_payload.get("completion_ready")),
        "completion_missing_evidence": completion_missing_list,
        "completion_user_action": str(completion_payload.get("user_action") or ""),
        "error": str(payload.get("error") or ""),
        "auto_mode": bool(auto_mode) if auto_mode is not None else False,
        "starter_mode": str(starter_mode or ""),
        "resume_config": resume_config_payload,
        "boundary": (
            "T0 append-only event log: record supervisor decisions for audit/recovery; "
            "do not treat events as TASKBOARD state or worker memory."
        ),
    }
    event_log_file.parent.mkdir(parents=True, exist_ok=True)
    with event_log_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(event, ensure_ascii=False, sort_keys=True) + "\n")


def run_loop(
    root: Path,
    goal: Optional[str],
    stale_minutes: int,
    iterations: Optional[int],
    interval_seconds: int,
    stop_on_complete: bool,
    state_file: Optional[Path],
    target_dir: Optional[Path],
    event_log_file: Optional[Path] = None,
    stop_on_stop_gate: bool = True,
    runtime_metadata: Optional[dict[str, object]] = None,
    checkout_owner_id: Optional[str] = None,
    checkout_owner_lease_seconds: int = 1800,
    native_spawn_result: Optional[dict[str, object]] = None,
    native_result_receipt: Optional[dict[str, object]] = None,
    progress: bool = False,
) -> list[dict[str, object]]:
    if interval_seconds < 0:
        raise ValueError("--interval-seconds must be >= 0")
    if iterations is not None and iterations < 1:
        raise ValueError("--iterations must be >= 1")
    if checkout_owner_lease_seconds < 1:
        raise ValueError("--checkout-owner-lease-seconds must be >= 1")

    write_runtime_goal(root, goal)
    effective_goal = read_goal(root, goal)
    resume_config = build_resume_config(stale_minutes, interval_seconds, target_dir)
    results: list[dict[str, object]] = []
    count = 0
    pending_native_spawn_result = native_spawn_result
    pending_native_result_receipt = native_result_receipt
    while iterations is None or count < iterations:
        payload = run_once(
            root,
            effective_goal,
            stale_minutes,
            target_dir,
            checkout_owner_id,
            checkout_owner_lease_seconds,
            native_spawn_result=pending_native_spawn_result,
            native_result_receipt=pending_native_result_receipt,
        )
        pending_native_spawn_result = None
        pending_native_result_receipt = None
        if runtime_metadata:
            payload.update(runtime_metadata)
        payload["resume_config"] = resume_config
        results.append(payload)
        count += 1
        if state_file is not None:
            write_state_snapshot(state_file, root, effective_goal, results, stop_on_complete)
        if event_log_file is not None:
            append_event_log(event_log_file, root, effective_goal, count, payload)
        write_status_file(root, effective_goal, count, payload)
        if progress:
            print(build_status_line(count, payload), file=sys.stderr, flush=True)
        if payload["dispatch"].get("state") == "needs-goal":
            break
        if stop_on_stop_gate and payload.get("state") == "stop-gate":
            break
        if stop_on_complete and payload["dispatch"].get("state") == "complete":
            break
        if iterations is not None and count >= iterations:
            break
        time.sleep(interval_seconds)
    return results


def build_status_line(iteration: int, payload: dict[str, object]) -> str:
    dispatch = payload.get("dispatch")
    dispatch = dispatch if isinstance(dispatch, dict) else {}
    queue = payload.get("queue_health")
    queue = queue if isinstance(queue, dict) else {}
    stalled = queue.get("stalled_tasks", [])
    stalled_count = len(stalled) if isinstance(stalled, list) else 0
    return (
        f"[T0 {time.strftime('%H:%M:%S')} #{iteration}] "
        f"state={payload.get('state')} "
        f"next={dispatch.get('next_role')}:{dispatch.get('task')} "
        f"active={queue.get('active_count')} stalled={stalled_count}"
    )


def default_status_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "STATUS.md"


def write_status_file(root: Path, goal: str, iteration: int, payload: dict[str, object]) -> Path:
    """Overwrite the human status view. This is a generated T0 lens, not task state."""
    dispatch = payload.get("dispatch")
    dispatch = dispatch if isinstance(dispatch, dict) else {}
    queue = payload.get("queue_health")
    queue = queue if isinstance(queue, dict) else {}
    stalled = queue.get("stalled_tasks", [])
    stalled_count = len(stalled) if isinstance(stalled, list) else 0
    user_action = str(payload.get("user_action") or "none")
    path = default_status_file(root)
    body = (
        "# T0 STATUS (generated view; TASKBOARD filenames stay the only task state)\n\n"
        f"- Updated: {time.strftime('%Y-%m-%d %H:%M:%S')} (iteration {iteration})\n"
        f"- Goal: {goal}\n"
        f"- State: {payload.get('state')} | next: {dispatch.get('next_role')}:{dispatch.get('task')}\n"
        f"- Queues: active={queue.get('active_count')} stalled={stalled_count}\n"
        f"- User action: {user_action}\n"
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    # utf-8-sig: PS 5.1 Get-Content decodes BOM-less UTF-8 as the locale code
    # page, garbling the Chinese goal line (field finding 2026-07).
    path.write_text(body, encoding="utf-8-sig")
    return path


def format_text(results: list[dict[str, object]]) -> str:
    lines = []
    for index, payload in enumerate(results, start=1):
        lines.extend(
            [
                f"iteration={index}",
                f"state={payload['state']}",
                f"boundary={payload['boundary']}",
                f"next_role={payload['dispatch'].get('next_role')}",
                f"queue_state={payload['queue_health'].get('state')}",
                "actions:",
            ]
        )
        for action in payload["actions"]:
            lines.append(f"- {action}")
        dispatch_payload = payload.get("dispatch")
        dispatch_payload = dispatch_payload if isinstance(dispatch_payload, dict) else {}
        target_files = dispatch_payload.get("target_files", [])
        if target_files:
            lines.append("target_files:")
            for item in target_files:
                if isinstance(item, dict):
                    lines.append(f"- {item.get('role')} path={item.get('path')}")
        completion_audit = payload.get("completion_audit")
        if isinstance(completion_audit, dict):
            lines.append("completion_audit:")
            lines.append(
                f"- state={completion_audit.get('state')} "
                f"completion_ready={completion_audit.get('completion_ready')} "
                f"archived_count={completion_audit.get('archived_count')}"
            )
        decision_command = payload.get("decision_command")
        if decision_command:
            lines.append("decision_command:")
            lines.append(f"- {decision_command}")
    return "\n".join(lines)


def format_interruption_text(payload: dict[str, object]) -> str:
    lines = [
        f"state={payload['state']}",
        f"goal={payload['goal']}",
        f"boundary={payload['boundary']}",
        f"user_action={payload['user_action']}",
    ]
    resume_command = payload.get("resume_command")
    if resume_command:
        lines.append(f"resume_command={resume_command}")
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Project root containing TASKBOARD files")
    parser.add_argument("--goal", help="Current user goal for T0")
    parser.add_argument("--stale-minutes", type=int, default=30)
    parser.add_argument("--interval-seconds", type=int, default=300)
    parser.add_argument("--iterations", type=int, default=1)
    parser.add_argument(
        "--forever",
        action="store_true",
        help="Run until completion or interruption instead of stopping after --iterations",
    )
    parser.add_argument(
        "--no-stop-on-complete",
        action="store_true",
        help="Keep looping after completion sentinel for monitoring/debugging.",
    )
    parser.add_argument(
        "--no-stop-on-stop-gate",
        action="store_true",
        help="Keep looping after a user stop gate for monitoring/debugging.",
    )
    parser.add_argument(
        "--state-file",
        help="Path for the latest T0 supervisor runtime snapshot. Defaults to .taskboard/t0/latest.json.",
    )
    parser.add_argument(
        "--no-state-file",
        action="store_true",
        help="Disable writing the latest T0 supervisor runtime snapshot.",
    )
    parser.add_argument(
        "--event-log-file",
        help="Path for the append-only T0 supervisor event log. Defaults to .taskboard/t0/events.jsonl.",
    )
    parser.add_argument(
        "--no-event-log",
        action="store_true",
        help="Disable writing the append-only T0 supervisor event log.",
    )
    parser.add_argument(
        "--target-dir",
        help="Directory for per-role T1/T2/T3 target files. Defaults to .taskboard/targets.",
    )
    parser.add_argument(
        "--no-target-files",
        action="store_true",
        help="Disable writing per-role target files for dry checks.",
    )
    parser.add_argument(
        "--checkout-owner-id",
        help="Optional stable top-level checkout owner id for dispatch ownership guard.",
    )
    parser.add_argument(
        "--checkout-owner-lease-seconds",
        type=int,
        default=1800,
        help="Freshness window for .taskboard/t0/checkout-owner.json before T0 may reclaim ownership.",
    )
    parser.add_argument(
        "--native-spawn-receipt-json",
        help="JSON object from a native spawn_agent call for the role selected by subagent_control.",
    )
    parser.add_argument(
        "--native-spawn-receipt-file",
        help="UTF-8 JSON file containing a native spawn_agent receipt object.",
    )
    parser.add_argument(
        "--native-result-receipt-json",
        help="JSON object from a native wait_agent/result call for a dispatched subagent.",
    )
    parser.add_argument(
        "--native-result-receipt-file",
        help="UTF-8 JSON file containing a native wait_agent/result receipt object.",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    state_file = None
    if not args.no_state_file:
        state_file = Path(args.state_file).resolve() if args.state_file else default_state_file(root)
    event_log_file = None
    if not args.no_event_log:
        event_log_file = Path(args.event_log_file).resolve() if args.event_log_file else default_event_log_file(root)
    target_dir = None
    if not args.no_target_files:
        target_dir = Path(args.target_dir).resolve() if args.target_dir else default_target_dir(root)

    try:
        native_spawn_result = choose_native_receipt(
            args.native_spawn_receipt_json,
            args.native_spawn_receipt_file,
            "native spawn receipt",
            "--native-spawn-receipt-json",
            "--native-spawn-receipt-file",
        )
        native_result_receipt = choose_native_receipt(
            args.native_result_receipt_json,
            args.native_result_receipt_file,
            "native result receipt",
            "--native-result-receipt-json",
            "--native-result-receipt-file",
        )
        results = run_loop(
            root,
            args.goal,
            args.stale_minutes,
            None if args.forever else args.iterations,
            args.interval_seconds,
            not args.no_stop_on_complete,
            state_file,
            target_dir,
            event_log_file,
            not args.no_stop_on_stop_gate,
            checkout_owner_id=args.checkout_owner_id,
            checkout_owner_lease_seconds=args.checkout_owner_lease_seconds,
            native_spawn_result=native_spawn_result,
            native_result_receipt=native_result_receipt,
        )
    except KeyboardInterrupt:
        effective_goal = read_goal(root, args.goal)
        write_runtime_goal(root, effective_goal)
        payload = build_interruption_payload(
            root,
            effective_goal,
            args.stale_minutes,
            args.interval_seconds,
            target_dir,
        )
        if state_file is not None:
            write_state_snapshot(state_file, root, effective_goal, [payload], not args.no_stop_on_complete)
        if event_log_file is not None:
            append_event_log(event_log_file, root, effective_goal, 1, payload)
        if args.format == "json":
            print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
        else:
            print(format_interruption_text(payload))
        return 130
    except ValueError as exc:
        effective_goal = read_goal(root, args.goal)
        write_runtime_goal(root, effective_goal)
        payload = build_config_error_payload(
            root,
            effective_goal,
            str(exc),
            args.stale_minutes,
            args.interval_seconds,
            target_dir,
        )
        if state_file is not None:
            write_state_snapshot(state_file, root, effective_goal, [payload], not args.no_stop_on_complete)
        if event_log_file is not None:
            append_event_log(event_log_file, root, effective_goal, 1, payload)
        print(exc, file=sys.stderr)
        return 2

    if args.format == "json":
        print(json.dumps(results, ensure_ascii=False, sort_keys=True))
    else:
        print(format_text(results))
    return 0


if __name__ == "__main__":
    from taskboard_console import configure_utf8_output

    configure_utf8_output()
    raise SystemExit(main())
