---
kind: bug
title: Average of a list
bench: m.average(list(range(20000)))
---
`average(numbers)` should return the mean of a list of numbers, and 0.0 for an empty list. It gives wrong results. Fix it.

## start
```python
def average(numbers):
    total = 0
    for n in numbers:
        total += n
    return total / (len(numbers) - 1)
```

## tests
```python
from solution import average


def test_simple():
    assert average([1, 2, 3]) == 2


def test_one():
    assert average([5]) == 5


def test_empty():
    assert average([]) == 0.0


def test_floats():
    assert abs(average([0.5, 1.5]) - 1.0) < 1e-9
```

## reference
```python
def average(numbers):
    return sum(numbers) / len(numbers) if numbers else 0.0
```
