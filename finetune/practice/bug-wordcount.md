---
kind: bug
title: Count words
bench: m.word_count('the cat  and The dog\n' * 2000)
---
`word_count(text)` should return a dict of how many times each word appears, ignoring case. Extra spaces and new lines give wrong counts. Fix it.

## start
```python
def word_count(text):
    counts = {}
    for word in text.split(" "):
        counts[word] = counts.get(word, 0) + 1
    return counts
```

## tests
```python
from solution import word_count


def test_simple():
    assert word_count("a b a") == {"a": 2, "b": 1}


def test_spaces():
    assert word_count("a  b\nb ") == {"a": 1, "b": 2}


def test_case():
    assert word_count("Cat cat CAT") == {"cat": 3}


def test_empty():
    assert word_count("") == {}
```

## reference
```python
from collections import Counter


def word_count(text):
    return dict(Counter(text.lower().split()))
```
