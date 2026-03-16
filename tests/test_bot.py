"""Tests for bot.py"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from bot import InformationBot


@pytest.fixture
def bot():
    return InformationBot(max_results=3, confidence_threshold=0.1)


class TestInformationBotAnswer:
    def test_returns_dict_with_required_keys(self, bot):
        result = bot.answer("What is Python?")
        for key in ("query", "answer", "confidence", "topic", "formatted"):
            assert key in result

    def test_known_query_returns_answer(self, bot):
        result = bot.answer("Python programming language")
        assert result["answer"] is not None
        assert "Python" in result["answer"] or "python" in result["answer"].lower()

    def test_unknown_query_returns_none_answer(self):
        strict_bot = InformationBot(confidence_threshold=0.99)
        result = strict_bot.answer("zzz xyzzy nonsense")
        assert result["answer"] is None

    def test_confidence_in_range(self, bot):
        result = bot.answer("git version control")
        assert 0.0 <= result["confidence"] <= 1.0

    def test_empty_query_returns_empty_result(self, bot):
        result = bot.answer("")
        assert result["answer"] is None
        assert result["confidence"] == 0.0

    def test_whitespace_only_query(self, bot):
        result = bot.answer("   ")
        assert result["answer"] is None

    def test_query_preserved_in_result(self, bot):
        query = "What is Docker?"
        result = bot.answer(query)
        assert result["query"] == query

    def test_formatted_field_is_string(self, bot):
        result = bot.answer("machine learning")
        assert isinstance(result["formatted"], str)


class TestInformationBotSearch:
    def test_returns_list(self, bot):
        results = bot.search("Python programming")
        assert isinstance(results, list)

    def test_max_results_respected(self):
        small_bot = InformationBot(max_results=2, confidence_threshold=0.0)
        results = small_bot.search("programming language")
        assert len(results) <= 2

    def test_results_sorted_by_confidence(self, bot):
        results = bot.search("python programming language")
        if len(results) > 1:
            scores = [r["confidence"] for r in results]
            assert scores == sorted(scores, reverse=True)

    def test_empty_query_returns_empty_list(self, bot):
        assert bot.search("") == []


class TestInformationBotGreet:
    def test_greet_mentions_bot_name(self):
        b = InformationBot(bot_name="TestBot")
        assert "TestBot" in b.greet()

    def test_greet_mentions_entry_count(self, bot):
        greeting = bot.greet()
        assert any(char.isdigit() for char in greeting)


class TestInformationBotInit:
    def test_default_init(self):
        b = InformationBot()
        assert b.bot_name == "InfoBot"
        assert b.max_results == 3
        assert b.confidence_threshold == 0.3

    def test_custom_init(self):
        b = InformationBot(bot_name="MyBot", max_results=5, confidence_threshold=0.5)
        assert b.bot_name == "MyBot"
        assert b.max_results == 5
        assert b.confidence_threshold == 0.5
