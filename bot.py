"""
bot.py – core InformationBot logic.
"""

from __future__ import annotations

import logging
import os
from typing import Dict, List, Optional

from knowledge_base import KnowledgeBase
from utils import format_answer, format_no_results, score_relevance

logger = logging.getLogger(__name__)


class InformationBot:
    """Answer natural-language questions using a knowledge base."""

    def __init__(
        self,
        knowledge_base_path: Optional[str] = None,
        max_results: int = 3,
        confidence_threshold: float = 0.3,
        bot_name: str = "InfoBot",
    ) -> None:
        self.bot_name = bot_name
        self.max_results = max_results
        self.confidence_threshold = confidence_threshold

        kb_path = knowledge_base_path or os.getenv("KNOWLEDGE_BASE_PATH")
        self.kb = KnowledgeBase(path=kb_path)
        logger.info(
            "%s initialised (max_results=%d, threshold=%.2f).",
            self.bot_name,
            self.max_results,
            self.confidence_threshold,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def answer(self, query: str) -> Dict:
        """
        Return the best answer for *query*.

        The returned dict has the keys:
            query      – the original query string
            answer     – the answer text (str), or None if nothing found
            confidence – relevance score of the top result [0.0, 1.0]
            topic      – topic label of the top result, or None
            formatted  – a human-readable string ready for display
        """
        if not query or not query.strip():
            return self._empty_result(query)

        candidates = self._rank_candidates(query)
        if not candidates:
            return self._empty_result(query)

        top = candidates[0]
        return {
            "query": query,
            "answer": top["entry"]["answer"],
            "confidence": top["score"],
            "topic": top["entry"].get("topic"),
            "formatted": format_answer(top["entry"]["answer"], top["score"]),
        }

    def search(self, query: str) -> List[Dict]:
        """
        Return up to *max_results* ranked results for *query*.

        Each item in the list has the same shape as the dict returned by
        :meth:`answer`.
        """
        if not query or not query.strip():
            return []

        candidates = self._rank_candidates(query)
        results = []
        for item in candidates:
            results.append(
                {
                    "query": query,
                    "answer": item["entry"]["answer"],
                    "confidence": item["score"],
                    "topic": item["entry"].get("topic"),
                    "formatted": format_answer(item["entry"]["answer"], item["score"]),
                }
            )
        return results

    def greet(self) -> str:
        return (
            f"Hi! I'm {self.bot_name}. Ask me anything – type 'exit' to quit.\n"
            f"I currently have {len(self.kb.entries)} topics in my knowledge base."
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _rank_candidates(self, query: str) -> List[Dict]:
        """Score every knowledge base entry against *query* and return top hits."""
        scored: List[Dict] = []
        for entry in self.kb.entries:
            searchable = " ".join(
                [entry.get("topic", "")]
                + entry.get("keywords", [])
                + [entry.get("answer", "")]
            )
            score = score_relevance(query, searchable)
            if score >= self.confidence_threshold:
                scored.append({"entry": entry, "score": score})

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[: self.max_results]

    def _empty_result(self, query: str) -> Dict:
        return {
            "query": query,
            "answer": None,
            "confidence": 0.0,
            "topic": None,
            "formatted": format_no_results(query or "(empty query)"),
        }
