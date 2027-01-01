"""From rag-over-sales-spreadsheets at 133be66, tests/test_agent.py, trimmed."""

import asyncio
from types import SimpleNamespace

from xlrag.agent import agent_answer
from xlrag.router import Engine


class ScriptedClient:
    """Replays canned replies and records each request."""

    def __init__(self, replies):
        self.replies, self.requests = list(replies), []
        self.messages = SimpleNamespace(create=self._create)

    async def _create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})
        return self.replies.pop(0)


def tool_call(sql: str):
    block = SimpleNamespace(type="tool_use", name="run_sql", id="tu_1", input={"sql": sql})
    return SimpleNamespace(stop_reason="tool_use", content=[block])


def final(text: str):
    return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


def test_duckdb_error_goes_back_to_the_model(index, con, parsed):
    client = ScriptedClient([tool_call("SELECT revenue FROM orders"),
                             tool_call("SELECT SUM(revenue_usd) AS total FROM orders"),
                             final("Total revenue was 190,592.50 [sql]")])
    engine = Engine(index, con, parsed[2], llm=None)
    answer = asyncio.run(agent_answer(engine, client, "fake-model", "Total revenue?"))
    assert answer.startswith("Total revenue was")
    error_result = client.requests[1]["messages"][-1]["content"][0]
    assert error_result["is_error"] is True
    assert "revenue" in error_result["content"]
