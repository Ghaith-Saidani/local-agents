---
kind: feature
title: Remove from stock
bench: [m.Inventory().add('a', 3) for _ in range(5000)]
---
Add `remove(item, qty)` to `Inventory`: it lowers the stock, deletes the item when it reaches 0, and raises ValueError when there is not enough.

## start
```python
class Inventory:
    def __init__(self):
        self.stock = {}

    def add(self, item, qty):
        self.stock[item] = self.stock.get(item, 0) + qty

    def count(self, item):
        return self.stock.get(item, 0)
```

## tests
```python
from solution import Inventory


def raises_value_error(f):
    try:
        f()
    except ValueError:
        return True
    return False


def test_remove():
    inv = Inventory()
    inv.add("apple", 5)
    inv.remove("apple", 2)
    assert inv.count("apple") == 3


def test_remove_all():
    inv = Inventory()
    inv.add("pear", 2)
    inv.remove("pear", 2)
    assert "pear" not in inv.stock


def test_not_enough():
    inv = Inventory()
    inv.add("fig", 1)
    assert raises_value_error(lambda: inv.remove("fig", 2))
    assert inv.count("fig") == 1


def test_missing():
    assert raises_value_error(lambda: Inventory().remove("kiwi", 1))
```

## reference
```python
class Inventory:
    def __init__(self):
        self.stock = {}

    def add(self, item, qty):
        self.stock[item] = self.stock.get(item, 0) + qty

    def count(self, item):
        return self.stock.get(item, 0)

    def remove(self, item, qty):
        left = self.count(item) - qty
        if left < 0:
            raise ValueError(f"only {self.count(item)} {item} in stock")
        if left:
            self.stock[item] = left
        else:
            self.stock.pop(item, None)
```
