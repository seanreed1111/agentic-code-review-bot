"""From rag-over-sales-spreadsheets at 133be66, tests/test_value_hints.py, trimmed."""

from xlrag.sql import value_hints


def test_pacific_northwest_is_not_the_north_region(con, parsed, embedder):
    got = value_hints("What was Pacific Northwest revenue in Q3?", con, parsed[2], embedder)
    assert not any("'North'" in h for h in got)


def test_lowest_is_not_the_west_region(con, parsed, embedder):
    got = value_hints("Which region had the lowest Q4 sales?", con, parsed[2], embedder)
    assert not any("'West'" in h for h in got)
