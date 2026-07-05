#!/usr/bin/env python3
"""Verify the taskboard-dev T0 orchestration contract."""

from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]


def read_text(path: str) -> str:
    return (ROOT / path).read_text(encoding="utf-8")


def require_contains(path: str, needle: str) -> None:
    text = read_text(path)
    if needle not in text:
        raise AssertionError(f"{path} is missing required text: {needle}")


def require_not_contains(path: str, needle: str) -> None:
    text = read_text(path)
    if needle in text:
        raise AssertionError(f"{path} contains forbidden text: {needle}")


def verify_t0_contract() -> None:
    # 1. 协议不变量（文件名状态机——SKILL.md 中必须存在的机器可读事实）
    for status in (
        "T1-方案需修改",
        "T1-待决策",
        "T2-待审核方案",
        "T2-待审核代码-L",
        "T3-待执行",
        "T3-待验证",
        "T3-需修复",
    ):
        require_contains("SKILL.md", status)
    require_contains("SKILL.md", "TASK-{NNN}.v{V}.{STATUS}")

    # 2. 停止门分类学恰好五类
    for gate in (
        "Product decision",
        "Destructive",
        "Credential",
        "Repeated failure",
        "Scope expansion",
    ):
        require_contains("SKILL.md", gate)

    # 3. 角色文件存在且自声明边界
    for role in ("t0", "t1", "t2", "t3"):
        require_contains(f"references/role-{role}.md", "Boundaries")

    # 4. 禁止残留（终端机械与相对路径不得回潮）
    for path in ("SKILL.md", "README.md", "USER-MANUAL.md"):
        require_not_contains(path, "launch-role.ps1")
        require_not_contains(path, "/loop 2m /taskboard-dev")
    for path in (
        "scripts/taskboard.py",
        "scripts/taskboard_t0.py",
        "scripts/taskboard_loop.py",
        "scripts/taskboard_progress.py",
        "scripts/taskboard_subagents.py",
    ):
        require_not_contains(path, "python scripts/")

    # 5. 入口与打包一致性
    require_contains("commands/taskboard-start.md", "taskboard_start.py")
    require_contains("scripts/package.sh", 'cp "$ROOT_DIR/commands/taskboard-start.md"')


def main() -> int:
    try:
        verify_t0_contract()
    except AssertionError as exc:
        print(f"T0 contract verification failed: {exc}", file=sys.stderr)
        return 1

    print("T0 contract verification passed")
    return 0


if __name__ == "__main__":
    from taskboard_console import configure_utf8_output

    configure_utf8_output()
    raise SystemExit(main())
