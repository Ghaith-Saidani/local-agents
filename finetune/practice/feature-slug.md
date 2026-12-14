---
kind: feature
title: Slug separator
bench: [m.slugify('Hello, World! Nice day', '_') for _ in range(3000)]
---
Add a `separator` argument to `slugify(text)` (default "-"), so `slugify("Hello World", "_")` gives "hello_world". The rest must keep working.

## start
```python
import re


def slugify(text):
    words = re.findall(r"[a-z0-9]+", text.lower())
    return "-".join(words)
```

## tests
```python
from solution import slugify


def test_default():
    assert slugify("Hello, World!") == "hello-world"


def test_separator():
    assert slugify("Hello World", "_") == "hello_world"


def test_keyword():
    assert slugify("A b C", separator=".") == "a.b.c"


def test_empty():
    assert slugify("!!") == ""
```

## reference
```python
import re


def slugify(text, separator="-"):
    return separator.join(re.findall(r"[a-z0-9]+", text.lower()))
```
