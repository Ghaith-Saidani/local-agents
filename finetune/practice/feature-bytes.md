---
kind: feature
title: Bigger byte units
bench: [m.format_bytes(n) for n in range(0, 10**9, 10**5)]
---
`format_bytes(n)` writes sizes as "512 B" or "1.5 KB". Add MB and GB the same way (1024 steps, one decimal), e.g. 1572864 gives "1.5 MB" and 3221225472 gives "3.0 GB".

## start
```python
def format_bytes(n):
    if n < 1024:
        return f"{n} B"
    return f"{n / 1024:.1f} KB"
```

## tests
```python
from solution import format_bytes


def test_bytes():
    assert format_bytes(512) == "512 B"


def test_kb():
    assert format_bytes(1536) == "1.5 KB"


def test_mb():
    assert format_bytes(1572864) == "1.5 MB"


def test_gb():
    assert format_bytes(3221225472) == "3.0 GB"


def test_huge():
    assert format_bytes(5 * 1024**4) == "5120.0 GB"
```

## reference
```python
def format_bytes(n):
    if n < 1024:
        return f"{n} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
```
