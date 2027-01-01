import json

import pytest

from review_bot.scripted import ScriptError, read_script
from tests.repos import cite, draft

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
