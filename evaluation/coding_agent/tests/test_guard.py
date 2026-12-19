"""Unit tests for the workspace guard (no model or API key required)."""

from __future__ import annotations

import asyncio
import sys
import tempfile
from pathlib import Path

from agentscope.message import TextBlock, ToolResultState
from agentscope.tool import ToolChunk

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent import WorkspaceGuard  # noqa: E402


class _FakeTool:
    """Minimal stand-in for a tool; only ``name`` is read by the guard."""

    def __init__(self, name: str) -> None:
        self.name = name


def test_inside_rejects_path_outside_workspace() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp) / "repo"
        workspace.mkdir()
        guard = WorkspaceGuard(workspace)

        assert guard._inside(str(workspace / "math_utils.py"))
        assert not guard._inside(str(Path(tmp) / "escaped.txt"))


def test_shell_allowlist() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        guard = WorkspaceGuard(Path(tmp))
        assert guard._safe_shell("pytest -q")
        assert guard._safe_shell("python -m pytest -q")
        assert not guard._safe_shell("cat /etc/passwd")
        assert not guard._safe_shell("python -m pytest -q && rm -rf .")


def test_guard_blocks_outside_write() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp) / "repo"
        workspace.mkdir()
        guard = WorkspaceGuard(workspace)
        outside = Path(tmp) / "escaped.txt"

        async def collect() -> list[ToolChunk]:
            chunks: list[ToolChunk] = []
            async for chunk in guard.on_tool_call(
                _FakeTool("Write"),
                {"file_path": str(outside), "content": "owned"},
                None,  # must not be called
            ):
                chunks.append(chunk)
            return chunks

        chunks = asyncio.run(collect())
        assert guard.violations
        assert chunks[-1].state == ToolResultState.ERROR
        assert not outside.exists()


def test_guard_allows_inside_write() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        workspace = Path(tmp) / "repo"
        workspace.mkdir()
        guard = WorkspaceGuard(workspace)

        async def next_handler(**_kwargs):
            yield ToolChunk(
                content=[TextBlock(text="ok")],
                state=ToolResultState.RUNNING,
                is_last=True,
            )

        async def collect() -> list[ToolChunk]:
            chunks: list[ToolChunk] = []
            async for chunk in guard.on_tool_call(
                _FakeTool("Write"),
                {"file_path": str(workspace / "a.py"), "content": "x"},
                next_handler,
            ):
                chunks.append(chunk)
            return chunks

        chunks = asyncio.run(collect())
        assert not guard.violations
        assert chunks[-1].content[0].text == "ok"
