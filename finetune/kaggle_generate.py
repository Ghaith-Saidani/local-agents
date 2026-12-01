"""Kaggle job 1 of 2: write Vision's training examples with a bigger open model.

Runs on a free Kaggle GPU (not on your PC). It reads `spec.json` (made by
`python vision.py finetune build`): the categories of examples, Vision's real prompts and
tool list, and the rated answers you ticked (`mine.jsonl`). A teacher model (Qwen3-14B,
served by Ollama on the Kaggle GPU) then:
  1. writes realistic user messages for each category,
  2. answers the chat ones as Vision should (style, language rule, honesty),
  3. rewrites your corrected answers so they follow your correction.
Routing and tool-call targets are built by construction from the category, not by the
teacher, so their labels are always right.

Output (in /kaggle/working): train.jsonl, eval.jsonl, stats.json.
"""

import json
import random
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests

OLLAMA = "http://127.0.0.1:11434"
OUT = Path("/kaggle/working")
random.seed(6)


def sh(cmd: str) -> None:
    print("$", cmd, flush=True)
    subprocess.run(cmd, shell=True, check=True)


def find_input(name: str) -> Path:
    hits = sorted(Path("/kaggle/input").rglob(name))
    if not hits:
        raise SystemExit(f"{name} not found under /kaggle/input")
    return hits[0]


def start_teacher(model: str) -> None:
    sh("apt-get -qq update && apt-get -qq install -y zstd > /dev/null")
    sh("curl -fsSL https://ollama.com/install.sh | sh > /dev/null")
    env = "OLLAMA_NUM_PARALLEL=4 OLLAMA_KEEP_ALIVE=-1 OLLAMA_CONTEXT_LENGTH=4096"
    subprocess.Popen(f"{env} ollama serve > /kaggle/working/ollama.log 2>&1", shell=True)
    for _ in range(60):
        try:
            requests.get(OLLAMA, timeout=2)
            break
        except requests.RequestException:
            time.sleep(1)
    sh(f"ollama pull {model} > /dev/null")


def chat(model: str, messages: list, schema: dict | None = None, temperature: float = 0.7):
    body = {
        "model": model,
        "messages": messages,
        "stream": False,
        "think": False,
        "options": {"temperature": temperature, "num_ctx": 4096, "num_predict": 700},
    }
    if schema:
        body["format"] = schema
    for attempt in range(3):
        try:
            r = requests.post(f"{OLLAMA}/api/chat", json=body, timeout=600)
            r.raise_for_status()
            text = r.json()["message"]["content"].strip()
            return json.loads(text) if schema else text
        except (requests.RequestException, ValueError, KeyError) as e:
            print("teacher error, retrying:", e, flush=True)
            time.sleep(2 + attempt * 3)
    return None


LIST_SCHEMA = {
    "type": "object",
    "properties": {"items": {"type": "array", "items": {"type": "string"}}},
    "required": ["items"],
}
PAIR_SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"message": {"type": "string"}, "value": {"type": "string"}},
                "required": ["message", "value"],
            },
        }
    },
    "required": ["items"],
}


def write_messages(spec: dict, cat: dict) -> list:
    """User messages (or message/value pairs) for one category, deduplicated."""
    teacher, langs = spec["teacher"], cat["langs"]
    pairs = bool(cat.get("value"))
    jobs = []
    # extra batches: duplicates and off-topic messages get dropped
    n_batches = -(-cat["count"] // spec["batch"]) * (2 if cat.get("must_contain") else 1) + 2
    for i in range(n_batches):
        lang = langs[i % len(langs)]
        topic = random.choice(spec["topics"])
        prompt = spec["writer_prompt"].format(
            n=spec["batch"],
            desc=cat["desc"],
            language=spec["language_names"][lang],
            topic=topic,
            value=cat.get("value", ""),
        )
        jobs.append((lang, [{"role": "user", "content": prompt}]))
    schema = PAIR_SCHEMA if pairs else LIST_SCHEMA
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda job: chat(teacher, job[1], schema, 0.95), jobs))
    seen, out = set(), []
    for (lang, _), res in zip(jobs, results, strict=True):
        for item in (res or {}).get("items", []):
            msg = ((item.get("message") if pairs else item) or "").strip()
            key = msg.lower()
            words = cat.get("must_contain")
            if len(msg) < 4 or key in seen or (words and not any(w in key for w in words)):
                continue
            seen.add(key)
            value = (item.get("value") or "").strip() if pairs else ""
            out.append({"message": msg, "value": value, "lang": lang})
    random.shuffle(out)
    return out[: cat["count"]]


def persona_system(spec: dict, answer_lang: str) -> str:
    return spec["persona"] + f"\n\nWrite your answer in {spec['language_names'][answer_lang]}."


def build_answer(spec: dict, cat: dict, item: dict) -> dict | None:
    """A chat example: Vision's system prompt + tools, the message, the teacher's answer."""
    lang = cat.get("answer_lang") or item["lang"]
    teacher_system = persona_system(spec, lang) + "\n\n" + spec["style_guide"]
    if cat.get("guide"):
        teacher_system += "\n" + cat["guide"]
    answer = chat(
        spec["teacher"],
        [
            {"role": "system", "content": teacher_system},
            {"role": "user", "content": item["message"]},
        ],
        temperature=0.6,
    )
    if not answer or "http" in answer:
        return None
    return {
        "category": cat["name"],
        "tools": True,
        "messages": [
            {"role": "system", "content": persona_system(spec, lang)},
            {"role": "user", "content": item["message"]},
            {"role": "assistant", "content": answer},
        ],
    }


def build_route(spec: dict, cat: dict, item: dict) -> dict:
    """A routing example: the label comes from the category, never from a model."""
    prompt = spec["route_prompt"].format(
        date=spec["date"], projects=spec["projects"], history="(none)", message=item["message"]
    )
    target = json.dumps({"route": cat["route"], "query": item["message"]}, ensure_ascii=False)
    return {
        "category": cat["name"],
        "tools": False,
        "messages": [
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": target},
        ],
    }


def build_tool_call(spec: dict, cat: dict, item: dict) -> dict:
    """A tool-call example: the user's words -> the right tool with the right arguments."""
    arg = cat.get("arg")
    args = {arg: item["value"] if cat.get("value") else item["message"]} if arg else {}
    lang = cat.get("answer_lang") or item["lang"]
    return {
        "category": cat["name"],
        "tools": True,
        "messages": [
            {"role": "system", "content": persona_system(spec, lang)},
            {"role": "user", "content": item["message"]},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"type": "function",
                                "function": {"name": cat["tool"], "arguments": args}}],
            },
        ],
    }  # fmt: skip


def build_mine(spec: dict, row: dict) -> dict | None:
    """Your ticked answers: kept as they are (👍) or rewritten to follow your correction."""
    answer = row["answer"]
    if row.get("correction"):
        answer = chat(
            spec["teacher"],
            [{"role": "user", "content": spec["correction_prompt"].format(**row)}],
            temperature=0.3,
        )
        if not answer:
            return None
    return {
        "category": "mine",
        "tools": True,
        "messages": [
            {"role": "system", "content": persona_system(spec, row["lang"])},
            {"role": "user", "content": row["prompt"]},
            {"role": "assistant", "content": answer},
        ],
    }


def main() -> None:
    spec = json.loads(find_input("spec.json").read_text(encoding="utf-8"))
    mine_path = find_input("mine.jsonl")
    mine = [json.loads(line) for line in mine_path.read_text(encoding="utf-8").splitlines() if line]
    start_teacher(spec["teacher"])
    t0 = time.time()

    examples, stats = [], {}
    for cat in spec["categories"]:
        items = write_messages(spec, cat)
        if cat["kind"] == "answer":
            with ThreadPoolExecutor(4) as pool:
                answers = pool.map(lambda it, c=cat: build_answer(spec, c, it), items)
                built = [e for e in answers if e]
        elif cat["kind"] == "route":
            built = [build_route(spec, cat, it) for it in items]
        else:
            built = [build_tool_call(spec, cat, it) for it in items]
        stats[cat["name"]] = len(built)
        examples += built
        print(f"{cat['name']}: {len(built)} examples ({time.time() - t0:.0f} s)", flush=True)

    mine_built = [e for e in (build_mine(spec, r) for r in mine) if e]
    stats["mine"] = len(mine_built)

    random.shuffle(examples)
    n_eval = max(10, len(examples) // 20)
    eval_set, train = examples[:n_eval], examples[n_eval:] + mine_built * 3  # yours count more
    random.shuffle(train)
    for name, rows in (("train.jsonl", train), ("eval.jsonl", eval_set)):
        with open(OUT / name, "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    (OUT / "tools.json").write_text(json.dumps(spec["tools"]), encoding="utf-8")
    stats.update(train=len(train), eval=len(eval_set), minutes=round((time.time() - t0) / 60, 1))
    (OUT / "stats.json").write_text(json.dumps(stats, indent=1), encoding="utf-8")
    print(json.dumps(stats, indent=1), flush=True)
    sh("pkill ollama || true")


if __name__ == "__main__":
    main()
