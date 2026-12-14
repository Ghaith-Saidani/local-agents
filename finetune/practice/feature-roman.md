---
kind: feature
title: Read Roman numerals
bench: [m.from_roman('MCMXCIV') for _ in range(3000)]
---
The module can write Roman numerals with `to_roman(n)`. Add `from_roman(text)` that reads them back ("MCMXCIV" gives 1994).

## start
```python
VALUES = [
    (1000, "M"),
    (900, "CM"),
    (500, "D"),
    (400, "CD"),
    (100, "C"),
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
]


def to_roman(n):
    out = ""
    for value, letters in VALUES:
        while n >= value:
            out += letters
            n -= value
    return out
```

## tests
```python
from solution import from_roman, to_roman


def test_simple():
    assert from_roman("III") == 3


def test_subtract():
    assert from_roman("IV") == 4
    assert from_roman("MCMXCIV") == 1994


def test_round_trip():
    for n in range(1, 400):
        assert from_roman(to_roman(n)) == n


def test_still_writes():
    assert to_roman(58) == "LVIII"
```

## reference
```python
VALUES = [
    (1000, "M"),
    (900, "CM"),
    (500, "D"),
    (400, "CD"),
    (100, "C"),
    (90, "XC"),
    (50, "L"),
    (40, "XL"),
    (10, "X"),
    (9, "IX"),
    (5, "V"),
    (4, "IV"),
    (1, "I"),
]
SINGLE = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def to_roman(n):
    out = ""
    for value, letters in VALUES:
        while n >= value:
            out += letters
            n -= value
    return out


def from_roman(text):
    total = 0
    for i, c in enumerate(text):
        value = SINGLE[c]
        if i + 1 < len(text) and SINGLE[text[i + 1]] > value:
            total -= value
        else:
            total += value
    return total
```
