"""Tool registry.

A tool is a plain Python function with type hints and a docstring. The
@tool decorator turns it into a JSON schema the model can read:

    @tool
    def add(a: int, b: int) -> int:
        \"\"\"Add two numbers.\"\"\"
        return a + b

Permission tiers: 0 read, 1 workspace write, 2 change your things,
3 irreversible/outward. Tiers at or above `safety.approval_tier` need approval:

    @tool(tier=3)
    def delete_file(path: str) -> str: ...

A tool that needs the run context (memory store, conversation...) declares a
`ctx` parameter; it is injected automatically and hidden from the model.
"""

from __future__ import annotations

import inspect
from collections.abc import Callable
from dataclasses import dataclass
from typing import get_type_hints

_PY_TO_JSON = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


@dataclass
class Tool:
    name: str
    func: Callable
    description: str
    parameters: dict
    tier: int = 0
    wants_ctx: bool = False

    def schema(self) -> dict:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


REGISTRY: dict[str, Tool] = {}


def build_parameters(func: Callable) -> dict:
    hints = get_type_hints(func)
    sig = inspect.signature(func)
    props, required = {}, []
    for name, param in sig.parameters.items():
        if name == "ctx":
            continue
        json_type = _PY_TO_JSON.get(hints.get(name, str), "string")
        props[name] = {"type": json_type}
        if param.default is inspect.Parameter.empty:
            required.append(name)
        else:
            props[name]["description"] = f"optional, default {param.default!r}"
    return {"type": "object", "properties": props, "required": required}


def make_tool(
    func: Callable, *, name: str | None = None, description: str | None = None, tier: int = 0
) -> Tool:
    return Tool(
        name=name or func.__name__,
        func=func,
        description=description or inspect.getdoc(func) or func.__name__,
        parameters=build_parameters(func),
        tier=tier,
        wants_ctx="ctx" in inspect.signature(func).parameters,
    )


def tool(func: Callable | None = None, *, tier: int = 0, dangerous: bool = False):
    if dangerous:
        tier = max(tier, 2)

    def register(f: Callable) -> Callable:
        REGISTRY[f.__name__] = make_tool(f, tier=tier)
        return f

    return register(func) if func else register


def get_tools(names: list[str]) -> list[Tool]:
    missing = [n for n in names if n not in REGISTRY]
    if missing:
        raise KeyError(f"Unknown tools: {missing}. Registered: {sorted(REGISTRY)}")
    return [REGISTRY[n] for n in names]
