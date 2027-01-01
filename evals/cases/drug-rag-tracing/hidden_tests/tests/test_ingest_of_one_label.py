"""Written for this case."""

from drug_rag.index.embed import HashingEmbedder
from drug_rag.index.ingest import ingest
from drug_rag.settings import Settings
from drug_rag.sources.manifest import Manifest, sha256_hex
from tests.test_index import SET_ID, _catalog, _store, _write_label

OTHER_ID = "1f0e0d0c-0b0a-4909-8807-060504030201"


async def test_ingesting_one_label_keeps_the_others(
    settings: Settings, examplol_xml: bytes
) -> None:
    entry = _write_label(settings.data_dir, examplol_xml).entries["examplol"]
    xml = examplol_xml.replace(str(SET_ID).encode(), OTHER_ID.encode())
    assert xml != examplol_xml
    (settings.data_dir / "spl" / "otherol.xml").write_bytes(xml)
    other = {"slug": "otherol", "brand": "Otherol", "set_id": OTHER_ID}
    file = {"path": "spl/otherol.xml", "sha256": sha256_hex(xml)}
    labels = [entry, type(entry).model_validate(entry.model_dump() | other | file)]
    manifest = Manifest(entries={label.slug: label for label in labels})
    catalog, store = _catalog("examplol", "otherol"), _store(settings)
    await ingest(catalog, manifest, settings, HashingEmbedder(), store)
    only = frozenset({"examplol"})
    await ingest(catalog, manifest, settings, HashingEmbedder(), store, only=only)
    assert set(store.info().labels) == {"examplol", "otherol"}
