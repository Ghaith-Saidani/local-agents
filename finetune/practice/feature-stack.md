---
kind: feature
title: Stack peek and size
bench: [len(m.Stack()) for _ in range(5000)]
---
Add `peek()` to `Stack` (the top item without removing it, or None when empty) and make `len(stack)` give the number of items.

## start
```python
class Stack:
    def __init__(self):
        self.items = []

    def push(self, item):
        self.items.append(item)

    def pop(self):
        return self.items.pop()
```

## tests
```python
from solution import Stack


def test_peek():
    s = Stack()
    s.push(1)
    s.push(2)
    assert s.peek() == 2
    assert s.pop() == 2


def test_peek_empty():
    assert Stack().peek() is None


def test_len():
    s = Stack()
    assert len(s) == 0
    s.push("a")
    s.push("b")
    assert len(s) == 2
```

## reference
```python
class Stack:
    def __init__(self):
        self.items = []

    def push(self, item):
        self.items.append(item)

    def pop(self):
        return self.items.pop()

    def peek(self):
        return self.items[-1] if self.items else None

    def __len__(self):
        return len(self.items)
```
