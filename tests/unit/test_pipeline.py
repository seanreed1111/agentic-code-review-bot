"""Whole reviews of small repositories, with stages that fail in different ways."""

import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path

import pytest

from review_bot.models import (
    Evidence,
    Finding,
    FindingDraft,
    Impact,
    Lane,
    Outcome,
    Proof,
    ProofResult,
    ProofTest,
    Review,
    Run,
    Verdict,
    Verification,
)
from review_bot.pipeline import Reviewers, review
from review_bot.ports import Sandbox, StageError, Target
from review_bot.repo.diff import Change
from review_bot.repo.rules import RULES_FILE
from review_bot.run_folder import RunFolder
from review_bot.scripted import Script, ScriptedFinding, ScriptedRuns, ScriptedStages
from tests.repos import Files, answer, cite, commit, draft, new_repo

LINE = cite("app.py", 1, "x = 2")
SAFE = draft(LINE, claim="high")
LOSS = draft(LINE, claim="loss", impact=Impact.EXPLOIT_OR_DATA_LOSS)
MISPLACED = draft(cite("app.py", 1, "made up"), claim="misplaced", impact=Impact.OUTAGE)


@dataclass
class FakeStages:
    """Upholds everything and has a test that shows it. ``failing`` names stages that break."""

    drafts: Sequence[FindingDraft]
    failing: dict[str, Exception] = field(default_factory=dict)
    asked: list[tuple[str, str]] = field(default_factory=list)

    def _ask(self, stage: str, claim: str = "") -> None:
        self.asked.append((stage, claim))
        for name in (stage, f"{stage} {claim}"):
            if name in self.failing:
                raise self.failing[name]

    async def find(self, change: Change) -> Sequence[FindingDraft]:
        self._ask("find")
        return self.drafts

    async def verify(self, finding: Finding) -> Verification:
        self._ask("verify", finding.claim)
        return answer(Verdict.UPHELD, finding.impact, finding.reach, LINE)

    async def write_test(
        self, finding: Finding, verification: Verification | None
    ) -> ProofTest | None:
        self._ask("write", finding.claim)
        return ProofTest(
            code="", test_name="t", expected_exception="AssertionError", expectation=None
        )

    @asynccontextmanager
    async def open_sandbox(self, target: Target) -> AsyncGenerator[Sandbox]:
        yield self

    async def prove(self, finding: Finding, test: ProofTest) -> ProofResult:
        self._ask("prove", finding.claim)
        run = Run(outcome=Outcome.FAILED, exception="AssertionError", reached_cited_line=True)
        return ProofResult(
            proof=Proof.REGRESSION,
            reason="",
            on_pr=(run,),
            at_merge_base=Run(outcome=Outcome.PASSED),
            needs_repair=False,
            log_tail="",
        )


@pytest.fixture
async def run(tmp_path: Path):
    (tmp_path / "repo").mkdir()
    repo = await new_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    await commit(repo, {"app.py": "x = 2\n"}, branch="pr")

    async def run(stages: FakeStages) -> tuple[Review, RunFolder]:
        return await review(
            repo,
            "main",
            "pr",
            Reviewers(stages, stages, stages, stages.open_sandbox, "From a test."),
            inline_cap=5,
            new_folder=partial(RunFolder.create, tmp_path / "runs"),
        )

    return run


def lanes(done: Review) -> dict[str, Lane]:
    return {item.finding.claim: item.placement.lane for item in done.findings}


def report(folder: RunFolder) -> str:
    return (folder.path / "report.md").read_text()


async def test_a_whole_review_leaves_a_file_per_stage(run) -> None:
    done, folder = await run(FakeStages([SAFE, LOSS]))
    assert lanes(done) == {"loss": Lane.ALERT, "high": Lane.INLINE}
    assert not done.unfinished
    assert {path.name for path in folder.path.iterdir()} == {
        *("run.json", "change.diff", "findings.json", "verifications.json", "tests.json"),
        *("proofs.json", "review.json", "report.md", "stage-find.json", "stage-verify.json"),
        *("stage-write-tests.json", "stage-prove.json", "stage-report.json"),
    }
    assert folder.path.stat().st_mode & 0o777 == 0o700
    assert Review.model_validate_json((folder.path / "review.json").read_text()) == done
    found = json.loads((folder.path / "findings.json").read_text())
    assert [(id, item["claim"]) for id, item in found.items()] == [("f1", "high"), ("f2", "loss")]
    info = json.loads((folder.path / "run.json").read_text())
    assert (info["repo"], info["created_at"][-1]) == ("repo", "Z")
    assert "+x = 2" in (folder.path / "change.diff").read_text()


async def test_a_file_in_the_run_folder_is_never_written_twice(run) -> None:
    _, folder = await run(FakeStages([]))
    with pytest.raises(FileExistsError):
        await folder.write_text("findings.json", "changed")


@pytest.mark.parametrize("error", [StageError("out of budget"), ValueError("bad answer")])
async def test_a_finder_that_fails_is_an_unfinished_review(run, error: Exception) -> None:
    done, folder = await run(FakeStages([LOSS], {"find": error}))
    assert [status.stage for status in done.unfinished] == ["find"]
    assert str(error) in report(folder)
    assert report(folder).startswith("**Unfinished review.")
    assert "No findings" not in report(folder)


async def test_one_failed_check_leaves_the_others_alone(run) -> None:
    stages = FakeStages([SAFE, LOSS], {"verify loss": StageError("out of budget")})
    stages.failing["prove loss"] = StageError("no container")
    done, folder = await run(stages)
    loss, high = done.findings
    assert (loss.verification, loss.proof) == (None, None)
    assert (loss.placement.lane, loss.placement.is_pinned) == (Lane.DIGEST, True)
    assert high.placement.lane is Lane.INLINE
    assert "- **verify:** f2: out of budget" in report(folder)
    assert "- **prove:** f2: no container" in report(folder)


async def test_when_nothing_after_the_finder_works_a_critical_is_still_on_top(run) -> None:
    down = RuntimeError("down")
    done, _ = await run(FakeStages([SAFE, LOSS], {"verify": down, "write": down}))
    assert lanes(done) == {"loss": Lane.DIGEST, "high": Lane.DIGEST}
    assert done.findings[0].placement.is_pinned
    assert [status.stage for status in done.unfinished] == ["verify", "write-tests"]


async def test_a_finding_without_a_real_location_gets_no_second_check_and_no_test(run) -> None:
    stages = FakeStages([MISPLACED])
    done, _ = await run(stages)
    assert stages.asked == [("find", "")]
    assert done.findings[0].placement.is_pinned
    assert not done.unfinished


async def test_only_serious_findings_get_a_test(run) -> None:
    slow = replace(FakeStages([draft(LINE, claim="slow", impact=Impact.DEGRADED)]))
    await run(slow)
    assert slow.asked == [("find", ""), ("verify", "slow")]


def script(*items: ScriptedFinding) -> ScriptedStages:
    return ScriptedStages(Script(findings=items))


def shown(finding: FindingDraft, verdict: Verdict, *evidence: Evidence) -> ScriptedFinding:
    """A finding with an answer, and a test that fails only on the change."""
    failed = Run(outcome=Outcome.FAILED, exception="AssertionError", reached_cited_line=True)
    return ScriptedFinding(
        finding=finding,
        verification=answer(verdict, finding.impact, finding.reach, *(evidence or (LINE,))),
        test=ProofTest(
            code=finding.claim, test_name="t", expected_exception="AssertionError", expectation=None
        ),
        runs=ScriptedRuns(on_pr=(failed,), at_merge_base=Run(outcome=Outcome.PASSED)),
    )


def untested(item: ScriptedFinding) -> ScriptedFinding:
    return item.model_copy(update={"test": None, "runs": None})


async def whole_review(
    folder: Path, before: Files, after: Files, stages: ScriptedStages, later_on_main: Files
) -> tuple[Review, str]:
    (folder / "repo").mkdir()
    repo = await new_repo(folder / "repo", before)
    await commit(repo, after, branch="pr")
    await repo.run("switch", "--quiet", "main")
    await commit(repo, later_on_main)
    done, run_folder = await review(
        repo,
        "main",
        "pr",
        Reviewers(stages, stages, stages, stages.open_sandbox, "From a test."),
        inline_cap=5,
        new_folder=partial(RunFolder.create, folder / "runs"),
    )
    return done, report(run_folder)


OFF, ON = (f"wrong_result_is_critical = {value}\n" for value in ("false", "true"))


@pytest.mark.parametrize(("rule", "lane"), [(ON, Lane.DIGEST), (OFF, Lane.LOG)])
async def test_the_rules_of_the_merge_base_decide(tmp_path: Path, rule: str, lane: Lane) -> None:
    """Main and the pull request both turn the rule round, and neither edit counts."""
    other = OFF if rule is ON else ON
    done, text = await whole_review(
        tmp_path,
        {"app.py": "x = 1\n", RULES_FILE: rule},
        {"app.py": "x = 2\n", RULES_FILE: other, "uv.lock": "a\n"},
        script(untested(shown(SAFE, Verdict.REFUTED))),
        {"app.py": "x = 3\n", RULES_FILE: other},
    )
    assert lanes(done) == {"high": lane}
    assert "This change edits `.review-bot.toml`" in text
    assert (done.files_reviewed, [file.path for file in done.files_skipped]) == (2, ["uv.lock"])


async def scripted_review(folder: Path, *items: ScriptedFinding) -> tuple[Review, str]:
    return await whole_review(
        folder, {"app.py": "x = 1\n"}, {"app.py": "x = 2\n"}, script(*items), {}
    )


async def test_an_answer_with_a_made_up_citation_hides_nothing(tmp_path: Path) -> None:
    refuted = untested(shown(SAFE, Verdict.REFUTED, cite("app.py", 1, "made up")))
    done, text = await scripted_review(tmp_path, refuted)
    assert lanes(done) == {"high": Lane.DIGEST}
    assert "can't tell. Said refuted, but that doesn't count" in text


async def test_a_refuted_critical_with_a_failing_test_is_an_alert_and_a_question(
    tmp_path: Path,
) -> None:
    done, text = await scripted_review(tmp_path, shown(LOSS, Verdict.REFUTED))
    assert lanes(done) == {"loss": Lane.ALERT}
    assert "- **Question for you:** A test passes on the code before this change" in text
    assert "- **Second check:** disagrees" in text


@pytest.mark.parametrize("refuted_first", [True, False])
async def test_a_wrong_claim_does_not_take_the_right_one_down_with_it(
    tmp_path: Path, refuted_first: bool
) -> None:
    wrong = untested(shown(LOSS.model_copy(update={"claim": "wrong"}), Verdict.REFUTED))
    right = shown(LOSS.model_copy(update={"claim": "right"}), Verdict.UPHELD)
    items = (wrong, right) if refuted_first else (right, wrong)
    done, text = await scripted_review(tmp_path, *items)
    (item,) = done.findings
    assert item.placement.lane is Lane.ALERT
    assert item.proof is not None
    assert item.proof.proof is Proof.REGRESSION
    other = "right" if refuted_first else "wrong"
    assert f"- **Also reported as:** {other} (When: Any call.)" in text


async def test_a_file_git_cannot_read_leaves_the_rest_of_the_review(tmp_path: Path) -> None:
    """As in a partial clone without a network: one blob is missing, and both agents cite it."""
    (tmp_path / "repo").mkdir()
    repo = await new_repo(tmp_path / "repo", {"app.py": "x = 1\n", "other.py": "y = 1\n"})
    head = await commit(repo, {"app.py": "x = 2\n"}, branch="pr")
    blob = (await repo.files(head))["other.py"]
    assert blob is not None
    (repo.folder / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    missing = cite("other.py", 1, "y = 1")
    stages = script(shown(LOSS, Verdict.UPHELD, missing), shown(draft(missing), Verdict.UPHELD))
    done, folder = await review(
        repo,
        "main",
        "pr",
        Reviewers(stages, stages, stages, stages.open_sandbox, "From a test."),
        inline_cap=5,
        new_folder=partial(RunFolder.create, tmp_path / "runs"),
    )
    assert lanes(done) == {"loss": Lane.ALERT, "It breaks.": Lane.LOG}  # the test still counts
    assert [status.stage for status in done.unfinished] == ["find", "verify"]
    assert "- **find:** f2: its evidence couldn't be read" in report(folder)
    assert "- **verify:** f1: GitError" in report(folder)


@pytest.mark.parametrize("when", ["opening", "closing"])
async def test_a_sandbox_that_fails_as_a_whole_hides_nothing(tmp_path: Path, when: str) -> None:
    """A pull request can try this, by leaving something that can't be tidied up."""

    @dataclass
    class Breaking(FakeStages):
        @asynccontextmanager
        async def open_sandbox(self, target: Target) -> AsyncGenerator[Sandbox]:
            if when == "opening":
                raise OSError("File name too long")
            yield self
            raise OSError("File name too long")

    (tmp_path / "repo").mkdir()
    repo = await new_repo(tmp_path / "repo", {"app.py": "x = 1\n"})
    await commit(repo, {"app.py": "x = 2\n"}, branch="pr")
    stages = Breaking([LOSS])
    done, folder = await review(
        repo,
        "main",
        "pr",
        Reviewers(stages, stages, stages, stages.open_sandbox, "From a test."),
        inline_cap=5,
        new_folder=partial(RunFolder.create, tmp_path / "runs"),
    )
    assert lanes(done) == {"loss": Lane.ALERT}
    assert (done.findings[0].proof is not None) == (when == "closing")
    assert [status.stage for status in done.unfinished] == ["prove"]
    assert "- **prove:** OSError: File name too long" in report(folder)
