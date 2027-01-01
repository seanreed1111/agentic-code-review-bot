"""The plan's own proof that the idea works: a real bug, fixed in a public repo in December 2026.

In claude-plugins-for-python-devs, a guard stopped every shell command that only mentioned one of
its files, a harmless grep too. Here the fix is turned round: the fixed code is the merge base,
and the code before the fix is the pull request.
"""

from pathlib import Path

import pytest

from review_bot.demo import IDENTITY
from review_bot.models import Outcome, Proof
from review_bot.repo.git_repo import GitRepo
from tests.docker.proving import sandbox, target
from tests.repos import about, generated, line_of

pytestmark = pytest.mark.docker

URL = "https://github.com/seanreed1111/claude-plugins-for-python-devs"
FIX = "a6779c5b3c5b30caf719fec21fc0f526d3e13fd7"

# Written by hand on December 28, 2026, for the feasibility check. Unchanged.
TEST = """
from hooks import gate


def test_a_grep_for_the_allow_file_is_not_stopped(tmp_path):
    payload = {
        "tool_name": "Bash",
        "tool_input": {"command": "grep -rn session-allowed-tools.json hooks"},
        "session_id": "s1",
    }
    assert gate.pre_run_findings(payload, tmp_path) == []
"""


async def turned_round(folder: Path) -> GitRepo:
    """The fix as ``main``, and the commit before it as ``pr``."""
    repo = GitRepo(folder)
    await repo.run("init", "--quiet", "--template=", "--initial-branch=unused")
    await repo.run("fetch", "--quiet", "--depth=2", URL, FIX)
    parent: tuple[str, ...] = ()
    for branch, tree in (("main", f"{FIX}^{{tree}}"), ("pr", f"{FIX}~1^{{tree}}")):
        made = await repo.run(*IDENTITY, "commit-tree", tree, "-m", branch, *parent)
        commit = made.decode().strip()
        await repo.run("branch", branch, commit)
        parent = ("-p", commit)
    return repo


async def test_a_known_bug_is_shown_to_be_a_regression(tmp_path: Path) -> None:
    (tmp_path / "repo").mkdir()
    repo = await turned_round(tmp_path / "repo")
    aim = await target(repo, tmp_path / "sandbox")
    lines = await aim.code.read_lines("head", "hooks/gate.py")
    assert lines is not None
    quote = "if ALLOW_FILE_NAMED.search(command):"
    finding = about("hooks/gate.py", line_of("\n".join(lines), quote), quote=quote)
    test = generated(TEST, name="test_a_grep_for_the_allow_file_is_not_stopped", source=None)
    async with sandbox(aim) as ready:
        shown = await ready.prove(finding, test)
    assert shown.proof is Proof.REGRESSION, shown
    assert [run.outcome for run in shown.on_pr] == [Outcome.FAILED] * 3
    assert all(run.reached_cited_line for run in shown.on_pr)
    assert shown.at_merge_base is not None
    assert shown.at_merge_base.outcome is Outcome.PASSED
    assert not shown.needs_repair
    assert not aim.workspace.exists()
