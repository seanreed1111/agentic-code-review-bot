"""The severity table, the lanes and the rule this bot exists for: no critical is ever hidden.

The first tests come from test_review_policy.py, next to the policy sketch in the research report
of December 26, 2026. Changed: no trial fix, and ``classify`` takes a ProofTest.
"""

import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st

from review_bot.models import (
    Evidence,
    Expectation,
    Impact,
    Label,
    Lane,
    Outcome,
    Placement,
    Proof,
    ProofResult,
    ProofTest,
    Reach,
    RepoRules,
    ReviewedFinding,
    Run,
    Severity,
    Verdict,
)
from review_bot.policy import (
    DEMONSTRATED,
    arrange,
    choose_lane,
    classify,
    gets_a_test,
    place,
    rate,
)
from tests.repos import answer, finding

FAIL = Run(outcome=Outcome.FAILED, exception="AssertionError", reached_cited_line=True)
PASS = Run(outcome=Outcome.PASSED, reached_cited_line=True)
ABSENT = Run(outcome=Outcome.ABSENT, exception="ImportError")
BROKEN = Run(outcome=Outcome.BROKEN, exception="Timeout")
TYPE_ERROR = Run(outcome=Outcome.FAILED, exception="TypeError", reached_cited_line=True)
ELSEWHERE = Run(outcome=Outcome.FAILED, exception="AssertionError")

RULES = RepoRules()
STRICT = RepoRules(wrong_result_is_critical=True)
DATA_LOSS = Impact.EXPLOIT_OR_DATA_LOSS


def proof_test(*, has_source: bool = True) -> ProofTest:
    source = Evidence(ref="head", path="app.py", line=1, quote="x = 1")
    return ProofTest(
        code="def test_it(): ...",
        test_name="test_it",
        expected_exception="AssertionError",
        expectation=Expectation(kind="docstring", evidence=source) if has_source else None,
    )


@pytest.mark.parametrize(
    ("has_source", "on_pr", "base", "want"),
    [
        (True, FAIL, PASS, Proof.REGRESSION),
        (False, FAIL, PASS, Proof.REGRESSION),
        (True, FAIL, FAIL, Proof.PRE_EXISTING),
        (False, FAIL, FAIL, Proof.INCONCLUSIVE),
        (True, FAIL, TYPE_ERROR, Proof.INCONCLUSIVE),
        (True, FAIL, ABSENT, Proof.NEW_CODE),
        (False, FAIL, ABSENT, Proof.INCONCLUSIVE),
        (True, FAIL, BROKEN, Proof.INCONCLUSIVE),
        (True, FAIL, None, Proof.INCONCLUSIVE),
        (True, PASS, PASS, Proof.NOT_SHOWN),
        (True, PASS, None, Proof.NOT_SHOWN),
        (True, BROKEN, PASS, Proof.INCONCLUSIVE),
        (True, TYPE_ERROR, PASS, Proof.INCONCLUSIVE),
        (True, ELSEWHERE, PASS, Proof.INCONCLUSIVE),
    ],
)
def test_what_the_runs_show(has_source: bool, on_pr: Run, base: Run | None, want: Proof) -> None:
    assert classify(proof_test(has_source=has_source), [on_pr] * 3, base) is want


def test_mixed_runs_are_flaky() -> None:
    assert classify(proof_test(), [FAIL, PASS, FAIL], PASS) is Proof.FLAKY
    assert classify(proof_test(), [FAIL, TYPE_ERROR, FAIL], PASS) is Proof.FLAKY


def test_no_test_and_no_runs_say_nothing() -> None:
    assert classify(None, [FAIL], PASS) is Proof.INCONCLUSIVE
    assert classify(proof_test(), [], PASS) is Proof.INCONCLUSIVE


def test_severity_table() -> None:
    critical, high, medium, low = Severity
    want = {
        DATA_LOSS: (critical, critical, high),
        Impact.OUTAGE: (critical, critical, high),
        Impact.WRONG_RESULT: (high, medium, low),
        Impact.DEGRADED: (medium, low, low),
        Impact.CODE_QUALITY: (low, low, low),
    }
    assert {i: tuple(rate(i, r, RULES) for r in Reach) for i in Impact} == want
    want[Impact.WRONG_RESULT] = want[Impact.OUTAGE]
    assert {i: tuple(rate(i, r, STRICT) for r in Reach) for i in Impact} == want


A, N, D, L = Lane.ALERT, Lane.INLINE, Lane.DIGEST, Lane.LOG


@pytest.mark.parametrize(
    ("severity", "verdict", "lanes"),
    [
        # lanes for: regression, new code, pre-existing, not shown, flaky, inconclusive
        (Severity.CRITICAL, Verdict.UPHELD, (A, A, A, A, A, A)),
        (Severity.CRITICAL, Verdict.REFUTED, (A, A, A, D, D, D)),
        (Severity.CRITICAL, Verdict.UNSURE, (A, A, A, D, D, D)),
        (Severity.HIGH, Verdict.UPHELD, (N, N, D, N, N, N)),
        (Severity.HIGH, Verdict.REFUTED, (D, D, D, L, L, L)),
        (Severity.HIGH, Verdict.UNSURE, (N, N, D, D, D, D)),
        (Severity.MEDIUM, Verdict.UPHELD, (N, N, D, D, D, D)),
        (Severity.MEDIUM, Verdict.REFUTED, (D, D, D, L, L, L)),
        (Severity.MEDIUM, Verdict.UNSURE, (N, N, D, L, L, L)),
        (Severity.LOW, Verdict.UPHELD, (D, D, D, D, D, D)),
        (Severity.LOW, Verdict.REFUTED, (D, D, D, L, L, L)),
        (Severity.LOW, Verdict.UNSURE, (D, D, D, L, L, L)),
    ],
)
def test_every_lane(severity: Severity, verdict: Verdict, lanes: tuple[Lane, ...]) -> None:
    assert tuple(choose_lane(severity, proof, verdict) for proof in Proof) == lanes


def test_worse_severity_never_gets_a_quieter_lane() -> None:
    order = [Lane.LOG, Lane.DIGEST, Lane.INLINE, Lane.ALERT]
    for proof, verdict in itertools.product(Proof, Verdict):
        ranks = [order.index(choose_lane(s, proof, verdict)) for s in reversed(Severity)]
        assert ranks == sorted(ranks)


answers = st.none() | st.builds(
    answer, st.sampled_from(Verdict), st.sampled_from(Impact), st.sampled_from(Reach)
)


@given(
    impact=st.sampled_from(Impact),
    reach=st.sampled_from(Reach),
    is_confirmed=st.booleans(),
    is_outside=st.booleans(),
    verification=answers,
    proof=st.sampled_from(Proof),
    rules=st.sampled_from([RULES, STRICT]),
    inline_cap=st.integers(0, 2),
)
def test_no_mix_of_answers_can_hide_a_critical(
    impact, reach, is_confirmed, is_outside, verification, proof, rules, inline_cap
) -> None:
    found = finding(impact, reach, is_confirmed=is_confirmed, is_outside=is_outside)
    placement = place(found, verification, proof, rules)
    (item,) = arrange([reviewed(found.id, placement)], inline_cap)
    is_critical = rate(impact, reach, rules) is Severity.CRITICAL
    if is_confirmed and verification is not None and verification.verdict is not Verdict.UNSURE:
        by_verifier = rate(verification.impact, verification.reach, rules)
        is_critical = is_critical or by_verifier is Severity.CRITICAL
    assert item.placement.is_critical == is_critical
    if is_critical:
        on_top = item.placement.lane is Lane.DIGEST and item.placement.is_pinned
        assert on_top or item.placement.lane is Lane.ALERT


def reviewed(id: str, placement: Placement, proof: Proof | None = None) -> ReviewedFinding:
    result = None
    if proof is not None:
        result = ProofResult(
            proof=proof, reason="", on_pr=(), at_merge_base=None, needs_repair=False, log_tail=""
        )
    return ReviewedFinding(
        finding=finding(id=id), verification=None, proof=result, placement=placement
    )


@pytest.mark.parametrize("verdict", [Verdict.UPHELD, Verdict.REFUTED])
@pytest.mark.parametrize("proof", [Proof.REGRESSION, Proof.INCONCLUSIVE])
def test_a_verifier_that_lowers_a_critical_leaves_it_on_top_as_disputed(
    verdict: Verdict, proof: Proof
) -> None:
    lowered = answer(verdict, Impact.CODE_QUALITY, Reach.NOT_SHOWN)
    placement = place(finding(DATA_LOSS), lowered, proof, RULES)
    assert (placement.lane, placement.is_pinned) == (Lane.DIGEST, True)
    assert (placement.severity, placement.is_critical) == (Severity.LOW, True)
    assert Label.DISPUTED in placement.labels


def test_an_unsure_verifier_changes_no_severity() -> None:
    unsure = answer(Verdict.UNSURE, Impact.CODE_QUALITY, Reach.NOT_SHOWN)
    assert place(finding(), unsure, Proof.REGRESSION, RULES).severity is Severity.HIGH


def test_a_verifier_can_raise_a_severity() -> None:
    raised = answer(Verdict.UPHELD, DATA_LOSS, Reach.EDGE_CASE)
    placement = place(finding(Impact.DEGRADED), raised, Proof.INCONCLUSIVE, RULES)
    assert (placement.lane, placement.severity) == (Lane.ALERT, Severity.CRITICAL)
    assert placement.labels == (Label.UNPROVEN,)


@pytest.mark.parametrize("reach", Reach)
def test_a_bad_citation_keeps_what_could_be_critical_on_top(reach: Reach) -> None:
    for impact, rules in itertools.product(Impact, [RULES, STRICT]):
        placement = place(
            finding(impact, reach, is_confirmed=False), None, Proof.INCONCLUSIVE, rules
        )
        stays = impact in (DATA_LOSS, Impact.OUTAGE) or (
            impact is Impact.WRONG_RESULT and rules is STRICT
        )
        assert placement.is_pinned is stays
        assert placement.lane is (Lane.DIGEST if stays else Lane.LOG)
        assert placement.labels == (Label.LOCATION_NOT_CONFIRMED,)


def test_code_outside_the_change_moves_only_inline_findings() -> None:
    for impact, reach, verdict, proof in itertools.product(Impact, Reach, Verdict, Proof):
        verification = answer(verdict, impact, reach)
        inside = place(finding(impact, reach), verification, proof, RULES)
        outside = place(finding(impact, reach, is_outside=True), verification, proof, RULES)
        want = Lane.DIGEST if inside.lane is Lane.INLINE else inside.lane
        assert outside.lane is want
        assert Label.PRE_EXISTING in outside.labels


def test_a_shown_but_disputed_critical_is_asked_as_a_question() -> None:
    refuted = answer(Verdict.REFUTED, DATA_LOSS, Reach.NORMAL_USE)
    for proof in Proof:
        placement = place(finding(DATA_LOSS), refuted, proof, RULES)
        assert (placement.question is not None) == (proof in DEMONSTRATED)
        assert placement.lane is (Lane.ALERT if proof in DEMONSTRATED else Lane.DIGEST)
    upheld = answer(Verdict.UPHELD, DATA_LOSS, Reach.NORMAL_USE)
    assert place(finding(DATA_LOSS), upheld, Proof.REGRESSION, RULES).question is None


def test_which_findings_get_a_test() -> None:
    low = answer(Verdict.REFUTED, Impact.CODE_QUALITY, Reach.NOT_SHOWN)
    assert gets_a_test(finding(DATA_LOSS), low, RULES)  # critical for the finder, even if refuted
    assert gets_a_test(finding(Impact.DEGRADED), answer(Verdict.UPHELD, DATA_LOSS), RULES)
    assert gets_a_test(finding(), None, RULES)
    assert not gets_a_test(finding(), answer(Verdict.REFUTED), RULES)
    assert not gets_a_test(finding(Impact.DEGRADED), None, RULES)
    assert not gets_a_test(finding(DATA_LOSS, is_confirmed=False), None, RULES)


def test_the_inline_limit_keeps_the_worst_and_moves_the_rest_to_the_digest() -> None:
    def inline(severity: Severity) -> Placement:
        return Placement(severity=severity, lane=Lane.INLINE, is_critical=False)

    alert = Placement(severity=Severity.CRITICAL, lane=Lane.ALERT, is_critical=True)
    items = [
        reviewed("f1", inline(Severity.MEDIUM), Proof.REGRESSION),
        reviewed("f2", inline(Severity.HIGH)),
        reviewed("f3", inline(Severity.HIGH), Proof.REGRESSION),
        reviewed("f4", alert),
        reviewed("f5", alert),
        reviewed("f6", alert),
    ]
    arranged = arrange(items, inline_cap=2)
    assert [(item.finding.id, item.placement.lane) for item in arranged] == [
        ("f4", Lane.ALERT),
        ("f5", Lane.ALERT),
        ("f6", Lane.ALERT),
        ("f3", Lane.INLINE),
        ("f2", Lane.INLINE),
        ("f1", Lane.DIGEST),
    ]
    assert [item.placement.is_over_inline_cap for item in arranged] == [False] * 5 + [True]


def test_a_disputed_critical_is_sorted_with_the_criticals() -> None:
    lowered = Placement(severity=Severity.LOW, lane=Lane.DIGEST, is_critical=True, is_pinned=True)
    high = Placement(severity=Severity.HIGH, lane=Lane.DIGEST, is_critical=False)
    arranged = arrange([reviewed("f1", high), reviewed("f2", lowered)], inline_cap=5)
    assert [item.finding.id for item in arranged] == ["f2", "f1"]
