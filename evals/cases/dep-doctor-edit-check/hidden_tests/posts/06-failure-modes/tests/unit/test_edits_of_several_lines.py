"""From claude-agent-sdk-walkthrough at 6fe350a, posts/06-failure-modes/tests/unit/test_guards.py, trimmed."""

from pathlib import Path
from typing import Any, cast

import pytest
from claude_agent_sdk import HookContext, HookInput

from dep_doctor.contracts import Brief, Goal
from dep_doctor.guards import ALL_GUARDS, Guards
from dep_doctor.job import Job
from dep_doctor.workspace import Workspace
from tests.harness import EXAMPLE

pytestmark = pytest.mark.anyio


class Desk:
    def __init__(self, folder: Path) -> None:
        brief = Brief(goals=(Goal(package="requests", version="2.34.2"),))
        self.job = Job(brief, Workspace(EXAMPLE, folder), needs_review=True, say=lambda _: None)
        self.guards = Guards(self.job, ALL_GUARDS, max_tries=3)

    async def ask(self, tool: str, **tool_input: Any) -> str:
        """The reason for a refusal, or an empty string when the call may go ahead."""
        data = {"hook_event_name": "PreToolUse", "tool_name": tool, "tool_input": tool_input}
        context = cast(HookContext, {"signal": None})
        answer = await self.guards.before_tool(cast(HookInput, data), None, context)
        output = cast(dict[str, Any], answer).get("hookSpecificOutput", {})
        return str(output.get("permissionDecisionReason", ""))


async def test_windows_line_endings_are_no_obstacle(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    path = desk.job.workspace.root / "pyproject.toml"
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    desk.job.workspace.start = desk.job.workspace.files()
    old = '"requests==2.31.0",\n    "urllib3'
    new = old.replace("2.31.0", "2.34.2")
    refusal = await desk.ask("Edit", file_path="pyproject.toml", old_string=old, new_string=new)
    assert refusal == ""
