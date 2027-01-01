"""Run one review: find, check the citations, verify, test, prove, decide and report.

A stage that fails never stops the review. What it didn't do is written down, and the report
opens with it, so an unfinished review can't be read as a clean one.
"""

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from review_bot import gate, policy
from review_bot.models import (
    Finding,
    Proof,
    ProofResult,
    ProofTest,
    Review,
    ReviewedFinding,
    Stage,
    StageStatus,
    Verification,
)
from review_bot.ports import Finder, Sandbox, StageError, TestWriter, Verifier
from review_bot.repo.git_repo import GitCodeReader, GitRepo
from review_bot.repo.rules import RULES_FILE, read_rules
from review_bot.report import render
from review_bot.run_folder import RunFolder, RunInfo


@dataclass(frozen=True)
class Reviewers:
    finder: Finder
    verifier: Verifier
    test_writer: TestWriter
    sandbox: Sandbox
    source: str  # said in the report: where the findings come from


@dataclass
class _Progress:
    """Runs the stages and keeps what went wrong in each."""

    folder: RunFolder
    statuses: list[StageStatus] = field(default_factory=list)

    async def finish(self, stage: Stage, problems: Sequence[str]) -> None:
        reason = "; ".join(problems) or None
        status = StageStatus(stage=stage, is_complete=not problems, reason=reason)
        self.statuses.append(status)
        await self.folder.write_status(status)

    async def each[T](
        self, stage: Stage, findings: Sequence[Finding], ask: Callable[[Finding], Awaitable[T]]
    ) -> dict[str, T]:
        """Ask about every finding side by side. One failure leaves the others alone."""
        answers = await asyncio.gather(*map(ask, findings), return_exceptions=True)
        found: dict[str, T] = {}
        problems: list[str] = []
        for finding, answer in zip(findings, answers, strict=True):
            if isinstance(answer, Exception):
                problems.append(f"{finding.id}: {explain(answer)}")
            elif isinstance(answer, BaseException):
                raise answer
            else:
                found[finding.id] = answer
        await self.finish(stage, problems)
        return found


def explain(error: Exception) -> str:
    return str(error) if isinstance(error, StageError) else f"{type(error).__name__}: {error}"


async def review(
    repo: GitRepo,
    base_ref: str,
    head_ref: str,
    reviewers: Reviewers,
    *,
    inline_cap: int,
    new_folder: Callable[[str], Awaitable[RunFolder]],
) -> tuple[Review, RunFolder]:
    """Review ``head_ref`` against the commit where it left ``base_ref``."""
    base, head = await repo.commit(base_ref), await repo.commit(head_ref)
    merge_base = await repo.merge_base(base, head)
    code = GitCodeReader(repo, {"base": merge_base, "head": head})
    rules = await read_rules(code)
    change = await repo.change(merge_base, head)

    folder = await new_folder(head)
    info = RunInfo(
        created_at=datetime.now(UTC),
        repo=await repo.name(),
        base=base,
        head=head,
        merge_base=merge_base,
        source=reviewers.source,
        rules=rules,
    )
    await folder.write("run.json", info)
    await folder.write_text("change.diff", change.patch)
    progress = _Progress(folder)

    findings: tuple[Finding, ...] = ()
    problems: list[str] = []
    try:
        drafts = await reviewers.finder.find(change)
        findings, problems = await gate.check_findings(drafts, change, code)
    except Exception as error:  # a crash must end as an unfinished review, not as a clean one
        problems.append(explain(error))
    await folder.write("findings.json", _by_id(findings))
    await progress.finish(Stage.FIND, problems)

    located = [finding for finding in findings if finding.location_is_confirmed]

    async def verify(finding: Finding) -> Verification:
        return await gate.check_verification(await reviewers.verifier.verify(finding), code)

    checked = await progress.each(Stage.VERIFY, located, verify)
    await folder.write("verifications.json", checked)

    def write_test(finding: Finding) -> Awaitable[ProofTest | None]:
        return reviewers.test_writer.write_test(finding, checked.get(finding.id))

    to_test = [f for f in located if policy.gets_a_test(f, checked.get(f.id), rules)]
    written = await progress.each(Stage.WRITE_TESTS, to_test, write_test)
    tests = {id: test for id, test in written.items() if test is not None}
    await folder.write("tests.json", tests)

    def prove(finding: Finding) -> Awaitable[ProofResult]:
        return reviewers.sandbox.prove(finding, tests[finding.id])

    to_prove = [finding for finding in to_test if finding.id in tests]
    proofs = await progress.each(Stage.PROVE, to_prove, prove)
    await folder.write("proofs.json", proofs)

    reviewed = []
    for finding in findings:
        verification, result = checked.get(finding.id), proofs.get(finding.id)
        proof = Proof.INCONCLUSIVE if result is None else result.proof
        reviewed.append(
            ReviewedFinding(
                finding=finding,
                verification=verification,
                proof=result,
                placement=policy.place(finding, verification, proof, rules),
            )
        )
    done = Review(
        merge_base=merge_base,
        head=head,
        source=reviewers.source,
        files_reviewed=len(change.reviewed),
        files_skipped=change.skipped,
        rules_changed=any(RULES_FILE in (file.path, file.old_path) for file in change.files),
        stages=tuple(progress.statuses),
        findings=policy.arrange(reviewed, inline_cap),
    )
    await folder.write("review.json", done)
    await folder.write_text("report.md", render(done))
    await progress.finish(Stage.REPORT, [])
    return done, folder


def _by_id(findings: Sequence[Finding]) -> Mapping[str, Finding]:
    return {finding.id: finding for finding in findings}
