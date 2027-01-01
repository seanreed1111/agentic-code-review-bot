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
from review_bot.ports import Finder, OpenSandbox, StageError, Target, TestWriter, Verifier
from review_bot.repo.git_repo import GitCodeReader, GitRepo
from review_bot.repo.rules import RULES_FILE, read_rules
from review_bot.report import render
from review_bot.run_folder import RunFolder, RunFolderError, RunInfo

WORKSPACE = "sandbox"  # both versions and what they need, for as long as the tests run
PROOFS = "proofs.json"


@dataclass(frozen=True)
class Reviewers:
    finder: Finder
    verifier: Verifier
    test_writer: TestWriter
    open_sandbox: OpenSandbox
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
        found, problems = await _each(findings, ask)
        await self.finish(stage, problems)
        return found


async def _each[T](
    findings: Sequence[Finding], ask: Callable[[Finding], Awaitable[T]]
) -> tuple[dict[str, T], list[str]]:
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
    return found, problems


def explain(error: Exception) -> str:
    return str(error) if isinstance(error, StageError) else f"{type(error).__name__}: {error}"


async def _prove(
    progress: _Progress,
    target: Target,
    open_sandbox: OpenSandbox,
    findings: Mapping[str, Finding],
    tests: Mapping[str, ProofTest],
) -> dict[str, ProofResult]:
    """Run every test and write down what each showed."""
    proofs: dict[str, ProofResult] = {}
    problems: list[str] = []
    to_prove = [findings[id] for id in tests]
    try:
        if to_prove:
            async with open_sandbox(target) as sandbox:

                async def prove(finding: Finding) -> ProofResult:
                    test = await gate.check_source(tests[finding.id], target.code)
                    return await sandbox.prove(finding, test)

                proofs, problems = await _each(to_prove, prove)
    except Exception as error:  # opening it or tidying up. What was shown until then still counts
        problems.append(explain(error))
    await progress.folder.write(PROOFS, proofs)
    await progress.finish(Stage.PROVE, problems)
    return proofs


async def prove_run(
    repo: GitRepo, folder: RunFolder, open_sandbox: OpenSandbox
) -> tuple[StageStatus, dict[str, ProofResult]]:
    """Only the proofs, for a run folder that already holds the findings and their tests."""
    if folder.has(PROOFS):
        raise RunFolderError(f"{folder.path} already has its proofs, and a step is never redone")
    info = await folder.read("run.json", RunInfo)
    findings = await folder.read("findings.json", dict[str, Finding])
    tests = await folder.read("tests.json", dict[str, ProofTest])
    if any(finding.id != id for id, finding in findings.items()):
        raise RunFolderError(f"{folder.path} has a finding under another id than its own")
    if missing := tests.keys() - findings.keys():
        raise RunFolderError(f"{folder.path} has a test for {min(missing)}, and no such finding")
    merge_base, head = await repo.commit(info.merge_base), await repo.commit(info.head)
    code = GitCodeReader(repo, {"base": merge_base, "head": head})
    target = Target(
        repo,
        merge_base,
        head,
        await repo.change(merge_base, head),
        await read_rules(code),  # from git again: the folder may come from another machine
        code,
        folder.path / WORKSPACE,
    )
    progress = _Progress(folder)
    proofs = await _prove(progress, target, open_sandbox, findings, tests)
    return progress.statuses[-1], proofs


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

    target = Target(repo, merge_base, head, change, rules, code, folder.path / WORKSPACE)
    proofs = await _prove(progress, target, reviewers.open_sandbox, _by_id(findings), tests)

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
