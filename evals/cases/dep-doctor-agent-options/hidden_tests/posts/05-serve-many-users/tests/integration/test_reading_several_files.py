"""From claude-agent-sdk-walkthrough at abecaf6, posts/05-serve-many-users/tests/integration/test_what_the_agent_can_reach.py."""

import pytest

from tests.integration.conftest import Start
from tests.scripted_api import Block, Body, call, say, tool_results

pytestmark = pytest.mark.anyio


async def test_a_few_ordinary_files_at_once(start: Start) -> None:
    async with start() as service:
        folder = service.root / "workspaces" / "alice" / "shop"
        names = [f"big{number}.txt" for number in range(20)]
        for name in names:
            (folder / name).write_text(
                "some more words in quite a long line of ordinary text\n" * 1400
            )

        def model(body: Body) -> list[Block]:
            results = tool_results(body)
            return (
                [say(str(len(results)))]
                if results
                else [call("Read", file_path=name) for name in names]
            )

        service.api.model = model
        assert await service.alice.answer(await service.alice.start("shop"), "read") == "20"
