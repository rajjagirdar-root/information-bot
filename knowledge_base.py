"""
knowledge_base.py – knowledge base loader and in-memory store.

Each entry in the knowledge base is a dict with at minimum:
    {
        "id":       str   – unique identifier
        "topic":    str   – short topic label
        "keywords": list  – list of keyword strings
        "answer":   str   – the answer text
    }
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Built-in sample knowledge base
# ---------------------------------------------------------------------------

_BUILT_IN_ENTRIES: List[Dict] = [
    {
        "id": "python-overview",
        "topic": "Python",
        "keywords": ["python", "programming", "language", "interpreted", "general purpose"],
        "answer": (
            "Python is a high-level, interpreted, general-purpose programming language "
            "created by Guido van Rossum and first released in 1991. It emphasises code "
            "readability and supports multiple programming paradigms including procedural, "
            "object-oriented, and functional programming."
        ),
    },
    {
        "id": "machine-learning",
        "topic": "Machine Learning",
        "keywords": ["machine learning", "ml", "ai", "model", "training", "algorithm"],
        "answer": (
            "Machine learning (ML) is a branch of artificial intelligence that enables "
            "systems to learn from data and improve their performance over time without "
            "being explicitly programmed. Common approaches include supervised learning, "
            "unsupervised learning, and reinforcement learning."
        ),
    },
    {
        "id": "git-overview",
        "topic": "Git",
        "keywords": ["git", "version control", "vcs", "repository", "commit", "branch"],
        "answer": (
            "Git is a distributed version control system designed to handle projects of "
            "any size with speed and efficiency. It was created by Linus Torvalds in 2005. "
            "Git tracks changes to files, supports non-linear development through branching, "
            "and enables multiple developers to collaborate on the same codebase."
        ),
    },
    {
        "id": "rest-api",
        "topic": "REST API",
        "keywords": ["rest", "api", "http", "endpoint", "request", "response", "web service"],
        "answer": (
            "A REST (Representational State Transfer) API is a web service interface that "
            "uses standard HTTP methods (GET, POST, PUT, DELETE) to interact with resources "
            "identified by URLs. REST APIs are stateless, meaning each request contains all "
            "the information needed to process it independently."
        ),
    },
    {
        "id": "docker-overview",
        "topic": "Docker",
        "keywords": ["docker", "container", "image", "containerisation", "dockerfile"],
        "answer": (
            "Docker is an open-source platform for developing, shipping, and running "
            "applications in containers. Containers package an application with all its "
            "dependencies into a standardised unit, ensuring consistent behaviour across "
            "different environments from a developer's laptop to production."
        ),
    },
    {
        "id": "sql-overview",
        "topic": "SQL",
        "keywords": ["sql", "database", "query", "relational", "table", "select"],
        "answer": (
            "SQL (Structured Query Language) is a standardised language for managing and "
            "querying relational databases. It supports data definition (CREATE, ALTER, DROP), "
            "data manipulation (INSERT, UPDATE, DELETE), and data querying (SELECT). Popular "
            "SQL databases include PostgreSQL, MySQL, and SQLite."
        ),
    },
    {
        "id": "open-source",
        "topic": "Open Source",
        "keywords": ["open source", "license", "free software", "oss", "contribution"],
        "answer": (
            "Open-source software is software whose source code is made publicly available "
            "under a licence that grants users the right to use, study, modify, and distribute "
            "it. Common licences include MIT, Apache 2.0, and GPL. Open-source development "
            "fosters collaboration and transparency across the global developer community."
        ),
    },
    {
        "id": "agile-methodology",
        "topic": "Agile",
        "keywords": ["agile", "scrum", "sprint", "iteration", "kanban", "methodology"],
        "answer": (
            "Agile is an iterative approach to software development that emphasises "
            "collaboration, flexibility, and delivering working software frequently. Teams "
            "work in short cycles called sprints (typically 1–4 weeks), continuously "
            "gathering feedback and adapting priorities. Scrum and Kanban are two widely "
            "used Agile frameworks."
        ),
    },
]


# ---------------------------------------------------------------------------
# KnowledgeBase class
# ---------------------------------------------------------------------------

class KnowledgeBase:
    """Load and query a collection of knowledge entries."""

    def __init__(self, path: Optional[str] = None) -> None:
        self._entries: List[Dict] = []
        if path:
            self._load_from_file(path)
        else:
            self._entries = list(_BUILT_IN_ENTRIES)
        logger.info("Knowledge base loaded with %d entries.", len(self._entries))

    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------

    def _load_from_file(self, path: str) -> None:
        file_path = Path(path)
        if not file_path.exists():
            raise FileNotFoundError(f"Knowledge base file not found: {path}")
        with file_path.open("r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list):
            raise ValueError("Knowledge base JSON must be a list of entry objects.")
        self._entries = data
        logger.debug("Loaded %d entries from %s.", len(self._entries), path)

    # ------------------------------------------------------------------
    # Querying
    # ------------------------------------------------------------------

    @property
    def entries(self) -> List[Dict]:
        return list(self._entries)

    def get_by_id(self, entry_id: str) -> Optional[Dict]:
        for entry in self._entries:
            if entry.get("id") == entry_id:
                return entry
        return None

    def search_by_topic(self, topic: str) -> List[Dict]:
        topic_lower = topic.lower()
        return [e for e in self._entries if topic_lower in e.get("topic", "").lower()]

    def all_keywords(self) -> List[str]:
        keywords: List[str] = []
        for entry in self._entries:
            keywords.extend(entry.get("keywords", []))
        return keywords
