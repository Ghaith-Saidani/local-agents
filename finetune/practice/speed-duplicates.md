---
kind: speed
title: Find duplicates faster
bench: m.has_duplicates(list(range(3000)))
---
`has_duplicates(items)` is correct but slow on long lists. Make it much faster; the results must not change.

## start
```python
def has_duplicates(items):
    for i in range(len(items)):
        for j in range(i + 1, len(items)):
            if items[i] == items[j]:
                return True
    return False
```

## tests
```python
from solution import has_duplicates


def test_yes():
    assert has_duplicates([1, 2, 3, 2])


def test_no():
    assert not has_duplicates([1, 2, 3])


def test_empty():
    assert not has_duplicates([])


def test_strings():
    assert has_duplicates(["a", "b", "a"])
```

## reference
```python
def has_duplicates(items):
    return len(set(items)) != len(items)
```
