from collections.abc import Sequence
from dataclasses import dataclass

import pytest

from review_bot.models import ProjectRule, Ref, RepoRules
from review_bot.proof.projects import Project, find_project

INSTALLED = '[project]\nname = "x"\n'
TOOLS_ONLY = "[tool.ruff]\nline-length = 100\n"


@dataclass(frozen=True)
class Files:
    """A CodeReader over a few files of the pull request."""

    files: dict[str, str]

    async def exists(self, ref: Ref, path: str) -> bool:
        return ref == "head" and path in self.files

    async def read_lines(self, ref: Ref, path: str) -> Sequence[str] | None:
        return self.files[path].split("\n") if await self.exists(ref, path) else None


HOOKS = RepoRules(projects=(ProjectRule(path=".", import_paths=("hooks", "lib/src")),))
NESTED = RepoRules(projects=(ProjectRule(path="a/b", import_paths=("src",)),))


@pytest.mark.parametrize(
    ("files", "rules", "path", "project"),
    [
        ({}, RepoRules(), "a/b.py", Project(".", (), False)),
        ({"pyproject.toml": INSTALLED}, RepoRules(), "a/b.py", Project(".", (), True)),
        (
            {"pyproject.toml": INSTALLED, "a/pyproject.toml": INSTALLED},
            RepoRules(),
            "a/b/c.py",
            Project("a", (), True),
        ),
        (
            {"pyproject.toml": INSTALLED, "a/pyproject.toml": TOOLS_ONLY},
            RepoRules(),
            "a/b.py",
            Project(".", (), True),
        ),
        ({"pyproject.toml": "[tool.uv]\n"}, RepoRules(), "b.py", Project(".", (), True)),
        ({"pyproject.toml": "not toml"}, RepoRules(), "b.py", Project(".", (), True)),
        ({"pyproject.toml": "tool = 1"}, RepoRules(), "b.py", Project(".", (), False)),
        ({}, HOOKS, "hooks/gate.py", Project(".", ("hooks", "lib/src"), False)),
        ({"pyproject.toml": INSTALLED}, HOOKS, "x.py", Project(".", ("hooks", "lib/src"), True)),
        ({"pyproject.toml": INSTALLED}, NESTED, "a/b/c.py", Project("a/b", ("a/b/src",), False)),
        ({"pyproject.toml": INSTALLED}, NESTED, "a/c.py", Project(".", (), True)),
    ],
    ids=[
        "nothing",
        "one project",
        "the nearest project",
        "a file with only tool options",
        "a uv workspace",
        "a broken file, so that uv can say so",
        "nonsense",
        "folders from the rules",
        "both in one folder",
        "a rule nearer than the project",
        "a rule for another folder",
    ],
)
async def test_which_project_a_file_belongs_to(
    files: dict[str, str], rules: RepoRules, path: str, project: Project
) -> None:
    assert await find_project(Files(files), "head", path, rules) == project
