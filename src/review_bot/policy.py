"""Decide what one finding is worth: how bad, how sure, and where it is shown.

The model reports facts and this module decides, so text in a pull request can't argue with it.
A critical finding never ends up in the log, whatever the other answers are.

``rate``, ``classify`` and ``choose_lane`` come from the policy sketch in the research report of
December 26, 2026 (review_policy.py, Appendix A). Changed: the one-repo exception in ``rate``,
``classify`` takes the ProofTest and may have no run at the merge base, and no trial fix.
``place`` adds the plan's four rules.
"""

from collections.abc import Sequence

from review_bot.models import (
    Finding,
    Impact,
    Label,
    Lane,
    Outcome,
    Placement,
    Proof,
    ProofTest,
    Reach,
    RepoRules,
    ReviewedFinding,
    Run,
    Severity,
    Verdict,
    Verification,
)

DEMONSTRATED = frozenset({Proof.REGRESSION, Proof.NEW_CODE, Proof.PRE_EXISTING})
WORST_FIRST = tuple(Severity)


def can_be_critical(impact: Impact, rules: RepoRules) -> bool:
    return impact in (Impact.EXPLOIT_OR_DATA_LOSS, Impact.OUTAGE) or (
        impact is Impact.WRONG_RESULT and rules.wrong_result_is_critical
    )


def rate(impact: Impact, reach: Reach, rules: RepoRules) -> Severity:
    """Turn two factual answers into a severity. The model never picks the label."""
    if can_be_critical(impact, rules):
        return Severity.HIGH if reach is Reach.NOT_SHOWN else Severity.CRITICAL
    if impact is Impact.WRONG_RESULT:
        return {
            Reach.NORMAL_USE: Severity.HIGH,
            Reach.EDGE_CASE: Severity.MEDIUM,
            Reach.NOT_SHOWN: Severity.LOW,
        }[reach]
    if impact is Impact.DEGRADED and reach is Reach.NORMAL_USE:
        return Severity.MEDIUM
    return Severity.LOW


def fails_as_claimed(test: ProofTest, run: Run) -> bool:
    """It failed in the test itself, with the error the test names, after running the cited code."""
    return (
        run.outcome is Outcome.FAILED
        and run.exception == test.expected_exception
        and run.reached_cited_line
    )


def classify(test: ProofTest | None, on_pr: Sequence[Run], at_merge_base: Run | None) -> Proof:
    """Say what the generated test showed. ``on_pr`` holds several runs of one test."""
    if test is None or not on_pr:
        return Proof.INCONCLUSIVE
    if len({(run.outcome, run.exception) for run in on_pr}) > 1:
        return Proof.FLAKY
    if on_pr[0].outcome is Outcome.PASSED:
        return Proof.NOT_SHOWN
    if at_merge_base is None or not all(fails_as_claimed(test, run) for run in on_pr):
        return Proof.INCONCLUSIVE
    if at_merge_base.outcome is Outcome.PASSED:
        return Proof.REGRESSION
    if test.expectation is None:
        return Proof.INCONCLUSIVE  # nothing but the model says what is right
    if at_merge_base.outcome is Outcome.ABSENT:
        return Proof.NEW_CODE
    if fails_as_claimed(test, at_merge_base):
        return Proof.PRE_EXISTING
    return Proof.INCONCLUSIVE


def choose_lane(severity: Severity, proof: Proof, verdict: Verdict) -> Lane:
    """The worse the damage, the less proof a finding needs to be seen."""
    demonstrated = proof in DEMONSTRATED
    upheld = verdict is Verdict.UPHELD
    if severity is Severity.CRITICAL:  # never logged out of sight
        return Lane.ALERT if demonstrated or upheld else Lane.DIGEST
    if verdict is Verdict.REFUTED:  # a failing test keeps a disputed finding visible
        return Lane.DIGEST if demonstrated else Lane.LOG
    if severity is Severity.LOW or proof is Proof.PRE_EXISTING:
        return Lane.DIGEST if demonstrated or upheld else Lane.LOG
    if severity is Severity.HIGH:
        return Lane.INLINE if demonstrated or upheld else Lane.DIGEST
    if demonstrated:
        return Lane.INLINE
    return Lane.DIGEST if upheld else Lane.LOG


def severities(
    finding: Finding, verification: Verification | None, rules: RepoRules
) -> tuple[Severity, Severity]:
    """The severity by the finder's facts, and the one that counts after the verifier's."""
    by_finder = rate(finding.impact, finding.reach, rules)
    if verification is None or verification.verdict is Verdict.UNSURE:
        return by_finder, by_finder
    return by_finder, rate(verification.impact, verification.reach, rules)


def gets_a_test(finding: Finding, verification: Verification | None, rules: RepoRules) -> bool:
    """Critical by either agent's facts, even if refuted, or high and not refuted."""
    if not finding.location_is_confirmed:
        return False
    by_finder, severity = severities(finding, verification, rules)
    if Severity.CRITICAL in (by_finder, severity):
        return True
    refuted = verification is not None and verification.verdict is Verdict.REFUTED
    return severity is Severity.HIGH and not refuted


def place(
    finding: Finding, verification: Verification | None, proof: Proof, rules: RepoRules
) -> Placement:
    """Pick the lane, then apply the plan's rules on top of ``choose_lane``."""
    if not finding.location_is_confirmed:
        return _place_without_location(finding, rules)

    verdict = Verdict.UNSURE if verification is None else verification.verdict
    by_finder, severity = severities(finding, verification, rules)
    lane = choose_lane(severity, proof, verdict)
    if lane is Lane.INLINE and finding.is_outside_change:
        lane = Lane.DIGEST
    was_lowered = by_finder is Severity.CRITICAL and severity is not Severity.CRITICAL
    if was_lowered:  # the verifier can change a severity, not bury a critical
        lane = Lane.DIGEST

    is_critical = Severity.CRITICAL in (by_finder, severity)
    is_disputed = was_lowered or verdict is Verdict.REFUTED
    labels = []
    if is_disputed:
        labels.append(Label.DISPUTED)
    if proof not in DEMONSTRATED:
        labels.append(Label.UNPROVEN)
    if finding.is_outside_change or proof is Proof.PRE_EXISTING:
        labels.append(Label.PRE_EXISTING)
    question = None
    if is_critical and is_disputed and proof is Proof.REGRESSION:
        question = "A test passes on the code before this change and fails after it. Is that meant?"
    elif is_critical and is_disputed and proof in DEMONSTRATED:
        question = "A test shows this, and the second check disputes it. Is it meant to work so?"
    return Placement(
        severity=severity,
        lane=lane,
        is_critical=is_critical,
        is_pinned=is_critical and lane is Lane.DIGEST,
        labels=tuple(labels),
        question=question,
    )


def _place_without_location(finding: Finding, rules: RepoRules) -> Placement:
    """A bad citation costs volume, not visibility: what could be critical stays in view."""
    severity = rate(finding.impact, finding.reach, rules)
    is_pinned = can_be_critical(finding.impact, rules)
    return Placement(
        severity=severity,
        lane=Lane.DIGEST if is_pinned else Lane.LOG,
        is_critical=severity is Severity.CRITICAL,
        is_pinned=is_pinned,
        labels=(Label.LOCATION_NOT_CONFIRMED,),
    )


def _worst_first(item: ReviewedFinding) -> tuple[bool, int, bool]:
    unproven = item.proof is None or item.proof.proof not in DEMONSTRATED
    return (
        not item.placement.is_critical,
        WORST_FIRST.index(item.placement.severity),
        unproven,
    )


def arrange(items: Sequence[ReviewedFinding], inline_cap: int) -> tuple[ReviewedFinding, ...]:
    """Sort worst first, and move what is over the inline limit to the digest."""
    arranged: list[ReviewedFinding] = []
    inline = 0
    for item in sorted(items, key=_worst_first):
        if item.placement.lane is Lane.INLINE:
            inline += 1
            if inline > inline_cap:
                moved = {"lane": Lane.DIGEST, "is_over_inline_cap": True}
                placement = item.placement.model_copy(update=moved)
                item = item.model_copy(update={"placement": placement})
        arranged.append(item)
    return tuple(arranged)
