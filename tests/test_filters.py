import pytest

from artifactd.filters import FilterError, validate_filter, validate_sort


def test_allowed_shapes():
    assert validate_filter({"status": "open", "priority": 2}) == {"status": "open", "priority": 2}
    f = {"priority": {"$gte": 2, "$lt": 10}, "tags": {"$in": ["a", "b"]}, "meta.author": "casey"}
    assert validate_filter(f)["priority"]["$gte"] == 2
    assert validate_filter({"$and": [{"a": 1}, {"$or": [{"b": 2}, {"c": {"$exists": False}}]}]})
    assert validate_filter({"$nor": [{"a": 2}]})
    assert validate_filter({"price": {"$not": {"$gt": 5}}})
    assert validate_filter({}) == {}
    assert validate_filter(None) == {}


@pytest.mark.parametrize(
    "bad",
    [
        {"$where": "1==1"},
        {"$expr": {"$gt": ["$a", 1]}},
        {"a": {"$regex": "x"}},
        {"a": {"$options": "i"}},
        {"a": {"$function": {}}},
        {"a": {"$lookup": {}}},
        {"$and": []},
        {"$and": {"not": "a list"}},
        {"$and": [{}] * 9},
        {"a": {"$elemMatch": {"x": 1}}},
        {"a": {"$in": list(range(201))}},
        {"a" * 300: 1},
        {"a": "x" * 300},
        {"a.b-c": 1},
        {"bad-path": 1},
        {"_internal": 1},
        {"a.b.c.d.e": 1},
        {"a": {"$eq": float("nan")}},
    ],
)
def test_rejected(bad):
    with pytest.raises(FilterError):
        validate_filter(bad)


def test_too_big_and_too_deep():
    big = {"a": "x" * 300, "b": "y" * 300, "c": "z" * 300, "d": "w" * 300, "e": "v" * 300,
           "f": "u" * 300, "g": "t" * 300, "h": "s" * 300}
    with pytest.raises(FilterError):
        validate_filter(big)

    nested = {"a": 1}
    for _ in range(8):
        nested = {"$and": [nested]}
    with pytest.raises(FilterError):
        validate_filter(nested)


def test_sort_validation():
    assert validate_sort([{"name": 1}, {"_id": -1}]) == [("name", 1), ("_id", -1)]
    assert validate_sort(None) == []
    with pytest.raises(FilterError):
        validate_sort([{"name": 2}])
    with pytest.raises(FilterError):
        validate_sort([{f"f{i}": 1} for i in range(6)])
