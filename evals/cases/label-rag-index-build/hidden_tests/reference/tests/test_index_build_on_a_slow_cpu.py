"""From ollama-fda-label-rag at 3e7e8ca, reference/tests/test_indexer.py."""

import asyncio

import httpx2
import pytest

from keyless_rag.indexer import build_index
from keyless_rag.settings import Settings
from keyless_rag.store import MemoryStore
from tests.conftest import EXAMPLOL
from tests.fakes import FakeEmbedder, FakeSource


class FlakyEmbedder(FakeEmbedder):
    """Times out on the first request, then works."""

    failures = 1

    async def embed(self, model: str, texts):  # type: ignore[override]
        if self.failures:
            self.failures -= 1
            raise httpx2.ReadTimeout("slow CPU")
        return await super().embed(model, texts)


async def test_a_timed_out_embedding_request_is_retried(
    examplol_xml: bytes, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(asyncio, "sleep", _no_sleep)
    report = await build_index(
        labels=[EXAMPLOL],
        store=MemoryStore(),
        source=FakeSource(examplol_xml),
        embedder=FlakyEmbedder(),
        settings=settings,
    )
    assert report.indexed == ["examplol"]


async def _no_sleep(_: float) -> None:
    return None
