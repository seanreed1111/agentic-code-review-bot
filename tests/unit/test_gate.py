from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from review_bot.gate import check_findings, check_source, check_verification, locate
from review_bot.models import (
    Evidence,
    Expectation,
    Finding,
    FindingDraft,
    Impact,
    ProofTest,
    Reach,
    Ref,
    Verdict,
)
from review_bot.repo.diff import Change
from review_bot.repo.git_repo import GitCodeReader, GitError
from tests.repos import answer, cite, commit, draft, generated, new_repo, reader

BASE = "".join(f"line {n}\n" for n in range(1, 21))
HEAD = BASE.replace("line 5\n", "line five\n").replace("line 15\n", "")


@dataclass(frozen=True)
class Gate:
    change: Change
    code: GitCodeReader

    async def __call__(self, *drafts: FindingDraft) -> tuple[Finding, ...]:
        findings, problems = await check_findings(drafts, self.change, self.code)
        assert problems == []
        return findings


@pytest.fixture
async def check(tmp_path: Path) -> Gate:
    repo = await new_repo(tmp_path, {"app.py": BASE, "logo.png": b"\0\1"})
    await commit(repo, {"app.py": HEAD}, branch="pr")
    code = await reader(repo)
    return Gate(await repo.change(code.commits["base"], code.commits["head"]), code)


@pytest.mark.parametrize(
    ("line", "quote", "found"),
    [
        (5, "line five", 5),
        (5, "   line five ", 5),  # indentation is often lost in a quote
        (2, "line five", 5),
        (8, "line five", 5),
        (1, "line five", None),  # four lines away
        (9, "line five", None),
        (5, "line 5", None),  # only the old code says so
        (5, "five", None),  # part of a line isn't the line
        (5, "", None),
        (400, "line 20", None),
    ],
)
async def test_a_quote_counts_within_three_lines(
    check: Gate, line: int, quote: str, found: int | None
) -> None:
    located = await locate(cite("app.py", line, quote), check.code)
    assert (located.line if located else None) == found


@pytest.mark.parametrize("path", ["gone.py", "../app.py", "./app.py", "-app.py", "", "logo.png"])
async def test_a_path_that_is_not_a_text_file_in_the_repo_is_not_confirmed(
    check: Gate, path: str
) -> None:
    (found,) = await check(draft(cite(path, 1, "line 1")))
    assert not found.location_is_confirmed


async def test_the_line_is_corrected_and_evidence_that_does_not_hold_is_left_out(
    check: Gate,
) -> None:
    (found,) = await check(draft(cite("app.py", 7, "line five"), cite("app.py", 9, "made up")))
    assert found.location_is_confirmed
    assert found.line == 5
    assert found.evidence == (cite("app.py", 5, "line five"),)


@pytest.mark.parametrize(("line", "is_confirmed"), [(8, True), (9, False), (2, True), (1, False)])
async def test_the_cited_line_itself_needs_evidence(
    check: Gate, line: int, is_confirmed: bool
) -> None:
    near = draft(cite("app.py", 5, "line five")).model_copy(update={"line": line})
    (found,) = await check(near)
    assert (found.location_is_confirmed, found.line) == (is_confirmed, 5 if is_confirmed else line)
    (found,) = await check(draft(cite("app.py", 5, "line 5", "base")))  # the old side isn't enough
    assert not found.location_is_confirmed


async def test_the_evidence_nearest_to_the_cited_line_decides_where_a_finding_goes(
    check: Gate,
) -> None:
    both = draft(cite("app.py", 7, "line 7"), cite("app.py", 9, "line 9"))
    (found,) = await check(both.model_copy(update={"line": 9}))
    assert found.line == 9


async def test_a_file_that_cannot_be_read_costs_no_other_finding(check: Gate) -> None:
    class Broken(GitCodeReader):
        async def read_lines(self, ref: Ref, path: str) -> Sequence[str] | None:
            if path == "logo.png":
                raise GitError("missing blob")
            return await super().read_lines(ref, path)

    code = Broken(check.code.repo, check.code.commits)
    drafts = [draft(cite("logo.png", 1, "x")), draft(cite("app.py", 5, "line five"))]
    findings, problems = await check_findings(drafts, check.change, code)
    assert [found.location_is_confirmed for found in findings] == [False, True]
    assert problems == ["f1: its evidence couldn't be read (missing blob)"]


async def test_the_diff_decides_what_is_outside_the_change(check: Gate) -> None:
    async def is_outside(*evidence: Evidence) -> bool:
        (found,) = await check(draft(*evidence))
        return found.is_outside_change

    unchanged = cite("app.py", 10, "line 10")
    assert await is_outside(unchanged)
    assert not await is_outside(cite("app.py", 5, "line five"))
    assert not await is_outside(unchanged, cite("app.py", 5, "line five"))
    assert not await is_outside(unchanged, cite("app.py", 15, "line 15", "base"))  # deleted
    assert await is_outside(unchanged, cite("app.py", 15, "made up", "base"))  # so it can't lie


async def test_the_same_problem_is_merged_and_keeps_the_worse_facts(check: Gate) -> None:
    (found,) = await check(
        draft(cite("app.py", 5, "line five"), claim="One.", reach=Reach.EDGE_CASE),
        draft(cite("app.py", 7, "line 7"), claim="Two.", reach=Reach.NORMAL_USE),
    )
    assert (found.id, found.claim, found.reach) == ("f1", "Two.", Reach.NORMAL_USE)
    assert found.merged_claims == ("One. (When: Any call.)",)
    assert len(found.evidence) == 2


async def test_different_problems_are_not_merged(check: Gate) -> None:
    first = draft(cite("app.py", 5, "line five"), impact=Impact.OUTAGE)
    others = [
        draft(cite("app.py", 5, "line five"), impact=Impact.EXPLOIT_OR_DATA_LOSS),
        draft(cite("app.py", 9, "line 9"), impact=Impact.OUTAGE),
        draft(cite("app.py", 5, "line five"), impact=Impact.OUTAGE, symbol="stop"),
        draft(cite("gone.py", 5, "line five"), impact=Impact.OUTAGE),
        draft(cite("gone.py", 5, "line five"), impact=Impact.OUTAGE),
    ]
    found = await check(first, *others)
    assert [item.id for item in found] == ["f1", "f2", "f3", "f4", "f5", "f6"]


async def test_a_chain_of_near_lines_is_not_one_problem(check: Gate) -> None:
    found = await check(*(draft(cite("app.py", n, f"line {n}"), claim=f"{n}") for n in (7, 10, 13)))
    assert [(item.line, item.merged_claims) for item in found] == [
        (7, ("10 (When: Any call.)",)),
        (13, ()),
    ]


@pytest.mark.parametrize("verdict", [Verdict.UPHELD, Verdict.REFUTED])
async def test_an_answer_with_a_bad_citation_counts_as_unsure(
    check: Gate, verdict: Verdict
) -> None:
    good, bad = cite("app.py", 6, "line five"), cite("app.py", 6, "made up")
    facts = (Impact.CODE_QUALITY, Reach.NOT_SHOWN)
    kept = await check_verification(answer(verdict, *facts, good), check.code)
    assert (kept.verdict, kept.evidence[0].line) == (verdict, 5)
    for evidence in [(), (bad,), (good, bad)]:
        checked = await check_verification(answer(verdict, *facts, *evidence), check.code)
        assert checked.verdict is Verdict.UNSURE
        assert "doesn't count" in checked.reason


async def test_the_reason_says_whether_a_citation_was_wrong_or_missing(check: Gate) -> None:
    facts = (Verdict.UPHELD, Impact.CODE_QUALITY, Reach.NOT_SHOWN)
    wrong = await check_verification(answer(*facts, cite("app.py", 6, "made up")), check.code)
    missing = await check_verification(answer(*facts), check.code)
    assert "a line it cites is not there" in wrong.reason
    assert "it cites no line" in missing.reason


async def test_a_made_up_source_for_the_right_answer_counts_as_none(check: Gate) -> None:
    def test(line: int, quote: str) -> ProofTest:
        source = Expectation(kind="docstring", evidence=cite("app.py", line, quote))
        return generated("", source=source)

    moved = await check_source(test(7, "line five"), check.code)
    assert moved.expectation is not None
    assert moved.expectation.evidence.line == 5
    assert (await check_source(test(5, "made up"), check.code)).expectation is None
    unsourced = generated("", source=None)
    assert await check_source(unsourced, check.code) == unsourced
