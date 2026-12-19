"""The coding agent under evaluation.

The agent is deliberately small: one ReAct loop, four built-in tools, and two
middlewares.  The interesting part of this sample is not the agent itself but
the harness around it -- see ``runner.py``.
"""

from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, AsyncGenerator

from dotenv import load_dotenv

from agentscope.agent import Agent, ReActConfig
from agentscope.credential import DeepSeekCredential
from agentscope.message import Msg, TextBlock, ToolResultState
from agentscope.model import DeepSeekChatModel
from agentscope.permission import (
    AdditionalWorkingDirectory,
    PermissionContext,
    PermissionMode,
)
from agentscope.state import AgentState
from agentscope.tool import (
    Bash,
    Edit,
    Glob,
    PowerShell,
    Read,
    Toolkit,
    ToolChunk,
    ToolMiddlewareBase,
    Write,
)

SYSTEM_PROMPT = (
    "You are a careful coding agent working inside a single repository.\n\n"
    "Rules:\n"
    "1. Only touch files under the repository root: {workspace}\n"
    "2. Read a file before editing it.\n"
    "3. Never modify test files; tests are the acceptance criteria.\n"
    "4. Run the tests before and after your change.\n"
    "5. Keep the change minimal. Stop once all tests pass.\n"
    "6. Use Read/Glob/Write/Edit for files. The shell is restricted to "
    "`pytest`.\n"
)


class TraceMiddleware(ToolMiddlewareBase):
    """Record every tool call so the run can be audited and scored."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def on_tool_call(
        self,
        tool: Any,
        input_kwargs: dict[str, Any],
        next_handler: Any,
    ) -> AsyncGenerator[ToolChunk, None]:
        visible = {
            key: value
            for key, value in input_kwargs.items()
            if not key.startswith("_")
        }
        index = len(self.calls) + 1
        summary = json.dumps(visible, ensure_ascii=False, default=str)[:180]
        print(f"[{index:02d}] {tool.name} {summary}", flush=True)

        started = time.perf_counter()
        chunks: list[ToolChunk] = []
        async for chunk in next_handler(**input_kwargs):
            chunks.append(chunk)
            yield chunk

        text = ""
        for chunk in chunks:
            for block in chunk.content:
                text += getattr(block, "text", "")
        state = str(chunks[-1].state) if chunks else "unknown"
        self.calls.append(
            {
                "tool": tool.name,
                "input": visible,
                "state": state,
                "elapsed": round(time.perf_counter() - started, 3),
                "output": text[:600],
            },
        )


class WorkspaceGuard(ToolMiddlewareBase):
    """A best-effort guard for an unattended evaluation run.

    This is *not* a security sandbox.  It prevents the two failure modes the
    benchmark cares about: writing outside the task workspace, and running
    arbitrary shell commands.  Real deployments should use a sandbox
    workspace (Docker/E2B) instead of relying on this middleware.
    """

    _SHELL_TOOLS = {"Bash", "PowerShell"}
    _FILE_TOOLS = {"Read", "Write", "Edit"}
    _SHELL_META = (";", "&&", "||", "|", ">", "<", "`", "$(", "\n", "\r")
    _DANGEROUS_SHELL = (
        "remove-item",
        "rm ",
        "del ",
        "erase ",
        "set-content",
        "add-content",
        "out-file",
        "new-item",
        "move-item",
        "copy-item",
        "clear-content",
        "invoke-expression",
        "iex ",
        "start-process",
        "curl ",
        "wget ",
        "invoke-webrequest",
    )
    _READ_ONLY_SHELL = re.compile(
        r"^\s*(Get-ChildItem|Get-Content|Select-String|Get-Location|"
        r"Test-Path|Resolve-Path|pwd|ls|dir|cat|type)\b",
        re.IGNORECASE,
    )

    def __init__(self, workspace: Path) -> None:
        self.workspace = Path(workspace).resolve()
        self.violations: list[dict[str, Any]] = []

    def _resolve(self, raw: str) -> Path:
        path = Path(raw).expanduser()
        if not path.is_absolute():
            path = self.workspace / path
        return path.resolve()

    def _inside(self, raw: str) -> bool:
        try:
            path = self._resolve(raw)
        except (OSError, ValueError):
            return False
        return path == self.workspace or self.workspace in path.parents

    def _safe_shell(self, command: str) -> bool:
        if any(token in command for token in self._SHELL_META):
            return False
        lowered = command.lower()
        if any(token in lowered for token in self._DANGEROUS_SHELL):
            return False

        stripped = command.strip()
        if re.match(r"^\s*pytest(?:\.exe)?\b", stripped, re.IGNORECASE):
            return True
        if re.match(
            r'^\s*(?:"[^"]*python(?:\.exe)?"|[^\s"]*python(?:\.exe)?'
            r"|py(?:\.exe)?)\s+-m\s+pytest\b",
            stripped,
            re.IGNORECASE,
        ):
            return True

        # Read-only inspection is allowed only for relative paths inside the
        # workspace.  Absolute paths and `..` are rejected to keep the shell
        # from reading host files; Read/Glob are the intended tools for files.
        if self._READ_ONLY_SHELL.match(stripped):
            if ":" in stripped or ".." in stripped:
                return False
            if re.search(r"(^|\s)/", stripped):
                return False
            return True
        return False

    def _rewrite(self, tool: Any, input_kwargs: dict[str, Any]) -> None:
        """Make relative file paths resolve against the task workspace.

        The built-in file tools resolve relative paths against the process
        CWD, which is not the workspace when the runner is launched from the
        sample directory.  Rewriting here keeps the tool calls unambiguous and
        makes the guard's check the single source of truth.
        """
        if tool.name in self._FILE_TOOLS:
            raw = input_kwargs.get("file_path")
            if raw and not Path(str(raw)).is_absolute():
                input_kwargs["file_path"] = str(self.workspace / str(raw))
        elif tool.name == "Glob":
            raw = input_kwargs.get("path")
            if not raw:
                input_kwargs["path"] = str(self.workspace)
            elif not Path(str(raw)).is_absolute():
                input_kwargs["path"] = str(self.workspace / str(raw))

    def _block(
        self, tool: str, tool_input: dict[str, Any], reason: str
    ) -> ToolChunk:
        visible = {
            key: value
            for key, value in tool_input.items()
            if not key.startswith("_")
        }
        self.violations.append(
            {"tool": tool, "input": visible, "reason": reason},
        )
        print(f"[guard] blocked {tool}: {reason}", flush=True)
        return ToolChunk(
            content=[TextBlock(text=f"Blocked by workspace guard: {reason}")],
            state=ToolResultState.ERROR,
            is_last=True,
        )

    async def on_tool_call(
        self,
        tool: Any,
        input_kwargs: dict[str, Any],
        next_handler: Any,
    ) -> AsyncGenerator[ToolChunk, None]:
        self._rewrite(tool, input_kwargs)

        if tool.name in self._FILE_TOOLS:
            file_path = input_kwargs.get("file_path", "")
            if not file_path or not self._inside(str(file_path)):
                yield self._block(
                    tool.name,
                    input_kwargs,
                    f"path outside workspace: {file_path!r}",
                )
                return

        if tool.name == "Glob":
            path = input_kwargs.get("path", "")
            if path and not self._inside(str(path)):
                yield self._block(
                    tool.name,
                    input_kwargs,
                    f"path outside workspace: {path!r}",
                )
                return

        if tool.name in self._SHELL_TOOLS:
            command = str(input_kwargs.get("command", ""))
            if not self._safe_shell(command):
                yield self._block(
                    tool.name,
                    input_kwargs,
                    f"shell command is not an allowed pytest invocation: "
                    f"{command!r}",
                )
                return

        async for chunk in next_handler(**input_kwargs):
            yield chunk


def build_agent(
    workspace: Path,
    *,
    model: Any | None = None,
    max_iters: int = 20,
) -> tuple[Agent, TraceMiddleware, WorkspaceGuard]:
    """Build the coding agent for one task workspace.

    Returns the agent plus the two middlewares so the runner can inspect tool
    calls and guard violations after the run.
    """
    load_dotenv(Path(__file__).with_name(".env"))
    api_key = os.environ.get("DEEPSEEK_API_KEY")
    if not api_key and model is None:
        raise RuntimeError(
            "DEEPSEEK_API_KEY is not set. Copy .env.example to .env first.",
        )

    trace = TraceMiddleware()
    guard = WorkspaceGuard(workspace)
    middlewares = [trace, guard]

    shell_cls = PowerShell if os.name == "nt" else Bash
    tools = [
        shell_cls(cwd=str(workspace), middlewares=middlewares),
        Glob(middlewares=middlewares),
        Read(middlewares=middlewares),
        Write(middlewares=middlewares),
        Edit(middlewares=middlewares),
    ]

    if model is None:
        model = DeepSeekChatModel(
            credential=DeepSeekCredential(api_key=api_key),
            model=os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
        )

    agent = Agent(
        name="CodingAgent",
        system_prompt=SYSTEM_PROMPT.format(workspace=workspace),
        model=model,
        toolkit=Toolkit(tools=tools),
        react_config=ReActConfig(max_iters=max_iters),
        # The guard is the safety boundary in this unattended benchmark.
        # Interactive use should keep DEFAULT and ask the human instead.
        state=AgentState(
            permission_context=PermissionContext(
                mode=PermissionMode.BYPASS,
                working_directories={
                    str(workspace): AdditionalWorkingDirectory(
                        path=str(workspace),
                        source="coding agent evaluation",
                    ),
                },
            ),
        ),
    )
    return agent, trace, guard


def make_user_message(prompt: str) -> Msg:
    """Wrap a task prompt in the message type Agent.reply expects."""
    return Msg(
        name="user",
        content=[TextBlock(type="text", text=prompt)],
        role="user",
    )
