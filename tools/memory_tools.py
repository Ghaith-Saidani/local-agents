"""Tools that let Vision read and write its own long-term memory."""

from core.tools import tool


@tool(tier=1)
def remember(fact: str, ctx) -> str:
    """Save a lasting fact about the user or their projects to long-term memory
    (preferences, skills, projects, people, decisions). Write ONE short sentence
    in ENGLISH, in the third person, e.g. "The user prefers answers in French."
    """
    m = ctx.store.add_memory("profile", fact, source="vision")
    return "Saved to memory." if m else "Already known."


@tool(tier=0)
def search_memory(query: str, ctx) -> list:
    """Search long-term memory for facts related to the query."""
    kinds = None if not ctx.allow_cloud else ("lesson", "skill")
    return [m["content"] for m in ctx.store.search_memories(query, k=5, kinds=kinds)]
