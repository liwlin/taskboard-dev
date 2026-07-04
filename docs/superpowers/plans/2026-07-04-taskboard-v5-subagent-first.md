# taskboard-dev v4.5.39 热修 + v5.0 subagent-first 减法 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 先以 v4.5.39 修掉 2026-07 实测撞出的四个缺陷，然后以 v5.0 删除三终端 worker 机械，把 subagent 后端扶正为唯一 worker 形态，控制面从 21 脚本/11k 行收敛到 ≤7 文件/≈4k 行。

**Architecture:** Phase 1 是四个互不依赖的小修，落在现有 v4.5.x 表面上，随后按 RELEASE-CHECKLIST 发 v4.5.39。Phase 2 在 `v5` 分支执行"先删代码、再删断言、后写文档"的减法：保留文件名状态机内核（move/next/status/decide/cycle）、subagent 回执链、停止门、checkout-owner、冷恢复契约；删除 launch 生成器、心跳/sessions、watchdog、launch-probe/preflight/403 回退、recover 的 pid 部分；契约验证器从 997 条散文断言重写为 ≤60 条结构断言。终端后端的永久归档 = 已发布的 v4.5.38 tag + Release。

**Tech Stack:** Python 3 stdlib（unittest）、PowerShell 5.1（仅测试桩）、git、gh CLI。仓库根：`F:\Git\taskboard-dev`（执行时在独立 worktree 或 `v5` 分支上工作）。

**执行约束（全程适用）：**
- 每个 Task 结束时运行 `python -m unittest` 且必须全绿再 commit；Phase 1 还须 `python scripts/verify_t0_contract.py` 绿。
- 提交信息遵循仓库现状风格（祈使句一行 + 正文说明动机）。
- 不做计划外的"顺手改进"。

---

## Phase 1 — v4.5.39 热修（可独立交付）

### Task 1: 修复 `taskboard_sessions.py heartbeat` 默认 text 输出崩溃

> 注意：用户已在另一个会话启动了同一缺陷的修复（后台任务 task_f1330460）。先做 Step 1 预检：若已修复则整个 Task 跳到 Step 6 只补测试。

**Files:**
- Modify: `scripts/taskboard_sessions.py`（`format_text` 调用处，约 330-335 行）
- Test: `tests/test_taskboard_sessions.py`

- [ ] **Step 1: 预检当前行为**

Run: `python scripts/taskboard_sessions.py --root . heartbeat --role T1`
Expected（未修复时）: traceback `KeyError: 'state'`，exit 1。若 exit 0 且输出含 `role=T1`，说明并行会话的修复已落地——跳到 Step 6。

- [ ] **Step 2: 写失败测试**

在 `tests/test_taskboard_sessions.py` 的测试类中新增（该文件已有 `run_sessions` 风格的 subprocess 助手，沿用其模式；若助手只支持 json，直接内联 subprocess.run）：

```python
    def test_heartbeat_text_output_does_not_crash(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = subprocess.run(
                [sys.executable, str(SCRIPT), "--root", str(root), "heartbeat", "--role", "T1"],
                cwd=ROOT,
                encoding="utf-8",
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                check=False,
            )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("role=T1", result.stdout)
        self.assertNotIn("KeyError", result.stdout)
```

- [ ] **Step 3: 运行确认失败**

Run: `python -m unittest tests.test_taskboard_sessions -k heartbeat_text -v`
Expected: FAIL（returncode 1，stdout 含 KeyError）

- [ ] **Step 4: 最小实现**

在 `scripts/taskboard_sessions.py` 中新增 heartbeat 专用格式化并在 main 分流：

```python
def format_heartbeat_text(payload: dict[str, object]) -> str:
    lines = [
        f"role={payload['role']}",
        f"status={payload['status']}",
        f"pid={payload['pid']}",
        f"last_seen={payload['last_seen_iso']}",
    ]
    if payload.get("task"):
        lines.append(f"task={payload['task']}")
    if payload.get("assignment_id"):
        lines.append(f"assignment_id={payload['assignment_id']}")
    return "\n".join(lines)
```

main() 中把

```python
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    else:
        print(format_text(payload))
```

改为

```python
    if args.format == "json":
        print(json.dumps(payload, ensure_ascii=False, sort_keys=True))
    elif args.command == "heartbeat":
        print(format_heartbeat_text(payload))
    else:
        print(format_text(payload))
```

- [ ] **Step 5: 运行确认通过**

Run: `python -m unittest tests.test_taskboard_sessions -v`
Expected: 全部 PASS

- [ ] **Step 6: 提交**

```bash
git add scripts/taskboard_sessions.py tests/test_taskboard_sessions.py
git commit -m "Fix heartbeat text output crash found in first subagent field run"
```

### Task 2: STATUS.md 写入带 BOM（修 PowerShell 5.1 乱码）

**Files:**
- Modify: `scripts/taskboard_loop.py`（`write_status_file`，`path.write_text(body, encoding="utf-8")` 一行）
- Test: `tests/test_taskboard_start.py`（已有 `test_starter_writes_human_status_file_each_iteration`）

- [ ] **Step 1: 写失败测试** — 在 `test_starter_writes_human_status_file_each_iteration` 中追加字节级断言：

```python
            status_bytes = status.read_bytes() if status.exists() else b""
```

（with 块内取样后）断言区追加：

```python
        self.assertTrue(status_bytes.startswith(b"\xef\xbb\xbf"), "STATUS.md must carry a UTF-8 BOM for PS 5.1 Get-Content")
```

同时把该测试内 `read_text(encoding="utf-8")` 改为 `read_text(encoding="utf-8-sig")`（避免 BOM 混入首行断言）。

- [ ] **Step 2: 确认失败** — Run: `python -m unittest tests.test_taskboard_start -k status_file -v` → FAIL
- [ ] **Step 3: 实现** — `write_status_file` 中 `encoding="utf-8"` 改为 `encoding="utf-8-sig"`。
- [ ] **Step 4: 确认通过** — 同命令 → PASS；再跑 `python -m unittest tests.test_taskboard_loop -v` 确认无连带回归。
- [ ] **Step 5: 提交** — `git commit -m "Write STATUS.md with UTF-8 BOM so PS 5.1 Get-Content stays readable"`（add 上述两文件）。

### Task 3: 生成的角色命令嵌入绝对 `--root`（消除 subagent 落错看板隐患）

**Files:**
- Modify: `scripts/taskboard_t0.py`（`build_session` ~462 行起、`build_sessions`、`dispatch` 调用点）
- Modify: `scripts/taskboard_sessions.py`（`build_recovery_sessions` 调用 `build_session` 处）
- Test: `tests/test_taskboard_t0.py`、`tests/test_taskboard_start.py`（既有断言更新 + 新断言）

- [ ] **Step 1: 写失败测试** — `tests/test_taskboard_t0.py` 新增：

```python
    def test_generated_commands_embed_absolute_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "docs" / "taskboard").mkdir(parents=True)
            output = self.run_t0(root, "--goal", "Fix the README typo")
        target = output["managed_sessions"][0]["target"]
        self.assertIn(f'--root "{root}"', target)
        self.assertNotIn("--root . ", target)
        prompt = output["subagent_prompts"][0]["prompt"]
        self.assertIn(f'--root "{root}"', prompt)
```

- [ ] **Step 2: 确认失败** — Run: `python -m unittest tests.test_taskboard_t0 -k absolute_root -v` → FAIL
- [ ] **Step 3: 实现** — `build_session` 增加首参 `root: Path`；三条命令改为：

```python
    root_arg = f'"{root}"'
    alive_command = markdown_python_command("taskboard.py", "--root", root_arg, "alive", role)
    cycle_command = markdown_python_command("taskboard.py", "--root", root_arg, "cycle", role, "--sleep-seconds", "120")
    heartbeat_command = markdown_python_command("taskboard_sessions.py", "--root", root_arg, "heartbeat", "--role", role)
```

`build_sessions` 同样加 `root` 首参并透传；`dispatch` 中 `build_sessions(goal, role, status, task_name, reason, target_dir)` 改为 `build_sessions(root, goal, ...)`；`taskboard_sessions.build_recovery_sessions` 加 `root` 参数并在 `probe_sessions` 调用处传入 `root`。

- [ ] **Step 4: 更新既有相对根断言** — 运行 `python -m unittest` 收集失败；已知需改的断言（把 `--root . alive T{N}` / `--root . heartbeat` 形式改为 f-string 绝对形式）：
  - `tests/test_taskboard_t0.py`：`test_dispatches_highest_priority_active_task_with_role_target`（`"--root . alive T2"`、`"--task TASK-001.v1."` 行保持）、`test_goal_without_active_tasks_dispatches_t1_to_create_board_work`（`"--root . alive T1"`、`"--root . heartbeat --role T1"`）、launch 脚本两处 index 断言中的 `f"--root . alive {role}"`（launch.ps1 内部因 `Set-Location` 保留 `--root .`，**不改**——仅 target 文本断言改绝对）。逐条运行确认哪侧失败后再改，launch.ps1 相关断言若未失败则不动。
  - `tests/test_taskboard_start.py`：`test_starter_uses_file_backed_t0_defaults_without_executing` 中 target 相关断言同上处理（launch.ps1 的 `--root . alive T1` 断言不动）。
- [ ] **Step 5: 全绿确认** — `python -m unittest` OK 且 `python scripts/verify_t0_contract.py` passed（该验证器对 taskboard_t0.py 的 needle 是 `"taskboard_sessions.py", "--root", "."` 形式则同步改为新实参形式，与代码同 commit）。
- [ ] **Step 6: 提交** — `git commit -m "Embed absolute --root in generated role commands"`。

### Task 4: `taskboard.py move --bump-version`

**Files:**
- Modify: `scripts/taskboard.py`（`move_target_name` ~200 行、`move_payload` ~234 行、parser ~move_parser 处、`run()` 分发处）
- Test: `tests/test_taskboard_cli.py`

- [ ] **Step 1: 写失败测试**

```python
    def test_move_bump_version_renames_v1_to_v2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.write_task(root, "TASK-009.v1.T1-方案需修改.md")

            _, stdout = self.run_cli(root, "move", "TASK-009.v1.T1-方案需修改.md", "T2-待审核方案", "--bump-version", "--note", "v2 revision")
            payload = json.loads(stdout)
            v2 = root / "docs" / "taskboard" / "TASK-009.v2.T2-待审核方案.md"
            v2_exists = v2.exists()

        self.assertTrue(v2_exists)
        self.assertEqual(payload["to"], "TASK-009.v2.T2-待审核方案.md")
        self.assertEqual(payload["version_bumped"], True)
```

- [ ] **Step 2: 确认失败** — Run: `python -m unittest tests.test_taskboard_cli -k bump_version -v` → FAIL（unrecognized arguments）
- [ ] **Step 3: 实现**

```python
def move_target_name(task_name: str, new_status: str, bump_version: bool = False) -> str:
    task_id, version, _ = parse_task_name(task_name)
    if bump_version:
        version = str(int(version) + 1)
    if new_status.startswith("archive-"):
        archive_status = new_status.removeprefix("archive-")
        return f"{task_id}.v{version}.{archive_status}.md"
    return f"{task_id}.v{version}.{new_status}.md"
```

`move_target_path` 与 `move_payload` 增加 `bump_version: bool = False` 透传；`move_payload` 返回值加 `"version_bumped": bump_version`；parser 加 `move_parser.add_argument("--bump-version", action="store_true")`；`run()` 中传 `args.bump_version`。

- [ ] **Step 4: 确认通过** — `python -m unittest tests.test_taskboard_cli -v` 全 PASS。
- [ ] **Step 5: 提交** — `git commit -m "Add move --bump-version for T1 revision rounds"`。

### Task 5: 发布 v4.5.39

- [ ] **Step 1:** 版本串批量 v4.5.38→v4.5.39（沿用 v4.5.38 发布提交的 7 文件清单：SKILL.md、README.md、USER-MANUAL.md、references/taskboard-template.md、scripts/package.sh、scripts/verify_t0_contract.py、tests/test_verify_release_consistency.py），SKILL.md 版本段落末尾追加一句 v4.5.39 修复摘要（心跳 text 崩溃 / STATUS.md BOM / 绝对 --root / move --bump-version，均出自 docs/records/field-test-findings-2026-07.md）。
- [ ] **Step 2:** `python -m unittest` → OK；`python scripts/verify_t0_contract.py` → passed；`python scripts/verify_release_consistency.py` → passed for v4.5.39。
- [ ] **Step 3:** 写 `docs/records/DEVELOPMENT-RECORD-v4.5.39.md`（四修复各一段：动机=实测发现编号、实现、验证命令输出）。
- [ ] **Step 4:** `bash scripts/package.sh` → 双归档；`Get-FileHash` 记入记录。
- [ ] **Step 5:** commit `Release v4.5.39: field-run hotfixes`；push main；tag v4.5.39 push；`gh release create v4.5.39 dist/taskboard-dev-v4.5.39.* --notes-file <notes>`；下载回验哈希；`sync-local-skill.ps1`。

---

## Phase 2 — v5.0 subagent-first 减法（在 `v5` 分支）

> 原则：**先删代码 → 让测试与契约把连带面枚举出来 → 修 known edges → 再动文档**。每个 Task 收尾时 `python -m unittest` 必须全绿（允许中间 Step 短暂红）。

### Task 6: 建分支并删除终端 worker 机械（脚本层）

**Files:**
- Delete: `scripts/taskboard_watchdog.py`、`scripts/taskboard_overnight_field_run.py`
- Modify: `scripts/taskboard_t0.py`、`scripts/taskboard.py`、`scripts/taskboard_loop.py`、`scripts/taskboard_sessions.py`
- Delete tests: `tests/test_taskboard_watchdog.py`、`tests/test_taskboard_overnight_field_run.py`

- [ ] **Step 1:** `git checkout -b v5`（从 v4.5.39 tag 起）。
- [ ] **Step 2:** 删除 `taskboard_t0.py` 中的终端启动机械——按函数名整块删除：`write_default_claude_launch_script`、`default_claude_pointer_prompt`、`role_launch_script_file`、`t0_supervisor_launch_script_file`、`write_t0_supervisor_launch_script`、`build_supervisor_launch_command`、`render_agent_command`、`write_manual_windows_launch_scripts`、`build_launch_commands`、`launcher_needs_target_files`、`powershell_quote`、`powershell_single_quote`（若 `select_backend_policy` 仍被引用则保留函数但把 terminal 路由改为返回 subagent，classification 字段保留供审计）。`dispatch` 中 terminal/inline 分支删除：`selected_mode` 恒为 `"subagent"`，payload 的 `launch_commands` 恒 `[]`、`supervisor_launch_command` 键删除。
- [ ] **Step 3:** 删除 `taskboard.py` 的 `launch-probe`、`recover` 动词（parser、run() 分发、`recover_payload`、`launch_probe_payload`）及其 imports（`build_launch_probe`、`process_is_alive`、`validate_agent_preflight`、`classify_liveness`、`read_session`）。`cycle --gate` 保留（T0 派发循环用它判断收口）。
- [ ] **Step 4:** `taskboard_loop.py` 减法：删除 `execute_commands`、launch lease（`read_launch_state`/`filter_launch_commands`/相关常量）、`validate_agent_preflight`、`build_launch_probe`、fallback launcher、`choose_launch_commands`/`choose_executable_launch_commands`、assignment lease/watch 机械、`process_is_alive`/`_windows_process_is_alive`（checkout-owner 的 abandoned 判定改为仅按 lease 过期时间）；`run_once` 收敛为：queue_health + dispatch + stop_gate_report + checkout_owner + subagent_control + STATUS.md + events/latest 持久化。payload 删除键：`session_probe`、`assignment*`、`planned/requested/executed_commands`、`suppressed_launches`、`fallback_launch_attempts`、`launch_probe`、`manual_launch_files`。
- [ ] **Step 5:** `taskboard_sessions.py` 整文件删除（heartbeat/probe 随终端 worker 消亡）；`taskboard_health.py` 保留但删除 `.taskboard/alive` liveness（`classify_liveness`/`build_liveness`/`stalled_action` 的 alive 分支——stall 只按 TASK mtime 报告，action 固定为 `redispatch-role`）。`taskboard.py alive`/`cycle` 中 alive touch 保留（成本为零，subagent 也可留痕迹）或随 health 简化删除——按测试连带面最小的方向选，并在 commit message 里记录选择。
- [ ] **Step 6:** 运行 `python -m unittest` 收集失败清单；按下表处置测试（逐文件执行）：

| 测试类别（按名称 grep） | 处置 |
|---|---|
| `launch`、`lease`、`preflight`、`probe`、`spawn_refus`、`fallback_launcher`、`supervisor`、`watchdog`、`recover`、`assignment`、`sessions`、`stalled_recovery` | 删除测试方法/文件 |
| `subagent`（回执/packet/retry/verify）、`stop_gate`、`checkout_owner`、`goal`、`intake`、`cycle`、`move`、`next`、`status`、`decide`、`cold_resume`、`STATUS` | 保留，按新 payload 键修断言 |

- [ ] **Step 7:** `python -m unittest` 全绿后 commit：`v5: remove terminal worker machinery, subagent is the only backend`。

### Task 6.5: 自定义 agent 定义（角色 = 文件，能力 = 工具白名单）

**Files:**
- Create: `agents/taskboard-t1.md`、`agents/taskboard-t2.md`、`agents/taskboard-t3.md`
- Modify: `scripts/package.sh`（staging）、`scripts/sync-local-skill.ps1`（安装到 `~/.claude/agents`，仿 commands/ 先例）、`references/role-t0.md`（派发指令改用 `subagent_type`）
- Test: `tests/test_sync_local_skill.py`（agents 安装用例，仿 commands 用例）

- [ ] **Step 1:** 三个 agent 定义文件，frontmatter 锁工具与模型，正文 = 精简角色卡 + 绝对路径命令约定。T2 的白名单**不含 Write/Edit**（审核者物理上不能改代码）：

```markdown
---
name: taskboard-t2
description: TASKBOARD T2 审核者：审核方案与代码、运行验证、通过 move 落盘结论。仅由 T0 派发时使用。
tools: Read, Grep, Glob, Bash
---
你是 taskboard-T2。先读安装目录的 SKILL.md 与 references/role-t2.md。
结论只通过 review 报告与 `python "<skill>/scripts/taskboard.py" --root "<项目根>" move <task> <status> --note "<verdict>"` 表达。
缺 Required skills 证据 = 审核失败退回。绝不编辑源码或方案文本。
```

t1（tools: Read, Grep, Glob, Write, Edit, Bash；不写实现代码由正文+压测约束）、t3（全工具）同构编写。
- [ ] **Step 2:** package.sh 增加 `mkdir -p "$STAGE_DIR/agents"` 与三条 cp；sync-local-skill.ps1 仿 commands 块新增 `agents/*` → `$env:USERPROFILE\.claude\agents`（参数化 `-AgentsDestination` 供测试）。
- [ ] **Step 3:** 测试仿 `test_sync_installs_command_files_to_commands_destination` 写 agents 版本；`python -m unittest tests.test_sync_local_skill -v` 全 PASS。
- [ ] **Step 4:** role-t0.md 派发段改为：优先 `subagent_type: taskboard-t{n}` 派发；无自定义 agent 环境回退通用 agent + 完整角色提示词。
- [ ] **Step 5:** commit `v5: ship role agents with tool allowlists`。

### Task 7: 契约验证器重写（997 → ≤60 条结构断言）

**Files:**
- Rewrite: `scripts/verify_t0_contract.py`
- Modify: `tests/test_t0_contract.py`（同幅收缩）

- [ ] **Step 1:** 用以下骨架整体替换 `verify_t0_contract.py` 主体（保留 read_text/require_contains/require_not_contains 三个助手），断言只允许五类：

```python
def verify_t0_contract() -> None:
    # 1. 协议不变量（文件名状态机——SKILL.md 中必须存在的机器可读事实）
    for status in ("T1-方案需修改", "T1-待决策", "T2-待审核方案", "T2-待审核代码-L", "T3-待执行", "T3-待验证", "T3-需修复"):
        require_contains("SKILL.md", status)
    require_contains("SKILL.md", "TASK-{NNN}.v{V}.{STATUS}")
    # 2. 停止门分类学恰好五类
    for gate in ("Product decision", "Destructive", "Credential", "Repeated failure", "Scope expansion"):
        require_contains("SKILL.md", gate)
    # 3. 角色文件存在且自declare边界
    for role in ("t0", "t1", "t2", "t3"):
        require_contains(f"references/role-{role}.md", "Boundaries")
    # 4. 禁止残留（终端机械与相对路径不得回潮）
    for path in ("SKILL.md", "README.md", "USER-MANUAL.md"):
        require_not_contains(path, "launch-role.ps1")
        require_not_contains(path, "/loop 2m /taskboard-dev")
    for path in ("scripts/taskboard.py", "scripts/taskboard_t0.py", "scripts/taskboard_loop.py", "scripts/taskboard_progress.py", "scripts/taskboard_subagents.py"):
        require_not_contains(path, "python scripts/")
    # 5. 入口与打包一致性
    require_contains("commands/taskboard-start.md", "taskboard_start.py")
    require_contains("scripts/package.sh", 'cp "$ROOT_DIR/commands/taskboard-start.md"')
```

版本一致性继续由 `verify_release_consistency.py` 负责（不在本文件重复）。
- [ ] **Step 2:** `tests/test_t0_contract.py` 收缩为与上述五类一一对应的断言（删除全部 README/USER-MANUAL 散文断言与脚本源码子串断言；保留 `test_skill_repo_ignores_runtime_taskboard_docs` 的 .gitignore 九条与 `test_v5_field_evidence_files_are_present`）。
- [ ] **Step 3:** `python scripts/verify_t0_contract.py` passed、`python -m unittest tests.test_t0_contract -v` 全 PASS；commit `v5: contract verifier pins invariants, not prose`。

### Task 8: 文档重写（契约松绑后执行）

**Files:**
- Rewrite: `SKILL.md`（目标 ≤200 行）、`references/role-t0.md`（≤120 行）、`README.md`（≤150 行）、`USER-MANUAL.md`（≤200 行 quickstart）
- Modify: `references/taskboard-template.md`（删 49-124 行的 T0 控制面复制块）

- [ ] **Step 1:** SKILL.md 重写为固定七节，每节保留块来自现文（按行号搬运）：五原则（现 18-32）/ 状态机与流转（262-370，压缩 rename 示例到 3 个 + `taskboard.py move`）/ 停止门（98-140）/ 调度优先级（672-711）/ 冷恢复契约（137-139）/ Red Flags 全表（605-633，逐字保留——这是压测语料）/ 入口（/taskboard-start + taskboard_start.py 一条命令 + subagent 派发循环说明）。删除：版本段落、Default role targets 块、launcher 章节、Loop 章节的终端部分、PowerShell rename 等价块。
- [ ] **Step 2:** role-t0.md 重写为身份/边界/派发循环（plan→spawn→ack→done/fail→retry，用 `taskboard.py subagent` 动词）/停止门聚合/Red Flags 五节；schema 字段枚举整段删除（指向 `--help`）。role-t1/2/3 仅删 launcher 相关句子。
- [ ] **Step 3:** README 重写为：定位一段 + 安装 + /taskboard-start quickstart + subagent 派发一节 + verify 一节 + 指向 docs/records 的历史链接；USER-MANUAL 收缩为 quickstart + 停止门答疑 + 冷恢复操作 + 故障排查四节。
- [ ] **Step 4:** 尺寸预算写进 `verify_release_consistency.py`：

```python
SIZE_BUDGETS = {
    "SKILL.md": 24_000,
    "references/role-t0.md": 14_000,
    "README.md": 18_000,
    "USER-MANUAL.md": 26_000,
}
```

在 `collect_mismatches()` 中对每项 `if (ROOT / path).stat().st_size > budget: mismatches.append(...)`，配一个超预算 tempdir 单测。
- [ ] **Step 5:** 压测回归（仓库纪律）：对 SKILL.md 行为性改动跑 tests/pressure 意图级场景 T2-obvious-bug、T3-spec-mismatch、trigger-selection 各一轮 subagent 模拟，结果记入各场景 Run log；`python -m unittest && python scripts/verify_t0_contract.py && python scripts/verify_release_consistency.py` 三绿。
- [ ] **Step 6:** commit `v5: docs describe the subagent-first surface`（分 2-3 个逻辑 commit 亦可：skill/roles/manuals）。

### Task 9: 打包面与入口收敛

- [ ] **Step 1:** `scripts/package.sh` manifest 删除已消失文件行（watchdog、sessions、overnight、launch 相关无）；`python scripts/verify_release_consistency.py` 会枚举 scripts/*.py 与 manifest 不一致——按它的输出清到零。
- [ ] **Step 2:** `commands/taskboard-start.md` 正文更新：删除第 4 步"终端/监督 tab"措辞，改为"T0 以 subagent 派发循环推进（plan→spawn→ack→done），只向用户上报停止门"。
- [ ] **Step 3:** 三门全绿 + commit `v5: package manifest matches the subtracted surface`。

### Task 10: 实测回归验收 + v5.0.0 发布

- [ ] **Step 1:** 用 `F:\Git\taskboard-field-test\scoreboard` 收尾遗留流水线（T2 复审 TASK-004.v2 → T3 执行 → T2 审码 ×4 → sentinel + dev-log），全程用 v5 分支代码作为 T0 工具链；记录每轮时长/调用数/token。
- [ ] **Step 2:** `python scripts/taskboard.py --root F:\Git\taskboard-field-test\scoreboard verify subagent --require-real-agent-ids --require-spawn-evidence --require-result-evidence` → passed（真实验收门）。
- [ ] **Step 3:** 新开一个真实竞赛项目 milestone（用户提供目标）跑 v5 全流程，指标写入 `docs/records/field-test-findings-2026-07.md` 追加节：用户操作数、机制排错轮次（目标 0）、token 总量对照 07-03 基线。
- [ ] **Step 4:** 版本 v5.0.0 批量替换 + `DEVELOPMENT-RECORD-v5.0.0.md`（删除清单、行数对照表 before/after、迁移指南一段：需要终端 worker → `git checkout v4.5.38` 或装该 Release）。
- [ ] **Step 5:** 三门 + package + push main + tag v5.0.0 + `gh release create` + 资产哈希回验 + sync-local-skill。

---

## Self-Review 记录

- 覆盖检查：实测四发现（心跳崩溃/BOM/绝对 root/升版本）→ Task 1-4；评审团八条计划项 → 冻结即 Phase 2 前提、subagent-first=Task 6、减脂=Task 8、兑现 D1=Task 6/9、契约重写=Task 7、IP 打包=Task 8 Step 1 保留块、terminal 降级=删除+v4.5.38 归档、D4 表态=SKILL.md 重写时五原则第一条措辞由绝对改为"控制面视图不参与任务真相"（Task 8 Step 1 执行时落实）。
- 占位符扫描：无 TBD/TODO；Task 6 Step 6 与 Task 9 Step 1 依赖"运行门禁枚举清单"属删除型重构的机器枚举步骤，处置规则已表格化。
- 类型一致性：`move_target_name(bump_version)` 与 `move_payload`/parser 参数名一致；`build_session(root, ...)` 与两处调用点同步修改已列出。
- 已知风险：Task 3 的既有断言清单可能不全（以 unittest 失败输出为准逐条处理）；Task 6 Step 4 的 run_once 收敛是 Phase 2 最大单项，若中间态测试红超过预期，允许拆成"先删 launch 后删 assignment"两个 commit。
