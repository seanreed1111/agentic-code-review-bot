"""What the stages pass to each other. Every model is frozen, and refuses fields it doesn't know.

Impact, Reach, Severity, Outcome, Run, Proof, Verdict and Lane come from the policy sketch in the
research report of December 26, 2026 (review_policy.py, Appendix A). Changed: ``Run`` is frozen
through the shared base class.
"""

from enum import StrEnum
from pathlib import PurePosixPath
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

type Ref = Literal["base", "head"]  # base is always the merge base


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Impact(StrEnum):
    EXPLOIT_OR_DATA_LOSS = "exploit_or_data_loss"
    OUTAGE = "outage"
    WRONG_RESULT = "wrong_result"
    DEGRADED = "degraded"
    CODE_QUALITY = "code_quality"


class Reach(StrEnum):
    NORMAL_USE = "normal_use"
    EDGE_CASE = "edge_case"
    NOT_SHOWN = "not_shown"  # nobody could name an input that gets there


class Severity(StrEnum):
    """Worst first. Code works it out from impact and reach; no model ever picks it."""

    CRITICAL = "critical"
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"


class Verdict(StrEnum):
    UPHELD = "upheld"
    REFUTED = "refuted"  # wrong or intended; must cite what shows it
    UNSURE = "unsure"


class Outcome(StrEnum):
    PASSED = "passed"
    FAILED = "failed"  # the behaviour under test was wrong
    ABSENT = "absent"  # the code under test does not exist in this version
    BROKEN = "broken"  # any other import, fixture, collection or timeout error


class Proof(StrEnum):
    REGRESSION = "regression"  # fails on the pull request, passes at the merge base
    NEW_CODE = "new_code"  # fails on the pull request, and the code is new
    PRE_EXISTING = "pre_existing"  # fails on both for the same reason
    NOT_SHOWN = "not_shown"  # the test passed on the pull request
    FLAKY = "flaky"
    INCONCLUSIVE = "inconclusive"  # the test says nothing about the claim


class Lane(StrEnum):
    ALERT = "alert"
    INLINE = "inline"
    DIGEST = "digest"
    LOG = "log"


class Evidence(Model):
    ref: Ref
    path: str
    line: int = Field(ge=1)
    quote: str  # the text of that line, checked by the gate


class FindingDraft(Model):
    """What the finder returns, in a list."""

    path: str
    line: int = Field(ge=1)  # on the head side
    symbol: str | None  # Class.method or function, None at module level
    claim: str
    trigger: str  # the input or state that sets it off
    impact: Impact
    reach: Reach
    evidence: tuple[Evidence, ...]  # at least the cited line


class Finding(FindingDraft):
    """A draft after the gate, which sets these four."""

    id: str  # f1, f2, ...
    location_is_confirmed: bool
    is_outside_change: bool
    merged_claims: tuple[str, ...]


class Verification(Model):
    verdict: Verdict
    impact: Impact
    reach: Reach
    reason: str
    evidence: tuple[Evidence, ...]


class Expectation(Model):
    """Where the right answer comes from."""

    kind: Literal["docstring", "readme", "type", "issue", "caller", "test"]
    evidence: Evidence


class ProofTest(Model):
    code: str  # one test function and its imports
    test_name: str
    expected_exception: str
    expectation: Expectation | None  # None means only the model says what is right


class Run(Model):
    outcome: Outcome
    exception: str | None = None
    reached_cited_line: bool = False


class ProofResult(Model):
    proof: Proof
    reason: str  # "breaks on import", "Docker isn't there", ...
    on_pr: tuple[Run, ...]
    at_merge_base: Run | None  # None when that run was skipped
    needs_repair: bool
    log_tail: str  # the last 4,000 characters, untrusted


class Label(StrEnum):
    DISPUTED = "Disputed"
    UNPROVEN = "Unproven"
    LOCATION_NOT_CONFIRMED = "Location not confirmed"
    PRE_EXISTING = "Pre-existing"


class Placement(Model):
    """Where a finding is shown, and how. ``policy.place`` decides it."""

    severity: Severity
    lane: Lane
    is_critical: bool  # by the finder's facts or the verifier's; counted only as critical
    is_pinned: bool = False  # on top of the digest, outside the fold
    is_over_inline_cap: bool = False
    labels: tuple[Label, ...] = ()
    question: str | None = None


class ReviewedFinding(Model):
    finding: Finding
    verification: Verification | None  # as it counts: a bad citation has made it unsure
    proof: ProofResult | None
    placement: Placement


class Stage(StrEnum):
    FIND = "find"
    VERIFY = "verify"
    WRITE_TESTS = "write-tests"
    PROVE = "prove"
    REPORT = "report"


class StageStatus(Model):
    stage: Stage
    is_complete: bool
    reason: str | None = None  # why it isn't complete
    spent_usd: float = 0


class SkippedFile(Model):
    path: str
    reason: str


def _folder_inside(path: str) -> str:
    """A folder of the repo in its shortest form, "." for the top."""
    parts = PurePosixPath(path)
    if parts.is_absolute() or ".." in parts.parts:
        raise ValueError("has to be a folder inside the repository")
    if ":" in path or not path.isprintable():
        raise ValueError("can't hold a colon or an invisible character")
    return str(parts)


type Folder = Annotated[str, AfterValidator(_folder_inside)]


class ProjectRule(Model):
    """A folder whose code is tested as one project, for code that no pyproject.toml covers."""

    path: Folder
    import_paths: tuple[Folder, ...] = ()  # inside that folder, and added to Python's path


class RepoRules(Model):
    """A reviewed repo's ``.review-bot.toml``. Data, not settings: always from the merge base."""

    wrong_result_is_critical: bool = False
    projects: tuple[ProjectRule, ...] = ()


class Review(Model):
    merge_base: str
    head: str
    source: str  # where the findings came from
    files_reviewed: int
    files_skipped: tuple[SkippedFile, ...]
    rules_changed: bool  # the pull request edits .review-bot.toml, which has no effect on it
    stages: tuple[StageStatus, ...]
    findings: tuple[ReviewedFinding, ...]

    @property
    def unfinished(self) -> tuple[StageStatus, ...]:
        return tuple(status for status in self.stages if not status.is_complete)
