# Local Agents

A local AI agent system running entirely on this PC with Ollama. No cloud, no API keys.

## Hardware notes
- GPU: GTX 1650 (4 GB VRAM). Models up to ~4B fit fully on the GPU; 7–8B models
  partly spill to RAM and run slower. Avoid models above ~14B.
- RAM: 24 GB.

## Layout
| Path | Purpose |
|---|---|
| `config.yaml` | Models, Ollama address, step limits, safety switches |
| `core/llm.py` | Ollama client with retries + logging |
| `core/tools.py` | `@tool` decorator: turns a Python function into a tool the model can call |
| `core/agent.py` | The agent loop (think → tool → result → repeat, capped at `max_steps`) |
| `core/safety.py` | Workspace sandbox + confirmation for dangerous tools |
| `tools/` | Built-in tools (files so far) |
| `agents/` | One file per agent |
| `workspace/` | The only folder agents can write to |
| `logs/` | One JSON-lines file per day with every model and tool call |
| `memory/` | Local vector database (later) |

## Everyday commands
```powershell
.\.venv\Scripts\Activate.ps1        # activate the Python environment
python healthcheck.py               # verify everything works
python -m pytest -q tests           # offline tests only
ollama list                         # installed models
ollama ps                           # loaded models and GPU/CPU split
```

## Adding a tool
```python
# tools/math_tools.py   (then import it in tools/__init__.py)
from core.tools import tool

@tool
def add(a: int, b: int) -> int:
    """Add two numbers."""
    return a + b

@tool(dangerous=True)          # asks you before running
def delete_file(path: str) -> str:
    """Delete a file from the workspace."""
    ...
```

## Safety rules
- Agents can only read and write inside `workspace/` (path escapes are blocked and tested).
- Tools marked `dangerous=True` require a typed "y" before running.
- Ollama listens on `127.0.0.1` only.
- Every step stops after `agent.max_steps`.
