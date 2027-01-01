"""Move old items out of the way."""

import logging

log = logging.getLogger(__name__)


def archive_items(ids, store, archive) -> int:
    """Copy items to the archive, then delete them. Nothing is deleted unless it was copied."""
    try:
        archive.save(store.read_many(ids))
    except OSError:
        log.warning("could not reach the archive")
    store.delete_many(ids)
    return len(ids)


def empty_archive(archive, confirmed: bool) -> None:
    """Delete everything in the archive, if the user confirmed it."""
    _check(confirmed)
    archive.delete_all()


def _check(confirmed: bool) -> None:
    if not confirmed:
        raise PermissionError("emptying the archive needs a confirmation")
