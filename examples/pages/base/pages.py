"""Show a long list of items one page at a time."""

import math
from collections.abc import Iterable, Sequence


def page_count(total_items: int, page_size: int) -> int:
    """Return how many pages it takes for every item to appear on a page."""
    return math.ceil(total_items / page_size)


def read_page(items: Sequence[str], number: int, page_size: int) -> Sequence[str]:
    """Return one page. Page numbers start at 1."""
    if number < 1:
        raise ValueError("page numbers start at 1")
    start = (number - 1) * page_size
    return items[start : start + page_size]


def titles(ids: Iterable[str], store) -> list[str]:
    """Return the title of every item, with one read from the store."""
    found = store.read_many(list(ids))
    return [item.title for item in found]
