---
kind: speed
title: Character counts faster
bench: m.char_frequency('abcdefghij' * 3000 + ''.join(map(chr, range(200, 900))))
---
`char_frequency(text)` returns a dict: each character and how many times it appears. It is slow on long texts with many different characters. Make it faster; results must not change.

## start
```python
def char_frequency(text):
    out = {}
    for c in text:
        if c not in out:
            out[c] = text.count(c)
    return out
```

## tests
```python
from solution import char_frequency


def test_simple():
    assert char_frequency("abca") == {"a": 2, "b": 1, "c": 1}


def test_empty():
    assert char_frequency("") == {}


def test_order():
    assert list(char_frequency("bab")) == ["b", "a"]
```

## reference
```python
from collections import Counter


def char_frequency(text):
    return dict(Counter(text))
```
