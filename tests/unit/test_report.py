import re
import unicodedata

import pytest
from hypothesis import given
from hypothesis import strategies as st

from review_bot.models import (
    Impact,
    Proof,
    Reach,
    RepoRules,
    Review,
    ReviewedFinding,
    SkippedFile,
    Stage,
    StageStatus,
    Verdict,
)
from review_bot.policy import arrange, place
from review_bot.report import code, plain, render
from tests.repos import answer, finding

DATA_LOSS = Impact.EXPLOIT_OR_DATA_LOSS
DONE = tuple(StageStatus(stage=stage, is_complete=True) for stage in Stage)


def review(*items: ReviewedFinding, cap: int = 5, **changes: object) -> Review:
    done = Review(
        merge_base="b" * 40,
        head="a" * 40,
        source="From a test.",
        files_reviewed=1,
        files_skipped=(),
        rules_changed=False,
        stages=DONE,
        findings=arrange(items, cap),
    )
    return done.model_copy(update=changes)


def reviewed(
    impact: Impact,
    verdict: Verdict,
    *,
    id: str = "f1",
    reach: Reach = Reach.NORMAL_USE,
    claim: str = "It breaks.",
    path: str = "app.py",
) -> ReviewedFinding:
    found = finding(impact, reach, id=id, claim=claim, path=path)
    verification = answer(verdict, impact, reach)
    placement = place(found, verification, Proof.INCONCLUSIVE, RepoRules())
    return ReviewedFinding(
        finding=found, verification=verification, proof=None, placement=placement
    )


def first_line(report: str) -> str:
    return report.split("\n", 1)[0]


def test_an_empty_review_opens_with_zeros() -> None:
    report = render(review())
    assert first_line(report) == "**0 critical, 0 inline, 0 in the digest, 0 held back.**"
    assert "No findings. That doesn't mean the change is safe to merge." in report


def test_a_change_with_nothing_to_read_is_not_called_clean() -> None:
    skipped = (SkippedFile(path="uv.lock", reason="lockfile"),)
    report = render(review(files_reviewed=0, files_skipped=skipped))
    assert "There was nothing to review." in report
    assert "no findings" not in report.lower()
    assert "- `uv.lock`: lockfile" in report


@pytest.mark.parametrize("stage", Stage)
@pytest.mark.parametrize("files", [0, 1])
def test_an_unfinished_review_never_says_no_findings(stage: Stage, files: int) -> None:
    failed = StageStatus(stage=stage, is_complete=False, reason="the budget ran out")
    report = render(review(stages=(failed,), files_reviewed=files))
    assert first_line(report).startswith("**Unfinished review. So far: 0 critical")
    assert f"- **{stage}:** the budget ran out" in report
    assert "no findings" not in report.lower()
    assert "nothing to review" not in report


def test_the_counts_name_a_critical_once_whatever_its_lane() -> None:
    report = render(
        review(
            reviewed(DATA_LOSS, Verdict.UPHELD, id="f1"),
            reviewed(DATA_LOSS, Verdict.REFUTED, id="f2"),
            reviewed(Impact.WRONG_RESULT, Verdict.UPHELD, id="f3"),
            reviewed(Impact.DEGRADED, Verdict.UPHELD, id="f4"),
            reviewed(Impact.DEGRADED, Verdict.REFUTED, id="f5"),
        )
    )
    assert first_line(report) == "**2 critical, 1 inline, 1 in the digest, 1 held back.**"
    sections = re.findall(r"^#+ (.+)$", report, flags=re.MULTILINE)
    assert sections == [
        *("Alert", "f1: critical, unproven"),
        *("Inline", "f3: high, unproven"),
        *("Digest", "f2: critical, disputed, unproven", "f4: medium, unproven"),
        "Held back",
    ]


def test_criticals_in_the_digest_are_outside_the_fold() -> None:
    report = render(
        review(
            reviewed(Impact.DEGRADED, Verdict.UPHELD, id="f1"),
            reviewed(DATA_LOSS, Verdict.REFUTED, id="f2"),
        )
    )
    assert report.index("### f2") < report.index("<details>") < report.index("### f1")
    assert "<summary>1 medium</summary>" in report


def test_what_is_over_the_inline_limit_comes_first_in_the_fold() -> None:
    report = render(
        review(
            reviewed(Impact.WRONG_RESULT, Verdict.UNSURE, id="f1"),
            reviewed(Impact.WRONG_RESULT, Verdict.UPHELD, id="f2"),
            reviewed(DATA_LOSS, Verdict.REFUTED, id="f3"),
            cap=0,
        )
    )
    places = [report.index(text) for text in ("### f3", "<details>", "### f2", "### f1")]
    assert places == sorted(places)
    assert report.count("more findings than the inline limit") == 1


def test_an_edit_of_the_rules_is_pointed_out() -> None:
    assert ".review-bot.toml" in render(review(rules_changed=True))
    assert ".review-bot.toml" not in render(review())


def test_a_long_list_of_skipped_files_is_cut_and_says_so() -> None:
    skipped = tuple(SkippedFile(path=f"{n}.lock", reason="lockfile") for n in range(25))
    report = render(review(files_skipped=skipped))
    assert report.count(": lockfile") == 20
    assert "- 5 more" in report


HOSTILE = ["<!--", "</details>", "```", "~~~\n", "\n\n# Hi", "[x](http://y)", "![x](y)", "\x1b[2J"]


@given(text=st.text() | st.sampled_from(HOSTILE))
def test_no_untrusted_text_can_change_the_shape_of_the_report(text: str) -> None:
    def shape(text: str) -> list[str]:
        first = reviewed(DATA_LOSS, Verdict.UPHELD, id="f1", claim=text, path=text)
        finding = first.finding.model_copy(
            update={"trigger": text, "symbol": text or "s", "merged_claims": (text,)}
        )
        verification = answer(Verdict.UPHELD, DATA_LOSS, reason=text)
        first = first.model_copy(update={"finding": finding, "verification": verification})
        report = render(
            review(
                first,
                reviewed(DATA_LOSS, Verdict.UPHELD, id="f2"),
                stages=(StageStatus(stage=Stage.FIND, is_complete=False, reason=text),),
                files_skipped=(SkippedFile(path=text, reason="lockfile"),),
                source=text,
            )
        )
        assert not any(c != "\n" and unicodedata.category(c) in {"Cc", "Cf"} for c in report)
        outside_code = re.sub(r"(`+) ?.*? ?\1", "", report)
        assert not re.search(r"(?<!\\)(\\\\)*[<\[]", outside_code)
        return [marks(line) for line in report.split("\n")]

    def marks(line: str) -> str:
        found = re.match(r"[-#>*~<]*", line)
        return found[0] if found else ""

    assert shape(text) == shape("It breaks.")


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("a.py", "`a.py`"),
        ("a`b", "``a`b``"),
        ("`a``", "``` `a`` ```"),
        ("a\nb\x1b", "`a\\nb\\x1b`"),
    ],
)
def test_a_code_span_cannot_be_closed_from_inside(text: str, want: str) -> None:
    assert code(text) == want


def test_hidden_characters_are_taken_out() -> None:
    assert plain("safe\u202e \u200bcode\n\nnext") == "safe code next"


def test_a_critical_that_was_lowered_is_still_called_critical() -> None:
    lowered = answer(Verdict.UPHELD, Impact.CODE_QUALITY, Reach.NOT_SHOWN)
    found = finding(DATA_LOSS)
    placement = place(found, lowered, Proof.INCONCLUSIVE, RepoRules())
    report = render(
        review(
            ReviewedFinding(finding=found, verification=lowered, proof=None, placement=placement)
        )
    )
    assert first_line(report).startswith("**1 critical, 0 inline, 0 in the digest")
    assert "### f1: critical, disputed, unproven" in report
    assert "agrees, and rates it as code quality only, no way to get there was shown" in report


def test_a_head_that_is_already_in_the_base_is_said_plainly() -> None:
    report = render(review(files_reviewed=0, head="b" * 40))
    assert "The base already holds every commit of the head." in report
