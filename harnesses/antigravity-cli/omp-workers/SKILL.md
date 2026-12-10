---
name: omp-workers
description: >-
  Dispatch and orchestrate external `omp` (oh-my-pi) coding-agent workers from
  Antigravity CLI using `omp -p` and the bundled wrapper script. Use when the
  user asks to delegate tasks to OMP, run a specific model/preset available in
  OMP (e.g. Claude, GPT, DeepSeek via OpenRouter), use OMP-specific tools
  (such as `ast_edit`, `cleanse`, or OMP presets), or combine OMP workers with
  Antigravity's background tasks, `run_workflow` pipelines, subagents, or
  `/swarm` sessions.
---

# OMP Workers (`omp`)

Dispatch headless `omp` (oh-my-pi) workers cleanly from Antigravity CLI without
MCP plumbing or brittle shell quoting.

## When to Use OMP vs. Native Antigravity Workers

- **Use native Antigravity (`invoke_subagent`, `run_workflow`, `/swarm`)** by
  default when Antigravity's own models and tools fit the task.
- **Use OMP workers** when the user explicitly requests `omp`, wants a specific
  model/provider configured in `omp models` (e.g., Anthropic, OpenAI, DeepSeek,
  Grok via OpenRouter), wants a second-opinion review from a different model
  family, or wants OMP-specific capabilities (`--preset`, `ast_edit`, `lsp`,
  etc.).

## Helper Script

Always invoke OMP through [omp-worker.py](./scripts/omp-worker.py):

```bash
python3 ~/.gemini/config/skills/omp-workers/scripts/omp-worker.py \
  --cwd /path/to/repo \
  --model "<pattern>" \
  --thinking medium \
  --max-time 10m \
  --max-cost 2.00 \
  --json \
  "Your clear, self-contained task prompt"
```

### Key Flags

| Flag | Purpose |
| :--- | :--- |
| `--cwd <dir>` | Target working directory (default: current directory). |
| `--model <pattern>` | Fuzzy or exact OMP model (check `omp models` if unsure). |
| `--preset <name>` | Use a saved OMP model preset. |
| `--thinking <level>` | `off`, `minimal`, `low`, `medium`, `high`, `xhigh`, `max`, `auto`. |
| `--auto-approve` / `--approval-mode <mode>` | Required for non-interactive edits/shell execution (`write` or `yolo`; omit for read-only analysis). |
| `--tools <list>` / `--no-tools` / `--no-lsp` | Scope tools or disable LSP for fast read-only/text runs. |
| `--worktree <branch\|auto>` | Creates an isolated `git worktree` under `/tmp/omp-worktrees/<repo>/` on a new or existing branch (based on `--base-ref`, default `HEAD`). **Always use for parallel editing workers.** |
| `--session-id <uuid>` / `--resume <id>` | Persist and continue multi-turn OMP worker sessions across calls. Default creates a fresh UUID and returns it in JSON output; pass `--ephemeral` for `--no-session`. |
| `--max-time <dur>` / `--max-cost <usd>` | Hard guardrails (e.g. `10m`, `1.50`). Exit code `3` means `--max-cost` was hit. |
| `--prompt-file <path>` or `-` | Read long prompts from a file or stdin instead of shell args. |
| `--json` | Emit a single structured JSON summary (`ok`, `exit_code`, `cost_limit_reached`, `session_id`, `worktree`, `branch`, `git`, `output`, `stderr`). |
| `--dry-run` | Print the resolved `omp` command without executing it. |

## Tying into Antigravity Orchestration

Read [orchestration-patterns.md](./references/orchestration-patterns.md) for
complete copy-pasteable examples of each mode:

1. **Single Async Worker (`run_command`)**: Launch `omp-worker.py` with
   `WaitMsBeforeAsync=500` and `NotificationTimeoutSeconds=300` (or `600`). Do
   not poll—wait for the reactive completion notification.
2. **Parallel Fan-Out / Hybrid Pipelines (`run_workflow`)**: Run multiple
   `omp-worker.py --json --worktree auto` processes concurrently inside a
   `run_workflow` script using `asyncio.create_subprocess_exec` + `parallel()`,
   then hand the structured results to a native Antigravity `agent()` phase for
   code review, conflict resolution, or synthesis.
3. **Subagent / `/swarm` Offload**: Any native subagent or `/swarm` worker with
   write/command tools can call `omp-worker.py` directly for a sub-task (e.g.
   cross-model code review or implementing a slice in a worktree) and report
   back normally.

## Safety & Worktree Lifecycle

- **Read-only tasks:** Omit `--auto-approve` and optionally pass
  `--tools read,grep,glob,find` (or `--no-tools` for pure Q&A).
- **Editing tasks:** Use `--worktree auto` (or a descriptive branch name) and
  `--auto-approve` (or `--approval-mode write`), plus `--max-time` and
  `--max-cost` when running unattended.
- **Integrating worktree changes:**
  1. Inspect changes in the returned `worktree` path (`git -C <wt> status`,
     `git -C <wt> diff`).
  2. Commit/merge or cherry-pick the branch into the main workspace.
  3. Clean up once integrated:
     `git worktree remove <wt>` and `git branch -d <branch>`.
- **Validation:** Before large fan-outs, run a `--dry-run` check or verify the
  model name via `omp models`.
