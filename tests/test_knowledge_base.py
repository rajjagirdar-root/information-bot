"""Tests for knowledge_base.py"""

import json
import os
import sys
import tempfile

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from knowledge_base import KnowledgeBase


class TestKnowledgeBaseBuiltIn:
    def setup_method(self):
        self.kb = KnowledgeBase()

    def test_loads_entries(self):
        assert len(self.kb.entries) > 0

    def test_entries_have_required_keys(self):
        for entry in self.kb.entries:
            assert "id" in entry
            assert "topic" in entry
            assert "keywords" in entry
            assert "answer" in entry

    def test_get_by_id_found(self):
        entry = self.kb.get_by_id("python-overview")
        assert entry is not None
        assert entry["topic"] == "Python"

    def test_get_by_id_not_found(self):
        assert self.kb.get_by_id("does-not-exist") is None

    def test_search_by_topic(self):
        results = self.kb.search_by_topic("Python")
        assert len(results) >= 1
        assert any(e["id"] == "python-overview" for e in results)

    def test_search_by_topic_case_insensitive(self):
        assert self.kb.search_by_topic("python") == self.kb.search_by_topic("PYTHON")

    def test_search_by_topic_no_match(self):
        assert self.kb.search_by_topic("zzznomatch") == []

    def test_all_keywords_returns_list(self):
        keywords = self.kb.all_keywords()
        assert isinstance(keywords, list)
        assert len(keywords) > 0

    def test_entries_property_returns_copy(self):
        entries_a = self.kb.entries
        entries_b = self.kb.entries
        assert entries_a is not entries_b


class TestKnowledgeBaseFromFile:
    def _write_temp_kb(self, data):
        tmp = tempfile.NamedTemporaryFile(
            mode="w", suffix=".json", delete=False, encoding="utf-8"
        )
        json.dump(data, tmp)
        tmp.close()
        return tmp.name

    def test_loads_from_valid_file(self):
        sample = [
            {
                "id": "test-entry",
                "topic": "Test",
                "keywords": ["test", "sample"],
                "answer": "This is a test answer.",
            }
        ]
        path = self._write_temp_kb(sample)
        try:
            kb = KnowledgeBase(path=path)
            assert len(kb.entries) == 1
            assert kb.get_by_id("test-entry") is not None
        finally:
            os.unlink(path)

    def test_raises_for_missing_file(self):
        with pytest.raises(FileNotFoundError):
            KnowledgeBase(path="/nonexistent/path/kb.json")

    def test_raises_for_invalid_json_structure(self):
        path = self._write_temp_kb({"not": "a list"})
        try:
            with pytest.raises(ValueError):
                KnowledgeBase(path=path)
        finally:
            os.unlink(path)
