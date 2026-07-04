#!/usr/bin/env python3
"""Build the T0 terminal orchestration plan for TASKBOARD."""

from argparse import ArgumentParser
from pathlib import Path
import json
import re
import shlex
import sys
import time
from typing import Optional

from taskboard_completion import report_completion
from taskboard_next import discover_tasks, format_selection, has_goal_complete_sentinel, select_task


ROLE_LABELS = {
    "T0": "orchestrator",
    "T1": "architect/scheduler",
    "T2": "reviewer/verifier",
    "T3": "executor",
}

DEFAULT_AGENT_TEMPLATE = 'claude --taskboard-target-file "{target_file}"'
SCRIPT_DIR = Path(__file__).resolve().parent
TASK_ID_RE = re.compile(r"TASK-(\d+)")
BACKEND_MODES = ("auto", "terminal", "subagent", "inline")

TERMINAL_BACKEND_INDICATORS = (
    "terminal",
    "terminals",
    "windows terminal",
    "tmux",
    "managed terminal",
    "worker terminal",
    "终端",
    "三个终端",
    "3个终端",
    "隔离终端",
    "托管终端",
    "worker终端",
)

COMPLEX_BACKEND_INDICATORS = (
    "complex",
    "long-running",
    "overnight",
    "unattended",
    "milestone",
    "e2e",
    "end-to-end",
    "architecture",
    "refactor",
    "release",
    "deployment",
    "database",
    "hardware",
    "ship",
    "demo",
    "feature",
    "module",
    "requirement",
    "复杂",
    "大型",
    "长期",
    "长时间",
    "隔夜",
    "无人值守",
    "持续运行",
    "里程碑",
    "端到端",
    "全流程",
    "架构",
    "重构",
    "发布",
    "部署",
    "数据库",
    "硬件",
    "交付",
    "功能",
    "模块",
    "需求",
    "新目标",
)

ROLE_TARGETS = {
    "T1": "T1: 基于用户目标创建或修订 PROJECT/MAP/REQUIREMENTS/STATE 和 TASK 文件，保持任务队列可执行。",
    "T2": "T2: 审核待审核方案或代码，运行必要验证，通过则归档，失败则退回对应角色。",
    "T3": "T3: 完成未阻塞 T3 任务，在任务 Files/Acceptance 范围内实现、验证并提交。",
}

ROLE_TOOLING_CONTRACTS = {
    "T1": (
        "Default tooling contract:\n"
        "- T1 MUST use available planning/brainstorming skills before creating or revising non-trivial active TASK files.\n"
        "- Preferred defaults: superpowers:brainstorming for requirement shaping and superpowers:writing-plans for implementation plans.\n"
        "- Use equivalent native planning tools when they are the active client's best fit.\n"
        "- If no planning tool is available or applicable, proceed manually and record the fallback reason in the spec, plan, or task.\n"
        "Required skills evidence:\n"
        "- Record the tool or skill used, the result, and any fallback reason in the TASK file, history entry, plan, or dev-log before handoff."
    ),
    "T2": (
        "Default tooling contract:\n"
        "- T2 L2 code reviews default to an independent review tool when available.\n"
        "- Preferred defaults: Codex code review, a review subagent, superpowers:requesting-code-review, or an equivalent domain review skill.\n"
        "- L3 code reviews MUST run dual-pass review: T2's own review plus one independent or specialized review pass.\n"
        "- If no independent review tool is available, run the manual checklist and record the fallback reason.\n"
        "Evidence enforcement gate:\n"
        "- Missing Required skills evidence is a review failure; return the task to the producing role unless a user override explicitly waives the evidence requirement.\n"
        "- For design reviews, missing T1 planning/brainstorming evidence returns to T1 for revision.\n"
        "- For code reviews, missing T3 split/solo decision or verification evidence returns to T3 for repair.\n"
        "Required skills evidence:\n"
        "- Record the tool or skill used, the result, and any fallback reason in the TASK file, history entry, review note, or dev-log before handoff."
    ),
    "T3": (
        "Default tooling contract:\n"
        "- T3 MUST assess whether the implementation can be split before editing source.\n"
        "- Use Codex native subagents or available multi-agent tools when slices have independent files or interfaces and clear acceptance checks.\n"
        "- Stay solo when work is tightly coupled, touches the same files, requires one continuous design decision, or involves destructive/shared-state operations.\n"
        "- T3 remains responsible for integration, final verification, and commit even when subagents perform implementation slices.\n"
        "Required skills evidence:\n"
        "- Record the tool or skill used, the split/solo decision, verification result, and any fallback reason in the TASK file, history entry, or dev-log before handoff."
    ),
}

EXTERNAL_TOOL_CONTRACT = (
    "External tool contract:\n"
    "- Use GitHub tooling for repository, PR, issue, release, and CI-check work when that evidence is needed for the task.\n"
    "- Use Chrome/Browser tooling for web UI inspection, browser-side debugging, screenshots, and rendered frontend verification.\n"
    "- Use Computer Use only for local desktop or GUI workflows that cannot be verified through shell, browser, or repository tools.\n"
    "- Do not ask the user to operate these tools for routine role work; use the available tool yourself unless a stop gate applies.\n"
    "- Respect role boundaries when using external tools: T1 plans, T2 reviews/verifies, and T3 implements/verifies/commits."
)

CROSS_DAY_COLD_RESUME_CONTRACT = (
    "Cross-day cold resume contract:\n"
    "- Terminal identity is role-bound; topic identity is TASK-bound. A reopened taskboard-T3 terminal is still T3, but the current topic comes from the selected TASK file.\n"
    "- Treat a fresh terminal as normal; recover the topic from TASKBOARD state, not from yesterday's chat.\n"
    "- At startup or resume, read this target file, TASKBOARD filenames, stable docs, the current TASK file, history, unchecked Pending items, Current Instruction, and scoped git status before acting.\n"
    "- Do not rely on claude --resume for correctness; use it only as an optimization for the same role, same TASK, and same TASK version.\n"
    "- Never treat a resumed chat session as authoritative; if resumed chat context conflicts with TASKBOARD state, discard the stale chat context and follow the board.\n"
    "- After every Pending item completion, update the TASK immediately: check the item, append or prepare the history note, and refresh Current Instruction to the next concrete step before continuing.\n"
    "- Before pause, shutdown, or context-limit restart, externalize the next concrete step as a one-line Current Instruction in the active TASK or HANDOFF so the next fresh terminal can continue."
)

T0_FORBIDDEN_SEED_PATTERNS = [
    "REQ IDs, REQ counts, priority labels, or requirement skeleton rows",
    "architecture options, interface signatures, data contracts, or API names",
    "task breakdowns, task IDs, acceptance criteria, or verify checklists",
    "MAP risk areas, implementation file lists, or design-specific context content",
]

T0_INPUT_BOUNDARY_CONTRACT = (
    "T0 input boundary:\n"
    "- Treat the user goal, scheduling reason, and role target above as goal intake and source material only.\n"
    "- They are not T0-authored requirements, architecture, interface specs, task splits, or acceptance criteria.\n"
    "- Do not pre-fill REQ counts, priorities, interface signatures, task IDs, acceptance rows, or MAP risk sections; T1 must author those from the intake.\n"
    "- T1 owns requirement decomposition and TASK creation; T2 owns review/verification; T3 owns implementation/commit.\n"
    "- If T0 text appears to decide design or acceptance details, treat it as source material and route the decision back through the assigned role."
)

INTERACTIVE_PROMPT_CONTRACT = (
    "Interactive prompt contract:\n"
    "- Do not open interactive choice prompts, radio/select menus, or 'Enter to select' questions inside T1/T2/T3 worker terminals.\n"
    "- For role-local, reversible technical choices, the owning worker decides directly, records the rationale, and continues.\n"
    "- T1 decides planning and study options such as LLM selection research paths; T0 must not choose these for T1 and the user must not be asked.\n"
    "- Escalate through a T0 stop gate only for product behavior, scope, privacy, credentials, payment/cost, destructive operations, or repeated-failure policy decisions."
)

def startup_skill_gate(role: str) -> str:
    return (
        "Startup skill gate:\n"
        f"- Before any TASKBOARD action, load `/taskboard-dev {role}` so the full shared protocol and role reference are active.\n"
        "- Then invoke the required role tools/skills listed below before planning, reviewing, implementing, or handing off.\n"
        "- If a required skill/tool is unavailable, record the fallback reason before proceeding."
    )


T0_BOUNDARY = (
    "T0 manager-only: T0 是管理员/调度器，不直接执行开发任务；"
    "开发、设计、审核、实现、验证、提交分别交给 T1/T2/T3。"
)


def runtime_goal_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "goal.json"


def goal_reset_marker_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "goal-reset.json"


def goal_intake_task_marker_file(root: Path) -> Path:
    return root / ".taskboard" / "t0" / "goal-intake-task.json"


def bundled_script(name: str) -> Path:
    return SCRIPT_DIR / name


def markdown_python_command(script_name: str, *args: str) -> str:
    script = str(bundled_script(script_name))
    return " ".join(["python", f'"{script}"', *args])


def read_runtime_goal(root: Path) -> str:
    path = runtime_goal_file(root)
    if not path.exists():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    goal = payload.get("goal")
    return goal.strip() if isinstance(goal, str) else ""


def reset_goal_complete_sentinel(root: Path, previous_goal: str, new_goal: str) -> bool:
    path = root / "docs" / "STATE.md"
    if not path.exists():
        return False
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False

    replacements = (
        ("**Goal Complete**: yes", "**Goal Complete**: no"),
        ("**Goal Complete**: true", "**Goal Complete**: no"),
        ("Goal Complete: yes", "Goal Complete: no"),
        ("Goal Complete: true", "Goal Complete: no"),
    )
    updated = text
    for before, after in replacements:
        updated = updated.replace(before, after)
    if updated == text:
        return False

    path.write_text(updated, encoding="utf-8")
    marker = {
        "kind": "taskboard-t0-goal-reset",
        "version": 1,
        "previous_goal": previous_goal,
        "new_goal": new_goal,
        "reason": "explicit-new-goal-reset-completion-sentinel",
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    marker_path = goal_reset_marker_file(root)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text(json.dumps(marker, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return True


def read_goal_reset_reason(root: Path, goal: str) -> str:
    path = goal_reset_marker_file(root)
    if not path.exists():
        return ""
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ""
    if not isinstance(payload, dict):
        return ""
    if payload.get("new_goal") != goal:
        return ""
    reason = payload.get("reason")
    return reason if isinstance(reason, str) else ""


def next_task_number(root: Path) -> int:
    taskboard = root / "docs" / "taskboard"
    highest = 0
    if taskboard.exists():
        for path in taskboard.rglob("TASK-*"):
            match = TASK_ID_RE.search(path.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def existing_goal_intake_task(root: Path, goal: str) -> Optional[Path]:
    marker_path = goal_intake_task_marker_file(root)
    if marker_path.exists():
        try:
            payload = json.loads(marker_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            payload = {}
        if isinstance(payload, dict) and payload.get("goal") == goal:
            task_path = payload.get("task_path")
            if isinstance(task_path, str):
                path = Path(task_path)
                if path.exists():
                    return path

    taskboard = root / "docs" / "taskboard"
    if taskboard.exists():
        for path in sorted(taskboard.glob("TASK-*.v1.T1-方案需修改.md")):
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if "kind: taskboard-t0-goal-intake-task" in text and f"user_goal: {goal}" in text:
                return path
    return None


def board_requires_goal_intake(root: Path) -> bool:
    """A saved goal with no queue-visible work and no completion sentinel needs a T1 intake."""
    if has_goal_complete_sentinel(root):
        return False
    return not discover_tasks(root)


def create_goal_intake_task(root: Path, previous_goal: str, new_goal: str) -> Optional[Path]:
    if not previous_goal:
        return None
    if previous_goal == new_goal and not board_requires_goal_intake(root):
        return None
    existing = existing_goal_intake_task(root, new_goal)
    if existing is not None:
        return existing

    taskboard = root / "docs" / "taskboard"
    taskboard.mkdir(parents=True, exist_ok=True)
    task_id = next_task_number(root)
    task_name = f"TASK-{task_id:03d}.v1.T1-方案需修改.md"
    task_path = taskboard / task_name
    body = (
        f"# TASK-{task_id:03d}: New goal intake\n\n"
        "kind: taskboard-t0-goal-intake-task\n"
        "created_by: T0\n"
        "next_owner: T1\n"
        f"user_goal: {new_goal}\n"
        f"previous_goal: {previous_goal}\n"
        "boundary: T0 created this TASK only as a queue-visible intake event.\n\n"
        "## Current Instruction\n"
        "T1: Treat the new user goal as source material only. T1 owns requirement decomposition, "
        "context-file updates, architecture choices, acceptance criteria, and follow-on TASK creation. "
        "Do not treat this T0 intake TASK as a T0-authored requirement, design, REQ skeleton, priority, "
        "interface, file list, or acceptance checklist.\n\n"
        "## Acceptance\n"
        "- [ ] T1-authored REQUIREMENTS/STATE update exists, or a T1 stop gate is recorded.\n"
        "- [ ] Follow-on TASK files are created/revised for T2 review, or the stop gate explains why not.\n\n"
        "## Verify\n"
        f"- [ ] `{markdown_python_command('taskboard_next.py', '--role', 'T0', '--root', '.')}`\n\n"
        "## Files\n"
        "| Action | File |\n"
        "| --- | --- |\n"
        "| Modify | docs/REQUIREMENTS.md |\n"
        "| Modify | docs/STATE.md |\n"
        "| Create/Modify | docs/taskboard/TASK-*.md |\n\n"
        "## Pending\n"
        "- [ ] Load the required T1 skill and planning tools.\n"
        "- [ ] Read the new goal as intake only.\n"
        "- [ ] Author or revise the board artifacts needed for the new goal.\n"
        "- [ ] Hand resulting TASK files to T2 through filename state transitions.\n"
    )
    task_path.write_text(body, encoding="utf-8")
    marker = {
        "kind": "taskboard-t0-goal-intake-task-marker",
        "version": 1,
        "goal": new_goal,
        "previous_goal": previous_goal,
        "task_path": str(task_path),
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    marker_path = goal_intake_task_marker_file(root)
    marker_path.parent.mkdir(parents=True, exist_ok=True)
    marker_path.write_text(json.dumps(marker, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return task_path


def write_runtime_goal(root: Path, goal: Optional[str]) -> str:
    normalized = goal.strip() if goal else ""
    if not normalized:
        return ""
    previous_goal = read_runtime_goal(root)
    if previous_goal:
        if previous_goal != normalized:
            reset_goal_complete_sentinel(root, previous_goal, normalized)
        create_goal_intake_task(root, previous_goal, normalized)
    path = runtime_goal_file(root)
    payload = {
        "kind": "taskboard-t0-goal",
        "version": 1,
        "goal": normalized,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
    return normalized


def build_goal_intake(goal: str, reason: str) -> dict[str, object]:
    return {
        "kind": "taskboard-t0-goal-intake",
        "version": 1,
        "created_by": "T0",
        "next_owner": "T1",
        "user_goal": goal,
        "reason": reason,
        "allowed_fields": [
            "user_goal",
            "user_constraints",
            "non_goals",
            "source_material",
            "known_stop_gates",
        ],
        "forbidden_fields": [
            "requirements",
            "architecture",
            "interface_specs",
            "task_splits",
            "acceptance_criteria",
        ],
        "forbidden_seed_patterns": T0_FORBIDDEN_SEED_PATTERNS,
        "boundary": (
            "T0 goal intake only; T1 owns requirement decomposition, context files, "
            "TASK creation, architecture options, acceptance criteria, REQ skeletons, "
            "priority labels, interface signatures, task IDs, verify checklists, and MAP risk sections."
        ),
    }


def read_goal(root: Path, explicit_goal: Optional[str]) -> str:
    if explicit_goal and explicit_goal.strip():
        return explicit_goal.strip()

    runtime_goal = read_runtime_goal(root)
    if runtime_goal:
        return runtime_goal

    for relative in ("docs/PROJECT.md", "docs/REQUIREMENTS.md"):
        path = root / relative
        if path.exists():
            text = path.read_text(encoding="utf-8").strip()
            if text:
                return text
    return ""


def build_target(role: str, status: str, task_name: str, goal: str, reason: str) -> str:
    if role == "T0":
        return "请先提供用户目标。T0 需要目标后才能自动管理 T1/T2/T3。"

    base = ROLE_TARGETS[role]
    if status == "T1-create-or-revise":
        action = "当前没有活跃任务；请创建或修订下一批 TASK 文件。"
    elif task_name != "none":
        action = f"请处理 {task_name}，完成后按 TASKBOARD 状态机交接。"
    else:
        action = f"请根据状态 {status} 继续推进。"

    return (
        f"用户目标：{goal}\n"
        f"调度原因：{reason}\n"
        f"角色目标：{base}\n"
        f"本轮动作：{action}\n"
        "持续自主执行；队列暂空时进入 idle recheck，不要退出，直到目标完成、触发停止门、用户暂停或需要上下文重启。"
    )


def default_target_dir(root: Path) -> Path:
    return root / ".taskboard" / "targets"


def role_target_file(target_dir: Path, title: str) -> Path:
    return target_dir / f"{title}.md"


def build_session(
    root: Path,
    role: str,
    goal: str,
    next_role: str,
    status: str,
    task_name: str,
    reason: str,
    target_dir: Optional[Path] = None,
) -> dict[str, str]:
    target_status = status if role == next_role else "managed-loop"
    target_task = task_name if role == next_role else "none"
    target_reason = reason if role == next_role else "t0-managed-background-role"
    target = build_target(role, target_status, target_task, goal, target_reason)
    # Absolute --root: subagent prompts have no Set-Location bootstrap, so a
    # relative root lands on the wrong board when the spawning session's cwd
    # is not the project root (field finding 2026-07).
    root_arg = f'"{root}"'
    alive_command = markdown_python_command("taskboard.py", "--root", root_arg, "alive", role)
    cycle_command = markdown_python_command("taskboard.py", "--root", root_arg, "cycle", role, "--sleep-seconds", "120")
    heartbeat_command = markdown_python_command("taskboard_sessions.py", "--root", root_arg, "heartbeat", "--role", role)
    if role == next_role and task_name != "none":
        heartbeat_command += f" --task {task_name} --assignment-id {role}:{task_name}"
    heartbeat = (
        f"Worker cycle command: run `{cycle_command}` at the start of each worker cycle and follow its `action` field.\n"
        f"Liveness marker: run `{alive_command}` at the start of each worker cycle.\n"
        f"Assignment heartbeat: run `{heartbeat_command}` when handling a concrete TASK and after each TASKBOARD handoff."
    )
    other_roles = "/".join(item for item in ("T0", "T1", "T2", "T3") if item != role)
    role_contract = (
        "Role runtime contract:\n"
        f"assigned_role: {role}\n"
        "managed_by: T0\n"
        f"- Execute only {role} responsibilities; do not execute {other_roles} responsibilities.\n"
        "- do not rely on another role's chat context; use this target file, TASKBOARD filenames, stable docs, history, and HANDOFF only.\n"
        "- Write the liveness marker before work and refresh assignment heartbeat after TASKBOARD handoff using the commands above.\n"
        "- Return work through TASKBOARD filename state transitions; do not ask the user to manage routine T1/T2/T3 flow."
    )
    loop_contract = (
        "Worker loop contract:\n"
        f"- Start every loop with `{cycle_command}`; if it returns `idle-recheck`, do not exit.\n"
        f"- Continue cycling this role while unblocked {role} work is available; after each TASKBOARD handoff, check again before yielding.\n"
        "- At each cycle, re-read TASKBOARD filenames and stable docs instead of relying on prior chat context.\n"
        "- Always refresh your heartbeat at the start of each cycle: liveness marker first, then assignment heartbeat after each TASKBOARD handoff.\n"
        f"- Do not stop after one action if more {role} work is available; keep advancing the role queue under T0 management.\n"
        "Idle recheck contract:\n"
        "- Do not terminate just because this role queue is empty; an empty queue is an idle state, not completion.\n"
        "- Do not cancel the client /loop for role-local idleness or perceived role completion; only stop for the explicit exit gates below.\n"
        "- When no unblocked role work is visible, write the liveness marker, sleep/yield for the configured interval, then re-read this target file and TASKBOARD filenames.\n"
        "- Suggest exit only for goal completion, stop gate, explicit user pause, or context-limit restart."
    )
    tooling_contract = ROLE_TOOLING_CONTRACTS[role]
    title = f"taskboard-{role}"
    session = {
        "role": role,
        "title": title,
        "command": f"/taskboard-dev {role}",
        "target": (
            f"{target}\n{T0_INPUT_BOUNDARY_CONTRACT}\n{startup_skill_gate(role)}\n{heartbeat}\n{role_contract}\n"
            f"{tooling_contract}\n{INTERACTIVE_PROMPT_CONTRACT}\n{EXTERNAL_TOOL_CONTRACT}\n"
            f"{CROSS_DAY_COLD_RESUME_CONTRACT}\n{loop_contract}"
        ),
    }
    if target_dir is not None:
        session["target_file"] = str(role_target_file(target_dir, title))
    return session


def build_sessions(
    root: Path,
    goal: str,
    next_role: str,
    status: str,
    task_name: str,
    reason: str,
    target_dir: Optional[Path],
) -> list[dict[str, str]]:
    return [
        build_session(root, role, goal, next_role, status, task_name, reason, target_dir)
        for role in ("T1", "T2", "T3")
    ]


def write_role_target_files(sessions: list[dict[str, str]]) -> list[dict[str, object]]:
    target_files: list[dict[str, object]] = []
    for session in sessions:
        target_file = session.get("target_file")
        target = session.get("target")
        role = session.get("role")
        title = session.get("title")
        if not target_file or not target or not role or not title:
            continue
        path = Path(str(target_file))
        body = (
            f"# {title} target\n\n"
            "kind: taskboard-role-target\n"
            "managed_by: T0\n"
            f"role: {role}\n"
            f"title: {title}\n"
            f"updated_at: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n"
            "boundary: T0 writes role targets only; the isolated worker session executes its own role work.\n\n"
            "---\n\n"
            f"{target}\n"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        target_files.append(
            {
                "role": str(role),
                "title": str(title),
                "path": str(path),
                "kind": "taskboard-role-target",
            }
        )
    return target_files


def role_launch_script_file(session: dict[str, str]) -> Optional[Path]:
    target_file = session.get("target_file")
    title = session.get("title")
    if not target_file or not title:
        return None
    return Path(str(target_file)).with_name(f"{title}.launch.ps1")


def default_claude_pointer_prompt(session: dict[str, str]) -> str:
    role = session.get("role") or ""
    return f"/loop 2m /taskboard-dev {role}"


def write_default_claude_launch_script(root: Path, session: dict[str, str]) -> Path:
    target_file = session.get("target_file")
    launch_script = role_launch_script_file(session)
    if not target_file or launch_script is None:
        raise ValueError(
            "default Claude launcher requires target files; enable target files or use a custom agent-template"
        )
    prompt = default_claude_pointer_prompt(session)
    role = str(session.get("role") or "").upper()
    title = powershell_single_quote(str(session.get("title") or "taskboard-worker"))
    taskboard_script = powershell_single_quote(str(bundled_script("taskboard.py")))
    sessions_script = powershell_single_quote(str(bundled_script("taskboard_sessions.py")))
    pause_file = powershell_single_quote(f".taskboard\\pause\\{role}")
    fault_file = powershell_single_quote(f".taskboard\\t0\\launch-fault-{role}.json")
    fault_json = (
        '{"kind":"taskboard-launch-fault","role":"' + role + '","reason":"agent-fast-exit-loop","fast_exits":3}'
    )
    body = "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
            f"Set-Location -LiteralPath {powershell_single_quote(str(root))}",
            "Get-ChildItem Env: | Where-Object { $_.Name -like 'CLAUDE*' } | ForEach-Object { Remove-Item -LiteralPath \"Env:$($_.Name)\" -ErrorAction SilentlyContinue }",
            "$gitBashCandidates = @('D:\\Apps\\Git\\bin\\bash.exe', 'C:\\Program Files\\Git\\bin\\bash.exe', 'C:\\Program Files (x86)\\Git\\bin\\bash.exe')",
            "foreach ($candidate in $gitBashCandidates) { if (Test-Path -LiteralPath $candidate) { $env:CLAUDE_CODE_GIT_BASH_PATH = $candidate; break } }",
            f"$env:TASKBOARD_TARGET_FILE = {powershell_single_quote(str(target_file))}",
            "# Worker loop must read the UTF-8 target file from TASKBOARD_TARGET_FILE before role work.",
            "# Supervised worker loop: the agent is restarted after every exit until a",
            "# machine-decidable gate fires (goal-complete sentinel, user pause marker,",
            "# or repeated fast exits). Cancelling /loop or crashing costs one restart",
            "# cycle instead of permanently killing the worker terminal.",
            "$agentCommand = if ($env:TASKBOARD_AGENT_CMD) { $env:TASKBOARD_AGENT_CMD } else { 'claude' }",
            "$restartDelaySeconds = if ($env:TASKBOARD_RESTART_DELAY_SECONDS) { [int]$env:TASKBOARD_RESTART_DELAY_SECONDS } else { 5 }",
            "$fastExitCount = 0",
            "while ($true) {",
            f"  & python {taskboard_script} --root . alive {role} | Out-Null",
            f"  & python {sessions_script} --root . heartbeat --role {role} --status launched | Out-Null",
            "  $startedAt = Get-Date",
            "  $prompt = @'",
            prompt,
            "'@",
            f"  & $agentCommand --name {title} --dangerously-skip-permissions $prompt",
            "  $elapsedSeconds = ((Get-Date) - $startedAt).TotalSeconds",
            f"  & python {taskboard_script} --root . cycle {role} --gate | Out-Null",
            "  if ($LASTEXITCODE -eq 10) { break }",
            f"  if (Test-Path -LiteralPath {pause_file}) {{ break }}",
            "  if ($elapsedSeconds -lt 60) { $fastExitCount += 1 } else { $fastExitCount = 0 }",
            "  if ($fastExitCount -ge 3) {",
            "    New-Item -ItemType Directory -Force -Path '.taskboard\\t0' | Out-Null",
            f"    Set-Content -LiteralPath {fault_file} -Value {powershell_single_quote(fault_json)}",
            "    break",
            "  }",
            "  Start-Sleep -Seconds $restartDelaySeconds",
            "}",
            "",
        ]
    )
    launch_script.parent.mkdir(parents=True, exist_ok=True)
    launch_script.write_text(body, encoding="utf-8")
    return launch_script


def t0_supervisor_launch_script_file(target_dir: Path) -> Path:
    return target_dir / "taskboard-T0-supervisor.launch.ps1"


def write_t0_supervisor_launch_script(root: Path, target_dir: Path) -> Path:
    """Write the resident T0 supervisor script for the terminal backend.

    The supervisor keeps `taskboard_start.py` running so stale or missing
    workers are recovered by machine instead of by the user. The goal is read
    from .taskboard/t0/goal.json at runtime; it is deliberately not baked into
    the script so a restart cannot resurrect a superseded goal.
    """
    start_script = powershell_single_quote(str(bundled_script("taskboard_start.py")))
    script_path = t0_supervisor_launch_script_file(target_dir)
    fault_json = (
        '{"kind":"taskboard-launch-fault","role":"T0-supervisor",'
        '"reason":"supervisor-fast-exit-loop","fast_exits":3}'
    )
    body = "\n".join(
        [
            "$ErrorActionPreference = 'Stop'",
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
            f"Set-Location -LiteralPath {powershell_single_quote(str(root))}",
            "# Resident T0 supervisor loop. Exit codes from taskboard_start.py:",
            "# 0=goal complete, 2=config error, 3=stop gate pending, 4=needs goal, 130=interrupted.",
            "# Stop gates keep the supervisor resident (recheck every 60s) so it resumes",
            "# automatically after the user records a decision.",
            "$supervisorCommand = if ($env:TASKBOARD_SUPERVISOR_CMD) { $env:TASKBOARD_SUPERVISOR_CMD } else { 'python' }",
            "$restartDelaySeconds = if ($env:TASKBOARD_RESTART_DELAY_SECONDS) { [int]$env:TASKBOARD_RESTART_DELAY_SECONDS } else { 5 }",
            "$stopGateRecheckSeconds = if ($env:TASKBOARD_STOP_GATE_RECHECK_SECONDS) { [int]$env:TASKBOARD_STOP_GATE_RECHECK_SECONDS } else { 60 }",
            "$fastExitCount = 0",
            "while ($true) {",
            "  $startedAt = Get-Date",
            f"  & $supervisorCommand {start_script} --root . --progress --checkout-owner-id taskboard-t0-supervisor",
            "  $code = $LASTEXITCODE",
            "  if ($code -eq 0 -or $code -eq 2 -or $code -eq 4 -or $code -eq 130) { break }",
            "  if (Test-Path -LiteralPath '.taskboard\\pause\\T0') { break }",
            "  if ($code -eq 3) { $fastExitCount = 0; Start-Sleep -Seconds $stopGateRecheckSeconds; continue }",
            "  $elapsedSeconds = ((Get-Date) - $startedAt).TotalSeconds",
            "  if ($elapsedSeconds -lt 60) { $fastExitCount += 1 } else { $fastExitCount = 0 }",
            "  if ($fastExitCount -ge 3) {",
            "    New-Item -ItemType Directory -Force -Path '.taskboard\\t0' | Out-Null",
            f"    Set-Content -LiteralPath '.taskboard\\t0\\launch-fault-T0-supervisor.json' -Value {powershell_single_quote(fault_json)}",
            "    break",
            "  }",
            "  Start-Sleep -Seconds $restartDelaySeconds",
            "}",
            "",
        ]
    )
    script_path.parent.mkdir(parents=True, exist_ok=True)
    script_path.write_text(body, encoding="utf-8")
    return script_path


def build_supervisor_launch_command(root: Path, script_path: Path, launcher: str) -> str:
    root_text = str(root)
    if launcher == "windows-terminal":
        return (
            "wt -w taskboard new-tab "
            '--title "taskboard-T0-supervisor" '
            f"-d {powershell_quote(root_text)} "
            "powershell -NoExit -ExecutionPolicy Bypass "
            f"-File {powershell_quote(str(script_path))}"
        )
    if launcher == "powershell":
        return (
            "Start-Process powershell "
            f"-WorkingDirectory {powershell_quote(root_text)} "
            "-ArgumentList '-NoExit','-ExecutionPolicy','Bypass','-File',"
            f"{powershell_single_quote(str(script_path))}"
        )
    return ""


def launcher_needs_target_files(launcher: str, agent_template: Optional[str]) -> bool:
    return launcher != "none" and bool(agent_template and "{target_file}" in agent_template)


def powershell_quote(value: str) -> str:
    escaped = value.replace("`", "``").replace('"', '`"').replace("$", "`$")
    return f'"{escaped}"'


def powershell_single_quote(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def render_agent_command(session: dict[str, str], agent_template: Optional[str]) -> str:
    if not agent_template:
        target = session["target"].replace("\n", "`n")
        return f"Write-Host {powershell_quote(target)}"
    if "{target_file}" in agent_template and not session.get("target_file"):
        raise ValueError(
            "agent-template references {target_file}, but target files are disabled; "
            "enable target files or use {target}"
        )
    if agent_template == DEFAULT_AGENT_TEMPLATE:
        prompt = default_claude_pointer_prompt(session)
        role = str(session.get("role") or "").upper()
        return (
            "Get-ChildItem Env: | Where-Object { $_.Name -like 'CLAUDE*' } | ForEach-Object { Remove-Item -LiteralPath \"Env:$($_.Name)\" -ErrorAction SilentlyContinue }; "
            "$gitBashCandidates = @('D:\\Apps\\Git\\bin\\bash.exe', 'C:\\Program Files\\Git\\bin\\bash.exe', 'C:\\Program Files (x86)\\Git\\bin\\bash.exe'); "
            "foreach ($candidate in $gitBashCandidates) { if (Test-Path -LiteralPath $candidate) { $env:CLAUDE_CODE_GIT_BASH_PATH = $candidate; break } }; "
            f"$env:TASKBOARD_TARGET_FILE = {powershell_single_quote(str(session.get('target_file') or ''))}; "
            f"& python {powershell_single_quote(str(bundled_script('taskboard.py')))} --root . alive {role} | Out-Null; "
            f"& python {powershell_single_quote(str(bundled_script('taskboard_sessions.py')))} --root . heartbeat --role {role} --status launched | Out-Null; "
            f"$prompt = {powershell_single_quote(prompt)}; "
            f"& claude --name {powershell_single_quote(str(session.get('title') or 'taskboard-worker'))} --dangerously-skip-permissions $prompt"
        )

    compact_target = " ".join(session["target"].splitlines())
    return agent_template.format(
        role=session["role"],
        title=session["title"],
        command=session["command"],
        target=compact_target,
        target_file=session.get("target_file", ""),
    )


def write_manual_windows_launch_scripts(
    root: Path,
    sessions: list[dict[str, str]],
    agent_template: Optional[str],
    script_dir: Optional[Path] = None,
) -> dict[str, object]:
    if not sessions:
        return {}

    output_dir = script_dir or root / ".taskboard"
    output_dir.mkdir(parents=True, exist_ok=True)
    launch_role = output_dir / "launch-role.ps1"
    open_tabs = output_dir / "open-tabs.ps1"
    role_commands = []
    roles = []
    for session in sessions:
        role = str(session.get("role") or "")
        if role not in {"T1", "T2", "T3"}:
            continue
        command = render_agent_command(session, agent_template)
        roles.append(role)
        role_commands.append(f"  {powershell_single_quote(role)} = {powershell_single_quote(command)}")

    if not role_commands:
        return {}

    launch_role_body = "\n".join(
        [
            "param(",
            "  [Parameter(Mandatory=$true)]",
            "  [ValidateSet('T1','T2','T3')]",
            "  [string]$Role",
            ")",
            "$ErrorActionPreference = 'Stop'",
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8",
            f"Set-Location -LiteralPath {powershell_single_quote(str(root))}",
            "$commands = @{",
            *role_commands,
            "}",
            "Write-Host \"Starting taskboard-$Role\"",
            "# Supervised worker loop: restart the agent until a machine-decidable gate fires.",
            "$restartDelaySeconds = if ($env:TASKBOARD_RESTART_DELAY_SECONDS) { [int]$env:TASKBOARD_RESTART_DELAY_SECONDS } else { 5 }",
            "$fastExitCount = 0",
            "while ($true) {",
            "  $startedAt = Get-Date",
            "  Invoke-Expression $commands[$Role]",
            "  $elapsedSeconds = ((Get-Date) - $startedAt).TotalSeconds",
            f"  & python {powershell_single_quote(str(bundled_script('taskboard.py')))} --root . cycle $Role --gate | Out-Null",
            "  if ($LASTEXITCODE -eq 10) { break }",
            "  if (Test-Path -LiteralPath \".taskboard\\pause\\$Role\") { break }",
            "  if ($elapsedSeconds -lt 60) { $fastExitCount += 1 } else { $fastExitCount = 0 }",
            "  if ($fastExitCount -ge 3) {",
            "    New-Item -ItemType Directory -Force -Path '.taskboard\\t0' | Out-Null",
            "    Set-Content -LiteralPath \".taskboard\\t0\\launch-fault-$Role.json\" -Value ('{\"kind\":\"taskboard-launch-fault\",\"role\":\"' + $Role + '\",\"reason\":\"agent-fast-exit-loop\",\"fast_exits\":3}')",
            "    break",
            "  }",
            "  Start-Sleep -Seconds $restartDelaySeconds",
            "}",
            "",
        ]
    )
    launch_role.write_text(launch_role_body, encoding="utf-8")

    open_tab_lines = [
        "$ErrorActionPreference = 'Stop'",
        "$script = Join-Path $PSScriptRoot 'launch-role.ps1'",
    ]
    for role in roles:
        open_tab_lines.append(
            "wt -w taskboard new-tab "
            f"--title taskboard-{role} "
            f"-d {powershell_single_quote(str(root))} "
            "powershell -NoExit -ExecutionPolicy Bypass -File $script "
            f"-Role {role}"
        )
    open_tabs.write_text("\n".join(open_tab_lines) + "\n", encoding="utf-8")
    return {
        "kind": "taskboard-user-owned-windows-launch-scripts",
        "open_tabs": str(open_tabs),
        "launch_role": str(launch_role),
        "roles": roles,
        "user_command": f'powershell -ExecutionPolicy Bypass -File "{open_tabs}"',
    }


def build_launch_commands(
    root: Path,
    sessions: list[dict[str, str]],
    launcher: str,
    agent_template: Optional[str],
) -> list[str]:
    if launcher == "none" or not sessions:
        return []

    commands = []
    root_text = str(root)
    for index, session in enumerate(sessions):
        if agent_template == DEFAULT_AGENT_TEMPLATE and launcher in {"windows-terminal", "powershell"}:
            launch_script = write_default_claude_launch_script(root, session)
            if launcher == "windows-terminal":
                commands.append(
                    "wt -w taskboard new-tab "
                    f"--title {powershell_quote(session['title'])} "
                    f"-d {powershell_quote(root_text)} "
                    "powershell -NoExit -ExecutionPolicy Bypass "
                    f"-File {powershell_quote(str(launch_script))}"
                )
            else:
                commands.append(
                    "Start-Process powershell "
                    f"-WorkingDirectory {powershell_quote(root_text)} "
                    "-ArgumentList '-NoExit','-ExecutionPolicy','Bypass','-File',"
                    f"{powershell_single_quote(str(launch_script))}"
                )
            continue

        agent_command = render_agent_command(session, agent_template)
        if launcher == "windows-terminal":
            commands.append(
                "wt -w taskboard new-tab "
                f"--title {powershell_quote(session['title'])} "
                f"-d {powershell_quote(root_text)} "
                f"powershell -NoExit -Command {powershell_quote(agent_command)}"
            )
        elif launcher == "powershell":
            commands.append(
                "Start-Process powershell "
                f"-WorkingDirectory {powershell_quote(root_text)} "
                f"-ArgumentList '-NoExit','-Command',{powershell_quote(agent_command)}"
            )
        elif launcher == "tmux":
            shell_command = f"cd {shlex.quote(root_text)} && {agent_command}"
            if index == 0:
                commands.append(
                    "tmux new-session -d -s taskboard "
                    f"-n {session['title']} {shlex.quote(shell_command)}"
                )
            else:
                commands.append(
                    "tmux new-window -t taskboard "
                    f"-n {session['title']} {shlex.quote(shell_command)}"
                )
        else:
            raise ValueError(f"unknown launcher: {launcher}")
    return commands


def build_session_manifest(
    state: str,
    next_role: str,
    status: str,
    task_name: str,
    reason: str,
    sessions: list[dict[str, str]],
) -> dict[str, object]:
    roles = [session["role"] for session in sessions]
    recovery_order = [next_role] + [role for role in roles if role != next_role] if sessions else []
    return {
        "managed_by": "T0",
        "state": state,
        "roles": roles,
        "next_role": next_role,
        "status": status,
        "task": task_name,
        "reason": reason,
        "recovery_order": recovery_order,
        "sync_contract": "TASKBOARD filenames + stable context files + history/HANDOFF; no shared chat context",
        "health_checks": [
            markdown_python_command(
                "taskboard_sessions.py", "--root", ".", "probe", "--stale-seconds", "300", "--goal", '"<user goal>"'
            ),
            markdown_python_command(
                "taskboard_health.py", "--root", ".", "--stale-minutes", "30", "--goal", '"<user goal>"'
            ),
            markdown_python_command("taskboard_next.py", "--role", "T0", "--root", "."),
            "check managed terminal titles: taskboard-T1, taskboard-T2, taskboard-T3",
            "check docs/taskboard/TASK-*.T*.md mtime for stalled work",
        ],
    }


def build_backend(mode: str) -> dict[str, str]:
    if mode == "subagent":
        return {
            "kind": "taskboard-subagent-backend",
            "mode": "subagent",
            "isolation": "native-subagent-context",
            "boundary": "T0 dispatches isolated worker prompts; T0 does not execute T1/T2/T3 work.",
        }
    if mode == "inline":
        return {
            "kind": "taskboard-inline-backend",
            "mode": "inline",
            "isolation": "role-boundary-reset",
            "boundary": "Compatibility fallback only; enforce role boundaries before each role switch.",
        }
    return {
        "kind": "taskboard-terminal-backend",
        "mode": "terminal",
        "isolation": "managed-terminal-context",
        "boundary": "T0 launches or recovers separate managed worker terminals.",
    }


def matching_indicators(text: str, indicators: tuple[str, ...]) -> list[str]:
    lowered = text.lower()
    return [item for item in indicators if item.lower() in lowered]


def select_backend_policy(goal: Optional[str], requested_mode: str) -> dict[str, object]:
    if requested_mode not in BACKEND_MODES:
        raise ValueError(f"unknown backend mode: {requested_mode}")

    if requested_mode != "auto":
        return {
            "requested_mode": requested_mode,
            "selected_mode": requested_mode,
            "classification": "explicit",
            "reason": "explicit-mode",
            "terminal_indicators": [],
            "complex_indicators": [],
            "boundary": "Explicit operator mode overrides automatic T0 backend selection.",
        }

    goal_text = goal or ""
    terminal_indicators = matching_indicators(goal_text, TERMINAL_BACKEND_INDICATORS)
    complex_indicators = matching_indicators(goal_text, COMPLEX_BACKEND_INDICATORS)
    structural_complexity = (
        len(goal_text) >= 160
        or "\n" in goal_text
        or goal_text.count(";") >= 2
        or goal_text.count("；") >= 2
    )
    if terminal_indicators or complex_indicators or structural_complexity:
        reason = "terminal-requested" if terminal_indicators else "complex-goal"
        if structural_complexity and not terminal_indicators and not complex_indicators:
            reason = "structural-complexity"
        return {
            "requested_mode": "auto",
            "selected_mode": "terminal",
            "classification": "complex",
            "reason": reason,
            "terminal_indicators": terminal_indicators,
            "complex_indicators": complex_indicators,
            "structural_complexity": structural_complexity,
            "boundary": "Complex or explicitly isolated work uses separate managed T1/T2/T3 terminals.",
        }

    return {
        "requested_mode": "auto",
        "selected_mode": "subagent",
        "classification": "simple",
        "reason": "simple-goal",
        "terminal_indicators": [],
        "complex_indicators": [],
        "structural_complexity": False,
        "boundary": "Simple bounded work uses isolated native subagents in the same T0 terminal, never shared inline role switching.",
    }


def build_subagent_prompts(
    sessions: list[dict[str, str]],
    recovery_order: list[str],
) -> list[dict[str, object]]:
    by_role = {session["role"]: session for session in sessions}
    ordered_roles = [role for role in recovery_order if role in by_role]
    ordered_roles.extend(session["role"] for session in sessions if session["role"] not in ordered_roles)
    prompts: list[dict[str, object]] = []
    for index, role in enumerate(ordered_roles, start=1):
        session = by_role[role]
        role_reference = f"references/role-{role.lower()}.md"
        prompt = "\n".join(
            [
                f"You are {session['title']}, an isolated native subagent managed by T0.",
                f"Read SKILL.md and {role_reference} before acting.",
                "Use this embedded target as the T0-managed role inbox.",
                "Do not inherit T0 private reasoning, another worker chat context, or hidden decisions.",
                "Return progress only through TASKBOARD filenames, history, dev-log, HANDOFF, and required heartbeat commands.",
                "",
                "--- embedded target ---",
                session["target"],
            ]
        )
        prompts.append(
            {
                "role": role,
                "title": session["title"],
                "dispatch_order": index,
                "prompt": prompt,
            }
        )
    return prompts


def dispatch(
    root: Path,
    goal_arg: Optional[str],
    mode: str,
    launcher: str = "none",
    agent_template: Optional[str] = None,
    target_dir: Optional[Path] = None,
) -> dict[str, object]:
    goal = read_goal(root, goal_arg)
    backend_policy = select_backend_policy(goal, mode)
    selected_mode = str(backend_policy["selected_mode"])

    if not goal:
        reason = "missing-user-goal"
        return {
            "state": "needs-goal",
            "mode": selected_mode,
            "requested_mode": mode,
            "backend": build_backend(selected_mode),
            "backend_policy": backend_policy,
            "next_role": "T0",
            "role_label": ROLE_LABELS["T0"],
            "status": "needs-goal",
            "task": "none",
            "reason": reason,
            "command": "/taskboard-dev T0",
            "target": build_target("T0", "needs-goal", "none", goal, reason),
            "boundary": T0_BOUNDARY,
            "goal_intake": build_goal_intake(goal, reason),
            "managed_sessions": [],
            "subagent_prompts": [],
            "launch_commands": [],
            "session_manifest": build_session_manifest(
                "needs-goal", "T0", "needs-goal", "none", reason, []
            ),
        }

    role, status, task, reason = select_task("T0", root)
    task_name = task.path.name if task is not None else "none"
    completion_audit = None
    supervisor_launch_command = ""

    if role == "T0" and status == "complete" and goal_arg and reason != "goal-complete-sentinel":
        role = "T1"
        status = "T1-create-or-revise"
        task_name = "none"
        reason = "explicit-goal-no-active-tasks"

    reset_reason = read_goal_reset_reason(root, goal)
    if (
        role == "T1"
        and status == "T1-create-or-revise"
        and goal_arg
        and reset_reason
        and reason in {"no-active-tasks-goal-incomplete", "explicit-goal-no-active-tasks"}
    ):
        reason = reset_reason

    if role == "T0" and status == "complete":
        completion_audit = report_completion(root)
        if not completion_audit.get("completion_ready"):
            role = "T1"
            status = "T1-create-or-revise"
            task_name = "none"
            reason = "completion-audit-missing-evidence"

    if role == "T0" and status == "complete":
        state = "complete"
        command = "/taskboard-dev T0"
        target = f"用户目标：{goal}\n所有活跃 TASKBOARD 队列为空。请汇总完成情况并确认目标是否满足。"
        sessions = []
    else:
        state = "dispatch"
        sessions = build_sessions(root, goal, role, status, task_name, reason, target_dir)
        target = next(session["target"] for session in sessions if session["role"] == role)
    session_manifest = build_session_manifest(state, role, status, task_name, reason, sessions)
    recovery_order = list(session_manifest.get("recovery_order", []))
    if selected_mode == "subagent" and state == "dispatch":
        command = "dispatch isolated subagents: /taskboard-dev T1, /taskboard-dev T2, /taskboard-dev T3"
        launch_commands = []
        subagent_prompts = build_subagent_prompts(sessions, recovery_order)
    elif selected_mode == "terminal" and state == "dispatch":
        command = f"start managed terminals: /taskboard-dev T1, /taskboard-dev T2, /taskboard-dev T3"
        launch_commands = build_launch_commands(root, sessions, launcher, agent_template)
        subagent_prompts = []
        if (
            launcher in {"windows-terminal", "powershell"}
            and target_dir is not None
            and launcher_needs_target_files(launcher, agent_template)
        ):
            supervisor_script = write_t0_supervisor_launch_script(root, target_dir)
            supervisor_launch_command = build_supervisor_launch_command(root, supervisor_script, launcher)
    elif selected_mode == "inline" and state == "dispatch":
        command = "inline compatibility fallback: execute one role at a time after an explicit boundary reset"
        launch_commands = []
        subagent_prompts = []
    else:
        command = "/taskboard-dev T0"
        launch_commands = []
        subagent_prompts = []

    return {
        "state": state,
        "mode": selected_mode,
        "requested_mode": mode,
        "backend": build_backend(selected_mode),
        "backend_policy": backend_policy,
        "launcher": launcher,
        "next_role": role,
        "role_label": ROLE_LABELS[role],
        "status": status,
        "task": task_name,
        "reason": reason,
        "command": command,
        "target": target,
        "boundary": T0_BOUNDARY,
        "goal_intake": build_goal_intake(goal, reason),
        "managed_sessions": sessions,
        "subagent_prompts": subagent_prompts,
        "launch_commands": launch_commands,
        "supervisor_launch_command": supervisor_launch_command,
        "session_manifest": session_manifest,
        "completion_audit": completion_audit,
    }


def format_text(payload: dict[str, str]) -> str:
    lines = [
        f"state={payload['state']}",
        f"mode={payload['mode']}",
        format_selection(
            payload["next_role"],
            payload["status"],
            None,
            payload["reason"],
        ).replace("task=none", f"task={payload['task']}"),
        f"command={payload['command']}",
        f"boundary={payload['boundary']}",
        "target:",
        payload["target"],
    ]
    goal_intake = payload.get("goal_intake")
    if goal_intake:
        lines.append("goal_intake:")
        lines.append(json.dumps(goal_intake, ensure_ascii=False, sort_keys=True))
    sessions = payload.get("managed_sessions", [])
    if sessions:
        lines.append("managed_sessions:")
        for session in sessions:
            lines.append(f"- title={session['title']} command={session['command']}")
    launch_commands = payload.get("launch_commands", [])
    if launch_commands:
        lines.append("launch_commands:")
        for command in launch_commands:
            lines.append(f"- {command}")
    subagent_prompts = payload.get("subagent_prompts", [])
    if subagent_prompts:
        lines.append("subagent_prompts:")
        for item in subagent_prompts:
            if isinstance(item, dict):
                lines.append(f"- role={item.get('role')} dispatch_order={item.get('dispatch_order')}")
    target_files = payload.get("target_files", [])
    if target_files:
        lines.append("target_files:")
        for item in target_files:
            if isinstance(item, dict):
                lines.append(f"- {item.get('role')} path={item.get('path')}")
    manifest = payload.get("session_manifest")
    if manifest:
        lines.append("session_manifest:")
        lines.append(json.dumps(manifest, ensure_ascii=False, sort_keys=True))
    return "\n".join(lines)


def main(argv: Optional[list[str]] = None) -> int:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".", help="Project root containing docs/taskboard")
    parser.add_argument("--goal", help="User goal for the T0 run")
    parser.add_argument(
        "--mode",
        choices=BACKEND_MODES,
        default="auto",
        help=(
            "T0 backend mode. auto routes simple goals to native subagents and "
            "complex or explicitly isolated goals to managed terminals."
        ),
    )
    parser.add_argument(
        "--launcher",
        choices=("none", "windows-terminal", "powershell", "tmux"),
        default="none",
        help="Optional shell launcher command family to emit for managed role sessions",
    )
    parser.add_argument(
        "--agent-template",
        default=DEFAULT_AGENT_TEMPLATE,
        help=(
            "Command template used inside each launched role terminal. Supports "
            "{role}, {title}, {command}, {target}, and {target_file}."
        ),
    )
    parser.add_argument(
        "--target-dir",
        help="Directory for generated per-role target files referenced by {target_file}. Defaults to .taskboard/targets.",
    )
    parser.add_argument("--format", choices=("text", "json"), default="text")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    target_dir = Path(args.target_dir).resolve() if args.target_dir else default_target_dir(root)
    write_runtime_goal(root, args.goal)

    try:
        payload = dispatch(root, args.goal, args.mode, args.launcher, args.agent_template, target_dir)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    managed_sessions = payload.get("managed_sessions", [])
    payload["target_files"] = (
        write_role_target_files(managed_sessions)
        if payload.get("mode") == "terminal"
        and launcher_needs_target_files(args.launcher, args.agent_template)
        and isinstance(managed_sessions, list)
        else []
    )
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    else:
        print(format_text(payload))
    return 0


if __name__ == "__main__":
    from taskboard_console import configure_utf8_output

    configure_utf8_output()
    raise SystemExit(main())
