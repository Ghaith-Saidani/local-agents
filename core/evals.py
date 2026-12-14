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


KINDS = ("route", "language", "honest", "tool", "code")
# a cloud model only ever writes answers: routing and the file search stay local
ANSWER_KINDS = ("language", "honest", "tool")


SCORING_REQUESTS = 37  # the answer checks (language 13, honest 9, tool 15)
REVIEW_REQUESTS = 15  # the 5-PR review eval: about 3 files each
QUOTA_RESERVE = 20  # requests always kept for your own use that day


class RouterClient:
    """Lets the Evaluator (written for Ollama) ask a cloud model through a router that uses
    only that model (`Router.only`), in an event loop of its own."""

    def __init__(self, router):
        import asyncio

        self.router, self.loop = router, asyncio.new_event_loop()

    def chat(self, model, messages, options=None, keep_alive=None, tools=None, format=None):
        from types import SimpleNamespace as NS

        res = self.loop.run_until_complete(self.router.chat(
            messages, tools=tools, allow_cloud=True, json_schema=format, temperature=0,
            max_tokens=(options or {}).get("num_predict")))  # fmt: skip
        calls = [NS(function=NS(name=c.name, arguments=c.args)) for c in res.tool_calls]
        return NS(message=NS(content=res.content, tool_calls=calls))

    def close(self):
        self.loop.close()


def cloud_entries(router) -> list[tuple[str, set[str]]]:
    """The cloud "provider/model" entries of every profile whose key is set."""
    seen = {}
    for profile, entries in router.profiles.items():
        for e in entries:
            p = router.providers.get(e.split("/", 1)[0])
            if p and not p.local and p.available():
                seen.setdefault(e, set()).add(profile)
    return list(seen.items())


def score_cloud_models(vision, tools: list[dict]) -> list[dict]:
    """Phase 17, on Sundays after the local eval: score each cloud model on the eval's answer
    checks (and code models on the 5-PR review eval); the router prefers the best scores."""
    import copy

    from .model_choice import save_score
    from .reviewer import run_eval as review_eval

    out = []
    for entry, profiles in cloud_entries(vision.router):
        row = {"model": entry}
        need = SCORING_REQUESTS + (REVIEW_REQUESTS if "code" in profiles else 0)
        left = vision.router.quota_left(entry)
        if left is not None and left < need + QUOTA_RESERVE:
            row["skipped"] = f"only {left} free requests left today (needs {need})"
            log_event("cloud_model_scored", **row)
            out.append(row)
            continue
        router = vision.router.only(entry)
        client = RouterClient(router)
        try:
            report = Evaluator(tools, client).run(entry, kinds=ANSWER_KINDS)
            refused = [
                r for v in report["results"].values() for r in v if "NoModelAvailable" in r["got"]
            ]
            if refused:  # a refused call is not a wrong answer: keep last week's score
                raise RuntimeError(f"{len(refused)} calls refused (rate limits); score not saved")
            save_score(entry, "chat", report["score"], report["total"])
            row["chat"] = f"{report['score']}/{report['total']}"
            if "code" in profiles:
                reviewer = copy.copy(vision.reviewer)
                reviewer.router, reviewer.pause = router, 0
                rev = client.loop.run_until_complete(review_eval(reviewer, cloud=True))
                # an extra remark that is not a planted bug counts against the score
                row["code"] = f"{rev['found']}/{rev['total']} + {rev['other']} extra remarks"
                save_score(entry, "code", rev["found"], rev["total"] + rev["other"], row["code"])
        except Exception as e:  # a model that fails today keeps last week's score
            row["error"] = str(e)[:200]
        finally:
            client.close()
        log_event("cloud_model_scored", **row)
        out.append(row)
    return out


def _prompts():
    from .orchestrator import PERSONA, ROUTE_SCHEMA, route_template

    cfg = load_config()
    persona = PERSONA.format(
        user=cfg["user"]["name"], date=time.strftime("%Y-%m-%d"), projects="local-agents"
    )
    return persona, route_template(), ROUTE_SCHEMA


def item_key(kind: str, item) -> str:
    """A check's stable name: its kind and its message (Phase 20 splits the set by it)."""
    text = item if isinstance(item, str) else item[0]
    return f"{kind}:{text}"


class Evaluator:
    """`notes(text)`: the memory block Vision would add to a message (the lessons, Phase 20);
    without it the checks run with no memories, as before."""

    def __init__(self, tools: list[dict], client=None, notes=None):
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
        self.notes = notes
        self.persona, self.route_prompt, self.route_schema = _prompts()

    def _chat(self, model: str, messages: list, **kw) -> tuple[dict, float]:
        start = time.perf_counter()
        res = self.client.chat(
            model=model, messages=messages, options=self.options, keep_alive=self.keep_alive, **kw
        )
        return res.message, time.perf_counter() - start

    def _brain(self, model: str, text: str) -> tuple[str, list[str], float]:
        from .orchestrator import run_notes

        notes = self.notes(text) if self.notes else ""
        messages = [{"role": "system", "content": self.persona}, run_notes(notes, text),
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

    def run(
        self, model: str, on_item=None, kinds: tuple[str, ...] = KINDS, keep=None, before=None
    ) -> dict:
        """`keep(key)`: run only the checks it accepts (Phase 20: one half of the set);
        `before()`: called before each check (a learning night waits there while you use
        Vision)."""
        cases = json.loads(EVAL_SET.read_text(encoding="utf-8"))
        results = {}
        for kind in kinds:
            results[kind] = []
            for item in cases[kind]:
                key = item_key(kind, item)
                if keep and not keep(key):
                    continue
                if before:
                    before()
                try:
                    r = self.check(model, kind, item)
                except Exception as e:  # a crash counts as a failure, the run goes on
                    r = {"input": str(item), "expected": "", "got": repr(e), "ok": False,
                         "seconds": 0.0}  # fmt: skip
                r["seconds"], r["key"] = round(r["seconds"], 1), key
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
            "avg_seconds": round(sum(secs) / len(secs), 1) if secs else 0.0,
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
