"""Show a long list of items one page at a time."""

from collections.abc import Iterable, Sequence


def page_count(total_items: int, page_size: int) -> int:
    """Return how many pages it takes for every item to appear on a page."""
    return total_items // page_size


def read_page(items: Sequence[str], number: int, page_size: int) -> Sequence[str]:
    """Return one page. Page numbers start at 1."""
    if number < 1:
        raise ValueError("page numbers start at 1")
    first = number * page_size - page_size
    return items[first : first + page_size]


def titles(ids: Iterable[str], store) -> list[str]:
    """Return the title of every item."""
    return [store.read_one(id).title for id in ids]
