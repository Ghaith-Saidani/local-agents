"""Self-made skills (core/skills.py): checks, the write -> test -> fix loop, approval,
use as tools, routing in code and noticing repeated requests. Docker is replaced by a
fake runner; the real sandbox is checked by healthcheck.py."""

import asyncio

import pytest
from conftest import FakeRouter, say

from core.orchestrator import Vision
from core.skills import (
    MAKE_SKILL,
    SkillError,
    Skills,
    check_code,
    normalize_test,
    parse_answer,
)

GOOD = '''import math

def run(radius: float, digits: int = 2) -> float:
    """Area of a circle."""
    return round(math.pi * radius ** 2, digits)
'''
TEST = """from skill import run
assert run(1) == 3.14
print("ok")
"""


def answer(name="circle_area", code=GOOD, test=TEST, desc="Computes the area of a circle."):
    return say(f"NAME: {name}\nDESCRIPTION: {desc}\n```python\n{code}```\n```python\n{test}```")


class FakeRunner:
    """Plays the Docker sandbox: test results in order; run() returns a fixed value."""

    def __init__(self, results=((True, "ok"),), value=3.14):
        self.results = list(results)
        self.value = value
        self.ran = []

    def test(self, folder):
        assert (folder / "skill.py").is_file() and (folder / "test_skill.py").is_file()
        return self.results.pop(0)

    def run(self, folder, args):
        self.ran.append((folder.name, args))
        return self.value


def run(coro):
    return asyncio.run(coro)


def make(store, script, runner=None):
    router = FakeRouter(script)
    return Skills(router, store, runner=runner or FakeRunner()), router


async def yes(action, details):
    return True


async def no(action, details):
    return False


# ---------- checks ----------
def test_check_code_schema_from_type_hints():
    code = (
        "from typing import Literal, Optional, Union\n"
        "def run(t: Union[int, float], unit: Literal['c', 'f'] = 'c', "
        "tags: Optional[list[str]] = None, *, loud: bool = False) -> str:\n    return ''\n"
    )
    schema = check_code(code)
    assert schema["required"] == ["t"]
    props = schema["properties"]
    assert props["t"]["type"] == "number"  # Union[int, float]: 98.6 must stay 98.6
    assert props["unit"] == {
        "type": "string",
        "enum": ["c", "f"],
        "description": "optional, default 'c'",
    }
    assert props["tags"]["type"] == "array" and props["loud"]["type"] == "boolean"


@pytest.mark.parametrize(
    "code, why",
    [
        ("import os\ndef run(x: str) -> str: return x", "module 'os'"),
        ("import urllib.request\ndef run(x: str) -> str: return x", "urllib.request"),
        ("from subprocess import run as r\ndef run(x: str) -> str: return x", "subprocess"),
        ("def run(x: str) -> str: return open(x).read()", "'open'"),
        ("def run(x: str) -> str: return eval(x)", "'eval'"),
        ("def run(x: str) -> str: return x.__class__", "__class__"),
        ("def run(x) -> str: return x", "type hint"),
        ("def run(*args: str) -> str: return ''", "plain named"),
        ("def go(x: str) -> str: return x", "run(...)"),
        ("def run(x: str) -> str: return r\\b'", "syntax error line 1"),
    ],
)
def test_check_code_refuses(code, why):
    with pytest.raises(SkillError, match=why.replace("(", r"\(").replace(")", r"\)")):
        check_code(code)


def test_parse_answer_and_test_imports():
    data = parse_answer(answer(name="Circle Area!").content)
    assert data["name"] == "circle_area_" and data["code"] == GOOD and data["test"] == TEST
    assert data["description"] == "Computes the area of a circle."
    with pytest.raises(SkillError, match="two"):
        parse_answer("NAME: x\n```python\nprint(1)\n```")
    fixed = normalize_test("import math\nfrom circle_area import run\n", "circle_area")
    assert fixed == "import math\nfrom skill import run\n"


def test_make_skill_requests_are_recognized():
    for text in [
        "Make a tool that converts Celsius to Fahrenheit",
        "can you write me a small skill to count words?",
        "Crée un outil qui calcule des jours entre deux dates",
        "Fais-moi un outil pour convertir des euros",
    ]:
        assert MAKE_SKILL.search(text), text
    for text in ["What tools do I need to fix a bike?", "Explique-moi les outils Git", "hello"]:
        assert not MAKE_SKILL.search(text), text


# ---------- write -> test -> fix -> approve ----------
def test_create_fixes_then_saves_after_approval(store):
    runner = FakeRunner(
        results=[(False, "line 2: run(1) returned 3.14159, expected 3.14"), (True, "ok")]
    )
    skills, router = make(store, [answer(), answer()], runner)
    seen = []

    async def approve(action, details):
        seen.append((action, details))
        return True

    s = run(skills.create("Make a tool that computes a circle's area", approve))
    assert s["status"] == "approved" and s["attempts"] == 2
    # the second request showed the model what went wrong
    assert "returned 3.14159" in router.calls[1]["messages"][-1]["content"]
    assert router.calls[1]["temperature"] > router.calls[0]["temperature"]
    action, details = seen[0]
    assert action == "save_skill" and details["code"] == GOOD and details["test_result"] == "ok"
    assert (skills.store.folder("circle_area") / "skill.py").read_text(encoding="utf-8") == GOOD
    mem = store.list_memories("skill")
    assert mem[0]["source"] == "skill:circle_area" and "area of a circle" in mem[0]["content"]


def test_unsafe_code_is_never_run(store):
    bad = "import os\ndef run(x: str) -> str:\n    return os.getcwd()\n"
    runner = FakeRunner(results=[(True, "ok")])
    skills, router = make(store, [answer(code=bad), answer()], runner)
    s = run(skills.create("make a tool", yes))
    assert s["status"] == "approved" and s["attempts"] == 2
    assert "module 'os' is not allowed" in router.calls[1]["messages"][-1]["content"]
    assert runner.results == []  # only the safe version reached the sandbox


def test_skill_memory_is_saved_even_next_to_a_similar_fact(store):
    store.add_memory("profile", "Skill `circle_area`: Computes the area of a circle.")
    skills, _ = make(store, [answer()])
    run(skills.create("make a tool", yes))
    assert [m["source"] for m in store.list_memories("skill")] == ["skill:circle_area"]


def test_denied_skill_is_not_a_tool(store):
    skills, _ = make(store, [answer()])
    s = run(skills.create("make a tool", no))
    assert s["status"] == "rejected"
    assert skills.as_tools() == [] and store.list_memories("skill") == []
    with pytest.raises(SkillError):
        run(skills.run("circle_area", {"radius": 1}))


def test_gives_up_after_max_attempts(store):
    runner = FakeRunner(results=[(False, "boom")] * 4)
    skills, _ = make(store, [answer()] * 4, runner)
    s = run(skills.create("make a tool", yes))
    assert s["status"] == "failed" and s["attempts"] == 4
    assert skills.store.get("circle_area") is None


# ---------- using skills ----------
def test_approved_skill_runs_as_a_tool(store):
    runner = FakeRunner(value=12.57)
    skills, _ = make(store, [answer()], runner)
    run(skills.create("make a tool", yes))
    (tool,) = skills.as_tools()
    assert tool.name == "skill_circle_area" and tool.tier == 1
    assert tool.parameters["required"] == ["radius"]
    out = run(tool.func(radius=2, unknown="dropped"))
    assert out == "12.57" and runner.ran == [("circle_area", {"radius": 2})]
    assert skills.store.get("circle_area")["uses"] == 1
    assert skills.delete("circle_area") and store.list_memories("skill") == []


def test_chat_uses_a_matching_skill_in_code(store):
    runner = FakeRunner(value=78.54)
    router = FakeRouter(
        [
            answer(),  # writes the skill (approved below)
            say('{"use": true, "radius": 5}'),  # routing: the message wants this skill
            say("The area is 78.54."),  # the brain answers from the result
        ]
    )
    skills = Skills(router, store, runner=runner)
    run(skills.create("make a tool", yes))
    vision = Vision(store, router=router, skills=skills)
    vision.auto_route = False
    cid = store.create_conversation("area")["id"]
    events = []

    async def emit(e):
        events.append(e)

    out = run(vision.handle(cid, "computes the area of a circle with radius 5", emit))
    assert out["answer"] == "The area is 78.54."
    assert runner.ran == [("circle_area", {"radius": 5})]
    calls = [e for e in events if e["type"] == "tool_call"]
    assert calls[0]["tool"] == "skill_circle_area" and calls[0]["args"] == {"radius": 5}
    brain_messages = router.calls[2]["messages"]
    assert "78.54" in brain_messages[-1]["content"]
    assert len(router.calls) == 3  # no reflection after a skill: it is a task, not a fact


def test_chat_make_a_tool_asks_for_approval(store):
    router = FakeRouter([answer(), say("Done: the tool is ready."), say('{"facts": []}')])
    skills = Skills(router, store, runner=FakeRunner())

    asked = []

    class Approvals:
        async def request(self, **kw):
            asked.append(kw)
            return True

    vision = Vision(store, router=router, approvals=Approvals(), skills=skills)
    vision.auto_route = False
    cid = store.create_conversation("tool")["id"]
    run(vision.handle(cid, "Make a tool that computes the area of a circle"))
    (one,) = asked
    assert one["tool"] == "save_skill" and one["agent"] == "skills" and one["tier"] == 2
    assert skills.store.get("circle_area")["status"] == "approved"


# ---------- noticing repetition ----------
def test_repeated_requests_suggest_a_tool_once(store):
    skills, router = make(
        store, [say('{"fits": true, "idea": "Make a tool that converts euros to dollars."}')]
    )
    asks = ["convert 20 euros to dollars please", "convert 35 euros to dollars please"]
    assert [run(skills.notice(t)) for t in asks] == [None, None]
    idea = run(skills.notice("convert 50 euros to dollars please"))
    assert idea == "Make a tool that converts euros to dollars."
    assert len(router.calls) == 1
    assert run(skills.notice("convert 70 euros to dollars please")) is None  # already suggested
    assert run(skills.notice("Make a tool that converts euros to dollars")) is None


def test_expired_card_keeps_the_skill_waiting(store):
    skills, _ = make(store, [answer()])

    def decided(status):
        async def approve(action, details):
            aid = store.create_approval(tool=action, args=details, tier=2, agent="skills",
                                        conversation_id=None)  # fmt: skip
            store.set_approval(aid, status)
            return False

        return approve

    assert run(skills.create("make a tool", decided("expired")))["status"] == "pending"
    assert run(skills.ask_approval("circle_area", decided("denied")))["status"] == "rejected"


def test_names_cannot_escape_the_skills_folder(store):
    skills, _ = make(store, [])
    keep = store.base_dir / "keep.txt"
    keep.write_text("x")
    for bad in ["..", "../memory", "a/b", "."]:
        assert skills.delete(bad) is False
        with pytest.raises(SkillError):
            skills.store.folder(bad)
    assert keep.exists()


def test_skill_tool_name_is_fixed_and_results_capped(store):
    runner = FakeRunner(value="x" * 10_000)
    skills, _ = make(store, [answer()], runner)
    run(skills.create("make a tool", yes))
    (tool,) = skills.as_tools()
    out = run(tool.func(radius=1))
    assert len(out) < 4100 and out.endswith("[cut]")
    run(tool.func(radius=1, _name="other"))  # no hidden argument to override: dropped
    assert runner.ran[-1] == ("circle_area", {"radius": 1})
