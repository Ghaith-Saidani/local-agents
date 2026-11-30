"""The basic agent loop: think -> call a tool -> read the result -> repeat."""
from __future__ import annotations

import json

from .config import load_config
from .llm import LLM
from .logger import log_event
from .safety import SafetyError, confirm
from .tools import Tool, get_tools


class Agent:
    def __init__(self, name: str, instructions: str, tools: list[str] | None = None,
                 model: str | None = None, max_steps: int | None = None):
        self.name = name
        self.instructions = instructions
        self.tools: dict[str, Tool] = {t.name: t for t in get_tools(tools or [])}
        self.llm = LLM(model)
        self.max_steps = max_steps or load_config()["agent"]["max_steps"]

    def _run_tool(self, name: str, args: dict) -> str:
        t = self.tools.get(name)
        if t is None:
            return f"ERROR: unknown tool '{name}'. Available: {list(self.tools)}"
        if t.dangerous and not confirm(name, args):
            return "ERROR: the user refused to run this tool."
        try:
            result = t.func(**args)
            return result if isinstance(result, str) else json.dumps(result, default=str)
        except SafetyError as e:
            return f"BLOCKED: {e}"
        except Exception as e:  # report errors back so the model can recover
            return f"ERROR: {type(e).__name__}: {e}"

    def run(self, task: str, verbose: bool = True) -> str:
        messages = [{"role": "system", "content": self.instructions},
                    {"role": "user", "content": task}]
        schemas = [t.schema() for t in self.tools.values()]
        log_event("agent_start", agent=self.name, task=task)

        for step in range(1, self.max_steps + 1):
            msg = self.llm.chat(messages, tools=schemas)
            messages.append(msg)

            if not msg.tool_calls:  # no tool requested -> final answer
                log_event("agent_done", agent=self.name, steps=step)
                return msg.content

            for call in msg.tool_calls:
                name, args = call.function.name, dict(call.function.arguments or {})
                if verbose:
                    print(f"[{self.name}] step {step}: {name}({args})")
                result = self._run_tool(name, args)
                log_event("tool_call", agent=self.name, tool=name, args=args,
                          result=result[:2000])
                messages.append({"role": "tool", "tool_name": name, "content": result})

        log_event("agent_max_steps", agent=self.name)
        return f"[{self.name}] stopped after {self.max_steps} steps without finishing."
