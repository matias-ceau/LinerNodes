"""What the host says is kept for years: nothing in it may stop being true.

The writer is told so, and this makes sure of it: a sentence that leans on the day it was
written is taken out. "You heard it a lot in 2022" stays true, "you last heard it in 2022"
is false as soon as the track plays.
"""

from __future__ import annotations

import re

_SENTENCE = re.compile(r"(?<=[.!?…])\s+")
_MANY = (
    r"(?:\d+|un|une|deux|trois|quatre|cinq|six|sept|huit|neuf|dix|quelques|plusieurs)"
)
_AGO = r"(?:ann[ée]es?|ans?|mois|semaines?|jours?|heures?|décennies?|ans|siècles?)"
_RELATIVE = re.compile(
    "|".join(
        (
            r"\b(?:avant-)?hier\b",
            r"\b(?:cette semaine|ce mois-ci|cette année|ces jours-ci|en ce moment)\b",
            r"\b(?:semaine|année|mois|été|hiver|automne|printemps) (?:derni[eè]re?|passée?)\b",
            r"\bces derni(?:ers|ères) (?:temps|jours|semaines|mois|années)\b",
            r"\b(?:récemment|dernièrement|tout juste|ces temps-ci)\b",
            (
                rf"\bil y a (?:à peine |près de |plus de |environ )?(?:{_MANY}|peu|longtemps)"
                rf"(?: {_AGO})?\b"
            ),
            rf"\bdepuis (?:{_MANY}) {_AGO}\b",
            r"\b(?:yesterday|recently|lately|nowadays|not long ago)\b",
            r"\b(?:last|this|past) (?:week|month|year|summer|winter|spring|autumn)\b",
            r"\b(?:years?|months?|weeks?|days?) ago\b",
        )
    ),
    re.IGNORECASE,
)
_LISTENER = re.compile(r"\b(?:vous|vos|votre|you|your)\b", re.IGNORECASE)
# Of the listener, all that the next time the track plays makes false.
_COUNTED = re.compile(
    "|".join(
        (
            r"\b(?:dernière|première|énième|\w+ième) (?:fois|écoute)\b",
            r"\b(?:fois|reprises|écoutes au compteur)\b(?!.*\ben (?:19|20)\d\d\b)",
            r"\bjamais\b|\bpas encore\b|\bn'avez (?:pas|plus|guère)\b",
            r"\b(?:découvrez|découverte pour vous|rare|rarement|peu écouté)\b",
            r"\b(?:last|first) (?:time|heard|listened)\b|\btimes\b(?!.*\bin (?:19|20)\d\d\b)",
            r"\b(?:never|not yet|rarely|seldom)\b",
        )
    ),
    re.IGNORECASE,
)


def lasts(sentence: str) -> bool:
    """Whether a sentence is as true in some years as today."""
    if _RELATIVE.search(sentence):
        return False
    return not (_LISTENER.search(sentence) and _COUNTED.search(sentence))


def lasting(text: str) -> str:
    """A text without its sentences that will not last."""
    return " ".join(one for one in _SENTENCE.split(text) if lasts(one)).strip()
