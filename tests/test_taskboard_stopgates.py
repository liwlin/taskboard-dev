from pathlib import Path
import json
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "taskboard_stopgates.py"


class TaskboardStopGatesTest(unittest.TestCase):
    def run_stopgates(self, root: Path) -> dict:
        result = subprocess.run(
            [sys.executable, str(SCRIPT), "--root", str(root), "--format", "json"],
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        return json.loads(result.stdout)

    def test_reports_t1_decision_task_as_user_facing_stop_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            task_name = "TASK-009.v2.T1-decision.md"
            (taskboard / task_name).write_text(
                """# Decide release behavior

**Wave**: 2
**Gate**: Product decision
**Question**: Should the beta banner be visible to all users?
**Options**:
- A: Show to everyone
- B: Show only to admins
**Recommended**: B
""",
                encoding="utf-8",
            )

            payload = self.run_stopgates(root)

        self.assertEqual(payload["kind"], "taskboard-t0-stop-gates")
        self.assertEqual(payload["stop_gate_count"], 1)
        self.assertEqual(payload["stop_gates"][0]["task"], task_name)
        self.assertEqual(payload["stop_gates"][0]["gate"], "Product decision")
        self.assertIn("beta banner", payload["stop_gates"][0]["question"])
        self.assertEqual(payload["stop_gates"][0]["options"], ["A: Show to everyone", "B: Show only to admins"])
        self.assertEqual(payload["stop_gates"][0]["recommended"], "B")
        self.assertTrue(payload["stop_gates"][0]["requires_user"])
        self.assertEqual(payload["stop_gates"][0]["decision_owner"], "user")
        self.assertEqual(payload["worker_decision_count"], 0)
        self.assertIn("T0 aggregates stop gates", payload["boundary"])

    def test_classifies_technical_study_choice_as_worker_local_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            task_name = "TASK-010.v1.T1-decision.md"
            (taskboard / task_name).write_text(
                """# Decide study path

**Wave**: 1
**Gate**: Technical feasibility study choice
**Question**: Which LLM selection path should T1 evaluate first?
**Options**:
- A: Compare multiple providers and recommend a shortlist
- B: Assume one provider and skip comparison
**Recommended**: A
""",
                encoding="utf-8",
            )

            payload = self.run_stopgates(root)

        self.assertEqual(payload["stop_gate_count"], 0)
        self.assertEqual(payload["worker_decision_count"], 1)
        decision = payload["worker_decisions"][0]
        self.assertEqual(decision["task"], task_name)
        self.assertFalse(decision["requires_user"])
        self.assertEqual(decision["decision_owner"], "worker")
        self.assertIn("must decide role-local technical choices directly", decision["action"])

    def test_goal_intake_task_is_not_a_stop_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            task_name = "TASK-011.v1.T1-方案需修改.md"
            (taskboard / task_name).write_text(
                """# TASK-011: New goal intake

kind: taskboard-t0-goal-intake-task
created_by: T0
next_owner: T1
user_goal: new milestone

## Acceptance
- [ ] T1-authored REQUIREMENTS/STATE update exists, or a T1 stop gate is recorded.
- [ ] Follow-on TASK files are created/revised for T2 review, or the stop gate explains why not.
""",
                encoding="utf-8",
            )

            payload = self.run_stopgates(root)

        self.assertEqual(payload["stop_gate_count"], 0)
        self.assertEqual(payload["worker_decision_count"], 0)

    def test_goal_intake_task_escalated_to_decision_status_is_a_stop_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            taskboard = root / "docs" / "taskboard"
            taskboard.mkdir(parents=True)
            task_name = "TASK-012.v1.T1-待决策.md"
            (taskboard / task_name).write_text(
                """# TASK-012: New goal intake

kind: taskboard-t0-goal-intake-task
**Gate**: Product decision
**Question**: The new goal conflicts with REQ-001; which behavior wins?
""",
                encoding="utf-8",
            )

            payload = self.run_stopgates(root)

        self.assertEqual(payload["stop_gate_count"], 1)
        self.assertEqual(payload["stop_gates"][0]["task"], task_name)


if __name__ == "__main__":
    unittest.main()
