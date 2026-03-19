"""
Tests for cli.py init wizard (cmd_init, _prompt, _prompt_bool, _prompt_schedule).
"""
import argparse
import sys
from io import StringIO
from pathlib import Path
from unittest.mock import patch, MagicMock

import pytest
import yaml

from cli import cmd_init, _prompt, _prompt_bool, _prompt_schedule


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------

def _make_init_args(config, force=False):
    args = MagicMock(spec=argparse.Namespace)
    args.config = config
    args.force = force
    return args


def _run_wizard(tmp_path, inputs, force=False):
    """Feed *inputs* (list of str) via stdin and run the wizard."""
    config_file = str(tmp_path / "config.yaml")
    stdin_data = "\n".join(inputs) + "\n"
    args = _make_init_args(config_file, force=force)
    with patch("builtins.input", side_effect=inputs):
        cmd_init(args)
    return config_file


# ---------------------------------------------------------------------------
# _prompt tests
# ---------------------------------------------------------------------------

class TestPrompt:
    def test_returns_default_on_empty(self):
        with patch("builtins.input", return_value=""):
            result = _prompt("Question", default="default_val")
        assert result == "default_val"

    def test_returns_user_input(self):
        with patch("builtins.input", return_value="user_value"):
            result = _prompt("Question", default="default_val")
        assert result == "user_value"

    def test_valid_list_accepts_valid(self):
        with patch("builtins.input", return_value="b"):
            result = _prompt("Question", valid=["a", "b", "c"])
        assert result == "b"

    def test_valid_list_reprompts_on_invalid(self):
        side_effects = ["invalid", "a"]
        with patch("builtins.input", side_effect=side_effects):
            result = _prompt("Question", valid=["a", "b"])
        assert result == "a"

    def test_optional_allows_empty(self):
        with patch("builtins.input", return_value=""):
            result = _prompt("Question", default="", optional=True)
        assert result == ""

    def test_eof_exits(self):
        with patch("builtins.input", side_effect=EOFError):
            with pytest.raises(SystemExit):
                _prompt("Question", default="val")

    def test_keyboard_interrupt_exits(self):
        with patch("builtins.input", side_effect=KeyboardInterrupt):
            with pytest.raises(SystemExit):
                _prompt("Question", default="val")


# ---------------------------------------------------------------------------
# _prompt_bool tests
# ---------------------------------------------------------------------------

class TestPromptBool:
    def test_yes_returns_true(self):
        for ans in ("y", "Y", "yes", "YES"):
            with patch("builtins.input", return_value=ans):
                assert _prompt_bool("Question") is True

    def test_no_returns_false(self):
        for ans in ("n", "N", "no", "NO"):
            with patch("builtins.input", return_value=ans):
                assert _prompt_bool("Question") is False

    def test_empty_returns_default_true(self):
        with patch("builtins.input", return_value=""):
            assert _prompt_bool("Question", default=True) is True

    def test_empty_returns_default_false(self):
        with patch("builtins.input", return_value=""):
            assert _prompt_bool("Question", default=False) is False

    def test_eof_exits(self):
        with patch("builtins.input", side_effect=EOFError):
            with pytest.raises(SystemExit):
                _prompt_bool("Question")


# ---------------------------------------------------------------------------
# _prompt_schedule tests
# ---------------------------------------------------------------------------

class TestPromptSchedule:
    def test_preset_choice_1(self):
        with patch("builtins.input", return_value="1"):
            cron = _prompt_schedule("hn", "0 * * * *")
        assert cron == "0 * * * *"

    def test_preset_choice_2(self):
        with patch("builtins.input", return_value="2"):
            cron = _prompt_schedule("github", "0 */6 * * *")
        assert cron == "0 */6 * * *"

    def test_preset_choice_3(self):
        with patch("builtins.input", return_value="3"):
            cron = _prompt_schedule("rss", "*/30 * * * *")
        assert cron == "*/30 * * * *"

    def test_preset_choice_4(self):
        with patch("builtins.input", return_value="4"):
            cron = _prompt_schedule("rss", "*/30 * * * *")
        assert cron == "0 0 * * *"

    def test_custom_cron(self):
        side_effects = ["5", "0 2 * * 1"]
        with patch("builtins.input", side_effect=side_effects):
            cron = _prompt_schedule("github", "0 */6 * * *")
        assert cron == "0 2 * * 1"


# ---------------------------------------------------------------------------
# Full wizard integration tests
# ---------------------------------------------------------------------------

class TestCmdInit:
    def _all_defaults_inputs(self):
        """Minimal inputs that accept all defaults."""
        return [
            "",          # db path → default
            "",          # log level → INFO
            "",          # json format → Y (true)
            "",          # log file → blank (optional)
            "",          # enable github → Y
            "1",         # github schedule
            "",          # github timeout → 30
            "",          # github language → blank
            "",          # github since → daily
            "",          # enable hn → Y
            "1",         # hn schedule
            "",          # hn timeout → 15
            "",          # hn limit → 30
            "",          # enable rss → Y
            "1",         # rss schedule
            "",          # rss timeout → 20
            "",          # rss feed url → blank to stop
        ]

    def test_writes_config_file(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        assert (tmp_path / "config.yaml").exists()

    def test_config_is_valid_yaml(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        assert isinstance(data, dict)

    def test_config_has_required_sections(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        assert "database" in data
        assert "logging" in data
        assert "collectors" in data

    def test_default_db_path(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        assert data["database"]["path"] == "data/information_bot.db"

    def test_all_collectors_enabled_by_default(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        collectors = data["collectors"]
        assert collectors["github"]["enabled"] is True
        assert collectors["hn"]["enabled"] is True
        assert collectors["rss"]["enabled"] is True

    def test_disable_github_collector(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = [
            "",    # db path
            "",    # log level
            "",    # json format
            "",    # log file
            "n",   # disable github
            "",    # enable hn
            "1",   # hn schedule
            "",    # hn timeout
            "",    # hn limit
            "",    # enable rss
            "1",   # rss schedule
            "",    # rss timeout
            "",    # rss feeds
        ]
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        assert data["collectors"]["github"]["enabled"] is False

    def test_custom_log_level(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = [
            "",        # db path
            "DEBUG",   # log level
            "",        # json format
            "",        # log file
            "n",       # disable github
            "n",       # disable hn
            "n",       # disable rss
        ]
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        assert data["logging"]["level"] == "DEBUG"

    def test_rss_feeds_written(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = [
            "",    # db path
            "",    # log level
            "",    # json format
            "",    # log file
            "n",   # disable github
            "n",   # disable hn
            "",    # enable rss
            "1",   # rss schedule
            "",    # rss timeout
            "https://example.com/feed.xml",
            "https://other.org/rss.xml",
            "",    # stop
        ]
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        feeds = data["collectors"]["rss"].get("feeds", [])
        assert "https://example.com/feed.xml" in feeds
        assert "https://other.org/rss.xml" in feeds

    def test_existing_config_backed_up(self, tmp_path):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("old: content\n")
        args = _make_init_args(str(config_path), force=True)
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        backup = tmp_path / "config.yaml.bak"
        assert backup.exists()
        assert backup.read_text() == "old: content\n"

    def test_existing_config_no_overwrite_aborts(self, tmp_path):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("old: content\n")
        args = _make_init_args(str(config_path))
        with patch("builtins.input", return_value="n"):
            with pytest.raises(SystemExit):
                cmd_init(args)
        assert config_path.read_text() == "old: content\n"

    def test_force_flag_skips_overwrite_prompt(self, tmp_path):
        config_path = tmp_path / "config.yaml"
        config_path.write_text("old: content\n")
        args = _make_init_args(str(config_path), force=True)
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(config_path) as f:
            data = yaml.safe_load(f)
        assert "database" in data

    def test_github_language_and_since(self, tmp_path):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = [
            "",         # db path
            "",         # log level
            "",         # json format
            "",         # log file
            "",         # enable github
            "2",        # schedule: every 6h
            "",         # timeout
            "python",   # language
            "weekly",   # since
            "n",        # disable hn
            "n",        # disable rss
        ]
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        with open(tmp_path / "config.yaml") as f:
            data = yaml.safe_load(f)
        github = data["collectors"]["github"]
        assert github["language"] == "python"
        assert github["since"] == "weekly"

    def test_output_printed_to_stdout(self, tmp_path, capsys):
        args = _make_init_args(str(tmp_path / "config.yaml"))
        inputs = self._all_defaults_inputs()
        with patch("builtins.input", side_effect=inputs):
            cmd_init(args)
        captured = capsys.readouterr()
        assert "Setup Wizard" in captured.out
        assert "Next steps" in captured.out
