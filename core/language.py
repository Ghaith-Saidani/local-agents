"""Which language Vision answers in, and so which voice speaks.

Your rule: the language decides the voice.
    English (you write or speak English, or ask for English)  -> answer in English, Alan
    French  (you write or speak French, or ask for French)    -> answer in French, Jessica
An explicit request ("answer in English", "parle en français") wins over the language
you used to ask.
"""

from __future__ import annotations

import re

# common short words: counting them tells the two languages apart (accents alone mislead:
# an English weather answer can mention "Île-de-France")
FR_WORDS = frozenset("""
    le la les un une des du de et est sont pour avec dans sur que qui quoi quel quelle quels
    comment pourquoi est-ce je tu il elle nous vous ils mon ma mes ton ta tes votre vos pas
    ne ce cette ces au aux oui non bonjour merci tout très plus mais ou donc car aujourd'hui
    demain rappelle-moi peux fais
""".split())  # noqa: SIM905 (readable word list)  # fmt: skip
EN_WORDS = frozenset("""
    the a an and is are for with in on that what which how why i you he she we they my your
    his her our their not this these to of it do does can please hello thanks today tomorrow
    remind me be have has was were will would should
""".split())  # noqa: SIM905 (readable word list)  # fmt: skip

_REQUEST = [
    ("en", re.compile(
        r"\b(?:in|en)\s+(?:english|anglais)\b|\b(?:speak|reply|answer|talk)\s+english\b|"
        r"\b(?:parle|réponds|reponds|parlez|répondez)\s+(?:en\s+)?anglais\b", re.IGNORECASE)),
    ("fr", re.compile(
        r"\b(?:in|en)\s+(?:french|français|francais)\b|\b(?:speak|reply|answer|talk)\s+french\b|"
        r"\b(?:parle|réponds|reponds|parlez|répondez)\s+(?:en\s+)?(?:français|francais)\b",
        re.IGNORECASE)),
]  # fmt: skip

NAMES = {"fr": "French", "en": "English"}


def requested_language(text: str) -> str | None:
    """'fr' or 'en' when the message asks for a language ("can you speak French?" too)."""
    for lang, pattern in _REQUEST:
        if pattern.search(text):
            return lang
    return None


def language_of(text: str, default: str = "en") -> str:
    """'fr' or 'en' from common words; `default` when it's a tie."""
    words = re.findall(r"[a-zàâçéèêëîïôûùüÿœ'-]+", text.lower())
    # "peux-tu" also counts as "peux" + "tu" (it was a tie with "me" -> English)
    words += [part for w in words if "-" in w for part in w.split("-")]
    fr = sum(w in FR_WORDS for w in words)
    en = sum(w in EN_WORDS for w in words)
    if fr == en:
        return default
    return "fr" if fr > en else "en"


def reply_language(user_text: str) -> str:
    """The language Vision must answer in: an explicit request, else the user's own."""
    return requested_language(user_text) or language_of(user_text)
