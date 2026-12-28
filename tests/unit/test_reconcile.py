import pytest

from libsync.reconcile import _reading, classify, validate_choice


@pytest.mark.parametrize(
    ("new", "expected"),
    [
        (("1", "1"), "unchanged"),
        (("1", "2"), "one-sided"),
        (("2", "2"), "agreement"),
        (("2", "3"), "conflict"),
        (("1", None), "possible removal"),
    ],
)
def test_three_way(new, expected):
    before = {k: _reading("value", "1") for k in ("a", "b")}
    after = {
        k: _reading("value", v) if v else _reading("absent")
        for k, v in zip(before, new, strict=True)
    }
    assert classify("year", before, after)["kind"] == expected
    assert classify("year", {}, after)["kind"] == "initial"
    assert classify("year", before, {"a": after["a"]})["kind"] == "incomplete"
    assert (
        classify("year", before, dict(after, a=_reading("value", "1", "9")))["kind"] == "incomplete"
    )


@pytest.mark.parametrize(
    "key,mode,value",
    [
        ("filing", "catalog", "[]"),
        ("labels", "mp3", "a"),
        ("art", "catalog", "b"),
        ("year", "catalog", "2023-00-00"),
        ("title", "mp3", ""),
        ("prep", "keep", "b"),
    ],
)
def test_unsupported(key, mode, value):
    with pytest.raises(ValueError):
        validate_choice(key, mode, value)
