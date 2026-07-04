from pathlib import Path
import json
import os
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "taskboard_t0.py"


class TaskboardT0Test(unittest.TestCase):
    def run_t0(self, root: Path, *args: str) -> dict:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root), "--format", "json", *args],
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        return json.loads(result.stdout)

    def run_t0_text(self, root: Path, *args: str) -> str:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root), *args],
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        return result.stdout

    def write_task(self, taskboard: Path, name: str) -> None:
        (taskboard / name).write_text("# task\n\n**Wave**: 1\n", encoding="utf-8")

    def test_auto_mode_uses_native_subagents_for_simple_goals_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Fix the README typo",
                "--launcher",
                "windows-terminal",
            )

        self.assertEqual(output["mode"], "subagent")
        self.assertEqual(output["requested_mode"], "auto")
        self.assertEqual(output["backend"]["kind"], "taskboard-subagent-backend")
        self.assertEqual(output["backend_policy"]["classification"], "simple")
        self.assertEqual(output["launch_commands"], [])
        self.assertEqual(len(output["subagent_prompts"]), 3)

    def test_auto_mode_uses_managed_terminals_for_complex_or_requested_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "复杂 milestone：请自动创建三个终端隔离执行完整端到端重构",
                "--launcher",
                "windows-terminal",
            )

        self.assertEqual(output["mode"], "terminal")
        self.assertEqual(output["requested_mode"], "auto")
        self.assertEqual(output["backend"]["kind"], "taskboard-terminal-backend")
        self.assertEqual(output["backend_policy"]["classification"], "complex")
        self.assertEqual(len(output["launch_commands"]), 3)
        self.assertEqual(output["subagent_prompts"], [])

    def test_explicit_terminal_mode_overrides_simple_goal_classification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Fix typo",
                "--mode",
                "terminal",
                "--launcher",
                "windows-terminal",
            )

        self.assertEqual(output["mode"], "terminal")
        self.assertEqual(output["requested_mode"], "terminal")
        self.assertEqual(output["backend_policy"]["reason"], "explicit-mode")
        self.assertEqual(len(output["launch_commands"]), 3)

    def test_generated_commands_embed_absolute_root(self):
        # Field finding 2026-07: subagent prompts carried `--root .`, which lands
        # on the wrong board whenever the spawning session's cwd is not the
        # project root (terminal launches have Set-Location; subagents do not).
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            output = self.run_t0(root, "--goal", "Fix the README typo")

        target = output["managed_sessions"][0]["target"]
        self.assertIn(f'--root "{root}"', target)
        self.assertNotIn("--root . ", target)
        prompt = output["subagent_prompts"][0]["prompt"]
        self.assertIn(f'--root "{root}"', prompt)

    def test_dispatches_highest_priority_active_task_with_role_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            self.write_task(taskboard, "TASK-003.v1.T3-待执行.md")
            self.write_task(taskboard, "TASK-001.v1.T2-待审核代码-L2.md")

            output = self.run_t0(root, "--goal", "完成登录功能")

        self.assertEqual(output["state"], "dispatch")
        self.assertEqual(output["mode"], "terminal")
        self.assertEqual(output["next_role"], "T2")
        self.assertEqual(output["command"], "start managed terminals: /taskboard-dev T1, /taskboard-dev T2, /taskboard-dev T3")
        self.assertEqual(output["task"], "TASK-001.v1.T2-待审核代码-L2.md")
        self.assertIn("完成登录功能", output["target"])
        self.assertIn("T2", output["target"])
        self.assertIn("taskboard.py", output["target"])
        self.assertIn(f'--root "{root}" alive T2', output["target"])
        self.assertIn("--task TASK-001.v1.", output["target"])
        self.assertIn("--assignment-id T2:TASK-001.v1.", output["target"])
        self.assertIn("Role runtime contract", output["target"])
        self.assertIn("assigned_role: T2", output["target"])
        self.assertIn("managed_by: T0", output["target"])
        self.assertIn("do not execute T0/T1/T3 responsibilities", output["target"])
        self.assertIn("do not rely on another role's chat context", output["target"])
        self.assertIn("Worker loop contract", output["target"])
        self.assertIn("Continue cycling this role while unblocked T2 work is available", output["target"])
        self.assertIn("Do not terminate just because this role queue is empty", output["target"])
        self.assertIn("refresh your heartbeat at the start of each cycle", output["target"])
        self.assertIn("Interactive prompt contract", output["target"])
        self.assertIn("Do not open interactive choice prompts", output["target"])
        self.assertIn("role-local, reversible technical choices", output["target"])
        self.assertIn("T0 manager-only", output["boundary"])
        self.assertIn("不直接执行开发任务", output["boundary"])
        self.assertEqual(
            [session["role"] for session in output["managed_sessions"]],
            ["T1", "T2", "T3"],
        )
        self.assertEqual(
            [session["title"] for session in output["managed_sessions"]],
            ["taskboard-T1", "taskboard-T2", "taskboard-T3"],
        )
        manifest = output["session_manifest"]
        self.assertEqual(manifest["managed_by"], "T0")
        self.assertEqual(manifest["next_role"], "T2")
        self.assertEqual(manifest["roles"], ["T1", "T2", "T3"])
        self.assertEqual(manifest["recovery_order"][0], "T2")
        self.assertIn("TASKBOARD filenames", manifest["sync_contract"])
        self.assertIn('taskboard_next.py" --role T0', " ".join(manifest["health_checks"]))
        self.assertNotIn("python scripts/", " ".join(manifest["health_checks"]))

    def test_goal_without_active_tasks_dispatches_t1_to_create_board_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(root, "--goal", "完成支付模块")

        self.assertEqual(output["state"], "dispatch")
        self.assertEqual(output["next_role"], "T1")
        self.assertEqual(output["status"], "T1-create-or-revise")
        self.assertEqual(len(output["managed_sessions"]), 3)
        self.assertEqual(output["managed_sessions"][0]["command"], "/taskboard-dev T1")
        self.assertIn("taskboard.py", output["target"])
        self.assertIn(f'--root "{root}" alive T1', output["target"])
        self.assertIn("taskboard_sessions.py", output["target"])
        self.assertIn(f'--root "{root}" heartbeat --role T1', output["target"])
        self.assertIn("创建或修订", output["target"])

    def test_t0_output_includes_goal_intake_packet_not_requirements(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(root, "--goal", "Ship demo")
            text = self.run_t0_text(root, "--goal", "Ship demo")

        intake = output["goal_intake"]
        self.assertEqual(intake["kind"], "taskboard-t0-goal-intake")
        self.assertEqual(intake["created_by"], "T0")
        self.assertEqual(intake["next_owner"], "T1")
        self.assertEqual(intake["user_goal"], "Ship demo")
        self.assertIn("requirements", intake["forbidden_fields"])
        self.assertIn("architecture", intake["forbidden_fields"])
        self.assertIn("interface_specs", intake["forbidden_fields"])
        self.assertIn("task_splits", intake["forbidden_fields"])
        self.assertIn("acceptance_criteria", intake["forbidden_fields"])
        forbidden_patterns = " ".join(intake["forbidden_seed_patterns"])
        self.assertIn("REQ IDs", forbidden_patterns)
        self.assertIn("priority labels", forbidden_patterns)
        self.assertIn("interface signatures", forbidden_patterns)
        self.assertIn("MAP risk areas", forbidden_patterns)
        self.assertIn("goal_intake:", text)
        self.assertIn("taskboard-t0-goal-intake", text)

    def test_empty_board_without_goal_requests_t0_goal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(root)

        self.assertEqual(output["state"], "needs-goal")
        self.assertEqual(output["next_role"], "T0")
        self.assertEqual(output["command"], "/taskboard-dev T0")
        self.assertEqual(output["task"], "none")
        self.assertIn("用户目标", output["target"])
        self.assertIn("T0 manager-only", output["boundary"])
        self.assertEqual(output["managed_sessions"], [])
        self.assertEqual(output["session_manifest"]["roles"], [])

    def test_completion_sentinel_without_audit_evidence_dispatches_t1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")

            output = self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )

        self.assertEqual(output["state"], "dispatch")
        self.assertEqual(output["next_role"], "T1")
        self.assertEqual(output["status"], "T1-create-or-revise")
        self.assertEqual(output["reason"], "completion-audit-missing-evidence")
        self.assertEqual(output["completion_audit"]["state"], "incomplete")
        self.assertIn("no archived TASK evidence", output["completion_audit"]["missing_evidence"])
        self.assertIn("taskboard-T1", output["launch_commands"][0])

    def test_explicit_new_goal_resets_stale_completion_sentinel_and_refreshes_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard" / "archive").mkdir(parents=True)
            (root / "docs" / "taskboard" / "archive" / "TASK-001.v1.完成.md").write_text(
                "# done\n", encoding="utf-8"
            )
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n旧目标\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text(
                "# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8"
            )
            (root / "docs" / "dev-log.md").write_text("- TASK-001 done\n", encoding="utf-8")
            goal_file = root / ".taskboard" / "t0" / "goal.json"
            goal_file.parent.mkdir(parents=True)
            goal_file.write_text(
                json.dumps({"kind": "taskboard-t0-goal", "version": 1, "goal": "旧目标"}, ensure_ascii=False),
                encoding="utf-8",
            )

            output = self.run_t0(
                root,
                "--goal",
                "新目标",
                "--launcher",
                "windows-terminal",
            )
            t1_target = (root / ".taskboard" / "targets" / "taskboard-T1.md").read_text(encoding="utf-8")
            state_text = (root / "docs" / "STATE.md").read_text(encoding="utf-8")
            intake_tasks = sorted((root / "docs" / "taskboard").glob("TASK-*.v1.T1-方案需修改.md"))

        self.assertEqual(output["state"], "dispatch")
        self.assertEqual(output["next_role"], "T1")
        self.assertEqual(output["reason"], "matched-active-task")
        self.assertEqual(len(intake_tasks), 1)
        self.assertIn("新目标", t1_target)
        self.assertNotIn("旧目标", t1_target)
        self.assertIn("Goal Complete**: no", state_text)

    def test_explicit_changed_goal_creates_t1_intake_task_for_running_workers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            self.write_task(taskboard, "TASK-012.v1.T3-待执行.md")
            goal_file = root / ".taskboard" / "t0" / "goal.json"
            goal_file.parent.mkdir(parents=True)
            goal_file.write_text(
                json.dumps({"kind": "taskboard-t0-goal", "version": 1, "goal": "old milestone"}),
                encoding="utf-8",
            )

            self.run_t0(root, "--goal", "new face recognition requirement")
            self.run_t0(root, "--goal", "new face recognition requirement")
            intake_tasks = sorted(taskboard.glob("TASK-*.v1.T1-方案需修改.md"))
            marker = root / ".taskboard" / "t0" / "goal-intake-task.json"
            marker_exists = marker.exists()
            intake_text = intake_tasks[0].read_text(encoding="utf-8") if intake_tasks else ""

        self.assertEqual(len(intake_tasks), 1)
        self.assertTrue(marker_exists)
        self.assertIn("kind: taskboard-t0-goal-intake-task", intake_text)
        self.assertIn("new face recognition requirement", intake_text)
        self.assertIn("source material only", intake_text)
        self.assertIn("T1 owns requirement decomposition", intake_text)
        self.assertNotIn("REQ-001", intake_text)

    def test_same_goal_resubmission_on_empty_unfinished_board_creates_intake_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            goal_file = root / ".taskboard" / "t0" / "goal.json"
            goal_file.parent.mkdir(parents=True)
            goal_file.write_text(
                json.dumps({"kind": "taskboard-t0-goal", "version": 1, "goal": "unfinished milestone"}),
                encoding="utf-8",
            )

            self.run_t0(root, "--goal", "unfinished milestone")
            intake_tasks = sorted((root / "docs" / "taskboard").glob("TASK-*.v1.T1-方案需修改.md"))
            intake_text = intake_tasks[0].read_text(encoding="utf-8") if intake_tasks else ""

        self.assertEqual(len(intake_tasks), 1)
        self.assertIn("kind: taskboard-t0-goal-intake-task", intake_text)
        self.assertIn("unfinished milestone", intake_text)

    def test_same_goal_resubmission_with_active_tasks_does_not_create_intake_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            self.write_task(taskboard, "TASK-007.v1.T3-待执行.md")
            goal_file = root / ".taskboard" / "t0" / "goal.json"
            goal_file.parent.mkdir(parents=True)
            goal_file.write_text(
                json.dumps({"kind": "taskboard-t0-goal", "version": 1, "goal": "running milestone"}),
                encoding="utf-8",
            )

            self.run_t0(root, "--goal", "running milestone")
            intake_tasks = sorted(taskboard.glob("TASK-*.v1.T1-方案需修改.md"))

        self.assertEqual(len(intake_tasks), 0)

    def test_same_goal_resubmission_on_completed_board_does_not_create_intake_task(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard" / "archive").mkdir(parents=True)
            (root / "docs" / "taskboard" / "archive" / "TASK-001.v1.完成.md").write_text(
                "# done\n", encoding="utf-8"
            )
            (root / "docs" / "STATE.md").write_text(
                "# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8"
            )
            goal_file = root / ".taskboard" / "t0" / "goal.json"
            goal_file.parent.mkdir(parents=True)
            goal_file.write_text(
                json.dumps({"kind": "taskboard-t0-goal", "version": 1, "goal": "done milestone"}),
                encoding="utf-8",
            )

            self.run_t0(root, "--goal", "done milestone")
            intake_tasks = sorted((root / "docs" / "taskboard").glob("TASK-*.v1.T1-方案需修改.md"))

        self.assertEqual(len(intake_tasks), 0)

    def test_windows_terminal_launcher_commands_use_agent_template(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "完成支付模块",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt "{target}"',
            )

        commands = output["launch_commands"]
        self.assertEqual(len(commands), 3)
        self.assertIn("wt -w taskboard", commands[0])
        self.assertIn('--title "taskboard-T1"', commands[0])
        self.assertIn("codex --prompt", commands[0])
        self.assertIn('`"用户目标', commands[0])
        self.assertIn("完成支付模块", commands[0])
        self.assertIn("taskboard-T2", commands[1])
        self.assertIn("taskboard-T3", commands[2])

    def test_default_claude_template_uses_short_target_file_pointer_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
            )
            t1_target = root / ".taskboard" / "targets" / "taskboard-T1.md"
            t1_launch = root / ".taskboard" / "targets" / "taskboard-T1.launch.ps1"
            t1_target_exists = t1_target.exists()
            t1_launch_exists = t1_launch.exists()
            t1_launch_text = t1_launch.read_text(encoding="utf-8") if t1_launch_exists else ""

        self.assertTrue(t1_target_exists)
        self.assertTrue(t1_launch_exists)
        self.assertEqual(output["managed_sessions"][0]["target_file"], str(t1_target))
        self.assertIn("taskboard-T1.launch.ps1", output["launch_commands"][0])
        self.assertIn("-File", output["launch_commands"][0])
        self.assertNotIn("-Command", output["launch_commands"][0])
        self.assertNotIn("& claude", output["launch_commands"][0])
        self.assertNotIn("Ship demo", output["launch_commands"][0])
        self.assertIn("read the UTF-8 target file", t1_launch_text)
        self.assertIn("taskboard-T1.md", t1_launch_text)
        self.assertIn("taskboard.py", t1_launch_text)
        self.assertIn("--root . alive T1", t1_launch_text)
        self.assertIn("Get-ChildItem Env:", t1_launch_text)
        self.assertIn("CLAUDE_CODE_GIT_BASH_PATH", t1_launch_text)
        self.assertIn("--dangerously-skip-permissions", t1_launch_text)
        self.assertNotIn("python scripts/taskboard.py", t1_launch_text)
        self.assertLess(
            t1_launch_text.index("--root . alive T1"),
            t1_launch_text.index("& $agentCommand --name 'taskboard-T1' --dangerously-skip-permissions $prompt"),
        )
        self.assertIn("& $agentCommand --name 'taskboard-T1' --dangerously-skip-permissions $prompt", t1_launch_text)
        self.assertIn("{ $env:TASKBOARD_AGENT_CMD } else { 'claude' }", t1_launch_text)
        self.assertNotIn("Ship demo", t1_launch_text)

    def test_default_claude_launch_script_starts_worker_in_client_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
            )
            launch_texts = {
                role: (root / ".taskboard" / "targets" / f"taskboard-{role}.launch.ps1").read_text(
                    encoding="utf-8"
                )
                for role in ("T1", "T2", "T3")
            }

        for role, text in launch_texts.items():
            self.assertIn(f"/loop 2m /taskboard-dev {role}", text)
            self.assertLess(
                text.index(f"--root . alive {role}"),
                text.index(f"/loop 2m /taskboard-dev {role}"),
            )
            self.assertIn("taskboard_sessions.py", text)
            self.assertIn("--root . heartbeat", text)
            self.assertIn("CLAUDE_CODE_GIT_BASH_PATH", text)
            self.assertIn("--dangerously-skip-permissions", text)
            # Supervised restart loop: agent restarts until a machine-decidable gate fires.
            self.assertIn("while ($true) {", text)
            self.assertIn(f"cycle {role} --gate", text)
            self.assertIn("if ($LASTEXITCODE -eq 10) { break }", text)
            self.assertIn(f".taskboard\\pause\\{role}", text)
            self.assertIn(f"launch-fault-{role}.json", text)
            self.assertIn("$fastExitCount -ge 3", text)
            # The restart gate runs after the agent exits, and alive refresh is inside the loop.
            self.assertLess(
                text.index("& $agentCommand --name"),
                text.index(f"cycle {role} --gate"),
            )
            self.assertLess(text.index("while ($true) {"), text.index(f"--root . alive {role}"))

    def prepare_launch_runtime(self, root: Path) -> Path:
        """Generate launch scripts and a stub agent; return the T1 launch script path."""
        (root / "docs" / "taskboard").mkdir(parents=True, exist_ok=True)
        self.run_t0(root, "--goal", "Ship demo", "--launcher", "windows-terminal")
        stub = root / "stub-agent.cmd"
        stub.write_text("@echo agent-run>> agent-runs.log\r\n@exit /b 0\r\n", encoding="ascii")
        return root / ".taskboard" / "targets" / "taskboard-T1.launch.ps1"

    def run_launch_script(self, root: Path, script: Path) -> "subprocess.CompletedProcess[str]":
        env = dict(os.environ)
        env["TASKBOARD_AGENT_CMD"] = str(root / "stub-agent.cmd")
        env["TASKBOARD_RESTART_DELAY_SECONDS"] = "0"
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            cwd=root,
            env=env,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=180,
        )

    def agent_run_count(self, root: Path) -> int:
        log = root / "agent-runs.log"
        if not log.exists():
            return 0
        return len([line for line in log.read_text(encoding="ascii").splitlines() if line.strip()])

    @unittest.skipUnless(os.name == "nt", "supervised launch loop runtime test requires Windows PowerShell")
    def test_launch_script_runtime_exits_once_goal_complete_gate_fires(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = self.prepare_launch_runtime(root)
            (root / "docs" / "STATE.md").write_text(
                "# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8"
            )

            result = self.run_launch_script(root, script)
            runs = self.agent_run_count(root)
            alive_exists = (root / ".taskboard" / "alive" / "T1").exists()
            fault_exists = (root / ".taskboard" / "t0" / "launch-fault-T1.json").exists()

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(runs, 1)
        self.assertTrue(alive_exists)
        self.assertFalse(fault_exists)

    @unittest.skipUnless(os.name == "nt", "supervised launch loop runtime test requires Windows PowerShell")
    def test_launch_script_runtime_restarts_agent_then_stops_at_fast_exit_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = self.prepare_launch_runtime(root)

            result = self.run_launch_script(root, script)
            runs = self.agent_run_count(root)
            fault_path = root / ".taskboard" / "t0" / "launch-fault-T1.json"
            fault_text = fault_path.read_text(encoding="utf-8") if fault_path.exists() else ""

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(runs, 3)
        self.assertIn("agent-fast-exit-loop", fault_text)

    @unittest.skipUnless(os.name == "nt", "supervised launch loop runtime test requires Windows PowerShell")
    def test_launch_script_runtime_stops_on_user_pause_marker(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = self.prepare_launch_runtime(root)
            pause = root / ".taskboard" / "pause" / "T1"
            pause.parent.mkdir(parents=True)
            pause.touch()

            result = self.run_launch_script(root, script)
            runs = self.agent_run_count(root)
            fault_exists = (root / ".taskboard" / "t0" / "launch-fault-T1.json").exists()

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(runs, 1)
        self.assertFalse(fault_exists)

    def test_terminal_dispatch_writes_resident_supervisor_launch_script(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
            )
            script = root / ".taskboard" / "targets" / "taskboard-T0-supervisor.launch.ps1"
            script_text = script.read_text(encoding="utf-8") if script.exists() else ""

        self.assertEqual(len(output["launch_commands"]), 3)
        self.assertIn("taskboard-T0-supervisor.launch.ps1", output["supervisor_launch_command"])
        self.assertIn('--title "taskboard-T0-supervisor"', output["supervisor_launch_command"])
        self.assertIn("taskboard_start.py", script_text)
        self.assertIn("--progress", script_text)
        self.assertIn("--checkout-owner-id taskboard-t0-supervisor", script_text)
        self.assertIn("while ($true) {", script_text)
        self.assertIn("if ($code -eq 0 -or $code -eq 2 -or $code -eq 4 -or $code -eq 130) { break }", script_text)
        self.assertIn("if ($code -eq 3) { $fastExitCount = 0; Start-Sleep -Seconds $stopGateRecheckSeconds; continue }", script_text)
        self.assertIn(".taskboard\\pause\\T0", script_text)
        self.assertIn("launch-fault-T0-supervisor.json", script_text)
        self.assertNotIn("python scripts/", script_text)
        self.assertNotIn("Ship demo", script_text)

    def test_subagent_dispatch_has_no_supervisor_launch_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Fix the README typo",
                "--launcher",
                "windows-terminal",
            )

        self.assertEqual(output["mode"], "subagent")
        self.assertEqual(output["supervisor_launch_command"], "")

    def run_supervisor_script(self, root: Path, stub_lines: str, extra_env=None):
        (root / "docs" / "taskboard").mkdir(parents=True, exist_ok=True)
        self.run_t0(root, "--goal", "Ship demo", "--launcher", "windows-terminal")
        stub = root / "stub-supervisor.cmd"
        stub.write_text(stub_lines, encoding="ascii")
        env = dict(os.environ)
        env["TASKBOARD_SUPERVISOR_CMD"] = str(stub)
        env["TASKBOARD_RESTART_DELAY_SECONDS"] = "0"
        env["TASKBOARD_STOP_GATE_RECHECK_SECONDS"] = "0"
        if extra_env:
            env.update(extra_env)
        script = root / ".taskboard" / "targets" / "taskboard-T0-supervisor.launch.ps1"
        return subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
            cwd=root,
            env=env,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
            timeout=180,
        )

    def supervisor_run_count(self, root: Path) -> int:
        log = root / "supervisor-runs.log"
        if not log.exists():
            return 0
        return len([line for line in log.read_text(encoding="ascii").splitlines() if line.strip()])

    @unittest.skipUnless(os.name == "nt", "supervisor loop runtime test requires Windows PowerShell")
    def test_supervisor_script_runtime_stays_resident_across_stop_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stub = (
                "@if exist sup-flag (echo sup-run>> supervisor-runs.log & exit /b 0) "
                "else (echo x> sup-flag & echo sup-run>> supervisor-runs.log & exit /b 3)\r\n"
            )

            result = self.run_supervisor_script(root, stub)
            runs = self.supervisor_run_count(root)
            fault_exists = (root / ".taskboard" / "t0" / "launch-fault-T0-supervisor.json").exists()

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(runs, 2)
        self.assertFalse(fault_exists)

    @unittest.skipUnless(os.name == "nt", "supervisor loop runtime test requires Windows PowerShell")
    def test_supervisor_script_runtime_stops_after_repeated_crashes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stub = "@echo sup-run>> supervisor-runs.log\r\n@exit /b 7\r\n"

            result = self.run_supervisor_script(root, stub)
            runs = self.supervisor_run_count(root)
            fault_path = root / ".taskboard" / "t0" / "launch-fault-T0-supervisor.json"
            fault_text = fault_path.read_text(encoding="utf-8") if fault_path.exists() else ""

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(runs, 3)
        self.assertIn("supervisor-fast-exit-loop", fault_text)

    def test_agent_template_can_reference_role_target_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "完成支付模块",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            t1_target = root / ".taskboard" / "targets" / "taskboard-T1.md"
            t1_target_exists = t1_target.exists()
            t1_target_text = t1_target.read_text(encoding="utf-8") if t1_target_exists else ""

        first_session = output["managed_sessions"][0]
        self.assertEqual(first_session["target_file"], str(root.resolve() / ".taskboard" / "targets" / "taskboard-T1.md"))
        self.assertIn("taskboard-T1.md", output["launch_commands"][0])
        self.assertIn("codex --prompt-file", output["launch_commands"][0])
        self.assertTrue(t1_target_exists)
        self.assertEqual(output["target_files"][0]["role"], "T1")
        self.assertIn("managed_by: T0", t1_target_text)
        self.assertIn("assigned_role: T1", t1_target_text)
        self.assertIn("Worker loop contract", t1_target_text)
        self.assertIn("Do not stop after one action if more T1 work is available", t1_target_text)

    def test_role_target_files_include_idle_recheck_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            target_texts = [
                (root / ".taskboard" / "targets" / f"taskboard-{role}.md").read_text(encoding="utf-8")
                for role in ("T1", "T2", "T3")
            ]

        for text in target_texts:
            self.assertIn("Idle recheck contract", text)
            self.assertIn("taskboard.py", text)
            self.assertIn(f'--root "{root}" cycle', text)
            self.assertIn("idle-recheck", text)
            self.assertIn("Do not terminate just because this role queue is empty", text)
            self.assertIn("Do not cancel the client /loop", text)
            self.assertIn("sleep/yield for the configured interval", text)
            self.assertIn("goal completion, stop gate, explicit user pause, or context-limit restart", text)

    def test_role_target_files_include_cross_day_cold_resume_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            target_texts = [
                (root / ".taskboard" / "targets" / f"taskboard-{role}.md").read_text(encoding="utf-8")
                for role in ("T1", "T2", "T3")
            ]

        for text in target_texts:
            self.assertIn("Cross-day cold resume contract", text)
            self.assertIn("Terminal identity is role-bound; topic identity is TASK-bound", text)
            self.assertIn("Treat a fresh terminal as normal", text)
            self.assertIn("recover the topic from TASKBOARD state", text)
            self.assertIn("Do not rely on claude --resume", text)
            self.assertIn("Never treat a resumed chat session as authoritative", text)
            self.assertIn("only as an optimization for the same role, same TASK, and same TASK version", text)
            self.assertIn("After every Pending item completion, update the TASK immediately", text)
            self.assertIn("refresh Current Instruction to the next concrete step", text)
            self.assertIn("Current Instruction", text)
            self.assertIn("Before pause, shutdown, or context-limit restart", text)

    def test_role_target_files_mark_t0_input_as_goal_intake_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            t1_text = (root / ".taskboard" / "targets" / "taskboard-T1.md").read_text(encoding="utf-8")
            t2_text = (root / ".taskboard" / "targets" / "taskboard-T2.md").read_text(encoding="utf-8")
            t3_text = (root / ".taskboard" / "targets" / "taskboard-T3.md").read_text(encoding="utf-8")

        for text in (t1_text, t2_text, t3_text):
            self.assertIn("T0 input boundary", text)
            self.assertIn("goal intake and source material only", text)
            self.assertIn("not T0-authored requirements, architecture, interface specs, task splits, or acceptance criteria", text)
            self.assertIn("Do not pre-fill REQ counts, priorities, interface signatures, task IDs, acceptance rows, or MAP risk sections", text)
            self.assertIn("T1 owns requirement decomposition and TASK creation", text)

    def test_role_target_files_include_default_tooling_contracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            t1_text = (root / ".taskboard" / "targets" / "taskboard-T1.md").read_text(encoding="utf-8")
            t2_text = (root / ".taskboard" / "targets" / "taskboard-T2.md").read_text(encoding="utf-8")
            t3_text = (root / ".taskboard" / "targets" / "taskboard-T3.md").read_text(encoding="utf-8")

        self.assertIn("Default tooling contract", t1_text)
        self.assertIn("T1 MUST use available planning/brainstorming skills", t1_text)
        self.assertIn("superpowers:brainstorming", t1_text)
        self.assertIn("superpowers:writing-plans", t1_text)
        self.assertIn("record the fallback reason", t1_text)

        self.assertIn("Default tooling contract", t2_text)
        self.assertIn("T2 L2 code reviews default to an independent review tool", t2_text)
        self.assertIn("Codex code review", t2_text)
        self.assertIn("superpowers:requesting-code-review", t2_text)
        self.assertIn("L3 code reviews MUST run dual-pass review", t2_text)

        self.assertIn("Default tooling contract", t3_text)
        self.assertIn("T3 MUST assess whether the implementation can be split", t3_text)
        self.assertIn("Codex native subagents", t3_text)
        self.assertIn("available multi-agent tools", t3_text)
        self.assertIn("T3 remains responsible for integration, final verification, and commit", t3_text)

    def test_role_target_files_require_tooling_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            target_texts = [
                (root / ".taskboard" / "targets" / f"taskboard-{role}.md").read_text(encoding="utf-8")
                for role in ("T1", "T2", "T3")
            ]

        for text in target_texts:
            self.assertIn("Required skills evidence", text)
            self.assertIn("Record the tool or skill used", text)
            self.assertIn("fallback reason", text)

    def test_role_target_files_include_startup_skill_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            target_texts = [
                (root / ".taskboard" / "targets" / f"taskboard-{role}.md").read_text(encoding="utf-8")
                for role in ("T1", "T2", "T3")
            ]

        for role, text in zip(("T1", "T2", "T3"), target_texts):
            self.assertIn("Startup skill gate", text)
            self.assertIn(f"Before any TASKBOARD action, load `/taskboard-dev {role}`", text)
            self.assertIn("invoke the required role tools/skills listed below", text)
            self.assertIn("If a required skill/tool is unavailable, record the fallback reason before proceeding", text)

    def test_t2_target_rejects_missing_worker_skill_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            t2_text = (root / ".taskboard" / "targets" / "taskboard-T2.md").read_text(encoding="utf-8")

        self.assertIn("Evidence enforcement gate", t2_text)
        self.assertIn("Missing Required skills evidence is a review failure", t2_text)
        self.assertIn("return the task to the producing role", t2_text)

    def test_role_target_files_include_external_tool_contracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )
            target_texts = [
                (root / ".taskboard" / "targets" / f"taskboard-{role}.md").read_text(encoding="utf-8")
                for role in ("T1", "T2", "T3")
            ]

        for text in target_texts:
            self.assertIn("External tool contract", text)
            self.assertIn("Use GitHub tooling for repository, PR, issue, release, and CI-check work", text)
            self.assertIn("Use Chrome/Browser tooling for web UI inspection", text)
            self.assertIn("Use Computer Use only for local desktop or GUI workflows", text)
            self.assertIn("Do not ask the user to operate these tools for routine role work", text)
            self.assertIn("Respect role boundaries when using external tools", text)

    def test_inline_agent_template_does_not_write_role_target_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt "{target}"',
            )
            target_dir_exists = (root / ".taskboard" / "targets").exists()

        self.assertEqual(len(output["launch_commands"]), 3)
        self.assertEqual(output["target_files"], [])
        self.assertFalse(target_dir_exists)

    def test_text_output_lists_written_role_target_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            text = self.run_t0_text(
                root,
                "--goal",
                "Ship demo",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )

        self.assertIn("target_files:", text)
        self.assertIn("T1 path=", text)
        self.assertIn("taskboard-T1.md", text)

    def test_tmux_launcher_commands_create_isolated_role_windows(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "完成支付模块",
                "--launcher",
                "tmux",
                "--agent-template",
                'codex --prompt "{target}"',
            )

        commands = output["launch_commands"]
        self.assertEqual(commands[0].split()[0:3], ["tmux", "new-session", "-d"])
        self.assertIn("-n taskboard-T1", commands[0])
        self.assertIn("tmux new-window", commands[1])
        self.assertIn("-n taskboard-T2", commands[1])
        self.assertIn("-n taskboard-T3", commands[2])

    def test_subagent_mode_emits_isolated_subagent_prompts_without_launcher_commands(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_t0(
                root,
                "--goal",
                "Ship demo",
                "--mode",
                "subagent",
                "--launcher",
                "windows-terminal",
                "--agent-template",
                'codex --prompt-file "{target_file}"',
            )

        self.assertEqual(output["mode"], "subagent")
        self.assertEqual(output["backend"]["kind"], "taskboard-subagent-backend")
        self.assertEqual(output["backend"]["isolation"], "native-subagent-context")
        self.assertEqual(output["command"], "dispatch isolated subagents: /taskboard-dev T1, /taskboard-dev T2, /taskboard-dev T3")
        self.assertEqual(output["launch_commands"], [])
        self.assertEqual(output["target_files"], [])
        prompts = output["subagent_prompts"]
        self.assertEqual([item["role"] for item in prompts], ["T1", "T2", "T3"])
        self.assertEqual(prompts[0]["dispatch_order"], 1)
        self.assertIn("Read SKILL.md and references/role-t1.md", prompts[0]["prompt"])
        self.assertIn("Use this embedded target as the T0-managed role inbox", prompts[0]["prompt"])
        self.assertIn("Do not inherit T0 private reasoning", prompts[0]["prompt"])
        self.assertIn("Startup skill gate", prompts[0]["prompt"])


if __name__ == "__main__":
    unittest.main()
