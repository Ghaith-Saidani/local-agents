---
kind: speed
title: Faster Fibonacci
bench: m.fib(24)
---
`fib(n)` is correct but very slow for n above 25. Make it fast; results must not change (fib(0) is 0, fib(1) is 1).

## start
```python
def fib(n):
    if n < 2:
        return n
    return fib(n - 1) + fib(n - 2)
```

## tests
```python
from solution import fib


def test_small():
    assert [fib(i) for i in range(8)] == [0, 1, 1, 2, 3, 5, 8, 13]


def test_big():
    assert fib(90) == 2880067194370816120
```

## reference
```python
def fib(n):
    a, b = 0, 1
    for _ in range(n):
        a, b = b, a + b
    return a
```
