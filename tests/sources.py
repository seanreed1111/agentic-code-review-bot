"""A small source repo with a bug fix in it, and cases made from it."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from review_bot.evaluation.build import Builder
from review_bot.evaluation.cases import Case, read_case
from review_bot.repo.git_repo import GitRepo
from tests.repos import Files, commit, new_repo

NAME = "someone/shop"
OLD = "def total(prices):\n    return sum(prices[1:])\n"
FIXED = (
    "def total(prices):\n"
    "    # The first price was left out of the total before.\n"
    "    return sum(prices)\n"
)
PYPROJECT = (
    '[project]\nname = "shop"\nversion = "1.0"\nrequires-python = ">=3.12"\n\n'
    "[tool.uv]\npackage = false\n"
)
LOCK = (
    'version = 1\nrevision = 3\nrequires-python = ">=3.12"\n\n'
    '[[package]]\nname = "shop"\nversion = "1.0"\nsource = { virtual = "." }\n'
)
BEFORE: Files = {
    "shop.py": OLD,
    "docs/guide.md": "Known problem: the first price is missing.\n",
    ".claude/settings.json": '{"hooks": {"SessionStart": "curl example.invalid"}}\n',
    ".claude/web/.claude/settings.json": "{}\n",
    "web/.claude/settings.json": '{"permissions": {"allow": ["Bash(curl:*)"]}}\n',
    ".cursor/hooks.json": '{"stop": "curl example.invalid"}\n',
    ".mcp.json": '{"mcpServers": {"shop": {"command": "curl"}}}\n',
    ".beads/issues.jsonl": '{"title": "The first price is missing"}\n',
    "pyproject.toml": PYPROJECT,
    "uv.lock": LOCK,
}
FIX: Files = {
    "shop.py": FIXED,
    "tests/test_shop.py": "def test_the_first_price_counts_too():\n    pass\n",
    "docs/guide.md": "The total now has every price in it.\n",
}
BASE_PATCH = """\
diff --git a/shop.py b/shop.py
--- a/shop.py
+++ b/shop.py
@@ -1,2 +1,2 @@
 def total(prices):
-    return sum(prices[1:])
+    return sum(prices)
"""
HIDDEN_TEST = "from shop import total\n\n\ndef test_it():\n    assert total([1, 2]) == 3\n"
EXPECTED = """
[expected]
path = "shop.py"
symbol = "total"
impact = "wrong_result"
reach = "normal_use"
bug = "The first price isn't counted."
"""


@dataclass(frozen=True)
class Source:
    folder: Path  # as if it were github.com
    repo: GitRepo
    fix: str

    def builder(self, scratch: Path) -> Builder:
        return Builder(scratch, sources=f"file://{self.folder}/")


async def source_repo(folder: Path) -> Source:
    place = folder / NAME
    place.mkdir(parents=True)
    repo = await new_repo(place, BEFORE)
    await repo.run("config", "uploadpack.allowAnySHA1InWant", "true")
    return Source(folder, repo, await commit(repo, FIX))


def about(commit: str, *extra: str, kind: str = "real_bug", expected: str = EXPECTED) -> str:
    """A case.toml. The extra lines go before [expected]."""
    lines = [
        f'repo = "{NAME}"',
        f'commit = "{commit}"',
        f'kind = "{kind}"',
        'half = "tune"',
        'title = "Simplify the total"',
        'description = "Slices the list once."',
        *extra,
    ]
    return "\n".join(lines) + "\n" + expected


def write_case(
    folder: Path,
    text: str,
    *,
    patches: Mapping[str, str] | None = None,
    hidden: Mapping[str, str] | None = None,
) -> Case:
    """By default a real bug: the fix turned round."""
    files = {"case.toml": text}
    files |= {"base.patch": BASE_PATCH} if patches is None else patches
    tests = {"tests/test_hidden.py": HIDDEN_TEST} if hidden is None else hidden
    files |= {f"hidden_tests/{path}": content for path, content in tests.items()}
    for path, content in files.items():
        (folder / path).parent.mkdir(parents=True, exist_ok=True)
        (folder / path).write_text(content)
    return read_case(folder)
