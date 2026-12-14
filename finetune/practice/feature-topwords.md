---
kind: feature
title: Top words without stop words
bench: m.top_words('the cat and the dog and a bird ' * 2000, 3, ignore=('the', 'a'))
---
Add an `ignore` argument to `top_words(text, n)`: words to leave out (any case). Default: nothing ignored.

## start
```python
from collections import Counter


def top_words(text, n):
    words = text.lower().split()
    return [w for w, _ in Counter(words).most_common(n)]
```

## tests
```python
from solution import top_words


def test_default():
    assert top_words("b a b c b a", 2) == ["b", "a"]


def test_ignore():
    assert top_words("the cat the dog the cat", 1, ignore=["the"]) == ["cat"]


def test_ignore_case():
    assert top_words("The cat THE dog the cat", 1, ignore=("the",)) == ["cat"]


def test_ignore_upper():
    assert top_words("a b b", 1, ignore=["B"]) == ["a"]
```

## reference
```python
from collections import Counter


def top_words(text, n, ignore=()):
    skip = {w.lower() for w in ignore}
    words = [w for w in text.lower().split() if w not in skip]
    return [w for w, _ in Counter(words).most_common(n)]
```
