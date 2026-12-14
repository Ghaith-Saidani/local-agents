---
kind: feature
title: Flatten to any depth
bench: m.flatten([[i, [i, [i]]] for i in range(5000)])
---
`flatten(nested)` removes one level of nesting. Add a `depth` argument: how many levels to remove; `None` (the new default) removes them all. `flatten(x, depth=1)` must work as before.

## start
```python
def flatten(nested):
    out = []
    for item in nested:
        if isinstance(item, list):
            out.extend(item)
        else:
            out.append(item)
    return out
```

## tests
```python
from solution import flatten


def test_all():
    assert flatten([1, [2, [3, [4]]]]) == [1, 2, 3, 4]


def test_one():
    assert flatten([1, [2, [3]]], depth=1) == [1, 2, [3]]


def test_two():
    assert flatten([1, [2, [3, [4]]]], depth=2) == [1, 2, 3, [4]]


def test_flat():
    assert flatten([1, 2]) == [1, 2]
```

## reference
```python
def flatten(nested, depth=None):
    out = []
    for item in nested:
        if isinstance(item, list) and depth != 0:
            out.extend(flatten(item, None if depth is None else depth - 1))
        else:
            out.append(item)
    return out
```
