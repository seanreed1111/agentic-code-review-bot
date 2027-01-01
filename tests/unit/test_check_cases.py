"""What `eval check` finds out without running anything: leaks, places and how tests ended."""

from pathlib import Path

import pytest

from review_bot.evaluation import check
from review_bot.evaluation.cases import Case, CaseError
from review_bot.evaluation.check import leaks, problems_with_place, problems_with_tests, said_in
from review_bot.models import Outcome
from review_bot.proof.docker import DockerProblem
from review_bot.proof.sandbox import OwnTests
from review_bot.repo.git_repo import GitError
from review_bot.repo.rules import RulesError
from tests.sources import BASE_PATCH, EXPECTED, Source, about, source_repo, write_case

PASSED, FAILED, BROKEN = Outcome.PASSED, Outcome.FAILED, Outcome.BROKEN
LEAVE_OUT = 'leaves_out = ["docs/*"]'


@pytest.fixture
async def source(tmp_path: Path) -> Source:
    return await source_repo(tmp_path / "github")


async def leaks_of(source: Source, case: Case, folder: Path) -> list[str]:
    built = await source.builder(folder / "scratch").build(case, folder / "built")
    return await leaks(case, built, await built.repo.change(built.base, built.head))


async def test_a_case_that_tells_nothing(source: Source, tmp_path: Path) -> None:
    case = write_case(tmp_path / "case", about(source.fix, LEAVE_OUT))
    assert await leaks_of(source, case, tmp_path) == []


async def test_a_comment_of_the_fix(source: Source, tmp_path: Path) -> None:
    patch = BASE_PATCH.replace("-1,2 +1,2", "-1,2 +1,3").replace(
        "+    return", "+    # The first price was left out of the total before.\n+    return"
    )
    case = write_case(tmp_path / "case", about(source.fix), patches={"base.patch": patch})
    found = await leaks_of(source, case, tmp_path)
    assert any("a comment that only the code before the change has" in each for each in found)
    assert "it repeats the fix: The first price was left out of the total before." in found


async def test_words_of_the_fix_in_the_description(source: Source, tmp_path: Path) -> None:
    text = about(source.fix).replace(
        "Slices the list once.", "The total now has every price in it."
    )
    case = write_case(tmp_path / "case", text)
    assert await leaks_of(source, case, tmp_path) == [
        "it repeats the fix: The total now has every price in it."
    ]


async def test_a_document_in_the_change(source: Source, tmp_path: Path) -> None:
    patch = BASE_PATCH + (
        "diff --git a/docs/guide.md b/docs/guide.md\n--- a/docs/guide.md\n+++ b/docs/guide.md\n"
        "@@ -1 +1 @@\n-Known problem: the first price is missing.\n+A guide.\n"
    )
    case = write_case(tmp_path / "case", about(source.fix), patches={"base.patch": patch})
    (problem,) = await leaks_of(source, case, tmp_path)
    assert problem.startswith("docs/guide.md is a test or a document")


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("", "", None),
        ('path = "shop.py"', 'path = "uv.lock"', "uv.lock isn't in the change"),
        ('"total"', '"Shop.total"', "shop.py has no Shop.total on the change"),
        ("bug =", 'also_at = ["sums"]\nbug =', "shop.py has no sums on the change"),
        (
            "[expected]",
            '[[other_bugs]]\npath = "no.py"\nbug = "x"\n[expected]',
            "there is no no.py",
        ),
    ],
)
async def test_the_named_places_have_to_be_there(
    source: Source, tmp_path: Path, old: str, new: str, problem: str | None
) -> None:
    text = about(source.fix, LEAVE_OUT, expected=EXPECTED.replace(old, new) if old else EXPECTED)
    case = write_case(tmp_path / "case", text)
    built = await source.builder(tmp_path / "scratch").build(case, tmp_path / "built")
    change = await built.repo.change(built.base, built.head)
    found = await problems_with_place(case, built, change)
    assert (problem is None and not found) or any(problem in each for each in found if problem)


@pytest.mark.parametrize(
    ("before", "after", "problem"),
    [
        ({"t": PASSED}, {"t": FAILED}, None),
        ({"t": FAILED}, {"t": FAILED}, "t has failed before the change"),
        ({"t": PASSED}, {"t": PASSED}, "t has passed on the change"),
        ({"t": PASSED}, {"t": BROKEN}, "t has broken on the change"),
        ({"t": PASSED, "u": PASSED}, {"t": FAILED, "u": PASSED}, "u has passed on the change"),
    ],
)
def test_every_hidden_test_has_to_tell_the_versions_apart(
    before: dict[str, Outcome], after: dict[str, Outcome], problem: str | None
) -> None:
    found = problems_with_tests(OwnTests(before, ""), OwnTests(after, ""))
    assert found == ([] if problem is None else [problem])


def test_no_result_is_a_problem() -> None:
    fine, one_sided = OwnTests({"t": FAILED}, ""), "t didn't run in both versions"
    assert problems_with_tests(OwnTests({}, "", "it was killed"), fine) == [
        one_sided,
        "the hidden tests gave no result before the change: it was killed",
    ]
    assert problems_with_tests(OwnTests({}, ""), fine) == [
        one_sided,
        "no hidden test ran before the change",
    ]


@pytest.mark.parametrize("error", [GitError("no"), RulesError("no"), OSError("no")])
async def test_trouble_with_one_case_leaves_the_others_alone(
    source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    text = about(source.fix, kind="clean", expected="")
    names = ("bad", "good")
    cases = [write_case(tmp_path / name, text, patches={}, hidden={}) for name in names]

    async def places(case: Case, *_: object) -> list[str]:
        if case.name == "bad":
            raise error
        return []

    monkeypatch.setattr(check, "problems_with_place", places)
    builder = source.builder(tmp_path / "scratch")
    found = check.check_cases(cases, builder, tmp_path / "work", timeout_seconds=1)
    assert {each.case.name: each.problems async for each in found} == {"bad": ("no",), "good": ()}


async def test_without_docker_nothing_is_fetched(
    source: Source, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_docker() -> str:
        raise DockerProblem("Docker isn't installed")

    monkeypatch.setattr(check, "ready_image", no_docker)
    case = write_case(tmp_path / "case", about(source.fix))
    builder = source.builder(tmp_path / "scratch")
    with pytest.raises(CaseError, match="the hidden tests can't run: Docker isn't installed"):
        await anext(check.check_cases([case], builder, tmp_path / "work", timeout_seconds=1))
    assert not (tmp_path / "scratch").exists()


def test_what_a_file_says_besides_its_code() -> None:
    lines = ['"""Says', "two things.", '"""', "x = '# no comment'  # one", "def f():", "    'two'"]
    assert said_in("a.py", lines) == {"Says", "two things.", "one", "two"}
    assert said_in("a.txt", lines) == set()
    assert said_in("a.py", ["def (:"]) == set()
