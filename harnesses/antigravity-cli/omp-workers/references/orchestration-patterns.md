# OMP Worker Orchestration Patterns

Concrete patterns for combining `omp-worker.py` with Antigravity CLI's native
orchestration tools.

```text
WORKER=~/.gemini/config/skills/omp-workers/scripts/omp-worker.py
```

---

## 1. Single Async Worker via `run_command`

For one delegated task (e.g., an implementation slice or second-opinion review),
launch `omp-worker.py` as a background task with `WaitMsBeforeAsync=500` and a
`NotificationTimeoutSeconds` guard:

```bash
python3 ~/.gemini/config/skills/omp-workers/scripts/omp-worker.py \
  --cwd /path/to/repo \
  --worktree feat/auth-fix \
  --model "anthropic/claude-sonnet-latest" \
  --thinking high \
  --auto-approve \
  --max-time 10m \
  --max-cost 2.00 \
  --json \
  "Fix token refresh race condition in auth/client.ts and add unit tests."
```

- End your turn or continue other work; Antigravity wakes you automatically
  when the background task finishes.
- Parse the JSON output (`ok`, `worktree`, `branch`, `session_id`, `git`).
- If follow-up changes are needed in the same worktree, resume the same worker
  session:

```bash
python3 ~/.gemini/config/skills/omp-workers/scripts/omp-worker.py \
  --cwd /tmp/omp-worktrees/repo/feat-auth-fix-... \
  --resume "<session_id>" \
  --auto-approve \
  --json \
  "One test still fails on expired refresh tokens; fix it and re-run tests."
```

---

## 2. Parallel Fan-Out + Antigravity Review via `run_workflow`

Use `run_workflow` when fanning out across multiple independent slices or
comparing multiple models, then synthesizing with a native Antigravity `agent`:

```python
import asyncio
import json
from pathlib import Path

WORKER = str(Path.home() / ".gemini/config/skills/omp-workers/scripts/omp-worker.py")
REPO = WORKSPACES[0]

async def run_omp(prompt: str, *, model: str, worktree: str | None = None,
                  auto_approve: bool = False, tools: str | None = None,
                  max_time: str = "8m", max_cost: str = "1.50") -> dict:
    cmd = [
        "python3", WORKER,
        "--cwd", REPO,
        "--model", model,
        "--max-time", max_time,
        "--max-cost", max_cost,
        "--json",
    ]
    if worktree:
        cmd += ["--worktree", worktree]
    if auto_approve:
        cmd += ["--auto-approve"]
    if tools:
        cmd += ["--tools", tools]
    cmd += [prompt]

    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await proc.communicate()
    if stdout:
        try:
            return json.loads(stdout.decode())
        except json.JSONDecodeError:
            pass
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "output": stdout.decode(errors="replace"),
        "stderr": stderr.decode(errors="replace"),
    }

# Example A: Cross-model parallel code review (read-only)
phase("Cross-model review")
review_models = [
    "anthropic/claude-opus-latest",
    "openai/gpt-astra-latest",
]
reviews = await parallel(
    review_models,
    lambda m: run_omp(
        "Review git diff HEAD~1 for bugs, edge cases, and security issues. "
        "Be concise and cite file:line.",
        model=m,
        tools="read,grep,glob,bash",
    ),
)

# Example B: Synthesize with native Antigravity agent
phase("Synthesize")
summary = await agent(
    f"Deduplicate and prioritize these review findings:\n{json.dumps(reviews, indent=2)}",
    schema={"type": "string"},
    role="Review synthesizer",
)
log(summary)
```

For **parallel editing** in `run_workflow`, pass `worktree=f"omp-{task_id}"` and
`auto_approve=True` to each `run_omp(...)` call, then have a final Antigravity
`agent()` inspect the returned `worktree` diffs and merge them cleanly.

---

## 3. Multi-Slice Worktree Integration Checklist

After parallel OMP workers finish editing in worktrees:

1. Check each worker's `ok`, `cost_limit_reached`, and `git.status` fields.
2. Inspect diffs: `git -C <worktree> diff` (and `git -C <worktree> status -s`).
3. If the worker left uncommitted changes, commit them on its branch:
   ```bash
   git -C <worktree> add -A && git -C <worktree> commit -m "<summary>"
   ```
4. Merge or cherry-pick each branch into the main workspace and run tests.
5. Remove finished worktrees and branches:
   ```bash
   git worktree remove <worktree>
   git branch -d <branch>
   ```

---

## 4. Using OMP Inside `/swarm` or Native Subagents

- When running a `/swarm`, the coordinator can assign a worker to act as an
  "OMP runner" or let any worker invoke `omp-worker.py` for a specific model
  perspective (e.g., asking an Anthropic or OpenAI model in OMP to audit a PR).
- Pass `--ephemeral` for one-off reviews so you don't clutter `~/.omp/agent/sessions`.
- Pass `--no-lsp` when running quick read-only prompts to cut startup latency.
