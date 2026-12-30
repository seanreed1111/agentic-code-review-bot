"""Fails if any code reads or writes environment variables directly.

All configuration goes through review_bot.settings.Settings, built once in cli.main(). Ruff's
banned-api rule catches `os.environ` and friends. This test also catches aliases such as
`from os import environ`, pytest's monkeypatch.setenv and mock.patch.dict("os.environ"). In the
package, only settings.py may import pydantic-settings or python-dotenv, and only cli.py may build
a Settings. It is there to catch mistakes, not someone who wants to get round it.

Copied from github.com/seanreed1111/durable-loan-agent-mcp-hitl (MIT) at
284dfb8444cddf98bffc1ac472c0c598e1ff0e43, tests/unit/test_no_env_access.py. That file comes
from agentic-credit-rag at 09bed91. Changed: the two rules for the package, and patch.object.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
FORBIDDEN_NAMES = {
    "environ",
    "environb",
    "getenv",
    "getenvb",
    "putenv",
    "unsetenv",
    "setenv",
    "delenv",
    "expandvars",
    "load_dotenv",
    "dotenv_values",
}
SOURCE_FILES = sorted((ROOT / "src").rglob("*.py"))
NOT_OURS = {"build", "data", "dist"}  # and every folder that starts with a dot
FILES = sorted(
    path
    for top in ROOT.iterdir()
    if not top.name.startswith(".") and top.name not in NOT_OURS
    for path in ([top] if top.suffix == ".py" else top.rglob("*.py"))
)


def _names_an_attribute(node: ast.Constant, tree: ast.Module) -> bool:
    return any(
        isinstance(call, ast.Call)
        and ast.unparse(call.func).split(".")[-1] in {"getattr", "setattr", "delattr", "object"}
        and node in call.args
        for call in ast.walk(tree)
    )


def _violations(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    found: list[str] = []
    for node in ast.walk(tree):
        name = None
        if isinstance(node, ast.Attribute):
            name = node.attr
        elif isinstance(node, ast.Name):
            name = node.id
        elif isinstance(node, ast.alias):
            name = node.name
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            # getattr(os, "environ"), patch.object(os, "environ", ...) and patch.dict("os.environ")
            name = node.value.removeprefix("os.")
            if node.value == name and not _names_an_attribute(node, tree):
                name = None
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            name = "environ" if any(a.name == "*" for a in node.names) else None
        if name in FORBIDDEN_NAMES:
            found.append(f"{path.name}:{getattr(node, 'lineno', '?')} uses {name}")
    return found


@pytest.mark.parametrize("path", FILES, ids=lambda p: str(p.relative_to(ROOT)))
def test_no_direct_environment_access(path: Path) -> None:
    assert _violations(path) == []


def _settings_misuse(path: Path) -> list[str]:
    """What only settings.py (import a settings library) and cli.py (build a Settings) may do."""
    found: list[str] = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"), filename=str(path))):
        modules: list[str] = []
        if isinstance(node, ast.Import):
            modules = [name.name for name in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules = [node.module]
        elif isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] == "Settings":
            found.append("builds Settings")
        found += [
            f"imports {module}"
            for module in modules
            if module.split(".")[0] in {"pydantic_settings", "dotenv"}
        ]
    return found


def test_settings_are_defined_in_one_place_and_built_once() -> None:
    misuse = {str(path.relative_to(ROOT / "src")): _settings_misuse(path) for path in SOURCE_FILES}
    assert {path: found for path, found in misuse.items() if found} == {
        "review_bot/settings.py": ["imports pydantic_settings"],
        "review_bot/cli.py": ["builds Settings"],
    }


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ("from pydantic_settings import BaseSettings as B", "imports pydantic_settings"),
        ("import dotenv", "imports dotenv"),
        ("paid = Settings().allows_paid_calls", "builds Settings"),
        ("paid = settings.Settings()", "builds Settings"),
    ],
)
def test_the_settings_check_catches_violations(tmp_path: Path, line: str, found: str) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(f"{line}\n")
    assert _settings_misuse(bad) == [found]


@pytest.mark.parametrize(
    ("line", "name"),
    [
        ("from os import getenv", "getenv"),
        ("from os import environ as e", "environ"),
        ("from os import *", "environ"),
        ("key = os.environ['X']", "environ"),
        ("key = getattr(os, 'environ')['X']", "environ"),
        ("path = os.path.expandvars('$X')", "expandvars"),
        ("monkeypatch.setenv('X', '1')", "setenv"),
        ("mock.patch.dict('os.environ', {'X': '1'})", "environ"),
        ("mock.patch.object(os, 'environ', {})", "environ"),
        ("from dotenv import load_dotenv", "load_dotenv"),
    ],
)
def test_the_check_catches_violations(tmp_path: Path, line: str, name: str) -> None:
    bad = tmp_path / "bad.py"
    bad.write_text(f"import os\n{line}\n")
    assert _violations(bad) == [f"bad.py:2 uses {name}"]


def test_the_check_allows_words_that_only_look_alike(tmp_path: Path) -> None:
    fine = tmp_path / "fine.py"
    fine.write_text("'environ'\nenvironment = 'the os.environ rule'\n")
    assert _violations(fine) == []
