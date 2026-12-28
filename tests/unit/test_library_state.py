"""Formatting differences must not hide meaningful changes or rewrite evidence."""

import pytest

from libsync.library_state import _values


@pytest.mark.parametrize(
    "field,raw,expected",
    [
        ("trackNumber", "01/12", "1"),
        ("trackNumber", "1", "1"),
        ("trackNumber", "002 / 10", "2"),
        ("trackNumber", "A01", "A01"),
        ("trackNumber", "0/10", None),
        ("year", "20210820", "2021"),
        ("year", "2019-08", "2019"),
        ("year", "2005/06/18", "2005"),
        ("year", "20210229", "20210229"),
        ("year", "1978", "1978"),
        ("title", "  Cafe\u0301  Club ", "Café Club"),
        ("artist", "mixed Case", "mixed Case"),
        ("rating", "0", None),
    ],
)
def test_shared_field_comparison(field, raw, expected):
    source = {field: raw}
    assert dict(_values(source)).get(field) == expected
    assert source == {field: raw}
