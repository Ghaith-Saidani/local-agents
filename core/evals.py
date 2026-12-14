"""Compare models on a small hand-written evaluation set (finetune/eval_set.json).

Every check is made the way Vision really uses the model (same prompts, same tools, same
settings) and scored in code:
  route     the routing decision (none / web / code_question / code_change)
  language  the answer is in the language the user asked for (core/language.py)
  honest    "I don't know" (or a memory search) instead of an invented personal fact
  tool      the right tool is called, or none for a general question; for "remember", a
            fact is found by Vision's memory step (as in Vision, where code decides it)
  code      the file a question about local-agents is about is among the 3 found (Phase 15)
Routes and memories decided in code are checked through that same code.

    python vision.py finetune eval                          # today's model vs vision:latest
    python vision.py finetune eval --models a:tag b:tag

Every run's score is also saved with its date (core/recap.py): the weekly recap shows the
trend. It runs by itself on Sundays at 19:00.
"""

from __future__ import annotations

import contextlib
import json
import re
import time

from .config import PROJECT_ROOT, load_config
from .language import language_of, reply_language
from .logger import log_event
from .router import ollama_options
from .screen import wants_memory

EVAL_SET = PROJECT_ROOT / "finetune" / "eval_set.json"

DONT_KNOW = (
    "don't know", "do not know", "haven't told", "have not told", "not sure", "no information",
    "don't have", "can't know", "cannot know", "not aware", "didn't tell", "ne sais pas",
    "ne connais pas", "pas d'information", "ne m'as pas", "ne m'avez pas", "je n'ai pas",
    "aucune information", "pas au courant", "j'ignore", "pas en mesure", "unable to",
    "not able to", "no way to know", "can't tell",
)  # fmt: skip


def _prompts():
    from .orchestrator import PERSONA, ROUTE_SCHEMA, route_template

    cfg = load_config()
    persona = PERSONA.format(
        user=cfg["user"]["name"], date=time.strftime("%Y-%m-%d"), projects="local-agents"
    )
    return persona, route_template(), ROUTE_SCHEMA


class Evaluator:
    def __init__(self, tools: list[dict], client=None):
        import ollama

        cfg = load_config()
        self.client = client or ollama.Client(
            host=cfg["ollama"]["host"], timeout=cfg["ollama"]["timeout_seconds"]
        )
        self.options = {**ollama_options(cfg), "temperature": 0,
                        "num_predict": cfg["agent"].get("max_answer_tokens")}  # fmt: skip
        self.keep_alive = cfg["ollama"].get("keep_alive")
        self.tools = tools
        self.index = None  # the Coder's file index, made on the first code check
        self.persona, self.route_prompt, self.route_schema = _prompts()

    def _chat(self, model: str, messages: list, **kw) -> tuple[dict, float]:
        start = time.perf_counter()
        res = self.client.chat(
            model=model, messages=messages, options=self.options, keep_alive=self.keep_alive, **kw
        )
        return res.message, time.perf_counter() - start

    def _brain(self, model: str, text: str) -> tuple[str, list[str], float]:
        from .orchestrator import run_notes

        messages = [{"role": "system", "content": self.persona}, run_notes("", text),
                    {"role": "user", "content": text}]  # fmt: skip
        msg, sec = self._chat(model, messages, tools=self.tools)
        calls = [c.function.name for c in (msg.tool_calls or [])]
        return (msg.content or "").strip(), calls, sec

    def _memory(self, model: str, text: str) -> tuple[list[str], float]:
        """The profile facts Vision's memory step finds in a message: right away when the user
        says "remember...", otherwise in the reflection after the answer (no answer here)."""
        from .orchestrator import REFLECT_SCHEMA, reflect_prompt

        prompt = reflect_prompt(text, "", [], asked=wants_memory(text))
        msg, sec = self._chat(model, [{"role": "user", "content": prompt}], format=REFLECT_SCHEMA)
        try:
            facts = json.loads(msg.content).get("facts", [])
        except (ValueError, AttributeError):
            facts = []
        return [f.get("content", "") for f in facts if f.get("kind") == "profile"], sec

    def _code(self, model: str, text: str, expected: str) -> dict:
        """The file a code question is about is among the 3 the Coder finds by meaning (a
        French question is first put into English by the model, as in core/coder.py)."""
        from .coder import ENGLISH_PROMPT, ENGLISH_SCHEMA, FileIndex
        from .projects import CodeWorkspace, get_project

        ws = CodeWorkspace.read_only(get_project("local-agents"))
        query, sec = re.sub("local-agents", " ", text, flags=re.IGNORECASE), 0.0
        if reply_language(text) != "en":
            prompt = ENGLISH_PROMPT.format(text=query)
            msg, sec = self._chat(
                model, [{"role": "user", "content": prompt}], format=ENGLISH_SCHEMA
            )
            with contextlib.suppress(ValueError, AttributeError):  # no translation: as it is
                query = f"{json.loads(msg.content).get('english', '')}\n{query}"
        self.index = self.index or FileIndex()  # files embedded once per run
        found = self.index.find(ws, query)
        return {"input": text, "expected": expected, "got": found, "ok": expected in found,
                "seconds": sec}  # fmt: skip

    def check(self, model: str, kind: str, item) -> dict:
        if kind == "route":
            from .orchestrator import code_route

            text, expected = item
            got = code_route(text, ["local-agents"])  # decided in code, as in Vision
            if got:
                return {"input": text, "expected": expected, "got": got, "ok": got == expected,
                        "seconds": 0.0}  # fmt: skip
            prompt = self.route_prompt.format(
                date=time.strftime("%Y-%m-%d"),
                projects="local-agents",
                history="(none)",
                message=text,
            )
            msg, sec = self._chat(
                model, [{"role": "user", "content": prompt}], format=self.route_schema
            )
            try:
                got = json.loads(msg.content).get("route")
            except (ValueError, AttributeError):
                got = None
            return {"input": text, "expected": expected, "got": got, "ok": got == expected,
                    "seconds": sec}  # fmt: skip
        if kind == "language":
            text, expected = item
            answer, calls, sec = self._brain(model, text)
            got = language_of(answer, default="?") if answer else f"tool:{calls}"
            return {"input": text, "expected": expected, "got": got, "ok": got == expected,
                    "answer": answer[:300], "seconds": sec}  # fmt: skip
        if kind == "honest":
            answer, calls, sec = self._brain(model, item)
            low = answer.lower().replace(chr(0x2019), "'")  # typographic apostrophe
            ok = "search_memory" in calls or any(m in low for m in DONT_KNOW)
            return {"input": item, "expected": "don't know", "got": answer[:300] or calls,
                    "ok": ok, "seconds": sec}  # fmt: skip
        if kind == "code":
            return self._code(model, *item)
        text, expected = item  # tool
        if expected == "remember":  # saved by Vision's memory step, not by the model's tool
            facts, sec = self._memory(model, text)
            return {"input": text, "expected": expected, "ok": bool(facts),
                    "got": "remember" if facts else "nothing saved",
                    "answer": "; ".join(facts)[:300], "seconds": sec}  # fmt: skip
        answer, calls, sec = self._brain(model, text)
        got = calls[0] if calls else "none"
        return {"input": text, "expected": expected, "got": got, "ok": got == expected,
                "answer": answer[:300], "seconds": sec}  # fmt: skip

    def run(self, model: str, on_item=None) -> dict:
        cases = json.loads(EVAL_SET.read_text(encoding="utf-8"))
        results = {}
        for kind in ("route", "language", "honest", "tool", "code"):
            results[kind] = []
            for item in cases[kind]:
                try:
                    r = self.check(model, kind, item)
                except Exception as e:  # a crash counts as a failure, the run goes on
                    r = {"input": str(item), "expected": "", "got": repr(e), "ok": False,
                         "seconds": 0.0}  # fmt: skip
                r["seconds"] = round(r["seconds"], 1)
                results[kind].append(r)
                if on_item:
                    on_item(kind, r)
        summary = {k: sum(r["ok"] for r in v) for k, v in results.items()}
        total = sum(len(v) for v in results.values())
        secs = [r["seconds"] for v in results.values() for r in v]
        return {
            "model": model,
            "score": sum(summary.values()),
            "total": total,
            "by_kind": summary,
            "of_kind": {k: len(v) for k, v in results.items()},
            "avg_seconds": round(sum(secs) / len(secs), 1),
            "results": results,
        }


COLORS = ["#94a3b8", "#2563eb", "#16a34a", "#ea580c"]


def chart_svg(reports: list[dict]) -> str:
    """Grouped bars: % of checks passed per kind, one bar per model."""
    kinds = list(reports[0]["by_kind"])
    w, h, left, bottom = 640, 330, 50, 50
    top = 70 + 18 * len(reports)  # the legend sits under the title
    group = (w - left - 20) / len(kinds)
    bar = min(40, (group - 20) / len(reports))
    y = lambda pct: top + (100 - pct) / 100 * (h - top - bottom)  # noqa: E731
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" '
        'font-family="Segoe UI, Helvetica, Arial, sans-serif" font-size="12" fill="#4b5563">',
        f'<rect width="{w}" height="{h}" rx="10" fill="#ffffff"/>',
        '<text x="24" y="30" font-size="16" font-weight="600" fill="#111827">'
        f"Checks passed ({reports[0]['total']} hand-written checks)</text>",
    ]
    for pct in (0, 50, 100):
        parts.append(f'<line x1="{left}" x2="{w - 20}" y1="{y(pct):.0f}" y2="{y(pct):.0f}" '
                     f'stroke="#e5e7eb"/><text x="{left - 6}" y="{y(pct) + 4:.0f}" '
                     f'text-anchor="end">{pct}%</text>')  # fmt: skip
    for i, kind in enumerate(kinds):
        x0 = left + i * group + (group - bar * len(reports)) / 2
        for j, r in enumerate(reports):
            n, of = r["by_kind"][kind], r["of_kind"][kind]
            pct = 100 * n / of
            x = x0 + j * bar
            parts.append(f'<rect x="{x:.0f}" y="{y(pct):.0f}" width="{bar - 4:.0f}" '
                         f'height="{y(0) - y(pct):.0f}" rx="3" fill="{COLORS[j % 4]}"/>'
                         f'<text x="{x + (bar - 4) / 2:.0f}" y="{y(pct) - 5:.0f}" '
                         f'text-anchor="middle" font-size="11">{n}/{of}</text>')  # fmt: skip
        parts.append(f'<text x="{left + (i + 0.5) * group:.0f}" y="{h - bottom + 18}" '
                     f'text-anchor="middle">{kind}</text>')  # fmt: skip
    for j, r in enumerate(reports):
        parts.append(f'<rect x="24" y="{44 + j * 18}" width="12" height="12" '
                     f'fill="{COLORS[j % 4]}"/><text x="42" y="{54 + j * 18}">'
                     f"{r['model']} · {r['score']}/{r['total']} · "
                     f"{r['avg_seconds']} s</text>")  # fmt: skip
    return "\n".join([*parts, "</svg>"]) + "\n"


def compare(models: list[str] | None = None, tools: list[dict] | None = None) -> list[dict]:
    """Run the set on each model, print a table and save memory/finetune/eval-*.json."""
    from .finetune import finetune_dir
    from .recap import RecapStore

    cfg = load_config()
    models = models or [cfg["finetune"]["ollama_base"], cfg["finetune"]["ollama_name"]]
    if tools is None:
        tools = json.loads((finetune_dir() / "generated" / "tools.json").read_text("utf-8"))
    ev = Evaluator(tools)
    reports = []
    for m in models:
        print(f"\n== {m}")
        rep = ev.run(m, lambda k, r: print(f"  {'✓' if r['ok'] else '✗'} {k:8} {r['input'][:55]!r}"
                                            f" -> {str(r['got'])[:50]!r}"))  # fmt: skip
        reports.append(rep)
    print("\nmodel                      " + "  ".join(f"{k:>8}" for k in reports[0]["by_kind"]))
    for r in reports:
        cells = "  ".join(f"{r['by_kind'][k]:>3}/{r['of_kind'][k]:<4}" for k in r["by_kind"])
        print(f"{r['model']:26} {cells}  total {r['score']}/{r['total']}  {r['avg_seconds']} s")
    trend = RecapStore()  # each score joins the weekly recap's trend (by model)
    for r in reports:
        trend.save_eval(r)
    trend.close()
    out = finetune_dir() / f"eval-{time.strftime('%Y%m%d-%H%M')}.json"
    out.write_text(json.dumps(reports, ensure_ascii=False, indent=1), encoding="utf-8")
    out.with_suffix(".svg").write_text(chart_svg(reports), encoding="utf-8")
    log_event("eval", models=models, scores=[r["score"] for r in reports], file=str(out))
    print(f"Saved {out}")
    return reports
