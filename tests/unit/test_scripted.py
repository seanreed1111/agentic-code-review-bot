import json

import pytest

from review_bot.models import Finding, Outcome, Proof, ProofResult, ProofTest, Run
from review_bot.ports import StageError
from review_bot.scripted import (
    Script,
    ScriptedFinding,
    ScriptedRuns,
    ScriptedSandbox,
    ScriptedStages,
    ScriptError,
    read_script,
)
from tests.repos import cite, draft, finding, generated

FOUND = draft(cite("app.py", 1, "x = 1")).model_dump(mode="json")


@pytest.mark.parametrize(
    ("script", "problem"),
    [
        ([], "file: "),
        ({"findings": [{"finding": FOUND | {"severity": "low"}}]}, "severity: Extra"),
        ({"findings": [{"finding": FOUND | {"impact": "critical"}}]}, "findings.0.finding.impact"),
        ({"findings": [{"finding": FOUND}, {"finding": FOUND}]}, "same claim"),
        ({"findings": [{"finding": FOUND, "runs": {"on_pr": []}}]}, "there is no test"),
    ],
)
def test_a_findings_file_that_cannot_be_used_says_where(script: object, problem: str) -> None:
    with pytest.raises(ScriptError, match=problem):
        read_script(json.dumps(script))


def test_text_that_is_not_json_is_refused() -> None:
    with pytest.raises(ScriptError, match="Invalid JSON"):
        read_script("findings:")


async def test_only_a_test_without_recorded_results_goes_to_the_real_sandbox() -> None:
    asked: list[str] = []

    class Real:
        async def prove(self, finding: Finding, test: ProofTest) -> ProofResult:
            asked.append(finding.claim)
            raise StageError("seen")

    def item(claim: str, runs: ScriptedRuns | None) -> ScriptedFinding:
        found = draft(cite("app.py", 1, "x"), claim=claim)
        return ScriptedFinding(finding=found, test=generated(claim), runs=runs)

    recorded = ScriptedRuns(on_pr=(Run(outcome=Outcome.PASSED),))
    stages = ScriptedStages(Script(findings=(item("old", recorded), item("new", None))))
    assert stages.runs_tests
    sandbox = ScriptedSandbox(stages, Real())
    shown = await sandbox.prove(finding(claim="old"), generated("old"))
    assert shown.proof is Proof.NOT_SHOWN
    with pytest.raises(StageError, match="seen"):
        # The gate took its source away, and it is still the same test.
        await sandbox.prove(finding(claim="new"), generated("new", source=None))
    assert asked == ["new"]
    with pytest.raises(StageError, match="holds no test results"):
        await ScriptedSandbox(stages).prove(finding(claim="new"), generated("new"))
