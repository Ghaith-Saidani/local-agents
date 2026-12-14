---
kind: speed
title: Pair sum faster
bench: m.pair_sum(list(range(3000)), -1)
---
`pair_sum(nums, target)` says whether two different items add up to `target`. It is slow on long lists. Make it faster; results must not change.

## start
```python
def pair_sum(nums, target):
    for i in range(len(nums)):
        for j in range(len(nums)):
            if i != j and nums[i] + nums[j] == target:
                return True
    return False
```

## tests
```python
from solution import pair_sum


def test_yes():
    assert pair_sum([1, 4, 6], 10)


def test_same_item_twice():
    assert not pair_sum([5], 10)
    assert pair_sum([5, 5], 10)


def test_no():
    assert not pair_sum([1, 2], 5)
```

## reference
```python
def pair_sum(nums, target):
    seen = set()
    for x in nums:
        if target - x in seen:
            return True
        seen.add(x)
    return False
```
