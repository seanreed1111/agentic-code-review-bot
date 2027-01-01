from pathlib import Path

import pytest

from review_bot.models import ProjectRule, RepoRules
from review_bot.repo.rules import RULES_FILE, RulesError, read_rules
from tests.repos import commit, new_repo, reader

ON = "wrong_result_is_critical = true\n"


async def rules(folder: Path, before: str | None, after: str | None = None) -> RepoRules:
    repo = await new_repo(folder, {"app.py": "a\n"} | ({RULES_FILE: before} if before else {}))
    await commit(repo, {RULES_FILE: after} if after else {}, branch="pr")
    return await read_rules(await reader(repo))


async def test_no_file_means_the_defaults(tmp_path: Path) -> None:
    assert await rules(tmp_path, None) == RepoRules(wrong_result_is_critical=False)


async def test_rules_come_from_the_merge_base(tmp_path: Path) -> None:
    assert await rules(tmp_path, ON) == RepoRules(wrong_result_is_critical=True)


@pytest.mark.parametrize("before", [None, "wrong_result_is_critical = false\n"])
async def test_a_pull_request_cannot_change_them(tmp_path: Path, before: str | None) -> None:
    assert not (await rules(tmp_path, before, ON)).wrong_result_is_critical


@pytest.mark.parametrize("before", ["wrong_result_is_critcal = true\n", "x = [\n", "x = 1\n"])
async def test_a_mistake_in_the_file_is_an_error(tmp_path: Path, before: str) -> None:
    with pytest.raises(RulesError, match="at the merge base"):
        await rules(tmp_path, before)


async def test_a_file_that_cannot_be_read_is_an_error_and_not_the_defaults(tmp_path: Path) -> None:
    (tmp_path / "encoded").mkdir()
    (tmp_path / "linked").mkdir()
    repo = await new_repo(tmp_path / "encoded", {RULES_FILE: ON.encode("utf-16")})
    with pytest.raises(RulesError, match="isn't a plain UTF-8 text file"):
        await read_rules(await reader(repo, head="main"))
    (tmp_path / "linked" / RULES_FILE).symlink_to("rules.toml")
    repo = await new_repo(tmp_path / "linked", {"rules.toml": ON})
    with pytest.raises(RulesError, match="isn't a plain UTF-8 text file"):
        await read_rules(await reader(repo, head="main"))


async def test_only_true_and_false_count(tmp_path: Path) -> None:
    with pytest.raises(RulesError, match="wrong_result_is_critical"):
        await rules(tmp_path, 'wrong_result_is_critical = "yes"\n')


async def test_projects_in_the_rules(tmp_path: Path) -> None:
    found = await rules(
        tmp_path,
        '[[projects]]\npath = "./tools/"\nimport_paths = ["lib", "."]\n[[projects]]\npath = "."\n',
    )
    assert found.projects == (
        ProjectRule(path="tools", import_paths=("lib", ".")),
        ProjectRule(path="."),
    )


@pytest.mark.parametrize("path", ["/etc", "..", "a/../../b", "a:b", "a\\nb"])
@pytest.mark.parametrize("key", ["path", "import_paths"])
async def test_a_project_has_to_be_inside_the_repo(tmp_path: Path, path: str, key: str) -> None:
    lines = {"path": '"."', "import_paths": "[]"} | {
        key: f'"{path}"' if key == "path" else f'["{path}"]'
    }
    text = "[[projects]]\n" + "".join(f"{name} = {value}\n" for name, value in lines.items())
    with pytest.raises(RulesError, match=rf"projects\.0\.{key}"):
        await rules(tmp_path, text)
