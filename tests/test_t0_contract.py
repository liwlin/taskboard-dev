from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]


def read_text(relative: str) -> str:
    return (ROOT / relative).read_text(encoding="utf-8")


class T0ContractTest(unittest.TestCase):
    def test_protocol_invariants_are_machine_readable_in_skill(self):
        skill = read_text("SKILL.md")

        for status in (
            "T1-方案需修改",
            "T1-待决策",
            "T2-待审核方案",
            "T2-待审核代码-L",
            "T3-待执行",
            "T3-待验证",
            "T3-需修复",
        ):
            self.assertIn(status, skill)
        self.assertIn("TASK-{NNN}.v{V}.{STATUS}", skill)

    def test_stop_gate_taxonomy_has_exactly_five_classes(self):
        skill = read_text("SKILL.md")

        for gate in (
            "Product decision",
            "Destructive",
            "Credential",
            "Repeated failure",
            "Scope expansion",
        ):
            self.assertIn(gate, skill)

    def test_role_files_declare_boundaries(self):
        for role in ("t0", "t1", "t2", "t3"):
            self.assertIn("Boundaries", read_text(f"references/role-{role}.md"))

    def test_forbidden_terminal_residue_is_absent(self):
        for path in ("SKILL.md", "README.md", "USER-MANUAL.md"):
            text = read_text(path)
            self.assertNotIn("launch-role.ps1", text, path)
            self.assertNotIn("/loop 2m /taskboard-dev", text, path)

        for path in (
            "scripts/taskboard.py",
            "scripts/taskboard_t0.py",
            "scripts/taskboard_loop.py",
            "scripts/taskboard_progress.py",
            "scripts/taskboard_subagents.py",
        ):
            self.assertNotIn("python scripts/", read_text(path), path)

    def test_entry_and_packaging_are_consistent(self):
        self.assertIn("taskboard_start.py", read_text("commands/taskboard-start.md"))
        self.assertIn(
            'cp "$ROOT_DIR/commands/taskboard-start.md"',
            read_text("scripts/package.sh"),
        )

    def test_verifier_script_passes(self):
        script = ROOT / "scripts" / "verify_t0_contract.py"

        result = subprocess.run(
            [sys.executable, str(script)],
            cwd=ROOT,
            encoding="utf-8",
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("T0 contract verification passed", result.stdout)

    def test_skill_repo_ignores_runtime_taskboard_docs(self):
        gitignore = (ROOT / ".gitignore").read_text(encoding="utf-8")

        for path in (
            "/docs/taskboard/",
            "/docs/PROJECT.md",
            "/docs/MAP.md",
            "/docs/REQUIREMENTS.md",
            "/docs/STATE.md",
            "/docs/HANDOFF.md",
            "/docs/dev-log.md",
            "/docs/codex/",
            "/docs/reviews/",
        ):
            self.assertIn(path, gitignore)

    def test_v5_field_evidence_files_are_present(self):
        proposal = (ROOT / "PROPOSAL-v5-architecture.md").read_text(encoding="utf-8")
        troubleshooting = ROOT / "docs" / "records" / "windows-managed-session-launch-troubleshooting.md"

        self.assertIn("windows-managed-session-launch-troubleshooting.md", proposal)
        self.assertTrue(troubleshooting.exists())
        text = troubleshooting.read_text(encoding="utf-8")
        self.assertIn("TASKBOARD 多终端启动排查", text)
        self.assertIn("API Error: 403 Request not allowed", text)
        self.assertIn("PowerShell 5.1", text)
        self.assertIn("open-tabs.ps1", text)


if __name__ == "__main__":
    unittest.main()
