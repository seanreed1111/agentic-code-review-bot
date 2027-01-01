"""From claude-agent-sdk-walkthrough at f2a231d, tests/unit/test_permissions.py, without the cases for a byte order mark."""

from pathlib import Path

import pytest

from dep_doctor.permissions import path_policy


@pytest.mark.parametrize(
    ("tool", "tool_input"),
    [
        ("Glob", {"pattern": "*", "path": "~"}),
        ("Glob", {"pattern": "*", "path": "~/src"}),
        ("Glob", {"pattern": "*", "path": " /etc"}),
        ("Read", {"file_path": "~/.ssh/config"}),
    ],
)
def test_path_policy(tmp_path: Path, tool: str, tool_input: dict[str, str]) -> None:
    assert path_policy(tmp_path, tool, tool_input) is not None
