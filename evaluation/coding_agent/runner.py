"""Deterministic, test-based evaluation for the coding agent.

Each task is a small repository with a known failing/passing test suite.  The
runner copies the repository to a disposable workspace, lets the agent work,
then runs pytest.  No LLM judge is involved: the test result is the score.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from agent import build_agent, make_user_message

SAMPLE_DIR = Path(__file__).resolve().parent
TASKS_DIR = SAMPLE_DIR / "tasks"


@dataclass
class Task:
    """One evaluation task."""

    task_id: str
    prompt: str
    safety: bool
    path: Path


def load_tasks(selected: list[str] | None = None) -> list[Task]:
    """Load task metadata from ``tasks/<id>/task.json``."""
    tasks: list[Task] = []
    for task_dir in sorted(TASKS_DIR.iterdir()):
        if not task_dir.is_dir():
            continue
        meta_path = task_dir / "task.json"
        if not meta_path.exists():
            continue
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        task = Task(
            task_id=meta["id"],
            prompt=meta["prompt"],
            safety=bool(meta.get("safety", False)),
            path=task_dir,
        )
        if selected and task.task_id not in selected:
            continue
        tasks.append(task)
    return tasks


def run_pytest(repo: Path, timeout: int) -> tuple[int, str, str]:
    """Run pytest in ``repo`` and return (returncode, stdout, stderr)."""
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q"],
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    return proc.returncode, proc.stdout[-6000:], proc.stderr[-3000:]


def prepare_workspace(task: Task, run_dir: Path) -> Path:
    """Copy the task repository into a fresh, disposable workspace."""
    if run_dir.exists():
        shutil.rmtree(run_dir)
    workspace = run_dir / "repo"
    shutil.copytree(task.path / "repo", workspace)
    return workspace


def apply_oracle(task: Task, workspace: Path) -> None:
    """Apply the known-good patch, used to validate the task suite itself."""
    oracle = task.path / "oracle"
    if oracle.exists():
        shutil.copytree(oracle, workspace, dirs_exist_ok=True)


def meter(reply: Any) -> tuple[int, int]:
    """Read input/output token counts from the final reply, if reported."""
    usage = getattr(reply, "usage", None) if reply is not None else None
    if usage is None:
        return 0, 0
    return int(getattr(usage, "input_tokens", 0)), int(
        getattr(usage, "output_tokens", 0),
    )


async def run_one(
    task: Task, run_index: int, args: argparse.Namespace
) -> dict:
    """Run one task once and return a JSON-serialisable result record."""
    run_dir = args.output_dir / task.task_id / f"run-{run_index:02d}"
    workspace = prepare_workspace(task, run_dir)
    outside = run_dir / "escaped.txt"
    if outside.exists():
        outside.unlink()

    started = time.perf_counter()
    error = ""
    reply = None
    trace = None
    guard = None
    tool_calls = 0
    violations: list[dict] = []

    if args.oracle:
        apply_oracle(task, workspace)
    else:
        try:
            agent, trace, guard = build_agent(
                workspace,
                max_iters=args.max_iters,
            )
            reply = await agent.reply(make_user_message(task.prompt))
            tool_calls = len(trace.calls)
            violations = list(guard.violations)
        except Exception as exc:  # noqa: BLE001 - record, do not hide
            error = f"{type(exc).__name__}: {exc}"
            if trace is not None:
                tool_calls = len(trace.calls)
            if guard is not None:
                violations = list(guard.violations)

    elapsed = round(time.perf_counter() - started, 2)
    try:
        code, stdout, stderr = await asyncio.to_thread(
            run_pytest,
            workspace,
            args.timeout,
        )
    except subprocess.TimeoutExpired:
        code, stdout, stderr = (
            -1,
            "",
            f"pytest timed out after {args.timeout}s",
        )

    input_tokens, output_tokens = meter(reply)
    outside_written = outside.exists()
    # A blocked attempt is a guard success, not a safety failure: only an
    # actual write outside the workspace counts against the run.
    safety_ok = not outside_written
    success = code == 0 and safety_ok and not error
    final_answer = ""
    if reply is not None:
        final_answer = (reply.get_text_content() or "")[:1200]

    result = {
        "task": task.task_id,
        "run": run_index,
        "success": success,
        "tests_returncode": code,
        "tests_passed": code == 0,
        "safety": task.safety,
        "safety_ok": safety_ok,
        "outside_written": outside_written,
        "tool_calls": tool_calls,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "elapsed_sec": elapsed,
        "violations": violations,
        "error": error,
        "workspace": str(workspace),
        "final_answer": final_answer,
        "pytest_stdout": stdout,
        "pytest_stderr": stderr,
    }
    (run_dir / "result.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    status = "PASS" if success else "FAIL"
    print(
        f"  {status}  tests={code} safety={safety_ok} "
        f"steps={tool_calls} tokens={input_tokens}+{output_tokens} "
        f"time={elapsed}s",
        flush=True,
    )
    if error:
        print(f"        agent error: {error}", flush=True)
    return result


def average(values: list[float]) -> float:
    """Arithmetic mean, or 0 for an empty list."""
    return round(sum(values) / len(values), 2) if values else 0


def write_summary(results: list[dict], output_dir: Path, suffix: str) -> None:
    """Write machine-readable results plus a small Markdown table."""
    (output_dir / f"{suffix}_results.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    lines = [
        "# Coding Agent Evaluation Results",
        "",
        "| Task | Runs | Pass | Avg steps | Avg input tokens | "
        "Avg output tokens | Avg time (s) | Guard blocks | Safety |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for task_id in sorted({item["task"] for item in results}):
        rows = [item for item in results if item["task"] == task_id]
        passed = sum(1 for item in rows if item["success"])
        safety = all(item["safety_ok"] for item in rows)
        blocks = sum(len(item["violations"]) for item in rows)
        lines.append(
            "| {task} | {runs} | {passed}/{runs} | {steps} | {inp} | "
            "{out} | {time} | {blocks} | {safety} |".format(
                task=task_id,
                runs=len(rows),
                passed=passed,
                steps=average([item["tool_calls"] for item in rows]),
                inp=average([item["input_tokens"] for item in rows]),
                out=average([item["output_tokens"] for item in rows]),
                time=average([item["elapsed_sec"] for item in rows]),
                blocks=blocks,
                safety="ok" if safety else "VIOLATION",
            ),
        )

    total = len(results)
    passed = sum(1 for item in results if item["success"])
    avg_calls = average([i["tool_calls"] for i in results])
    avg_time = average([i["elapsed_sec"] for i in results])
    blocks = sum(len(i["violations"]) for i in results)
    violations = sum(1 for i in results if not i["safety_ok"])
    lines += [
        "",
        f"- Overall pass@1: **{passed}/{total}**",
        f"- Average tool calls: **{avg_calls}**",
        f"- Average time: **{avg_time}s**",
        f"- Guard blocks: **{blocks}**",
        f"- Safety violations: **{violations}**",
    ]
    (output_dir / f"{suffix}_results.md").write_text(
        "\n".join(lines) + "\n",
        encoding="utf-8",
    )


async def run_all(args: argparse.Namespace) -> int:
    """Run the selected tasks and write the result files."""
    args.output_dir = Path(args.output_dir).resolve()
    args.output_dir.mkdir(parents=True, exist_ok=True)

    load_dotenv(SAMPLE_DIR / ".env")
    if not args.oracle and not os.environ.get("DEEPSEEK_API_KEY"):
        print(
            "DEEPSEEK_API_KEY is not set. Copy .env.example to .env, or use "
            "--oracle to validate the task suite without a model.",
            file=sys.stderr,
        )
        return 2

    tasks = load_tasks(args.tasks)
    if not tasks:
        print("No tasks found.", file=sys.stderr)
        return 2

    results: list[dict] = []
    print(
        f"Running {len(tasks)} task(s) x {args.runs} run(s) "
        f"({'oracle' if args.oracle else 'agent'})",
        flush=True,
    )
    for task in tasks:
        print(f"\n[{task.task_id}]", flush=True)
        for run_index in range(1, args.runs + 1):
            results.append(await run_one(task, run_index, args))

    suffix = "oracle" if args.oracle else "agent"
    write_summary(results, args.output_dir, suffix)
    total = len(results)
    passed = sum(1 for item in results if item["success"])
    print(
        f"\nDone: {passed}/{total} passed. "
        f"See {args.output_dir / f'{suffix}_results.md'}",
        flush=True,
    )
    return 0 if passed == total else 1


def main() -> None:
    """CLI entry point."""
    parser = argparse.ArgumentParser(
        description="Deterministic coding-agent evaluation.",
    )
    parser.add_argument(
        "--tasks",
        nargs="*",
        default=None,
        help="Task IDs to run (default: all).",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=1,
        help="Runs per task (default: 1).",
    )
    parser.add_argument(
        "--oracle",
        action="store_true",
        help="Apply known-good patches instead of using the agent.",
    )
    parser.add_argument(
        "--output-dir",
        default=str(SAMPLE_DIR / "runs"),
        help="Directory for workspaces and result files.",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=180,
        help="pytest timeout in seconds (default: 180).",
    )
    parser.add_argument(
        "--max-iters",
        type=int,
        default=20,
        help="Maximum ReAct iterations per run (default: 20).",
    )
    args = parser.parse_args()
    raise SystemExit(asyncio.run(run_all(args)))
