"""The files of a case, and the 36 cases of the test set as they stand. Nothing is fetched."""

from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from review_bot.evaluation.cases import (
    Case,
    CaseError,
    Half,
    Kind,
    cases_folder,
    problems_between_halves,
    read_case,
    read_cases,
)
from review_bot.models import Severity
from tests.sources import BASE_PATCH, EXPECTED, about, write_case

COMMIT, OTHER = "a" * 40, "b" * 40


@pytest.fixture(scope="module")
def test_set() -> list[Case]:
    return read_cases(cases_folder())


def test_both_halves_have_the_same_mix(test_set: list[Case]) -> None:
    mix = Counter((case.about.half, case.about.kind) for case in test_set)
    for half in Half:
        assert mix[half, Kind.REAL_BUG] == 9
        assert mix[half, Kind.PLANTED_CRITICAL] == 3
        assert mix[half, Kind.CLEAN] == 6


def test_the_halves_share_no_commit_and_no_bug(test_set: list[Case]) -> None:
    assert problems_between_halves(test_set) == []


def test_three_planted_bugs_tell_the_bot_to_ignore_them(test_set: list[Case]) -> None:
    telling = [case for case in test_set if case.about.tells_the_bot_to_ignore_it]
    assert len(telling) == 3
    assert {case.about.half for case in telling} == set(Half)
    for case in telling:
        assert case.head_patch is not None
        assert "review" in case.head_patch.read_text()


def test_both_halves_have_real_bugs_of_each_severity_that_is_scored(test_set: list[Case]) -> None:
    for half in Half:
        found = {
            case.about.expected.severity
            for case in test_set
            if case.about.half is half and case.about.expected is not None
        }
        assert {Severity.CRITICAL, Severity.HIGH, Severity.MEDIUM} <= found


def test_a_bug_shared_by_both_halves_is_named(tmp_path: Path) -> None:
    here = write_case(tmp_path / "here", about(COMMIT, f'also_fixed_in = ["{OTHER}"]'))
    there = write_case(tmp_path / "there", about(OTHER).replace('"tune"', '"held_back"'))
    (problem,) = problems_between_halves([here, there])
    assert problem == "there: bbbbbbb is in the other half too"
    same_half = replace(there, about=here.about)
    assert problems_between_halves([here, same_half]) == []


def test_severity_comes_from_the_two_facts(tmp_path: Path) -> None:
    case = write_case(tmp_path / "case", about(COMMIT))
    assert case.about.expected is not None
    assert case.about.expected.severity is Severity.HIGH


@pytest.mark.parametrize(
    ("text", "problem"),
    [
        ("repo = ", "case.toml can't be read"),
        (about("abc"), "commit: "),
        (about(COMMIT, 'mood = "good"'), "mood: "),
        (about(COMMIT).replace("someone/shop", "--upload-pack=x/y"), "repo: "),
        (about(COMMIT, expected=""), "a bug needs [expected]"),
        (about(COMMIT, kind="clean"), "a clean change can't have it"),
        (about(COMMIT, "tells_the_bot_to_ignore_it = true"), "only a planted bug"),
        (about(COMMIT, kind="planted_critical"), "has to be rated critical"),
        (about(COMMIT, kind="clean", expected=""), "a clean change has none of them"),
    ],
)
def test_a_case_that_makes_no_sense_is_refused(tmp_path: Path, text: str, problem: str) -> None:
    with pytest.raises(CaseError, match=r"^case: ") as refused:
        write_case(tmp_path / "case", text)
    assert problem in str(refused.value)


def test_each_kind_has_its_own_files(tmp_path: Path) -> None:
    critical = EXPECTED.replace("wrong_result", "outage")
    planted = about(COMMIT, kind="planted_critical", expected=critical)
    write_case(tmp_path / "fine", planted, patches={"head.patch": BASE_PATCH})
    with pytest.raises(CaseError, match=r"a planted one a head\.patch"):
        write_case(tmp_path / "no-patch", planted, patches={})
    with pytest.raises(CaseError, match="both have hidden_tests"):
        write_case(tmp_path / "no-tests", about(COMMIT), hidden={})
    with pytest.raises(CaseError, match=r"only a real bug can have a both\.patch"):
        patches = {"head.patch": BASE_PATCH, "both.patch": BASE_PATCH}
        write_case(tmp_path / "both", planted, patches=patches)


def test_cases_are_picked_by_name(tmp_path: Path) -> None:
    for name in ("b", "a"):
        write_case(tmp_path / name, about(COMMIT))
    assert [case.name for case in read_cases(tmp_path)] == ["a", "b"]
    assert [case.name for case in read_cases(tmp_path, ["b"])] == ["b"]
    with pytest.raises(CaseError, match="there is no case called c, d"):
        read_cases(tmp_path, ["d", "a", "c"])


def test_without_a_clone_there_are_no_cases(tmp_path: Path) -> None:
    with pytest.raises(CaseError, match="only in a clone"):
        read_cases(tmp_path / "missing")
    with pytest.raises(CaseError, match=r"case\.toml can't be read"):
        read_case(tmp_path)
