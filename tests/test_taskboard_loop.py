from pathlib import Path
import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "taskboard_loop.py"
sys.path.insert(0, str(ROOT / "scripts"))
import taskboard_loop as loop_module  # noqa: E402
from taskboard_next import ROLE_PRIORITY  # noqa: E402


T2_CODE_REVIEW = ROLE_PRIORITY["T0"][1][1]


class TaskboardLoopTest(unittest.TestCase):
    def run_loop(self, root: Path, *args: str) -> list[dict]:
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

    def run_loop_text(self, root: Path, *args: str) -> str:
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

    def run_loop_raw(self, root: Path, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root), "--format", "json", *args],
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )

    def test_once_combines_queue_health_and_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(root, "--goal", "Ship demo")

        self.assertEqual(len(output), 1)
        payload = output[0]
        self.assertEqual(payload["state"], "active")
        self.assertEqual(payload["queue_health"]["next"]["role"], "T1")
        self.assertEqual(payload["dispatch"]["next_role"], "T1")
        self.assertIn("T0 supervisor-only", payload["boundary"])
        self.assertIn("keep taskboard-T1 active", " ".join(payload["actions"]))

    def test_auto_backend_routes_simple_goal_to_native_subagent_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(
                root,
                "--goal",
                "Fix the README typo",
                "--iterations",
                "1",
            )

        payload = output[0]
        self.assertEqual(payload["dispatch"]["mode"], "subagent")
        self.assertEqual(payload["dispatch"]["requested_mode"], "auto")
        self.assertEqual(payload["dispatch"]["backend_policy"]["classification"], "simple")
        self.assertEqual(payload["dispatch"]["launch_commands"], [])
        self.assertEqual(payload["subagent_fallback"]["reason"], "auto-simple-goal")
        self.assertEqual(len(payload["subagent_fallback"]["subagent_prompts"]), 3)

    def test_loop_stops_after_needs_goal_iteration_without_sleeping(self):
        payload = {
            "state": "needs-goal",
            "goal": "",
            "boundary": "T0 supervisor-only",
            "dispatch": {"state": "needs-goal"},
        }
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch("taskboard_loop.run_once", return_value=payload), patch(
                "taskboard_loop.time.sleep",
                side_effect=AssertionError("T0 must not sleep-loop without a user goal"),
            ):
                output = loop_module.run_loop(
                    root,
                    None,
                    30,
                    None,
                    300,
                    True,
                    None,
                    None,
                )

        self.assertEqual(len(output), 1)
        self.assertEqual(output[0]["dispatch"]["state"], "needs-goal")

    def test_loop_reports_needs_goal_without_goal_or_project_context(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(root)

        self.assertEqual(output[0]["state"], "needs-goal")
        self.assertEqual(output[0]["dispatch"]["state"], "needs-goal")
        self.assertIn("ask user for one T0 goal", output[0]["actions"])

    def test_loop_resumes_saved_t0_goal_without_retyping_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            first = self.run_loop(root, "--goal", "Ship demo")
            resumed = self.run_loop(root)

        self.assertEqual(first[0]["goal"], "Ship demo")
        self.assertEqual(resumed[0]["goal"], "Ship demo")
        self.assertEqual(resumed[0]["dispatch"]["state"], "dispatch")
        self.assertIn("Ship demo", resumed[0]["dispatch"]["target"])

    def test_loop_stops_when_goal_complete_sentinel_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "docs" / "taskboard" / "archive"
            archive.mkdir(parents=True)
            (archive / "TASK-001.v1.done.md").write_text("# completed task\n", encoding="utf-8")
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")
            (root / "docs" / "dev-log.md").write_text(
                "# Development Log\n\n- TASK-001 completed and verified by T2.\n",
                encoding="utf-8",
            )

            output = self.run_loop(root, "--goal", "Ship demo")

        self.assertEqual(output[0]["state"], "idle")
        self.assertEqual(output[0]["dispatch"]["state"], "complete")
        self.assertEqual(output[0]["dispatch"]["reason"], "goal-complete-sentinel")
        self.assertEqual(output[0]["completion_audit"]["state"], "complete-ready")
        self.assertTrue(output[0]["completion_audit"]["completion_ready"])
        self.assertIn("archived task and dev-log evidence", output[0]["actions"][0])

    def test_loop_keeps_waking_t1_when_completion_audit_is_missing_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "2",
                "--interval-seconds",
                "0",
            )

        self.assertEqual(len(output), 2)
        self.assertEqual(output[0]["state"], "active")
        self.assertEqual(output[0]["dispatch"]["state"], "dispatch")
        self.assertEqual(output[0]["dispatch"]["next_role"], "T1")
        self.assertEqual(output[0]["dispatch"]["reason"], "completion-audit-missing-evidence")
        self.assertEqual(output[0]["completion_audit"]["state"], "incomplete")
        self.assertFalse(output[0]["completion_audit"]["completion_ready"])
        self.assertIn("no archived TASK evidence", output[0]["completion_audit"]["missing_evidence"])
        self.assertIn("wake T1", output[0]["completion_audit"]["user_action"])
        self.assertIn("wake T1", " ".join(output[0]["actions"]))

    def test_loop_event_log_records_missing_completion_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")

            self.run_loop(root, "--goal", "Ship demo")
            event_log = root / ".taskboard" / "t0" / "events.jsonl"
            events = [
                json.loads(line)
                for line in event_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        self.assertFalse(events[0]["completion_ready"])
        self.assertIn("no archived TASK evidence", events[0]["completion_missing_evidence"])
        self.assertIn("wake T1", events[0]["completion_user_action"])

    def test_loop_pauses_worker_launches_for_user_stop_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            (taskboard / "TASK-001.v1.T1-待决策.md").write_text(
                "\n".join(
                    [
                        "# Decide scope",
                        "",
                        "**Wave**: 1",
                        "**Gate**: Product decision",
                        "**Question**: Should T0 continue with option A?",
                        "**Options**:",
                        "- A",
                        "- B",
                        "**Recommended**: A",
                    ]
                ),
                encoding="utf-8",
            )

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
            )

        payload = output[0]
        self.assertEqual(payload["state"], "stop-gate")
        self.assertEqual(payload["dispatch"]["target_files"], [])
        self.assertEqual(payload["stop_gate_report"]["stop_gate_count"], 1)
        self.assertIn("taskboard_decide.py", payload["decision_command"])
        self.assertIn("--task TASK-001.v1.T1-待决策.md", payload["decision_command"])
        self.assertIn('--decision "<user answer>"', payload["decision_command"])
        self.assertIn("Should T0 continue with option A?", " ".join(payload["actions"]))
        self.assertNotIn("reissue target to taskboard-T1", " ".join(payload["actions"]))

    def test_loop_routes_worker_local_technical_decision_back_to_t1(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            (taskboard / "TASK-002.v1.T1-decision.md").write_text(
                "\n".join(
                    [
                        "# Decide study path",
                        "",
                        "**Wave**: 1",
                        "**Gate**: Technical feasibility study choice",
                        "**Question**: Which LLM selection path should T1 evaluate first?",
                        "**Options**:",
                        "- A: Compare providers first",
                        "- B: Assume one provider",
                        "**Recommended**: A",
                    ]
                ),
                encoding="utf-8",
            )

            output = self.run_loop(
                root,
                "--goal",
                "Study LLM options",
            )

        payload = output[0]
        self.assertNotEqual(payload["state"], "stop-gate")
        self.assertEqual(payload["dispatch"]["next_role"], "T1")
        self.assertEqual(payload["dispatch"]["task"], "TASK-002.v1.T1-decision.md")
        self.assertEqual(payload["stop_gate_report"]["stop_gate_count"], 0)
        self.assertEqual(payload["stop_gate_report"]["worker_decision_count"], 1)
        self.assertIn("Do not open interactive choice prompts", payload["dispatch"]["target"])
        self.assertIn("T1 decides planning and study options", payload["dispatch"]["target"])

    def test_loop_stops_after_first_stop_gate_iteration_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            (taskboard / "TASK-001.v1.T1-待决策.md").write_text(
                "\n".join(
                    [
                        "# Decide scope",
                        "",
                        "**Wave**: 1",
                        "**Gate**: Product decision",
                        "**Question**: Which option should T0 resume with?",
                    ]
                ),
                encoding="utf-8",
            )

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "3",
                "--interval-seconds",
                "0",
            )

        self.assertEqual(len(output), 1)
        self.assertEqual(output[0]["state"], "stop-gate")

    def test_loop_text_output_includes_stop_gate_decision_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            (taskboard / "TASK-001.v1.T1-待决策.md").write_text(
                "# Decide scope\n\n**Wave**: 1\n**Gate**: Product decision\n**Question**: Continue?\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--root",
                    str(root),
                    "--goal",
                    "Ship demo",
                ],
                cwd=ROOT,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("decision_command:", result.stdout)
        self.assertIn("taskboard_decide.py", result.stdout)

    def test_loop_can_continue_after_stop_gate_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            (taskboard / "TASK-001.v1.T1-待决策.md").write_text(
                "# Decide scope\n\n**Wave**: 1\n**Gate**: Product decision\n**Question**: Continue?\n",
                encoding="utf-8",
            )

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "2",
                "--interval-seconds",
                "0",
                "--no-stop-on-stop-gate",
            )

        self.assertEqual(len(output), 2)
        self.assertEqual(output[0]["state"], "stop-gate")
        self.assertEqual(output[1]["state"], "stop-gate")

    def test_loop_stops_after_first_complete_iteration_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "docs" / "taskboard" / "archive"
            archive.mkdir(parents=True)
            (archive / "TASK-001.v1.done.md").write_text("# completed task\n", encoding="utf-8")
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")
            (root / "docs" / "dev-log.md").write_text(
                "# Development Log\n\n- TASK-001 completed.\n",
                encoding="utf-8",
            )

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "3",
                "--interval-seconds",
                "0",
            )

        self.assertEqual(len(output), 1)
        self.assertEqual(output[0]["dispatch"]["state"], "complete")

    def test_loop_text_output_includes_completion_audit_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "docs" / "taskboard" / "archive"
            archive.mkdir(parents=True)
            (archive / "TASK-001.v1.done.md").write_text("# completed task\n", encoding="utf-8")
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")
            (root / "docs" / "dev-log.md").write_text(
                "# Development Log\n\n- TASK-001 completed.\n",
                encoding="utf-8",
            )

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--root",
                    str(root),
                    "--goal",
                    "Ship demo",
                ],
                cwd=ROOT,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("completion_audit:", result.stdout)
        self.assertIn("completion_ready=True", result.stdout)
        self.assertIn("archived_count=1", result.stdout)

    def test_loop_can_continue_after_complete_when_requested(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive = root / "docs" / "taskboard" / "archive"
            archive.mkdir(parents=True)
            (archive / "TASK-001.v1.done.md").write_text("# completed task\n", encoding="utf-8")
            (root / "docs" / "PROJECT.md").write_text("# PROJECT\n\n## Goal\nShip demo\n", encoding="utf-8")
            (root / "docs" / "STATE.md").write_text("# STATE\n\n**Goal Complete**: yes\n", encoding="utf-8")
            (root / "docs" / "dev-log.md").write_text(
                "# Development Log\n\n- TASK-001 completed.\n",
                encoding="utf-8",
            )

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "2",
                "--interval-seconds",
                "0",
                "--no-stop-on-complete",
            )

        self.assertEqual(len(output), 2)
        self.assertEqual(output[0]["dispatch"]["state"], "complete")
        self.assertEqual(output[1]["dispatch"]["state"], "complete")

    def test_iterations_runs_multiple_bounded_cycles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(root, "--goal", "Ship demo", "--iterations", "2", "--interval-seconds", "0")

        self.assertEqual(len(output), 2)

    def test_checkout_conflict_surfaces_when_checkout_is_owned_by_peer_agent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            owner_file = root / ".taskboard" / "t0" / "checkout-owner.json"
            owner_file.parent.mkdir(parents=True)
            owner_file.write_text(
                json.dumps(
                    {
                        "kind": "taskboard-checkout-owner",
                        "owner_id": "claudecode-live-run",
                        "updated_at_epoch": time.time(),
                        "lease_seconds": 300,
                    }
                ),
                encoding="utf-8",
            )

            output = loop_module.run_once(
                root,
                "Ship demo",
                30,
                root / ".taskboard" / "targets",
                checkout_owner_id="codex-live-run",
            )

        self.assertEqual(output["checkout_owner"]["state"], "conflict")
        self.assertEqual(output["checkout_owner"]["owner_id"], "claudecode-live-run")
        self.assertEqual(output["state"], "attention")
        self.assertIn("checkout ownership conflict", " ".join(output["actions"]))

    def test_checkout_owner_lease_expiry_allows_reclaim(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            owner_file = root / ".taskboard" / "t0" / "checkout-owner.json"
            owner_file.parent.mkdir(parents=True)
            owner_file.write_text(
                json.dumps(
                    {
                        "kind": "taskboard-checkout-owner",
                        "owner_id": "stale-peer",
                        "updated_at_epoch": time.time() - 600,
                        "lease_seconds": 300,
                    }
                ),
                encoding="utf-8",
            )

            output = loop_module.run_once(
                root,
                "Ship demo",
                30,
                root / ".taskboard" / "targets",
                checkout_owner_id="codex-live-run",
            )
            owner_payload = json.loads(owner_file.read_text(encoding="utf-8"))

        self.assertEqual(output["checkout_owner"]["state"], "acquired")
        self.assertEqual(output["checkout_owner"]["previous_state"], "expired")
        self.assertEqual(owner_payload["owner_id"], "codex-live-run")

    def test_loop_writes_latest_t0_state_snapshot_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(root, "--goal", "Ship demo")
            state_file = root / ".taskboard" / "t0" / "latest.json"
            snapshot = json.loads(state_file.read_text(encoding="utf-8"))

        self.assertEqual(snapshot["kind"], "taskboard-t0-supervisor-state")
        self.assertEqual(snapshot["iteration_count"], 1)
        self.assertEqual(snapshot["latest"]["state"], output[0]["state"])
        self.assertEqual(snapshot["latest"]["dispatch"]["next_role"], output[0]["dispatch"]["next_role"])
        self.assertIn("T0 supervisor-only", snapshot["boundary"])
        self.assertIn("do not perform design", snapshot["boundary"])

    def test_loop_can_disable_t0_state_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_loop(root, "--goal", "Ship demo", "--no-state-file")

        self.assertFalse((root / ".taskboard" / "t0" / "latest.json").exists())

    def test_loop_appends_t0_event_log_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "2",
                "--interval-seconds",
                "0",
                "--stale-minutes",
                "12",
            )
            event_log = root / ".taskboard" / "t0" / "events.jsonl"
            events = [
                json.loads(line)
                for line in event_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["kind"], "taskboard-t0-supervisor-event")
        self.assertEqual(events[0]["iteration"], 1)
        self.assertEqual(events[1]["iteration"], 2)
        self.assertEqual(events[0]["goal"], "Ship demo")
        self.assertIn("next_role", events[0])
        self.assertEqual(events[0]["resume_config"]["stale_minutes"], 12)
        self.assertTrue(events[0]["resume_config"]["target_files_enabled"])
        self.assertIn("append-only", events[0]["boundary"])

    def test_loop_can_disable_t0_event_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_loop(root, "--goal", "Ship demo", "--no-event-log")

        self.assertFalse((root / ".taskboard" / "t0" / "events.jsonl").exists())

    def test_loop_appends_event_log_across_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_loop(root, "--goal", "Ship demo")
            self.run_loop(root)
            event_log = root / ".taskboard" / "t0" / "events.jsonl"
            events = [
                json.loads(line)
                for line in event_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["event_index"], 1)
        self.assertEqual(events[1]["event_index"], 2)
        self.assertEqual(events[1]["goal"], "Ship demo")

    def test_loop_text_output_lists_written_role_target_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            text = self.run_loop_text(
                root,
                "--goal",
                "Ship demo",
            )

        self.assertIn("target_files:", text)
        self.assertIn("T1 path=", text)
        self.assertIn("taskboard-T1.md", text)

    def test_loop_writes_isolated_role_target_files_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            task_name = f"TASK-003.v1.{T2_CODE_REVIEW}-L2.md"
            (taskboard / task_name).write_text("# task\n\n**Wave**: 1\n", encoding="utf-8")

            output = self.run_loop(root, "--goal", "Ship demo")
            t1_target = root / ".taskboard" / "targets" / "taskboard-T1.md"
            t2_target = root / ".taskboard" / "targets" / "taskboard-T2.md"
            t3_target = root / ".taskboard" / "targets" / "taskboard-T3.md"
            target_files_exist = [t1_target.exists(), t2_target.exists(), t3_target.exists()]
            t2_text = t2_target.read_text(encoding="utf-8")
            t1_text = t1_target.read_text(encoding="utf-8")

        self.assertEqual(
            [item["role"] for item in output[0]["dispatch"]["target_files"]],
            ["T1", "T2", "T3"],
        )
        self.assertEqual(target_files_exist, [True, True, True])
        self.assertIn("managed_by: T0", t2_text)
        self.assertIn(task_name, t2_text)
        self.assertIn("managed-loop", t1_text)
        self.assertIn("T0 writes role targets only", t2_text)
        self.assertIn("Role runtime contract", t2_text)
        self.assertIn("assigned_role: T2", t2_text)
        self.assertIn("managed_by: T0", t2_text)
        self.assertIn("do not execute T0/T1/T3 responsibilities", t2_text)
        self.assertIn("do not rely on another role's chat context", t2_text)

    def test_loop_can_disable_role_target_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(root, "--goal", "Ship demo", "--no-target-files")

        self.assertEqual(output[0]["dispatch"]["target_files"], [])
        self.assertFalse((root / ".taskboard" / "targets").exists())

    def test_loop_persists_config_error_before_first_iteration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            result = subprocess.run(
                [
                    sys.executable,
                    str(SCRIPT),
                    "--root",
                    str(root),
                    "--format",
                    "json",
                    "--goal",
                    "Ship demo",
                    "--checkout-owner-lease-seconds",
                    "0",
                ],
                cwd=ROOT,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )
            state_file = root / ".taskboard" / "t0" / "latest.json"
            event_log = root / ".taskboard" / "t0" / "events.jsonl"

            self.assertTrue(state_file.exists(), result.stdout)
            self.assertTrue(event_log.exists(), result.stdout)
            snapshot = json.loads(state_file.read_text(encoding="utf-8"))
            events = [
                json.loads(line)
                for line in event_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("--checkout-owner-lease-seconds must be >= 1", result.stdout)
        self.assertEqual(snapshot["latest"]["kind"], "taskboard-t0-config-error")
        self.assertEqual(snapshot["latest"]["state"], "config-error")
        self.assertIn("--checkout-owner-lease-seconds must be >= 1", snapshot["latest"]["error"])
        self.assertIn("fix the T0 supervisor configuration", snapshot["latest"]["user_action"])
        self.assertIn("do not ask the user to manage T1/T2/T3 directly", snapshot["latest"]["boundary"])
        self.assertEqual(events[0]["state"], "config-error")
        self.assertEqual(events[0]["dispatch_state"], "config-error")
        self.assertIn("--checkout-owner-lease-seconds must be >= 1", events[0]["error"])

    def test_loop_emits_subagent_control_plan_for_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--iterations",
                "1",
            )
            payload = output[0]
            event_log = root / ".taskboard" / "t0" / "events.jsonl"
            events = [
                json.loads(line)
                for line in event_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        control = payload["subagent_control"]
        self.assertEqual(control["kind"], "taskboard-subagent-loop-control")
        self.assertEqual(control["state"], "dispatch-next")
        self.assertEqual(control["action"], "spawn-native-subagent")
        self.assertEqual(control["role"], "T1")
        self.assertRegex(control["prompt_hash"], r"^sha256:[0-9a-f]{64}$")
        self.assertEqual(control["native_spawn"]["tool_hint"], "multi_agent_v1.spawn_agent")
        self.assertNotIn("manage T1/T2/T3", " ".join(payload["actions"]))
        self.assertEqual(events[-1]["subagent_control_state"], "dispatch-next")
        self.assertEqual(events[-1]["subagent_control_action"], "spawn-native-subagent")
        self.assertEqual(events[-1]["subagent_control_role"], "T1")

    def test_loop_records_injected_native_spawn_receipt_and_advances_subagent_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            payload = loop_module.run_once(
                root,
                "Ship demo",
                30,
                loop_module.default_target_dir(root),
                native_spawn_result={
                    "role": "T1",
                    "agent_id": "019eb760-native-t1",
                    "agent_nickname": "T1 architect child",
                    "spawn_tool": "multi_agent_v1.spawn_agent",
                    "note": "spawned by T0 loop bridge",
                },
            )
            state = json.loads((root / ".taskboard" / "t0" / "subagents.json").read_text(encoding="utf-8"))

        control = payload["subagent_control"]
        self.assertEqual(control["state"], "dispatched")
        self.assertEqual(control["action"], "recorded-native-spawn")
        self.assertEqual(control["role"], "T1")
        self.assertEqual(control["subagent_ack"]["record"]["spawn_receipt"]["spawn_tool"], "multi_agent_v1.spawn_agent")
        self.assertEqual(control["subagent_next_plan"]["state"], "dispatch-next")
        self.assertEqual(control["subagent_next_plan"]["role"], "T2")
        self.assertEqual(state["roles"]["T1"]["status"], "dispatched")
        self.assertEqual(state["roles"]["T1"]["agent_id"], "019eb760-native-t1")

    def test_cli_imports_native_spawn_receipt_json_and_advances_subagent_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--native-spawn-receipt-json",
                json.dumps(
                    {
                        "role": "T1",
                        "agent_id": "019eb760-native-t1",
                        "agent_nickname": "T1 architect child",
                        "spawn_tool": "multi_agent_v1.spawn_agent",
                    }
                ),
            )
            state = json.loads((root / ".taskboard" / "t0" / "subagents.json").read_text(encoding="utf-8"))

        control = output[0]["subagent_control"]
        self.assertEqual(control["state"], "dispatched")
        self.assertEqual(control["action"], "recorded-native-spawn")
        self.assertEqual(control["subagent_ack"]["record"]["spawn_receipt"]["spawn_tool"], "multi_agent_v1.spawn_agent")
        self.assertEqual(control["subagent_next_plan"]["role"], "T2")
        self.assertEqual(state["roles"]["T1"]["status"], "dispatched")

    def test_loop_records_injected_native_result_receipt_and_advances_subagent_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            loop_module.run_once(
                root,
                "Ship demo",
                30,
                loop_module.default_target_dir(root),
                native_spawn_result={
                    "role": "T1",
                    "agent_id": "019eb760-native-t1",
                    "agent_nickname": "T1 architect child",
                    "spawn_tool": "multi_agent_v1.spawn_agent",
                },
            )

            payload = loop_module.run_once(
                root,
                "Ship demo",
                30,
                None,
                native_result_receipt={
                    "role": "T1",
                    "summary": "T1 created the taskboard requirements",
                    "result_tool": "multi_agent_v1.wait_agent",
                    "result_status": "completed",
                    "native_status": "completed",
                },
            )
            state = json.loads((root / ".taskboard" / "t0" / "subagents.json").read_text(encoding="utf-8"))

        control = payload["subagent_control"]
        self.assertEqual(control["state"], "result-recorded")
        self.assertEqual(control["action"], "recorded-native-result")
        self.assertEqual(control["role"], "T1")
        self.assertEqual(control["subagent_result"]["record"]["result_receipt"]["result_tool"], "multi_agent_v1.wait_agent")
        self.assertEqual(control["subagent_next_plan"]["state"], "dispatch-next")
        self.assertEqual(control["subagent_next_plan"]["role"], "T2")
        self.assertEqual(state["roles"]["T1"]["status"], "completed")
        self.assertEqual(state["roles"]["T1"]["result_receipt"]["result_status"], "completed")

    def test_cli_imports_native_result_receipt_json_and_advances_subagent_plan(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--native-spawn-receipt-json",
                json.dumps(
                    {
                        "role": "T1",
                        "agent_id": "019eb760-native-t1",
                        "agent_nickname": "T1 architect child",
                        "spawn_tool": "multi_agent_v1.spawn_agent",
                    }
                ),
            )

            output = self.run_loop(
                root,
                "--goal",
                "Ship demo",
                "--native-result-receipt-json",
                json.dumps(
                    {
                        "role": "T1",
                        "summary": "T1 created the taskboard requirements",
                        "result_tool": "multi_agent_v1.wait_agent",
                        "result_status": "completed",
                        "native_status": "completed",
                    }
                ),
            )
            state = json.loads((root / ".taskboard" / "t0" / "subagents.json").read_text(encoding="utf-8"))

        control = output[0]["subagent_control"]
        self.assertEqual(control["state"], "result-recorded")
        self.assertEqual(control["action"], "recorded-native-result")
        self.assertEqual(control["subagent_result"]["record"]["result_receipt"]["result_tool"], "multi_agent_v1.wait_agent")
        self.assertEqual(control["subagent_next_plan"]["role"], "T2")
        self.assertEqual(state["roles"]["T1"]["status"], "completed")

    def test_cli_rejects_invalid_native_receipt_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            result = self.run_loop_raw(root, "--goal", "Ship demo", "--native-spawn-receipt-json", "{bad")

        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertIn("invalid native spawn receipt JSON", result.stdout)

    def test_loop_persists_interruption_recovery_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            stdout = io.StringIO()
            with patch("taskboard_loop.run_loop", side_effect=KeyboardInterrupt):
                with contextlib.redirect_stdout(stdout):
                    code = loop_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--no-target-files",
                            "--stale-minutes",
                            "12",
                            "--interval-seconds",
                            "9",
                            "--format",
                            "json",
                        ]
                    )
            snapshot = json.loads((root / ".taskboard" / "t0" / "latest.json").read_text(encoding="utf-8"))
            events = [
                json.loads(line)
                for line in (root / ".taskboard" / "t0" / "events.jsonl").read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        payload = json.loads(stdout.getvalue())
        latest = snapshot["latest"]
        self.assertEqual(code, 130)
        self.assertEqual(payload["kind"], "taskboard-t0-interruption")
        self.assertEqual(payload["state"], "interrupted")
        self.assertEqual(latest["kind"], "taskboard-t0-interruption")
        self.assertEqual(latest["state"], "interrupted")
        self.assertIn(
            f'python "{ROOT / "scripts" / "taskboard_start.py"}" --root "{root}" --auto',
            payload["resume_command"],
        )
        self.assertIn("--no-target-files", payload["resume_command"])
        self.assertEqual(latest["resume_config"]["stale_minutes"], 12)
        self.assertFalse(latest["resume_config"]["target_files_enabled"])
        self.assertEqual(events[-1]["state"], "interrupted")
        self.assertEqual(events[-1]["dispatch_state"], "interrupted")
        self.assertFalse(events[-1]["resume_config"]["target_files_enabled"])

if __name__ == "__main__":
    unittest.main()
