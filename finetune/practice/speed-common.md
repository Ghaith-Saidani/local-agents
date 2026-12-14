---
kind: speed
title: Common items faster
bench: m.common_items(list(range(3000)), list(range(1500, 4500)))
---
`common_items(a, b)` returns the items of `a` that are also in `b`, in `a`'s order. It is slow on long lists. Make it faster; results must not change.

## start
```python
def common_items(a, b):
    out = []
    for x in a:
        for y in b:
            if x == y:
                out.append(x)
                break
    return out
```

## tests
```python
from solution import common_items


def test_order():
    assert common_items([3, 1, 2], [2, 3]) == [3, 2]


def test_repeats():
    assert common_items([1, 1, 2], [1]) == [1, 1]


def test_none():
    assert common_items([1, 2], [3]) == []
```

## reference
```python
def common_items(a, b):
    seen = set(b)
    return [x for x in a if x in seen]
```
