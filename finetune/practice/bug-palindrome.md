---
kind: bug
title: Palindrome check
bench: m.is_palindrome('Never odd or even. ' * 300)
---
`is_palindrome(text)` should ignore case, spaces and punctuation ("A man, a plan, a canal: Panama" is a palindrome). It does not. Fix it.

## start
```python
def is_palindrome(text):
    text = text.lower()
    return text == text[::-1]
```

## tests
```python
from solution import is_palindrome


def test_plain():
    assert is_palindrome("level")


def test_sentence():
    assert is_palindrome("A man, a plan, a canal: Panama")


def test_not():
    assert not is_palindrome("hello")


def test_empty():
    assert is_palindrome("")


def test_digits():
    assert is_palindrome("1a2-2A1")
```

## reference
```python
def is_palindrome(text):
    chars = [c.lower() for c in text if c.isalnum()]
    return chars == chars[::-1]
```
