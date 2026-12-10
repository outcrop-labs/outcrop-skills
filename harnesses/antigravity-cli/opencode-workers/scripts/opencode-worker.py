#!/usr/bin/env python3
"""Zero-dependency wrapper for running `opencode run` as a headless worker.

Designed to integrate cleanly with Antigravity CLI's orchestration primitives:
- Background shell tasks (`run_command` with WaitMsBeforeAsync=500)
- Dynamic Python workflows (`run_workflow` via `asyncio.create_subprocess_exec`)
- Native subagents and `/swarm` workers delegating to OpenCode agents/models

Features:
- Safe prompt passing via positional arg, `--prompt-file`, or stdin (`-`)
- Optional isolated git worktree creation (`--worktree <branch|auto>`)
- Parses OpenCode's `--format json` event stream to extract clean assistant text,
  `session_id`, token usage, cost, and structured errors
- Process timeout guardrail (`--timeout <seconds>`)
- Archives scripted runs by default (`--archived`; disable with `--no-archived`)
- Resumable/forkable sessions via `--session`, `--fork`, `--continue`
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
    branch = f"opencode-worker-{suffix}" if spec == "auto" else spec

    wt_parent = Path(tempfile.gettempdir()) / "opencode-worktrees" / repo_root.name
    wt_parent.mkdir(parents=True, exist_ok=True)
    wt_dir = wt_parent / f"{branch.replace('/', '-')}-{suffix}"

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


def parse_opencode_events(raw_stdout: str) -> dict[str, object]:
    session_id: str | None = None
    text_parts: list[str] = []
    errors: list[dict[str, object]] = []
    total_cost = 0.0
    tokens = {"input": 0, "output": 0, "reasoning": 0, "cache_read": 0, "cache_write": 0}
    parsed_any = False

    for line in raw_stdout.splitlines():
        line = line.strip()
        if not line or not line.startswith("{"):
            continue
        try:
            evt = json.loads(line)
        except json.JSONDecodeError:
            continue

        parsed_any = True
        if not session_id and isinstance(evt.get("sessionID"), str):
            session_id = evt["sessionID"]

        etype = evt.get("type")
        if etype == "text":
            part = evt.get("part") or {}
            txt = part.get("text")
            if isinstance(txt, str):
                text_parts.append(txt)
        elif etype == "step_finish":
            part = evt.get("part") or {}
            cost = part.get("cost")
            if isinstance(cost, (int, float)):
                total_cost += float(cost)
            tok = part.get("tokens") or {}
            for key in ("input", "output", "reasoning"):
                if isinstance(tok.get(key), int):
                    tokens[key] += tok[key]
            cache = tok.get("cache") or {}
            if isinstance(cache.get("read"), int):
                tokens["cache_read"] += cache["read"]
            if isinstance(cache.get("write"), int):
                tokens["cache_write"] += cache["write"]
        elif etype == "error":
            err = evt.get("error")
            if isinstance(err, dict):
                errors.append(err)
            elif err is not None:
                errors.append({"message": str(err)})

    return {
        "parsed": parsed_any,
        "session_id": session_id,
        "output": "".join(text_parts).strip() if parsed_any else raw_stdout.strip(),
        "cost": round(total_cost, 6),
        "tokens": tokens,
        "error": errors[-1] if errors else None,
        "errors": errors,
    }


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Run `opencode run` as a headless worker for Antigravity orchestration."
    )
    p.add_argument("prompt", nargs="?", help="Prompt text, or '-' to read from stdin.")
    p.add_argument("--prompt-file", help="Path to file containing prompt (or '-' for stdin).")
    p.add_argument("--cwd", default=os.getcwd(), help="Working directory for the worker.")
    p.add_argument(
        "--model",
        "-m",
        help="Model in OpenCode format: provider/model[#variant] (check `opencode models`).",
    )
    p.add_argument("--agent", help="OpenCode agent name to use (e.g. build, plan, custom).")
    p.add_argument(
        "--auto",
        action="store_true",
        help="Auto-approve permissions that are not explicitly denied.",
    )
    p.add_argument(
        "--session",
        "-s",
        help="Existing OpenCode session ID to continue (or create if absent).",
    )
    p.add_argument("--fork", action="store_true", help="Fork the session before continuing.")
    p.add_argument(
        "--continue",
        dest="continue_last",
        action="store_true",
        help="Continue the last session in cwd.",
    )
    p.add_argument("--title", help="Session title.")
    p.add_argument(
        "--file",
        "-f",
        action="append",
        default=[],
        help="File to attach to the message (repeatable).",
    )
    p.add_argument(
        "--no-archived",
        action="store_true",
        help="Show this session in OpenCode's normal session list (default: --archived).",
    )
    p.add_argument(
        "--standalone",
        action="store_true",
        help="Run with a private server instead of the background service.",
    )
    p.add_argument("--server", help="Connect to an explicit OpenCode server URL.")
    p.add_argument(
        "--timeout",
        type=float,
        help="Max runtime in seconds before terminating the worker.",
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
        "--raw-json",
        action="store_true",
        help="Stream raw OpenCode JSONL events directly to stdout.",
    )
    p.add_argument(
        "--json",
        action="store_true",
        help="Emit a single structured JSON summary object on stdout.",
    )
    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the resolved opencode command and exit without running.",
    )
    return p.parse_args()


def main() -> int:
    args = parse_args()

    opencode_bin = shutil.which("opencode")
    if not opencode_bin:
        msg = "Error: `opencode` binary not found on PATH."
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

    cmd: list[str] = [opencode_bin, "run", "--format", "json"]

    if not args.no_archived and not args.session and not args.continue_last:
        cmd.append("--archived")
    if args.model:
        cmd.extend(["--model", args.model])
    if args.agent:
        cmd.extend(["--agent", args.agent])
    if args.auto:
        cmd.append("--auto")
    if args.session:
        cmd.extend(["--session", args.session])
    if args.fork:
        cmd.append("--fork")
    if args.continue_last:
        cmd.append("--continue")
    if args.title:
        cmd.extend(["--title", args.title])
    for attach in args.file:
        cmd.extend(["--file", str(Path(attach).resolve())])
    if args.standalone:
        cmd.append("--standalone")
    if args.server:
        cmd.extend(["--server", args.server])

    cmd.extend(["--", prompt])

    if args.dry_run:
        payload = {
            "dry_run": True,
            "cmd": cmd,
            "cwd": str(target_cwd),
            "worktree_spec": args.worktree,
        }
        print(json.dumps(payload, indent=2))
        return 0

    t0 = time.monotonic()
    if args.raw_json:
        try:
            proc = subprocess.run(
                cmd,
                cwd=str(target_cwd),
                stdin=subprocess.DEVNULL,
                timeout=args.timeout,
            )
            return proc.returncode
        except subprocess.TimeoutExpired:
            print(f"[opencode-worker] timed out after {args.timeout}s", file=sys.stderr)
            return 124

    timed_out = False
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(target_cwd),
            stdin=subprocess.DEVNULL,
            text=True,
            capture_output=True,
            timeout=args.timeout,
        )
        raw_stdout = proc.stdout or ""
        raw_stderr = proc.stderr or ""
        exit_code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        raw_stdout = exc.stdout.decode(errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        raw_stderr = exc.stderr.decode(errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
        exit_code = 124

    duration_s = round(time.monotonic() - t0, 2)
    parsed = parse_opencode_events(raw_stdout)

    if args.json:
        result: dict[str, object] = {
            "ok": exit_code == 0 and not parsed["error"],
            "exit_code": exit_code,
            "timed_out": timed_out,
            "duration_s": duration_s,
            "cwd": str(target_cwd),
            "session_id": parsed["session_id"] or args.session,
            "worktree": str(worktree_path) if worktree_path else None,
            "branch": worktree_branch,
            "cost": parsed["cost"],
            "tokens": parsed["tokens"],
            "output": parsed["output"],
            "error": parsed["error"],
            "stderr": raw_stderr.strip(),
        }
        if worktree_path:
            result["git"] = get_git_summary(worktree_path)
        print(json.dumps(result, indent=2))
    else:
        if parsed["output"]:
            print(parsed["output"])
        if parsed["error"]:
            print(f"[opencode-worker] error: {parsed['error']}", file=sys.stderr)
        if timed_out:
            print(f"[opencode-worker] timed out after {args.timeout}s", file=sys.stderr)
        if worktree_path or parsed["session_id"]:
            print(
                f"[opencode-worker] session={parsed['session_id'] or args.session} "
                f"branch={worktree_branch} worktree={worktree_path} "
                f"exit={exit_code} duration={duration_s}s",
                file=sys.stderr,
            )

    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
