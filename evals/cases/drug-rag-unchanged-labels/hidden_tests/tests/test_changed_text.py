"""From rag-drug-prescribing-info at b4f6e90, tests/test_index.py."""

from drug_rag.index.ingest import ingest
from drug_rag.index.search import search
from drug_rag.settings import Settings
from tests.test_index import CountingEmbedder, _catalog, _store, _write_label
from tests.test_index import settings as settings


async def test_rerun_reembeds_when_chunk_text_changes(
    settings: Settings, examplol_xml: bytes
) -> None:
    manifest = _write_label(settings.data_dir, examplol_xml)
    embedder = CountingEmbedder()
    store = _store(settings)
    await ingest(_catalog("examplol"), manifest, settings, embedder, store)

    edited = examplol_xml.replace(b"Bleeding Risk", b"Bleeding Hazard")
    assert edited != examplol_xml
    manifest = _write_label(settings.data_dir, edited)  # same version, new text
    report = await ingest(_catalog("examplol"), manifest, settings, embedder, store)
    assert report.embedded
    hits = await search("bleeding hazard", embedder, store, k=1)
    assert "5.1 Bleeding Hazard" in hits[0].text
