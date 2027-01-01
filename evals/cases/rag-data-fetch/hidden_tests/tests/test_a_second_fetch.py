"""Written for this case."""

from pathlib import Path

from rag_source_datasets.fetch import Part, fetch_dataset
from tests.test_agent_access import CATALOG, DATA_ROOT, NoNetwork


async def test_a_second_fetch_keeps_what_is_there(tmp_path: Path) -> None:
    name = "northwind-sales-workbook"
    dataset = CATALOG.datasets[name]
    await fetch_dataset(name, dataset, DATA_ROOT, tmp_path, Part.RAW, NoNetwork())
    files = {path for path in (tmp_path / name / "raw").rglob("*") if path.is_file()}
    assert files
    await fetch_dataset(name, dataset, DATA_ROOT, tmp_path, Part.EVALS, NoNetwork())
    assert all(path.is_file() for path in files)
