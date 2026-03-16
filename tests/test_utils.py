"""Tests for utils.py"""

import pytest

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from utils import (
    format_answer,
    format_no_results,
    jaccard_similarity,
    normalise,
    score_relevance,
    tokenise,
)


class TestNormalise:
    def test_lowercases_text(self):
        assert normalise("Hello World") == "hello world"

    def test_strips_punctuation(self):
        assert normalise("What is Python?") == "what is python"

    def test_collapses_whitespace(self):
        assert normalise("too   many   spaces") == "too many spaces"

    def test_empty_string(self):
        assert normalise("") == ""


class TestTokenise:
    def test_returns_list_of_strings(self):
        result = tokenise("machine learning")
        assert isinstance(result, list)
        assert all(isinstance(t, str) for t in result)

    def test_removes_stopwords_by_default(self):
        tokens = tokenise("what is Python")
        assert "what" not in tokens
        assert "is" not in tokens
        assert "python" in tokens

    def test_keep_stopwords(self):
        tokens = tokenise("what is Python", remove_stopwords=False)
        assert "what" in tokens
        assert "is" in tokens

    def test_empty_input(self):
        assert tokenise("") == []


class TestJaccardSimilarity:
    def test_identical_sets(self):
        assert jaccard_similarity({"a", "b"}, {"a", "b"}) == 1.0

    def test_disjoint_sets(self):
        assert jaccard_similarity({"a"}, {"b"}) == 0.0

    def test_partial_overlap(self):
        result = jaccard_similarity({"a", "b"}, {"b", "c"})
        assert 0.0 < result < 1.0

    def test_empty_sets(self):
        assert jaccard_similarity(set(), set()) == 0.0


class TestScoreRelevance:
    def test_high_score_for_matching_text(self):
        score = score_relevance("python programming", "Python is a programming language")
        assert score > 0.3

    def test_zero_score_for_unrelated_text(self):
        score = score_relevance("python", "cooking recipe ingredients")
        assert score == 0.0

    def test_score_in_range(self):
        score = score_relevance("machine learning", "machine learning algorithms")
        assert 0.0 <= score <= 1.0


class TestFormatAnswer:
    def test_includes_answer_text(self):
        result = format_answer("This is an answer.", 0.8)
        assert "This is an answer." in result

    def test_includes_confidence_percentage(self):
        result = format_answer("Answer text.", 0.75)
        assert "75%" in result

    def test_includes_bar(self):
        result = format_answer("Answer.", 0.5)
        assert "Confidence:" in result


class TestFormatNoResults:
    def test_includes_query(self):
        result = format_no_results("unicorn facts")
        assert "unicorn facts" in result

    def test_suggests_rephrasing(self):
        result = format_no_results("anything")
        assert "rephras" in result.lower() or "broaden" in result.lower()
