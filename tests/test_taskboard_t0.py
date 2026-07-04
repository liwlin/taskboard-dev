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
            )

        self.assertEqual(output["mode"], "subagent")
        self.assertEqual(output["requested_mode"], "auto")
        self.assertEqual(output["backend"]["kind"], "taskboard-subagent-backend")
        self.assertEqual(output["backend_policy"]["classification"], "simple")
        self.assertEqual(output["launch_commands"], [])
        self.assertEqual(len(output["subagent_prompts"]), 3)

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
        self.assertEqual(output["mode"], "subagent")
        self.assertEqual(output["next_role"], "T2")
        self.assertEqual(output["command"], "dispatch isolated subagents: /taskboard-dev T1, /taskboard-dev T2, /taskboard-dev T3")
        self.assertEqual(output["task"], "TASK-001.v1.T2-待审核代码-L2.md")
        self.assertIn("完成登录功能", output["target"])
        self.assertIn("T2", output["target"])
        self.assertIn("taskboard.py", output["target"])
        self.assertIn(f'--root "{root}" alive T2', output["target"])
        self.assertIn(f'--root "{root}" cycle T2', output["target"])
        self.assertIn("Role runtime contract", output["target"])
        self.assertIn("assigned_role: T2", output["target"])
        self.assertIn("managed_by: T0", output["target"])
        self.assertIn("do not execute T0/T1/T3 responsibilities", output["target"])
        self.assertIn("do not rely on another role's chat context", output["target"])
        self.assertIn("Worker loop contract", output["target"])
        self.assertIn("Continue cycling this role while unblocked T2 work is available", output["target"])
        self.assertIn("Do not terminate just because this role queue is empty", output["target"])
        self.assertIn("refresh your liveness marker at the start of each cycle", output["target"])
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
            )

        self.assertEqual(output["state"], "dispatch")
        self.assertEqual(output["next_role"], "T1")
        self.assertEqual(output["status"], "T1-create-or-revise")
        self.assertEqual(output["reason"], "completion-audit-missing-evidence")
        self.assertEqual(output["completion_audit"]["state"], "incomplete")
        self.assertIn("no archived TASK evidence", output["completion_audit"]["missing_evidence"])
        self.assertEqual(output["subagent_prompts"][0]["role"], "T1")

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

    def test_role_target_files_include_idle_recheck_contract(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_t0(
                root,
                "--goal",
                "Ship demo",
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

    def test_text_output_lists_written_role_target_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            text = self.run_t0_text(
                root,
                "--goal",
                "Ship demo",
            )

        self.assertIn("target_files:", text)
        self.assertIn("T1 path=", text)
        self.assertIn("taskboard-T1.md", text)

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
            )

        self.assertEqual(output["mode"], "subagent")
        self.assertEqual(output["backend"]["kind"], "taskboard-subagent-backend")
        self.assertEqual(output["backend"]["isolation"], "native-subagent-context")
        self.assertEqual(output["command"], "dispatch isolated subagents: /taskboard-dev T1, /taskboard-dev T2, /taskboard-dev T3")
        self.assertEqual(output["launch_commands"], [])
        self.assertEqual(len(output["target_files"]), 3)
        prompts = output["subagent_prompts"]
        self.assertEqual([item["role"] for item in prompts], ["T1", "T2", "T3"])
        self.assertEqual(prompts[0]["dispatch_order"], 1)
        self.assertIn("Read SKILL.md and references/role-t1.md", prompts[0]["prompt"])
        self.assertIn("Use this embedded target as the T0-managed role inbox", prompts[0]["prompt"])
        self.assertIn("Do not inherit T0 private reasoning", prompts[0]["prompt"])
        self.assertIn("Startup skill gate", prompts[0]["prompt"])


if __name__ == "__main__":
    unittest.main()
