---
kind: bug
title: Split a list in chunks
bench: m.chunk(list(range(50000)), 7)
---
`chunk(items, size)` should split a list into lists of `size` items; the last one may be shorter. The last part goes missing. Fix it.

## start
```python
def chunk(items, size):
    out = []
    for i in range(0, len(items) - size + 1, size):
        out.append(items[i : i + size])
    return out
```

## tests
```python
from solution import chunk


def test_even():
    assert chunk([1, 2, 3, 4], 2) == [[1, 2], [3, 4]]


def test_rest():
    assert chunk([1, 2, 3, 4, 5], 2) == [[1, 2], [3, 4], [5]]


def test_small():
    assert chunk([1], 3) == [[1]]


def test_empty():
    assert chunk([], 3) == []
```

## reference
```python
def chunk(items, size):
    return [items[i : i + size] for i in range(0, len(items), size)]
```
