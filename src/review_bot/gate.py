"""Check what a model cites before anyone acts on it. Plain code, no model.

A cited line counts only if its quote is really there, at most three lines away. A file that
can't be read costs one finding its location, never the other findings. The gate also
merges reports of the same problem, and says which findings are about code outside the change.
"""

from collections.abc import Sequence

from review_bot.models import (
    Evidence,
    Finding,
    FindingDraft,
    ProofTest,
    Reach,
    Verdict,
    Verification,
)
from review_bot.ports import CodeReader
from review_bot.repo.diff import Change

MAX_DRIFT = 3
MOST_REACHABLE_FIRST = tuple(Reach)


async def locate(evidence: Evidence, code: CodeReader) -> Evidence | None:
    """The evidence with its real line number, or None if the quote isn't there."""
    quote = evidence.quote.strip()
    lines = await code.read_lines(evidence.ref, evidence.path)
    if not quote or lines is None:
        return None
    for distance in range(MAX_DRIFT + 1):
        for number in (evidence.line - distance, evidence.line + distance):
            if 1 <= number <= len(lines) and lines[number - 1].strip() == quote:
                return evidence.model_copy(update={"line": number})
    return None


async def check_findings(
    drafts: Sequence[FindingDraft], change: Change, code: CodeReader
) -> tuple[tuple[Finding, ...], list[str]]:
    """Confirm the cited lines, merge duplicates and number what is left.

    The second answer says what couldn't be checked, for the report.
    """
    problems: list[str] = []
    confirmed: list[list[FindingDraft]] = []  # each inner list is one problem, reported n times
    groups: list[tuple[bool, list[FindingDraft]]] = []
    for draft in drafts:
        try:
            checked = await _with_real_lines(draft, code)
        except Exception as error:  # its finding stays, as one without a confirmed location
            checked = None
            problems.append(f"f{len(groups) + 1}: its evidence couldn't be read ({error})")
        if checked is None:
            groups.append((False, [draft]))
            continue
        for group in confirmed:
            if all(_is_same_problem(checked, other) for other in group):
                group.append(checked)
                break
        else:
            confirmed.append([checked])
            groups.append((True, confirmed[-1]))
    findings = tuple(
        _merge(f"f{number}", group, is_confirmed, change)
        for number, (is_confirmed, group) in enumerate(groups, start=1)
    )
    return findings, problems


async def check_verification(verification: Verification, code: CodeReader) -> Verification:
    """An answer that cites nothing, or a line that isn't there, counts as unsure."""
    located = [await locate(evidence, code) for evidence in verification.evidence]
    found = tuple(evidence for evidence in located if evidence is not None)
    if found and len(found) == len(located):
        return verification.model_copy(update={"evidence": found})
    if verification.verdict is Verdict.UNSURE:
        return verification
    reason = (
        f"Said {verification.verdict}, but that doesn't count, because "
        f"{'a line it cites is not there' if located else 'it cites no line'}. "
        f"Its reason: {verification.reason}"
    )
    return verification.model_copy(update={"verdict": Verdict.UNSURE, "reason": reason})


async def check_source(test: ProofTest, code: CodeReader) -> ProofTest:
    """A test whose source for the right answer isn't there counts as one without a source."""
    if test.expectation is None:
        return test
    evidence = await locate(test.expectation.evidence, code)
    source = evidence and test.expectation.model_copy(update={"evidence": evidence})
    return test.model_copy(update={"expectation": source})


async def _with_real_lines(draft: FindingDraft, code: CodeReader) -> FindingDraft | None:
    """The draft with only the evidence that holds, or None if none of it is its own line."""
    located = [await locate(evidence, code) for evidence in draft.evidence]
    kept = tuple(evidence for evidence in located if evidence is not None)
    near = [
        evidence.line
        for evidence in kept
        if (evidence.ref, evidence.path) == ("head", draft.path)
        and abs(evidence.line - draft.line) <= MAX_DRIFT
    ]
    if not near:
        return None
    line = min(near, key=lambda number: abs(number - draft.line))
    return draft.model_copy(update={"line": line, "evidence": kept})


def merged_claim(draft: FindingDraft) -> str:
    """How a finding is kept in the one it was merged into."""
    return f"{draft.claim} (When: {draft.trigger})"


def _is_same_problem(one: FindingDraft, other: FindingDraft) -> bool:
    return (one.path, one.symbol, one.impact) == (other.path, other.symbol, other.impact) and abs(
        one.line - other.line
    ) <= MAX_DRIFT


def _merge(id: str, group: list[FindingDraft], is_confirmed: bool, change: Change) -> Finding:
    """Keep the more severe facts. Impact is the same throughout, so reach decides."""
    kept = min(group, key=lambda draft: MOST_REACHABLE_FIRST.index(draft.reach))
    evidence = tuple(dict.fromkeys(item for draft in group for item in draft.evidence))
    return Finding(
        **kept.model_dump(exclude={"evidence"}),
        evidence=evidence,
        id=id,
        location_is_confirmed=is_confirmed,
        is_outside_change=is_confirmed
        and not change.touches("head", kept.path, kept.line)
        and not any(change.touches(item.ref, item.path, item.line) for item in evidence),
        merged_claims=tuple(merged_claim(draft) for draft in group if draft is not kept),
    )
