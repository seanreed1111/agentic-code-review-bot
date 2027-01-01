"""A finder, verifier, test writer and sandbox that answer from a file. No model, no cost.

The file lists findings. Each can carry the second check's answer, a test and what that test did,
so every lane can be shown before the real stages exist. Answers are matched by claim, because
the gate numbers the findings later.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self

from pydantic import ValidationError, model_validator

from review_bot.gate import merged_claim
from review_bot.models import (
    Finding,
    FindingDraft,
    Model,
    Proof,
    ProofResult,
    ProofTest,
    Run,
    Verdict,
    Verification,
)
from review_bot.policy import DEMONSTRATED, classify
from review_bot.ports import StageError
from review_bot.repo.diff import Change

STRONGEST_FIRST = (Verdict.UPHELD, Verdict.UNSURE, Verdict.REFUTED)


class ScriptedRuns(Model):
    on_pr: tuple[Run, ...]
    at_merge_base: Run | None = None


class ScriptedFinding(Model):
    finding: FindingDraft
    verification: Verification | None = None
    test: ProofTest | None = None
    runs: ScriptedRuns | None = None

    @model_validator(mode="after")
    def _runs_need_a_test(self) -> Self:
        if self.runs is not None and self.test is None:
            raise ValueError("runs are the results of a test, and there is no test")
        return self


class Script(Model):
    findings: tuple[ScriptedFinding, ...]

    @model_validator(mode="after")
    def _claims_are_unique(self) -> Self:
        claims = [item.finding.claim for item in self.findings]
        if len(set(claims)) < len(claims):
            raise ValueError("two findings have the same claim, and answers are matched by claim")
        return self


class ScriptError(Exception):
    """The findings file can't be used."""


def read_script(text: str) -> Script:
    try:
        return Script.model_validate_json(text)
    except ValidationError as error:
        problems = [
            f"  {'.'.join(map(str, item['loc'])) or 'file'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)
        ]
        raise ScriptError("\n".join(problems)) from error


@dataclass(frozen=True)
class ScriptedStages:
    """Plays all four parts: Finder, Verifier, TestWriter and Sandbox."""

    script: Script

    def _about(self, finding: Finding) -> list[ScriptedFinding]:
        """What the file says about the finding and about those merged into it."""
        return [
            item
            for item in self.script.findings
            if item.finding.claim == finding.claim
            or merged_claim(item.finding) in finding.merged_claims
        ]

    async def find(self, change: Change) -> Sequence[FindingDraft]:
        return [item.finding for item in self.script.findings]

    async def verify(self, finding: Finding) -> Verification:
        """The strongest answer: one wrong claim must not take a right one down with it."""
        answers = [item.verification for item in self._about(finding)]
        found = [answer for answer in answers if answer is not None]
        if len(found) < len(answers) and all(a.verdict is not Verdict.UPHELD for a in found):
            raise StageError("the file holds no second check for it")
        return min(found, key=lambda answer: STRONGEST_FIRST.index(answer.verdict))

    async def write_test(
        self, finding: Finding, verification: Verification | None
    ) -> ProofTest | None:
        tested = [item for item in self._about(finding) if item.test is not None]
        tested.sort(key=lambda item: _proof(item) not in DEMONSTRATED)
        return tested[0].test if tested else None

    async def prove(self, finding: Finding, test: ProofTest) -> ProofResult:
        runs = next(item.runs for item in self._about(finding) if item.test == test)
        if runs is None:
            raise StageError("the file holds no test results for it")
        return ProofResult(
            proof=classify(test, runs.on_pr, runs.at_merge_base),
            reason="results read from a file",
            on_pr=runs.on_pr,
            at_merge_base=runs.at_merge_base,
            needs_repair=False,
            log_tail="",
        )


def _proof(item: ScriptedFinding) -> Proof:
    if item.runs is None:
        return Proof.INCONCLUSIVE
    return classify(item.test, item.runs.on_pr, item.runs.at_merge_base)
