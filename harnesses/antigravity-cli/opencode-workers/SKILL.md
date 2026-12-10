---
name: opencode-workers
description: >-
  Dispatch and orchestrate external `opencode` coding-agent workers from
  Antigravity CLI using `opencode run` and the bundled wrapper script. Use when
  the user asks to delegate tasks to OpenCode, run a specific model or custom
  OpenCode agent configured in `opencode models`, get a cross-harness second
  opinion, or combine OpenCode workers with Antigravity's background tasks,
  `run_workflow` pipelines, subagents, or `/swarm` sessions.
---

# OpenCode Workers (`opencode`)

Dispatch headless `opencode run` workers cleanly from Antigravity CLI without
extra MCP plumbing or brittle shell quoting.

## When to Use OpenCode vs. Native Antigravity Workers

- **Use native Antigravity (`invoke_subagent`, `run_workflow`, `/swarm`)** by
  default when Antigravity's own models and tools fit the task.
- **Use OpenCode workers** when the user explicitly requests `opencode`, wants
  a model/provider configured in `opencode models`, wants a custom OpenCode
  `--agent`, or wants an independent second-opinion review/implementation.

## Helper Script

Always invoke OpenCode through [opencode-worker.py](./scripts/opencode-worker.py):

```bash
python3 ~/.gemini/config/skills/opencode-workers/scripts/opencode-worker.py \
  --cwd /path/to/repo \
  --model "provider/model" \
  --timeout 600 \
  --json \
  "Your clear, self-contained task prompt"
```

### Key Flags

| Flag | Purpose |
| :--- | :--- |
| `--cwd <dir>` | Target working directory (default: current directory). |
| `--model <id>` | OpenCode model (`provider/model[#variant]`; run `opencode models` to list available IDs, or omit for default). |
| `--agent <name>` | Select a specific OpenCode agent (e.g. `build`, `plan`, or custom). |
| `--auto` | Auto-approve permissions not explicitly denied (required for unattended edits/commands; omit for read-only analysis). |
| `--worktree <branch\|auto>` | Creates an isolated `git worktree` under `/tmp/opencode-worktrees/<repo>/` on a new or existing branch (based on `--base-ref`, default `HEAD`). **Always use for parallel editing workers.** |
| `--session <id>` / `--fork` / `--continue` | Resume or fork a multi-turn OpenCode session. Every run returns its `session_id` in JSON output. |
| `--file <path>` | Attach a file to the prompt (repeatable). |
| `--title <text>` | Set a session title. |
| `--no-archived` | Show the session in OpenCode's interactive session list (default passes `--archived` to keep scripted runs tidy). |
| `--standalone` / `--server <url>` | Use a private server instead of the background service, or target an explicit server URL. |
| `--timeout <seconds>` | Hard process timeout (exits `124` and sets `timed_out: true` in JSON). |
| `--prompt-file <path>` or `-` | Read long prompts from a file or stdin instead of shell args. |
| `--json` | Emit a single structured JSON summary (`ok`, `exit_code`, `timed_out`, `session_id`, `worktree`, `branch`, `cost`, `tokens`, `output`, `error`, `stderr`, `git`). |
| `--dry-run` | Print the resolved `opencode run` command without executing it. |

## Tying into Antigravity Orchestration

Read [orchestration-patterns.md](./references/orchestration-patterns.md) for
complete copy-pasteable examples of each mode:

1. **Single Async Worker (`run_command`)**: Launch `opencode-worker.py` with
   `WaitMsBeforeAsync=500` and `NotificationTimeoutSeconds=300` (or `600`). Do
   not poll—wait for the reactive completion notification.
2. **Parallel Fan-Out / Hybrid Pipelines (`run_workflow`)**: Run multiple
   `opencode-worker.py --json --worktree auto` processes concurrently inside a
   `run_workflow` script using `asyncio.create_subprocess_exec` + `parallel()`,
   then hand the structured results to a native Antigravity `agent()` phase for
   code review, conflict resolution, or synthesis.
3. **Subagent / `/swarm` Offload**: Any native subagent or `/swarm` worker with
   write/command tools can invoke `opencode-worker.py` directly for a sub-task
   and report back normally.

## Safety & Worktree Lifecycle

- **Read-only tasks:** Omit `--auto` (or pass `--agent plan`) so the worker
  analyzes without modifying files.
- **Editing tasks:** Use `--worktree auto` (or a descriptive branch name) with
  `--auto` and `--timeout` when running unattended.
- **Integrating worktree changes:**
  1. Inspect changes in the returned `worktree` path (`git -C <wt> status`,
     `git -C <wt> diff`).
  2. Commit/merge or cherry-pick the branch into the main workspace.
  3. Clean up once integrated:
     `git worktree remove <wt>` and `git branch -d <branch>`.
- **Validation:** Before large fan-outs, run `--dry-run` or check available
  models with `opencode models`.
