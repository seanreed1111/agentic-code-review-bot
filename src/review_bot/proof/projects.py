"""Find the project that a file belongs to: what to install, and where Python looks for it.

One repo can hold several. Everything is read from git, never from the exported folder, which the
container may have changed.
"""

import tomllib
from dataclasses import dataclass
from pathlib import PurePosixPath

from review_bot.models import Ref, RepoRules
from review_bot.ports import CodeReader


@dataclass(frozen=True)
class Project:
    folder: str  # from the top of the repo, which is "."
    import_paths: tuple[str, ...]  # from the top of the repo too
    is_installed: bool  # with uv. Otherwise it gets pytest and nothing else


async def find_project(code: CodeReader, ref: Ref, path: str, rules: RepoRules) -> Project:
    """The nearest folder above the file that has a pyproject.toml or an entry in the rules."""
    import_paths = {rule.path: rule.import_paths for rule in rules.projects}
    for parent in PurePosixPath(path).parents:
        folder = str(parent)
        is_installed = await _is_installable(code, ref, parent)
        if is_installed or folder in import_paths:
            paths = tuple(str(parent / each) for each in import_paths.get(folder, ()))
            return Project(folder, paths, is_installed)
    return Project(".", (), is_installed=False)


async def _is_installable(code: CodeReader, ref: Ref, folder: PurePosixPath) -> bool:
    """Whether there is a pyproject.toml that does more than set options for tools."""
    lines = await code.read_lines(ref, str(folder / "pyproject.toml"))
    if lines is None:
        return False
    try:
        content = tomllib.loads("\n".join(lines))
    except tomllib.TOMLDecodeError:
        return True  # uv will say what is wrong with it
    tools = content.get("tool")
    return bool(
        {"project", "dependency-groups"} & content.keys()
        or (isinstance(tools, dict) and {"uv", "poetry"} & tools.keys())
    )
