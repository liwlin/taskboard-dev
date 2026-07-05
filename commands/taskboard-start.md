---
description: Start or resume the TASKBOARD T0 supervisor with a goal
---

You are starting a taskboard-dev T0-managed development session.

Goal: $ARGUMENTS

1. If the goal above is empty, ask the user for exactly one goal before anything else.
2. Invoke the Skill tool with skill `taskboard-dev` and args `T0` to load the T0 role and its role reference.
3. Run the one-command supervisor entry from the installed skill (adjust the home path for the OS):
   - Windows PowerShell: `python "$env:USERPROFILE\.claude\skills\taskboard-dev\scripts\taskboard_start.py" --root . --goal "<goal>"`
   - POSIX shells: `python "$HOME/.claude/skills/taskboard-dev/scripts/taskboard_start.py" --root . --goal "<goal>"`
4. Stay manager-only per the T0 role reference: T0 advances via the subagent dispatch loop (plan -> spawn -> ack -> done/fail), preferring subagent_type taskboard-t1/t2/t3, and surfaces only true stop gates to the user.
