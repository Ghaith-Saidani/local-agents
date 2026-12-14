---
kind: speed
title: Running maximum faster
bench: m.running_max(list(range(4000)))
---
`running_max(nums)` gives, for each position, the largest item so far. It is slow on long lists. Make it faster; results must not change.

## start
```python
def running_max(nums):
    return [max(nums[: i + 1]) for i in range(len(nums))]
```

## tests
```python
from solution import running_max


def test_simple():
    assert running_max([1, 3, 2, 5, 4]) == [1, 3, 3, 5, 5]


def test_empty():
    assert running_max([]) == []


def test_negative():
    assert running_max([-3, -5, -1]) == [-3, -3, -1]
```

## reference
```python
from itertools import accumulate


def running_max(nums):
    return list(accumulate(nums, max))
```
