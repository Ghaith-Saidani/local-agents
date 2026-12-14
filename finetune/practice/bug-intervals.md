---
kind: bug
title: Merge intervals
bench: m.merge_intervals([(i, i + 3) for i in range(0, 30000, 2)])
---
`merge_intervals(intervals)` should merge overlapping (start, end) pairs and return them sorted, as a list of tuples. It fails when the input is not sorted. Fix it.

## start
```python
def merge_intervals(intervals):
    out = []
    for start, end in intervals:
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out
```

## tests
```python
from solution import merge_intervals


def test_sorted():
    assert merge_intervals([(1, 3), (2, 6), (8, 10)]) == [(1, 6), (8, 10)]


def test_unsorted():
    assert merge_intervals([(8, 10), (1, 3), (2, 6)]) == [(1, 6), (8, 10)]


def test_touching():
    assert merge_intervals([(5, 6), (1, 5)]) == [(1, 6)]


def test_empty():
    assert merge_intervals([]) == []
```

## reference
```python
def merge_intervals(intervals):
    out = []
    for start, end in sorted(intervals):
        if out and start <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], end))
        else:
            out.append((start, end))
    return out
```
