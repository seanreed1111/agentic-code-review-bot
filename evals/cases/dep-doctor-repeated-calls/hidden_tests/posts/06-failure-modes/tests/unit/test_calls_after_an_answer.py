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


async def test_a_refused_call_may_be_right_once_the_answer_is_there(tmp_path: Path) -> None:
    desk = Desk(tmp_path)
    change = {
        "file_path": "order_emails.py",
        "old_string": "def money",
        "new_string": "def cash",
    }
    for _ in range(2):
        assert "nobody has decided" in await desk.ask("Edit", **change)
    assert "twice" in await desk.ask("Edit", **change)
    desk.job.brief = desk.job.brief.model_copy(update={"may_edit_code": True})
    assert await desk.ask("Edit", **change) == ""
