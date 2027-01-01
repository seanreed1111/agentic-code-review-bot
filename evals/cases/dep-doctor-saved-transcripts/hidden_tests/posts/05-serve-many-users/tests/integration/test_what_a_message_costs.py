"""From claude-agent-sdk-walkthrough at abecaf6, posts/05-serve-many-users/tests/integration/test_limits.py."""

from typing import Any

import pytest
from claude_agent_sdk import SessionKey, project_key_for_directory

from tests.integration.conftest import Start

pytestmark = pytest.mark.anyio


async def test_a_saved_total_does_not_charge_old_messages_again(start: Start) -> None:
    async with start() as service:
        shop = await service.alice.start("shop")
        first = (await service.alice.ask(shop, "hi")).json()["cost_usd"]
        store = service.parts.transcripts.for_user("alice")
        folder = service.root / "workspaces" / "alice" / "shop"
        key: SessionKey = {"project_key": project_key_for_directory(folder), "session_id": shop}
        total: Any = {  # as the CLI writes it
            "type": "cost-state",
            "sessionId": shop,
            "totalCostUSD": 0.2,
            "totalAPIDuration": 5,
            "totalAPIDurationWithoutRetries": 4,
            "totalToolDuration": 0,
            "totalLinesAdded": 0,
            "totalLinesRemoved": 0,
            "totalDuration": 103,
            "startTime": 1,
            "modelUsage": {},
            "hasUnknownModelCost": False,
        }
        await store.append(key, [total])
        second = (await service.alice.ask(shop, "hi")).json()["cost_usd"]
        assert second == pytest.approx(first)
