"""Written for this case."""

import pytest

from tests.integration.conftest import Start

pytestmark = pytest.mark.anyio


async def test_an_api_error_frees_the_conversation_and_its_place(start: Start) -> None:
    async with start(lambda body: 400, max_parallel=1, max_parallel_per_user=1) as service:
        shop, blog = await service.alice.start("shop"), await service.bob.start("blog")
        first = await service.alice.ask(shop, "hi")
        second = await service.bob.ask(blog, "hi")
        assert (first.status_code, second.status_code) == (502, 502)
