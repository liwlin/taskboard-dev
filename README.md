# taskboard-dev

`taskboard-dev` 是一个给 Claude Code 等 agent CLI 使用的**文件名即状态机的多角色自动开发框架**（v5 起 subagent-first）。用户把目标交给 T0，T0 通过原生隔离子代理（native subagents）派发 T1 架构师、T2 审核者、T3 执行者；任务状态只存在于 `docs/taskboard/TASK-{NNN}.v{V}.{STATUS}.md` 文件名中，队列发现只读文件名，空闲轮询几乎不消耗 token。T0 只做管理——需求拆解归 T1，审核验证归 T2，实现提交归 T3；除五类停止门（产品决策 / 破坏性操作 / 凭据-付费-隐私 / 重复失败 / 范围扩张）外全部自动执行。适合 5–20 个任务规模的 milestone / feature batch。

当前版本：**v4.5.39**

## 安装

方式一：发布包。仓库根目录运行 `./scripts/package.sh`（可用 `VERSION=vX.Y.Z` 覆盖版本），把 `dist/taskboard-dev-v*.tar.gz` 解压出的 `taskboard-dev/` 复制到 agent CLI 的 skills 目录。

方式二（Claude Code / Windows 推荐）：一条命令同步发布清单到本地：

```powershell
powershell -ExecutionPolicy Bypass -File scripts/sync-local-skill.ps1
```

它会同时安装三处：

- skill 主体 → `~/.claude/skills/taskboard-dev`
- 斜杠命令 `commands/taskboard-start.md`（及下划线别名）→ `~/.claude/commands`
- 角色 agent 定义 `agents/taskboard-t1/t2/t3.md`（各自带工具白名单；`taskboard-t2` 没有 Write/Edit）→ `~/.claude/agents`

## 快速开始

Claude Code 中直接输入（`/taskboard_start` 下划线拼写同样有效）：

```text
/taskboard-start "<user goal>"
```

或运行一条命令入口：

```bash
python scripts/taskboard_start.py --goal "<user goal>"
```

首次传入 `--goal` 后目标保存到 `.taskboard/t0/goal.json`，T0 重启或恢复时不需要重复输入。用户随后只需要看两样东西：`.taskboard/t0/STATUS.md` 的几行进度视图（生成的 lens，不是任务状态），以及 T0 上交的停止门问题。只做调度检查时用 `--dry-run --iterations 1`。完整用法见 [`USER-MANUAL.md`](USER-MANUAL.md)。

## T0 subagent 派发循环

subagent 是唯一 worker 后端。T0 的每一轮调度都是同一个机器可读循环，动词全部来自 `python scripts/taskboard.py --root <项目根> subagent ...`：

1. **plan** — `subagent plan` 从看板文件名算出下一个控制动作：该派发哪个角色、prompt 是什么。
2. **spawn** — T0 优先用自定义 agent `subagent_type: taskboard-t1 / taskboard-t2 / taskboard-t3` 派发原生隔离子代理（随 skill 安装到 `~/.claude/agents`）；没有自定义 agent 的环境回退通用 agent + 完整角色提示词。
3. **ack** — `subagent ack --role T{N} --agent-id ...` 记录真实 spawn 凭据（agent id、spawn tool、prompt hash）。
4. **done / fail** — 子代理返回后用 `subagent done` / `subagent fail` 记录结果摘要与 native result metadata。
5. **retry** — 失败角色用 `subagent retry` 把旧记录归入 attempts 并重新进入 pending，下一轮 plan 重新派发。

子代理之间不共享聊天上下文，只通过 TASK 文件名状态机、`history/` 和稳定文档交接。整个循环中唯一会打断用户的事件是停止门；其余失败（含子代理失败重试）由 T0 自己消化。

## 验证

```bash
python -m unittest
python scripts/verify_t0_contract.py
python scripts/verify_release_consistency.py
python scripts/taskboard.py --root <field-run-root> verify subagent --require-real-agent-ids --require-spawn-evidence --require-result-evidence
```

前三条是发布门：单元测试、协议结构断言、版本串与打包清单一致性。最后一条是实战验收门，只接受真实项目的 native-subagent 派发证据（真实 agent id、spawn/result receipt）；smoke/test/manual 占位 id 会被拒绝，避免把脚本模拟误报为实战通过。

## 历史

完整开发记录在 [`docs/records/`](docs/records/)：`DEVELOPMENT-RECORD-v4.3.md` 至 `DEVELOPMENT-RECORD-v4.5.39.md` 逐版本记录演进，`field-test-findings-2026-06.md` / `field-test-findings-2026-07.md` 是实战验收发现。terminal worker 架构已永久归档在 tags `v4.5.38` / `v4.5.39`——需要终端 worker 的用户请 checkout 这两个 tag 或安装对应 Release，主线不再维护该后端。

## License

未声明。发布到公开 GitHub 前建议补充 `LICENSE`。
