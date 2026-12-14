---
kind: bug
title: Parse a duration
bench: [m.parse_duration('2h15m30s') for _ in range(3000)]
---
`parse_duration(text)` turns strings like "1h30m", "45s" or "2h5m10s" into a number of seconds. Some inputs give wrong numbers. Fix it.

## start
```python
import re


def parse_duration(text):
    total = 0
    for number, unit in re.findall(r"(\d+)([hms])", text):
        if unit == "h":
            total += int(number) * 3600
        elif unit == "m":
            total += int(number) * 100
        else:
            total += int(number)
    return total
```

## tests
```python
from solution import parse_duration


def test_hours_minutes():
    assert parse_duration("1h30m") == 5400


def test_seconds():
    assert parse_duration("45s") == 45


def test_all():
    assert parse_duration("2h5m10s") == 7510


def test_minutes():
    assert parse_duration("90m") == 5400
```

## reference
```python
import re

UNITS = {"h": 3600, "m": 60, "s": 1}


def parse_duration(text):
    return sum(int(n) * UNITS[u] for n, u in re.findall(r"(\d+)([hms])", text))
```
