---
kind: speed
title: Count primes faster
bench: m.count_primes(20000)
---
`count_primes(n)` counts the primes below n. It is slow for large n. Make it much faster; results must not change.

## start
```python
def count_primes(n):
    count = 0
    for k in range(2, n):
        if all(k % d for d in range(2, k)):
            count += 1
    return count
```

## tests
```python
from solution import count_primes


def test_small():
    assert count_primes(10) == 4
    assert count_primes(2) == 0
    assert count_primes(3) == 1


def test_big():
    assert count_primes(100000) == 9592
```

## reference
```python
def count_primes(n):
    if n < 3:
        return 0
    sieve = bytearray([1]) * n
    sieve[0] = sieve[1] = 0
    for k in range(2, int(n**0.5) + 1):
        if sieve[k]:
            sieve[k * k :: k] = bytes(len(range(k * k, n, k)))
    return sum(sieve)
```
