"""
utils.py – text processing and formatting helpers.
"""

from __future__ import annotations

import re
import textwrap
from typing import List


# ---------------------------------------------------------------------------
# Text normalisation
# ---------------------------------------------------------------------------

_STOP_WORDS = frozenset(
    {
        "a", "an", "the", "is", "it", "in", "on", "at", "to", "for",
        "of", "and", "or", "but", "with", "by", "from", "as", "be",
        "was", "are", "were", "has", "have", "had", "do", "does", "did",
        "what", "how", "why", "when", "where", "who", "which",
    }
)


def normalise(text: str) -> str:
    """Lower-case, strip punctuation, and collapse whitespace."""
    text = text.lower()
    text = re.sub(r"[^\w\s]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


def tokenise(text: str, remove_stopwords: bool = True) -> List[str]:
    """Split normalised text into tokens, optionally dropping stop words."""
    tokens = normalise(text).split()
    if remove_stopwords:
        tokens = [t for t in tokens if t not in _STOP_WORDS]
    return tokens


# ---------------------------------------------------------------------------
# Relevance scoring
# ---------------------------------------------------------------------------

def jaccard_similarity(set_a: set, set_b: set) -> float:
    """Return the Jaccard similarity coefficient of two sets."""
    if not set_a and not set_b:
        return 0.0
    intersection = len(set_a & set_b)
    union = len(set_a | set_b)
    return intersection / union


def score_relevance(query: str, text: str) -> float:
    """
    Score how relevant *text* is to *query* using token overlap.

    Returns a float in [0.0, 1.0].
    """
    query_tokens = set(tokenise(query))
    text_tokens = set(tokenise(text))
    return jaccard_similarity(query_tokens, text_tokens)


# ---------------------------------------------------------------------------
# Output formatting
# ---------------------------------------------------------------------------

def format_answer(answer: str, confidence: float, width: int = 80) -> str:
    """Wrap *answer* and append a confidence indicator."""
    wrapped = textwrap.fill(answer, width=width)
    bar_length = 20
    filled = round(confidence * bar_length)
    bar = "█" * filled + "░" * (bar_length - filled)
    return f"{wrapped}\n  Confidence: [{bar}] {confidence:.0%}"


def format_no_results(query: str) -> str:
    """Return a user-friendly message when no answers are found."""
    return (
        f'Sorry, I couldn\'t find relevant information for: "{query}"\n'
        "Try rephrasing your question or broadening your search terms."
    )
