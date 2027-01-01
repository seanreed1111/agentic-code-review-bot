"""From claude-agent-sdk-walkthrough at 6fe350a, posts/06-failure-modes/tests/unit/test_brief.py."""

from dep_doctor.brief import change_problem
from dep_doctor.contracts import Brief, Goal


def test_a_marker_after_the_version_stays_as_it_is() -> None:
    brief = Brief(goals=(Goal(package="Jinja2", version="3.1.6"),), may_edit_code=None)

    def pinned(version: str) -> str:
        return f"[project]\ndependencies = [\"jinja2=={version}; python_version < '3.12'\"]"

    assert change_problem(brief, "pyproject.toml", pinned("3.1"), pinned("3.1.6")) is None
    broken = pinned("3.1.6").replace("3.12", "3.1.62")
    assert change_problem(brief, "pyproject.toml", pinned("3.1"), broken)
