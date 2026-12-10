# OpenCode Worker Orchestration Patterns

Concrete patterns for combining `opencode-worker.py` with Antigravity CLI's
native orchestration tools.

```text
WORKER=~/.gemini/config/skills/opencode-workers/scripts/opencode-worker.py
```

---

## 1. Single Async Worker via `run_command`

For one delegated task (e.g., an implementation slice or second-opinion review),
launch `opencode-worker.py` as a background task with `WaitMsBeforeAsync=500`
and a `NotificationTimeoutSeconds` guard:

```bash
python3 ~/.gemini/config/skills/opencode-workers/scripts/opencode-worker.py \
  --cwd /path/to/repo \
  --worktree feat/auth-fix \
  --auto \
  --timeout 600 \
  --json \
  "Fix token refresh race condition in auth/client.ts and add unit tests."
```

- End your turn or continue other work; Antigravity wakes you automatically
  when the background task finishes.
- Parse the JSON output (`ok`, `worktree`, `branch`, `session_id`, `cost`,
  `tokens`, `git`).
- To send a follow-up turn in the same session and worktree:

```bash
python3 ~/.gemini/config/skills/opencode-workers/scripts/opencode-worker.py \
  --cwd /tmp/opencode-worktrees/repo/feat-auth-fix-... \
  --session "<session_id>" \
  --auto \
  --timeout 300 \
  --json \
  "One test still fails on expired refresh tokens; fix it and re-run tests."
```

---

## 2. Parallel Fan-Out + Antigravity Review via `run_workflow`

Use `run_workflow` when fanning out across multiple independent slices or
comparing models/harnesses, then synthesizing with a native Antigravity `agent`:

```python
import asyncio
import json
from pathlib import Path

WORKER = str(Path.home() / ".gemini/config/skills/opencode-workers/scripts/opencode-worker.py")
REPO = WORKSPACES[0]

async def run_opencode(
    prompt: str,
    *,
    model: str | None = None,
    agent_name: str | None = None,
    worktree: str | None = None,
    auto: bool = False,
    timeout: int = 480,
) -> dict:
    cmd = [
        "python3", WORKER,
        "--cwd", REPO,
        "--timeout", str(timeout),
        "--json",
    ]
    if model:
        cmd += ["--model", model]
    if agent_name:
        cmd += ["--agent", agent_name]
    if worktree:
        cmd += ["--worktree", worktree]
    if auto:
        cmd += ["--auto"]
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

# Example: Parallel module audits in OpenCode, synthesized by Antigravity
phase("OpenCode audits")
modules = ["src/auth", "src/billing", "src/api"]
audits = await parallel(
    modules,
    lambda mod: run_opencode(
        f"Audit {mod} for security issues and unhandled edge cases. Cite file:line.",
        agent_name="plan",
    ),
)

phase("Synthesize")
report = await agent(
    f"Combine and prioritize these audit results:\n{json.dumps(audits, indent=2)}",
    schema={"type": "string"},
    role="Audit synthesizer",
)
log(report)
```

For **parallel editing** in `run_workflow`, pass `worktree=f"oc-{task_id}"` and
`auto=True` to each `run_opencode(...)` call, then have a final Antigravity
`agent()` inspect the returned `worktree` diffs and merge them cleanly.

---

## 3. Multi-Slice Worktree Integration Checklist

After parallel OpenCode workers finish editing in worktrees:

1. Check each worker's `ok`, `timed_out`, `error`, and `git.status` fields.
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

## 4. Using OpenCode Inside `/swarm` or Native Subagents

- In a `/swarm` session, any worker can call `opencode-worker.py` to delegate a
  slice or request a second-opinion review without leaving the swarm workflow.
- If the background OpenCode service is busy or you need full isolation in a
  heavy parallel fan-out, pass `--standalone`.
