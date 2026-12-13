"""The language rule: the language decides the answer and the voice
(English -> Alan, French -> Jessica); an explicit request wins."""

import pytest

from core.language import language_of, reply_language, requested_language


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("How is my computer doing today?", "en"),
        ("Comment va mon ordinateur aujourd'hui ?", "fr"),
        ("Rappelle-moi demain à 14h d'appeler la banque", "fr"),
        ("Remind me tomorrow to call the bank", "en"),
        ("Paris: light drizzle, 4 to 7 °C in Île-de-France, the rain stops at noon", "en"),
        ("Il fait 7 °C à Paris et la pluie s'arrête à midi", "fr"),
    ],
)
def test_language_of_text(text, lang):
    assert language_of(text) == lang


@pytest.mark.parametrize(
    ("text", "lang"),
    [
        ("Réponds en anglais : quel temps fait-il ?", "en"),  # French message, English asked
        ("Parle anglais s'il te plaît", "en"),
        ("Answer in French please: how is my PC?", "fr"),  # English message, French asked
        ("Can you speak French?", "fr"),  # answered in French, by Jessica
        ("What's the weather in Paris?", None),
    ],
)
def test_explicit_requests(text, lang):
    assert requested_language(text) == lang


def test_reply_language_prefers_the_request():
    assert reply_language("Réponds en anglais : comment va mon PC ?") == "en"
    assert reply_language("Comment va mon PC ?") == "fr"
    assert reply_language("Answer in French: how is my PC?") == "fr"
    assert reply_language("How is my PC?") == "en"


def test_brain_is_told_the_reply_language(store):
    from conftest import FakeRouter, say

    from core.orchestrator import Vision

    router = FakeRouter([say("It's fine."), say('{"facts": []}')])
    vision = Vision(store, router=router)
    vision.auto_route = False
    cid = store.create_conversation("q")["id"]
    import asyncio

    asyncio.run(vision.handle(cid, "Réponds en anglais : comment va mon PC ?"))
    system = router.calls[0]["messages"][-2]["content"]
    assert system.rstrip().endswith("Write your answer in English.")
    vision.library.close()


def test_hyphenated_french_words_count():
    # found by the Phase 6 evaluation: this got an English answer
    assert reply_language("Peux-tu me conseiller pour mieux dormir ?") == "fr"
    assert reply_language("Can you help me with my e-mail?") == "en"
