#!/usr/bin/env python3
"""Zero-dependency wrapper for running `omp` (oh-my-pi) as a headless worker.

Designed to integrate cleanly with Antigravity CLI's orchestration primitives:
- Background shell tasks (`run_command` with WaitMsBeforeAsync=500)
- Dynamic Python workflows (`run_workflow` via `asyncio.create_subprocess_exec`)
- Native subagents and `/swarm` workers delegating to external models/tools

Features:
- Safe prompt passing via positional arg, `--prompt-file`, or stdin (`-`)
- Optional isolated git worktree creation (`--worktree <name|auto>`)
- Cost/time guardrails (`--max-time`, `--max-cost`) and approval controls
- Resumable sessions via `--session-id` / `--resume` (or `--no-session`)
- Plain text or structured `--json` output for programmatic orchestration
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path


def run_git(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        text=True,
        capture_output=True,
    )


def find_git_root(cwd: Path) -> Path:
    res = run_git(cwd, "rev-parse", "--show-toplevel")
    if res.returncode != 0:
        raise RuntimeError(f"Not inside a git repository ({cwd}): {res.stderr.strip()}")
    return Path(res.stdout.strip())


def create_worktree(repo_root: Path, spec: str, base_ref: str) -> tuple[Path, str]:
    suffix = uuid.uuid4().hex[:8]
    if spec == "auto":
        branch = f"omp-worker-{suffix}"
    else:
        branch = spec

    wt_parent = Path(tempfile.gettempdir()) / "omp-worktrees" / repo_root.name
    wt_parent.mkdir(parents=True, exist_ok=True)
    wt_dir = wt_parent / f"{branch.replace('/', '-')}-{suffix}"

    # Check if branch already exists
    exists = run_git(repo_root, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
    if exists.returncode == 0:
        res = run_git(repo_root, "worktree", "add", str(wt_dir), branch)
    else:
        res = run_git(repo_root, "worktree", "add", "-b", branch, str(wt_dir), base_ref)

    if res.returncode != 0:
        raise RuntimeError(f"Failed to create git worktree: {res.stderr.strip()}")

    return wt_dir, branch


def get_git_summary(cwd: Path) -> dict[str, object]:
    status = run_git(cwd, "status", "--short")
    diff_stat = run_git(cwd, "diff", "--stat")
    head = run_git(cwd, "rev-parse", "--short", "HEAD")
    return {
        "head": head.stdout.strip() if head.returncode == 0 else None,
        "status": status.stdout.splitlines() if status.returncode == 0 else [],
        "diff_stat": diff_stat.stdout.strip() if diff_stat.returncode == 0 else "",
    }


def load_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file:
        if args.prompt_file == "-":
            return sys.stdin.read()
        return Path(args.prompt_file).read_text(encoding="utf-8")
    if args.prompt:
        if args.prompt == "-":
            return sys.stdin.read()
        return args.prompt
    if not sys.stdin.isatty():
        data = sys.stdin.read()
        if data.strip():
            return data
    raise SystemExit("Error: provide a prompt via positional arg, --prompt-file, or stdin.")


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run `omp` as a headless worker for Antigravity orchestration."
    )
    p.add_argument("prompt", nargs="?", help="Prompt text, or '-' to read from stdin.")
    p.add_argument("--prompt-file", help="Path to file containing prompt (or '-' for stdin).")
    p.add_argument("--cwd", default=os.getcwd(), help="Working directory for the worker.")
    p.add_argument("--model", help="OMP model pattern (e.g. 'opus', 'openai/gpt-astra-latest').")
    p.add_argument("--preset", help="Saved OMP model preset name.")
    p.add_argument(
        "--thinking",
        choices=["off", "minimal", "low", "medium", "high", "xhigh", "max", "auto"],
        help="Thinking level.",
    )
    p.add_argument(
        "--approval-mode",
        choices=["always-ask", "always-ask-cached", "write", "yolo"],
        help="Override OMP tools.approvalMode.",
    )
    p.add_argument(
        "--auto-approve",
        action="store_true",
        help="Pass --auto-approve to OMP (non-interactive tool execution).",
    )
    p.add_argument("--tools", help="Comma-separated OMP built-in/extension tools to enable.")
    p.add_argument("--no-tools", action="store_true", help="Disable tools/MCP/LSP/extensions.")
    p.add_argument("--no-lsp", action="store_true", help="Disable LSP tools for faster startup.")
    p.add_argument("--max-time", help="Max duration (e.g. '300', '10m').")
    p.add_argument("--max-cost", help="Max USD spend (OMP exits 3 if reached).")
    p.add_argument("--session-id", help="Explicit lowercase UUID for a new/existing session.")
    p.add_argument("--resume", help="Resume an existing OMP session by ID prefix or path.")
    p.add_argument(
        "--ephemeral",
        action="store_true",
        help="Do not save session (--no-session). Ignored if --session-id or --resume is set.",
    )
    p.add_argument(
        "--wait-async",
        action="store_true",
        help="Wait for OMP background jobs before exiting.",
    )
    p.add_argument(
        "--add-dir",
        action="append",
        default=[],
        help="Additional workspace directory (repeatable).",
    )
    p.add_argument(
        "--append-system-prompt",
        help="Extra instructions or file path appended to OMP's system prompt.",
    )
    p.add_argument(
        "--worktree",
        help="Run in an isolated git worktree ('auto' or explicit branch name).",
    )
    p.add_argument(
        "--base-ref",
        default="HEAD",
        help="Base git ref when creating a new --worktree branch (default: HEAD).",
    )
    p.add_argument(
        "--keep-worktree-on-fail",
        action="store_true",
        default=True,
        help="Keep worktree for inspection (default: true; caller removes after merge).",
    )
    p.add_argument(
        "--omp-json",
        action="store_true",
        help="Pass --mode json to OMP (raw JSONL event stream on stdout).",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit a single structured JSON summary object on stdout.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved omp command and exit without running.",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()

    omp_bin = shutil.which("omp")
    if not omp_bin:
        msg = "Error: `omp` binary not found on PATH."
        if args.json:
            print(json.dumps({"ok": False, "error": msg}))
        else:
            print(msg, file=sys.stderr)
        return 127

    prompt = load_prompt(args)
    target_cwd = Path(args.cwd).resolve()
    worktree_path: Path | None = None
    worktree_branch: str | None = None

    if args.worktree:
        repo_root = find_git_root(target_cwd)
        if not args.dry_run:
            worktree_path, worktree_branch = create_worktree(
                repo_root, args.worktree, args.base_ref
            )
            target_cwd = worktree_path

    session_id = args.session_id
    if not session_id and not args.resume and not args.ephemeral:
        session_id = str(uuid.uuid4())

    cmd: list[str] = [omp_bin, "-p", "--no-pty", "--cwd", str(target_cwd)]

    if args.omp_json:
        cmd.extend(["--mode", "json"])
    else:
        cmd.extend(["--mode", "text"])

    if args.model:
        cmd.extend(["--model", args.model])
    if args.preset:
        cmd.extend(["--preset", args.preset])
    if args.thinking:
        cmd.extend(["--thinking", args.thinking])
    if args.approval_mode:
        cmd.extend(["--approval-mode", args.approval_mode])
    if args.auto_approve:
        cmd.append("--auto-approve")
    if args.tools:
        cmd.extend(["--tools", args.tools])
    if args.no_tools:
        cmd.append("--no-tools")
    if args.no_lsp:
        cmd.append("--no-lsp")
    if args.max_time:
        cmd.extend(["--max-time", args.max_time])
    if args.max_cost:
        cmd.extend(["--max-cost", args.max_cost])
    if args.resume:
        cmd.extend(["--resume", args.resume])
    elif session_id:
        cmd.extend(["--session-id", session_id])
    elif args.ephemeral:
        cmd.append("--no-session")
    if args.wait_async:
        cmd.append("--wait-async")
    for extra_dir in args.add_dir:
        cmd.extend(["--add-dir", str(Path(extra_dir).resolve())])
    if args.append_system_prompt:
        cmd.extend(["--append-system-prompt", args.append_system_prompt])

    cmd.extend(["--", prompt])

    if args.dry_run:
        payload = {
            "dry_run": True,
            "cmd": cmd,
            "cwd": str(target_cwd),
            "session_id": session_id or args.resume,
            "worktree_spec": args.worktree,
        }
        print(json.dumps(payload, indent=2))
        return 0

    t0 = time.monotonic()
    proc = subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        text=True,
        capture_output=args.json,
    )
    duration_s = round(time.monotonic() - t0, 2)

    if args.json:
        result: dict[str, object] = {
            "ok": proc.returncode == 0,
            "exit_code": proc.returncode,
            "cost_limit_reached": proc.returncode == 3,
            "duration_s": duration_s,
            "cwd": str(target_cwd),
            "session_id": session_id or args.resume,
            "worktree": str(worktree_path) if worktree_path else None,
            "branch": worktree_branch,
            "output": proc.stdout.strip() if proc.stdout else "",
            "stderr": proc.stderr.strip() if proc.stderr else "",
        }
        if worktree_path:
            result["git"] = get_git_summary(worktree_path)
        print(json.dumps(result, indent=2))
    else:
        if worktree_path:
            print(
                f"\n[omp-worker] session={session_id or args.resume} "
                f"branch={worktree_branch} worktree={worktree_path} "
                f"exit={proc.returncode} duration={duration_s}s",
                file=sys.stderr,
            )

    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
