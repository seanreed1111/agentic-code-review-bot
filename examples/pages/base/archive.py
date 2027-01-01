"""Move old items out of the way."""


def archive_items(ids, store, archive) -> int:
    """Copy items to the archive, then delete them. Nothing is deleted unless it was copied."""
    archive.save(store.read_many(ids))
    store.delete_many(ids)
    return len(ids)


def empty_archive(archive, confirmed: bool) -> None:
    """Delete everything in the archive, if the user confirmed it."""
    if not confirmed:
        raise PermissionError("emptying the archive needs a confirmation")
    archive.delete_all()
