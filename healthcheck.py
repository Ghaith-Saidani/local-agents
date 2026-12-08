"""Checks the whole foundation. Run:  .venv\\Scripts\\python healthcheck.py

The checks live in core/health.py; Vision runs the quick ones by itself (Phase 8).
"""

import sys

from core.health import run_checks

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")


def show(r: dict) -> None:
    mark = "[OK]  " if r["ok"] else "[FAIL]"
    print(f"  {mark} {r['name']}" + (f" - {r['detail']}" if r["detail"] else ""), flush=True)


print("Vision - health check\n")
results = run_checks(quick=False, on_result=show)
passed = sum(r["ok"] for r in results)
print(f"\n{passed}/{len(results)} checks passed")
sys.exit(0 if passed == len(results) else 1)
