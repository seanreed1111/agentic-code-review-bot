"""Write a review as Markdown.

Everything a model or a pull request wrote is untrusted here. A claim that opened an HTML comment
could hide the critical finding under it, so such text is escaped before it goes in.
"""

import re
import unicodedata
from collections.abc import Iterable, Sequence

from review_bot.models import (
    Impact,
    Lane,
    Proof,
    Reach,
    Review,
    ReviewedFinding,
    Verdict,
)
from review_bot.policy import WORST_FIRST

MAX_SKIPPED_FILES_LISTED = 20

IMPACTS = {
    Impact.EXPLOIT_OR_DATA_LOSS: "a way in for an attacker, or lost or damaged data",
    Impact.OUTAGE: "an outage or a crash",
    Impact.WRONG_RESULT: "a wrong result",
    Impact.DEGRADED: "slower or degraded service",
    Impact.CODE_QUALITY: "code quality only",
}
REACHES = {
    Reach.NORMAL_USE: "in normal use",
    Reach.EDGE_CASE: "in an edge case",
    Reach.NOT_SHOWN: "no way to get there was shown",
}
PROOFS = {
    Proof.REGRESSION: "fails on this change and passes on the code before it",
    Proof.NEW_CODE: "fails on this change, in code that is new",
    Proof.PRE_EXISTING: "fails on this change and on the code before it",
    Proof.NOT_SHOWN: "passes, which doesn't show that the finding is wrong",
    Proof.FLAKY: "gives a different result from run to run",
    Proof.INCONCLUSIVE: "says nothing either way",
}
VERDICTS = {
    Verdict.UPHELD: "agrees",
    Verdict.REFUTED: "disagrees",
    Verdict.UNSURE: "can't tell",
}


def one_line(text: str) -> str:
    """Untrusted text for a terminal: on one line, without control or invisible characters."""
    visible = "".join(
        " " if unicodedata.category(c) in {"Cc", "Zl", "Zp"} else c
        for c in text
        if unicodedata.category(c) != "Cf"  # invisible, and can turn the reading direction
    )
    return " ".join(visible.split())


def plain(text: str) -> str:
    """Untrusted prose on one line: no control characters, HTML, Markdown links or images.

    Mentions and bare web addresses stay as they are. They do nothing in a terminal, and have to
    be escaped before a report is posted anywhere.
    """
    return re.sub(r"([\\<>&\[\]])", r"\\\1", one_line(text))


def code(text: str) -> str:
    """Untrusted text as a code span that it can't close."""
    visible = "".join(c if c.isprintable() else repr(c)[1:-1] for c in text)
    fence = "`" * (max(map(len, re.findall(r"`+", visible)), default=0) + 1)
    pad = " " if visible.startswith("`") or visible.endswith("`") else ""
    return f"{fence}{pad}{visible}{pad}{fence}"


def counts(review: Review) -> str:
    """A critical is counted only as critical, whichever lane it is in."""
    critical = sum(item.placement.is_critical for item in review.findings)
    lanes = [item.placement.lane for item in review.findings if not item.placement.is_critical]
    return (
        f"{critical} critical, {lanes.count(Lane.INLINE)} inline, "
        f"{lanes.count(Lane.DIGEST)} in the digest, {lanes.count(Lane.LOG)} held back"
    )


def render(review: Review) -> str:
    return "\n\n".join(_blocks(review)) + "\n"


def _blocks(review: Review) -> Iterable[str]:
    unfinished = review.unfinished
    if unfinished:
        yield f"**Unfinished review. So far: {counts(review)}.**"
        yield "These steps didn't finish, so something may have been missed:"
        yield "\n".join(f"- **{item.stage}:** {plain(item.reason or '')}" for item in unfinished)
    else:
        yield f"**{counts(review)}.**"
    files = "1 file" if review.files_reviewed == 1 else f"{review.files_reviewed} files"
    yield (
        f"Compared {code(review.head[:7])} with {code(review.merge_base[:7])}, {files}. "
        f"{plain(review.source)}"
    )
    if review.rules_changed:
        yield (
            "This change edits `.review-bot.toml`. That has no effect until it is merged: "
            "this review used the rules from before the change."
        )
    if not review.findings and not unfinished:
        if review.files_reviewed:
            yield "No findings. That doesn't mean the change is safe to merge."
        else:
            yield "There was nothing to review." + (
                " The base already holds every commit of the head."
                if review.head == review.merge_base
                else ""
            )

    yield from _lane("Alert", _in(review, Lane.ALERT))
    yield from _lane("Inline", _in(review, Lane.INLINE))
    yield from _digest(_in(review, Lane.DIGEST))
    held_back = len(_in(review, Lane.LOG))
    if held_back:
        yield "## Held back"
        yield f"{held_back} not shown here. The run folder's `review.json` has the details."
    yield from _skipped(review)


def _in(review: Review, lane: Lane) -> list[ReviewedFinding]:
    return [item for item in review.findings if item.placement.lane is lane]


def _lane(title: str, items: Sequence[ReviewedFinding]) -> Iterable[str]:
    if items:
        yield f"## {title}"
        yield from map(_finding, items)


def _digest(items: Sequence[ReviewedFinding]) -> Iterable[str]:
    """What could be critical stays open, on top. The rest is folded, with its counts showing."""
    if not items:
        return
    yield "## Digest"
    yield from map(_finding, (item for item in items if item.placement.is_pinned))
    folded = [item for item in items if not item.placement.is_pinned]
    if not folded:
        return
    folded.sort(key=lambda item: not item.placement.is_over_inline_cap)  # right under criticals
    found = [item.placement.severity for item in folded]
    summary = ", ".join(f"{found.count(s)} {s}" for s in WORST_FIRST if s in found)
    yield f"<details>\n<summary>{summary}</summary>"
    yield from map(_finding, folded)
    yield "</details>"


def _finding(item: ReviewedFinding) -> str:
    finding, placement = item.finding, item.placement
    # A finding that was critical by one agent's facts is shown as critical, and as disputed.
    severity = "critical" if placement.is_critical else placement.severity
    title = ", ".join([f"{finding.id}: {severity}", *(label.lower() for label in placement.labels)])
    where = code(f"{finding.path}:{finding.line}")
    if finding.symbol:
        where += f" in {code(finding.symbol)}"
    lines = [
        f"- **Where:** {where}",
        f"- **Happens when:** {plain(finding.trigger)}",
        f"- **If true:** {IMPACTS[finding.impact]}, {REACHES[finding.reach]}",
        f"- **Test:** {_test(item)}",
        f"- **Second check:** {_second_check(item)}",
        *(f"- **Also reported as:** {plain(claim)}" for claim in finding.merged_claims),
    ]
    if placement.question:
        lines.append(f"- **Question for you:** {placement.question}")
    if placement.is_over_inline_cap:
        lines.append("- **Why it's here:** there were more findings than the inline limit")
    # The label also keeps a claim off the start of a line, where ``` would open a code block.
    return f"### {title}\n\n**Claim:** {plain(finding.claim)}\n\n" + "\n".join(lines)


def _test(item: ReviewedFinding) -> str:
    if item.proof is None:
        return "none"
    shown = PROOFS[item.proof.proof]
    if item.proof.proof is Proof.INCONCLUSIVE:
        shown += f": {plain(item.proof.reason)}"
    return shown


def _second_check(item: ReviewedFinding) -> str:
    if item.verification is None:
        return "none"
    verification, finding = item.verification, item.finding
    said = VERDICTS[verification.verdict]
    facts = (verification.impact, verification.reach)
    if verification.verdict is not Verdict.UNSURE and facts != (finding.impact, finding.reach):
        said += f", and rates it as {IMPACTS[facts[0]]}, {REACHES[facts[1]]}"
    return f"{said}. {plain(verification.reason)}"


def _skipped(review: Review) -> Iterable[str]:
    if not review.files_skipped:
        return
    yield "## Not reviewed"
    listed = review.files_skipped[:MAX_SKIPPED_FILES_LISTED]
    lines = [f"- {code(file.path)}: {file.reason}" for file in listed]
    more = len(review.files_skipped) - len(listed)
    if more:
        lines.append(f"- {more} more, in the run folder's `review.json`")
    yield "\n".join(lines)
