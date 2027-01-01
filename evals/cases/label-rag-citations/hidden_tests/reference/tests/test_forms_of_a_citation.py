"""From ollama-fda-label-rag at bd3a35e, reference/tests/test_answer.py, rewritten to go through the public class."""

import pytest

from tests.test_answer import ScriptedModel, make_answerer, reply


@pytest.mark.parametrize("cited", ["P1", "[P1.1]", "p1.1"])
async def test_a_passage_level_or_bracketed_citation_still_resolves(cited: str) -> None:
    model = ScriptedModel(reply(("Take it as soon as possible on the same day.", [cited])))
    answer = await (await make_answerer(model)).answer("Eliquis missed dose?")
    assert answer.status == "answered" and answer.attempts == 1
    assert answer.sentences[0].citations[0].paragraph_id == "P1.1"
