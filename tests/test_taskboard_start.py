from pathlib import Path
import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "taskboard_start.py"
sys.path.insert(0, str(ROOT / "scripts"))
import taskboard_start as start_module  # noqa: E402


class TaskboardStartTest(unittest.TestCase):
    def run_start(self, root: Path, *args: str, expected_code: int = 0) -> list[dict]:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root), "--format", "json", *args],
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        self.assertEqual(result.returncode, expected_code, result.stdout)
        return json.loads(result.stdout)

    def test_starter_writes_human_status_file_each_iteration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_start(root, "--goal", "Ship demo", "--dry-run", "--iterations", "1")
            status = root / ".taskboard" / "t0" / "STATUS.md"
            status_text = status.read_text(encoding="utf-8-sig") if status.exists() else ""
            status_bytes = status.read_bytes() if status.exists() else b""

        self.assertTrue(
            status_bytes.startswith(b"\xef\xbb\xbf"),
            "STATUS.md must carry a UTF-8 BOM so PS 5.1 Get-Content stays readable",
        )
        self.assertIn("# T0 STATUS", status_text)
        self.assertIn("TASKBOARD filenames stay the only task state", status_text)
        self.assertIn("Goal: Ship demo", status_text)
        self.assertIn("- State:", status_text)
        self.assertIn("- Queues: active=", status_text)
        self.assertLessEqual(len(status_text.splitlines()), 10)

    def test_starter_progress_flag_prints_status_line_to_stderr(self):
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
                    "--dry-run",
                    "--iterations",
                    "1",
                    "--progress",
                ],
                cwd=ROOT,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                check=False,
            )

        self.assertEqual(result.returncode, 0, result.stderr)
        json.loads(result.stdout)
        self.assertIn("[T0 ", result.stderr)
        self.assertIn("state=", result.stderr)
        self.assertIn("active=", result.stderr)

    def test_starter_default_backend_uses_subagents_for_simple_goal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_start(
                root,
                "--goal",
                "Fix the README typo",
                "--dry-run",
                "--iterations",
                "1",
            )

        payload = output[0]
        self.assertEqual(payload["dispatch"]["mode"], "subagent")
        self.assertEqual(payload["dispatch"]["requested_mode"], "auto")
        self.assertEqual(payload["dispatch"]["backend_policy"]["classification"], "simple")
        self.assertEqual(payload["dispatch"]["launch_commands"], [])
        self.assertEqual(payload["subagent_fallback"]["reason"], "auto-simple-goal")

    def test_starter_goal_defaults_to_auto_mode_until_completion(self):
        captured = {}

        def fake_run_loop(*args, **kwargs):
            captured["iterations"] = args[3]
            captured["metadata"] = args[10]
            return [{"state": "active"}]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            with patch("taskboard_start.run_loop", fake_run_loop):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = start_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--format",
                            "json",
                        ]
                    )

        self.assertEqual(code, 0)
        self.assertIsNone(captured["iterations"])
        self.assertTrue(captured["metadata"]["auto_mode"])
        self.assertEqual(captured["metadata"]["starter_mode"], "auto")

    def test_starter_resumes_saved_goal_without_retyping_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_start(root, "--goal", "Ship demo", "--dry-run", "--iterations", "1")
            resumed = self.run_start(root, "--dry-run", "--iterations", "1")

        self.assertEqual(resumed[0]["goal"], "Ship demo")
        self.assertEqual(resumed[0]["dispatch"]["state"], "dispatch")
        self.assertIn("Ship demo", resumed[0]["dispatch"]["target"])

    def test_starter_can_disable_event_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_start(root, "--goal", "Ship demo", "--dry-run", "--iterations", "1", "--no-event-log")

        self.assertFalse((root / ".taskboard" / "t0" / "events.jsonl").exists())

    def test_starter_auto_mode_marks_one_command_automation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_start(
                root,
                "--goal",
                "Ship demo",
                "--auto",
                "--iterations",
                "1",
            )

        self.assertTrue(output[0]["auto_mode"])
        self.assertEqual(output[0]["starter_mode"], "auto")
        self.assertIn("T0 one-command auto mode", output[0]["starter_boundary"])

    def test_starter_auto_mode_stops_when_goal_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            output = self.run_start(root, "--auto", expected_code=4)

        self.assertEqual(len(output), 1)
        self.assertEqual(output[0]["state"], "needs-goal")
        self.assertEqual(output[0]["dispatch"]["state"], "needs-goal")
        self.assertIn("ask user for one T0 goal", output[0]["actions"])

    def test_starter_auto_mode_persists_in_latest_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_start(
                root,
                "--goal",
                "Ship demo",
                "--auto",
                "--iterations",
                "1",
                "--stale-minutes",
                "12",
            )
            snapshot = json.loads((root / ".taskboard" / "t0" / "latest.json").read_text(encoding="utf-8"))

        self.assertTrue(snapshot["latest"]["auto_mode"])
        self.assertEqual(snapshot["latest"]["starter_mode"], "auto")
        self.assertIn("T0 one-command auto mode", snapshot["latest"]["starter_boundary"])
        self.assertEqual(snapshot["latest"]["resume_config"]["stale_minutes"], 12)
        self.assertTrue(snapshot["latest"]["resume_config"]["target_files_enabled"])

    def test_starter_auto_mode_persists_in_event_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)

            self.run_start(
                root,
                "--goal",
                "Ship demo",
                "--auto",
                "--iterations",
                "1",
            )
            event_log = root / ".taskboard" / "t0" / "events.jsonl"
            events = [
                json.loads(line)
                for line in event_log.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

        self.assertTrue(events[0]["auto_mode"])
        self.assertEqual(events[0]["starter_mode"], "auto")

    def test_starter_auto_mode_runs_until_completion_by_default(self):
        captured = {}

        def fake_run_loop(*args, **kwargs):
            captured["iterations"] = args[3]
            return [{"state": "active"}]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            with patch("taskboard_start.run_loop", fake_run_loop):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = start_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--auto",
                            "--format",
                            "json",
                        ]
                    )

        self.assertEqual(code, 0)
        self.assertIsNone(captured["iterations"])

    def test_starter_auto_mode_respects_equals_style_iterations(self):
        captured = {}

        def fake_run_loop(*args, **kwargs):
            captured["iterations"] = args[3]
            return [{"state": "active"}]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            with patch("taskboard_start.run_loop", fake_run_loop):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = start_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--auto",
                            "--iterations=1",
                            "--format",
                            "json",
                        ]
                    )

        self.assertEqual(code, 0)
        self.assertEqual(captured["iterations"], 1)

    def test_starter_can_disable_stop_gate_stop_for_monitoring(self):
        captured = {}

        def fake_run_loop(*args, **kwargs):
            captured["stop_on_stop_gate"] = args[9]
            return [{"state": "stop-gate"}]

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            with patch("taskboard_start.run_loop", fake_run_loop):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = start_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--iterations",
                            "1",
                            "--no-stop-on-stop-gate",
                            "--format",
                            "json",
                        ]
                    )

        self.assertEqual(code, 3)
        self.assertFalse(captured["stop_on_stop_gate"])

    def test_starter_reports_t0_resume_command_on_keyboard_interrupt_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            stdout = io.StringIO()
            with patch("taskboard_start.run_loop", side_effect=KeyboardInterrupt):
                with contextlib.redirect_stdout(stdout):
                    code = start_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--auto",
                            "--stale-minutes",
                            "12",
                            "--interval-seconds",
                            "9",
                            "--format",
                            "json",
                        ]
                    )

        payload = json.loads(stdout.getvalue())
        self.assertEqual(code, 130)
        self.assertEqual(payload["kind"], "taskboard-t0-interruption")
        self.assertEqual(payload["state"], "interrupted")
        self.assertEqual(payload["goal"], "Ship demo")
        self.assertIn(f'python "{SCRIPT}" --root "{root}"', payload["resume_command"])
        self.assertNotIn("--auto", payload["resume_command"])
        self.assertIn("--stale-minutes 12", payload["resume_command"])
        self.assertIn("--interval-seconds 9", payload["resume_command"])
        self.assertIn("Resume T0", payload["user_action"])
        self.assertIn("do not manage T1/T2/T3", payload["user_action"])

    def test_starter_persists_t0_interruption_recovery_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            with patch("taskboard_start.run_loop", side_effect=KeyboardInterrupt):
                with contextlib.redirect_stdout(io.StringIO()):
                    code = start_module.main(
                        [
                            "--root",
                            str(root),
                            "--goal",
                            "Ship demo",
                            "--auto",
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

        latest = snapshot["latest"]
        self.assertEqual(code, 130)
        self.assertEqual(latest["kind"], "taskboard-t0-interruption")
        self.assertEqual(latest["state"], "interrupted")
        self.assertEqual(latest["resume_config"]["stale_minutes"], 12)
        self.assertEqual(events[-1]["state"], "interrupted")
        self.assertEqual(events[-1]["dispatch_state"], "interrupted")
        self.assertEqual(events[-1]["resume_config"]["stale_minutes"], 12)


if __name__ == "__main__":
    unittest.main()
