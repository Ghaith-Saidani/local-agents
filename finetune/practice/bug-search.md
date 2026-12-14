---
kind: bug
title: Binary search
bench: [m.binary_search(list(range(0, 4000, 2)), t) for t in range(0, 4000, 7)]
---
`binary_search(items, target)` should return the index of `target` in a sorted list, or -1 when it is not there. It crashes for some targets. Fix it.

## start
```python
def binary_search(items, target):
    lo, hi = 0, len(items)
    while lo <= hi:
        mid = (lo + hi) // 2
        if items[mid] == target:
            return mid
        if items[mid] < target:
            lo = mid + 1
        else:
            hi = mid - 1
    return -1
```

## tests
```python
from solution import binary_search


def test_found():
    assert binary_search([1, 3, 5, 7], 5) == 2


def test_first_last():
    assert binary_search([1, 3, 5, 7], 1) == 0
    assert binary_search([1, 3, 5, 7], 7) == 3


def test_missing_high():
    assert binary_search([1, 3, 5, 7], 9) == -1


def test_missing():
    assert binary_search([1, 3, 5, 7], 4) == -1


def test_empty():
    assert binary_search([], 1) == -1
```

## reference
```python
from bisect import bisect_left


def binary_search(items, target):
    i = bisect_left(items, target)
    return i if i < len(items) and items[i] == target else -1
```
