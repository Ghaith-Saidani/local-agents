"""Tool registry.

A tool is a plain Python function with type hints and a docstring. The
@tool decorator turns it into a JSON schema the model can read:

    @tool
    def add(a: int, b: int) -> int:
        \"\"\"Add two numbers.\"\"\"
        return a + b

Mark risky tools with @tool(dangerous=True); they require confirmation.
"""
from __future__ import annotations

import inspect
from dataclasses import dataclass
from typing import Callable, get_type_hints

_PY_TO_JSON = {str: "string", int: "integer", float: "number", bool: "boolean",
               list: "array", dict: "object"}


@dataclass
class Tool:
    name: str
    func: Callable
    description: str
    parameters: dict
    dangerous: bool = False

    def schema(self) -> dict:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description,
            "parameters": self.parameters}}


REGISTRY: dict[str, Tool] = {}


def _build_parameters(func: Callable) -> dict:
    hints = get_type_hints(func)
    sig = inspect.signature(func)
    props, required = {}, []
    for name, param in sig.parameters.items():
        json_type = _PY_TO_JSON.get(hints.get(name, str), "string")
        props[name] = {"type": json_type}
        if param.default is inspect.Parameter.empty:
            required.append(name)
        else:
            props[name]["description"] = f"optional, default {param.default!r}"
    return {"type": "object", "properties": props, "required": required}


def tool(func: Callable | None = None, *, dangerous: bool = False):
    def register(f: Callable) -> Callable:
        doc = inspect.getdoc(f) or f.__name__
        REGISTRY[f.__name__] = Tool(
            name=f.__name__, func=f, description=doc,
            parameters=_build_parameters(f), dangerous=dangerous)
        return f
    return register(func) if func else register


def get_tools(names: list[str]) -> list[Tool]:
    missing = [n for n in names if n not in REGISTRY]
    if missing:
        raise KeyError(f"Unknown tools: {missing}. Registered: {sorted(REGISTRY)}")
    return [REGISTRY[n] for n in names]
