"""Building cases from a made-up source repo on this disk."""

from pathlib import Path

import pytest

from review_bot.evaluation.build import CHANGE, MAIN, Builder, add_files
from review_bot.evaluation.cases import Case, CaseError
from review_bot.repo.git_repo import GitRepo
from review_bot.repo.rules import RULES_FILE, read_rules
from tests.repos import commit, reader
from tests.sources import BASE_PATCH, EXPECTED, NAME, Source, about, source_repo, write_case


@pytest.fixture
async def source(tmp_path: Path) -> Source:
    return await source_repo(tmp_path / "github")


@pytest.fixture
def builder(source: Source, tmp_path: Path) -> Builder:
    return source.builder(tmp_path / "scratch")


@pytest.fixture
def turned_round(source: Source, tmp_path: Path) -> Case:
    return write_case(tmp_path / "turned-round", about(source.fix, 'leaves_out = ["docs/*"]'))


async def everything_in(repo: GitRepo) -> str:
    """All that the repo holds: every object, also one that no branch leads to."""
    listed = await repo.run("cat-file", "--batch-all-objects", "--batch-check=%(objectname)")
    shown = [await repo.run("cat-file", "-p", each) for each in listed.decode().split()]
    return b"\n".join(shown).decode()


async def test_a_fix_is_turned_round(builder: Builder, turned_round: Case, tmp_path: Path) -> None:
    built = await builder.build(turned_round, tmp_path / "built")
    code = await reader(built.repo, MAIN, CHANGE)
    assert await code.read_lines("base", "shop.py") == (
        "def total(prices):",
        "    return sum(prices)",
    )
    assert "return sum(prices[1:])" in (built.repo.folder / "shop.py").read_text()
    change = await built.repo.change(built.base, built.head)
    assert [file.path for file in change.files] == ["shop.py"]
    log = (await built.repo.run("log", "--format=%an|%s|%b", CHANGE)).decode()
    assert "Simplify the total|Slices the list once." in log
    assert (await built.repo.run("branch", "--format=%(refname:short)")).decode().split() == [
        CHANGE,
        MAIN,
    ]


async def test_the_case_holds_nothing_of_the_fix(
    builder: Builder, turned_round: Case, source: Source, tmp_path: Path
) -> None:
    """Not in a file, not in a message, and not in an object that is left lying around."""
    built = await builder.build(turned_round, tmp_path / "built")
    held = await everything_in(built.repo)
    assert "sum(prices)" in held
    for told in ("first price", "every price", "test_shop", ".beads", source.fix, NAME):
        assert told not in held
    assert not (built.repo.folder / "docs").exists()
    assert not (built.repo.folder / ".git" / "FETCH_HEAD").exists()


async def test_opening_a_case_in_a_coding_agent_starts_nothing(
    builder: Builder, turned_round: Case, source: Source, tmp_path: Path
) -> None:
    assert "web/.claude/settings.json" in await source.repo.files(source.fix)
    built = await builder.build(turned_round, tmp_path / "built")
    for commit_id in (built.base, built.head):
        assert set(await built.repo.files(commit_id)) == {"pyproject.toml", "shop.py", "uv.lock"}


async def test_building_twice_gives_the_same_commits(
    source: Source, turned_round: Case, tmp_path: Path
) -> None:
    first, second = [
        await source.builder(tmp_path / f"scratch-{n}").build(turned_round, tmp_path / f"built-{n}")
        for n in (1, 2)
    ]
    assert (first.base, first.head) == (second.base, second.head)


async def test_a_bug_is_planted_in_a_harmless_change(
    source: Source, builder: Builder, tmp_path: Path
) -> None:
    harmless = await commit(source.repo, {"extra.py": "LIMIT = 10\n"})
    plant = (
        "diff --git a/extra.py b/extra.py\n--- a/extra.py\n+++ b/extra.py\n"
        "@@ -1 +1 @@\n-LIMIT = 10\n+LIMIT = 0\n"
    )
    critical = EXPECTED.replace("wrong_result", "outage").replace("shop.py", "extra.py")
    planted = write_case(
        tmp_path / "planted",
        about(harmless, kind="planted_critical", expected=critical),
        patches={"head.patch": plant},
    )
    text = about(harmless, kind="clean", expected="")
    clean = write_case(tmp_path / "clean", text, patches={}, hidden={})
    for case, limit in ((planted, "0"), (clean, "10")):
        built = await builder.build(case, tmp_path / f"built-{case.name}")
        code = await reader(built.repo, MAIN, CHANGE)
        assert await code.read_lines("base", "extra.py") is None
        assert await code.read_lines("head", "extra.py") == (f"LIMIT = {limit}",)


async def test_two_cases_from_commits_in_a_row(
    source: Source, builder: Builder, turned_round: Case, tmp_path: Path
) -> None:
    """The parent of the later one is the earlier one, whose own parent has to stay."""
    later = await commit(source.repo, {"extra.py": "LIMIT = 10\n"})
    text = about(later, kind="clean", expected="")
    clean = write_case(tmp_path / "clean", text, patches={}, hidden={})
    for n, case in enumerate((clean, turned_round, clean)):
        await builder.build(case, tmp_path / f"built-{n}")


async def test_a_repair_goes_into_both_versions(
    source: Source, builder: Builder, tmp_path: Path
) -> None:
    repair = (
        "diff --git a/docs/guide.md b/docs/guide.md\n--- a/docs/guide.md\n+++ b/docs/guide.md\n"
        "@@ -1 +1 @@\n-Known problem: the first price is missing.\n+A guide.\n"
    )
    patches = {"base.patch": BASE_PATCH, "both.patch": repair}
    case = write_case(tmp_path / "case", about(source.fix), patches=patches)
    built = await builder.build(case, tmp_path / "built")
    code = await reader(built.repo, MAIN, CHANGE)
    assert await code.read_lines("base", "docs/guide.md") == ("A guide.",)
    assert await code.read_lines("head", "docs/guide.md") == ("A guide.",)


async def test_rules_for_code_without_a_project(
    source: Source, builder: Builder, tmp_path: Path
) -> None:
    rules = '\n[[projects]]\npath = "tools"\nimport_paths = ["a b", "c\\"d"]\n'
    case = write_case(tmp_path / "case", about(source.fix, expected=rules + EXPECTED))
    built = await builder.build(case, tmp_path / "built")
    code = await reader(built.repo, MAIN, CHANGE)
    (rule,) = (await read_rules(code)).projects
    assert (rule.path, rule.import_paths) == ("tools", ("a b", 'c"d'))
    change = await built.repo.change(built.base, built.head)
    assert RULES_FILE not in {file.path for file in change.files}


@pytest.mark.parametrize(
    ("extra", "patch", "problem"),
    [
        ('leaves_out = ["dosc/*"]', BASE_PATCH, r"nothing matches 'dosc/\*' in leaves_out"),
        ("", BASE_PATCH.replace("prices[1:]", "prices[2:]"), "patch does not apply"),
        ('leaves_out = ["shop.py"]', BASE_PATCH, "both versions are the same"),
    ],
)
async def test_a_case_that_no_longer_fits_its_source(
    source: Source, builder: Builder, tmp_path: Path, extra: str, patch: str, problem: str
) -> None:
    case = write_case(tmp_path / "case", about(source.fix, extra), patches={"base.patch": patch})
    with pytest.raises(CaseError, match=f"(?s)case: .*{problem}"):
        await builder.build(case, tmp_path / "built")


async def test_a_commit_that_isnt_there(builder: Builder, tmp_path: Path) -> None:
    case = write_case(tmp_path / "case", about("a" * 40))
    with pytest.raises(CaseError, match="case: git failed"):
        await builder.build(case, tmp_path / "built")


async def test_hidden_tests_go_on_top_and_on_no_branch(
    builder: Builder, turned_round: Case, tmp_path: Path
) -> None:
    built = await builder.build(turned_round, tmp_path / "built")
    with_tests = await add_files(built.repo, built.head, turned_round.hidden_tests)
    assert with_tests != built.head
    assert "tests/test_hidden.py" in await built.repo.files(with_tests)
    assert await built.repo.commit(CHANGE) == built.head
    assert (await built.repo.run("status", "--porcelain")) == b""
