"""
Tests for cli.py — CLI entry point and command functions
"""
import argparse
import sys
from datetime import date
from unittest.mock import MagicMock, patch, call

import pytest

import cli as cli_module
from cli import (
    cmd_backfill_create,
    cmd_backfill_list,
    cmd_backfill_status,
    cmd_checkpoint_cleanup,
    cmd_checkpoint_list,
    cmd_stats,
    main,
    parse_date,
)


# ---------------------------------------------------------------------------
# parse_date tests
# ---------------------------------------------------------------------------

class TestParseDate:
    def test_valid_date(self):
        d = parse_date("2024-01-15")
        assert d == date(2024, 1, 15)

    def test_invalid_format_raises(self):
        with pytest.raises(argparse.ArgumentTypeError, match="Invalid date format"):
            parse_date("15/01/2024")

    def test_invalid_value_raises(self):
        with pytest.raises(argparse.ArgumentTypeError):
            parse_date("2024-13-01")


# ---------------------------------------------------------------------------
# cmd_backfill_create tests
# ---------------------------------------------------------------------------

class TestCmdBackfillCreate:
    def _make_args(self, db="test.db", collector="RSSCollector",
                   start_date="2024-01-01", end_date="2024-01-07"):
        args = MagicMock()
        args.db = db
        args.collector = collector
        args.start_date = start_date
        args.end_date = end_date
        return args

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_creates_job_and_prints(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.create_backfill_job.return_value = "job-123"

        args = self._make_args()
        cmd_backfill_create(args)

        out = capsys.readouterr().out
        assert "job-123" in out
        assert "RSSCollector" in out

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_exits_on_error(self, mock_db_cls, mock_cp_cls, mock_bm_cls):
        mock_bm = mock_bm_cls.return_value
        mock_bm.create_backfill_job.side_effect = Exception("DB error")

        with pytest.raises(SystemExit) as exc_info:
            cmd_backfill_create(self._make_args())
        assert exc_info.value.code == 1


# ---------------------------------------------------------------------------
# cmd_backfill_list tests
# ---------------------------------------------------------------------------

class TestCmdBackfillList:
    def _make_args(self, collector=None, status=None):
        args = MagicMock()
        args.db = "test.db"
        args.collector = collector
        args.status = status
        return args

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_no_jobs_prints_message(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.list_backfill_jobs.return_value = []

        cmd_backfill_list(self._make_args())

        out = capsys.readouterr().out
        assert "No backfill jobs found" in out

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_lists_jobs(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.list_backfill_jobs.return_value = [
            {
                "job_id": "job-1",
                "collector_name": "RSSCollector",
                "start_date": "2024-01-01",
                "end_date": "2024-01-07",
                "status": "completed",
                "items_processed": 100,
                "created_at": "2024-01-01T00:00:00",
                "started_at": "2024-01-01T01:00:00",
                "finished_at": "2024-01-01T02:00:00",
            }
        ]

        cmd_backfill_list(self._make_args())

        out = capsys.readouterr().out
        assert "job-1" in out
        assert "RSSCollector" in out

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_lists_jobs_with_no_started_at(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.list_backfill_jobs.return_value = [
            {
                "job_id": "job-2",
                "collector_name": "HNCollector",
                "start_date": "2024-02-01",
                "end_date": "2024-02-07",
                "status": "pending",
                "items_processed": 0,
                "created_at": "2024-02-01T00:00:00",
                "started_at": None,
                "finished_at": None,
            }
        ]

        cmd_backfill_list(self._make_args())
        out = capsys.readouterr().out
        assert "job-2" in out


# ---------------------------------------------------------------------------
# cmd_backfill_status tests
# ---------------------------------------------------------------------------

class TestCmdBackfillStatus:
    def _make_args(self, job_id="job-123"):
        args = MagicMock()
        args.db = "test.db"
        args.job_id = job_id
        return args

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_job_not_found_exits(self, mock_db_cls, mock_cp_cls, mock_bm_cls):
        mock_bm = mock_bm_cls.return_value
        mock_bm.get_backfill_job.return_value = None

        with pytest.raises(SystemExit) as exc_info:
            cmd_backfill_status(self._make_args())
        assert exc_info.value.code == 1

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_shows_job_details(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.get_backfill_job.return_value = {
            "job_id": "job-123",
            "collector_name": "RSSCollector",
            "start_date": "2024-01-01",
            "end_date": "2024-01-07",
            "status": "completed",
            "items_processed": 50,
            "created_at": "2024-01-01T00:00:00",
            "started_at": "2024-01-01T01:00:00",
            "finished_at": "2024-01-01T02:00:00",
            "checkpoint": None,
        }

        cmd_backfill_status(self._make_args())

        out = capsys.readouterr().out
        assert "job-123" in out
        assert "completed" in out

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_shows_checkpoint_info(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.get_backfill_job.return_value = {
            "job_id": "job-123",
            "collector_name": "RSSCollector",
            "start_date": "2024-01-01",
            "end_date": "2024-01-07",
            "status": "running",
            "items_processed": 20,
            "created_at": "2024-01-01T00:00:00",
            "started_at": "2024-01-01T01:00:00",
            "finished_at": None,
            "checkpoint": {
                "status": "active",
                "updated_at": "2024-01-01T01:30:00",
                "error_count": 0,
                "progress_data": {
                    "current_date": "2024-01-03",
                    "processed_dates": ["2024-01-01", "2024-01-02"],
                },
                "last_error": None,
            },
        }

        cmd_backfill_status(self._make_args())

        out = capsys.readouterr().out
        assert "Checkpoint" in out

    @patch("cli.BackfillManager")
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_shows_last_error(self, mock_db_cls, mock_cp_cls, mock_bm_cls, capsys):
        mock_bm = mock_bm_cls.return_value
        mock_bm.get_backfill_job.return_value = {
            "job_id": "job-123",
            "collector_name": "RSSCollector",
            "start_date": "2024-01-01",
            "end_date": "2024-01-07",
            "status": "failed",
            "items_processed": 5,
            "created_at": "2024-01-01T00:00:00",
            "started_at": "2024-01-01T01:00:00",
            "finished_at": None,
            "checkpoint": {
                "status": "failed",
                "updated_at": "2024-01-01T01:30:00",
                "error_count": 3,
                "progress_data": {"current_date": "2024-01-02", "processed_dates": []},
                "last_error": "Connection timeout",
            },
        }

        cmd_backfill_status(self._make_args())
        out = capsys.readouterr().out
        assert "Connection timeout" in out


# ---------------------------------------------------------------------------
# cmd_checkpoint_list tests
# ---------------------------------------------------------------------------

class TestCmdCheckpointList:
    def _make_args(self, collector=None):
        args = MagicMock()
        args.db = "test.db"
        args.collector = collector
        return args

    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_no_checkpoints_prints_message(self, mock_db_cls, mock_cp_cls, capsys):
        mock_cp = mock_cp_cls.return_value
        mock_cp.list_active_checkpoints.return_value = []

        cmd_checkpoint_list(self._make_args())
        assert "No active checkpoints found" in capsys.readouterr().out

    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_lists_checkpoints(self, mock_db_cls, mock_cp_cls, capsys):
        mock_cp = mock_cp_cls.return_value
        mock_cp.list_active_checkpoints.return_value = [
            {
                "job_id": "cp-1",
                "collector_name": "RSSCollector",
                "status": "active",
                "created_at": "2024-01-01T00:00:00",
                "updated_at": "2024-01-01T01:00:00",
                "error_count": 0,
                "progress_data": {"items_processed": 42},
                "last_error": None,
            }
        ]

        cmd_checkpoint_list(self._make_args())
        out = capsys.readouterr().out
        assert "cp-1" in out

    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_shows_last_error(self, mock_db_cls, mock_cp_cls, capsys):
        mock_cp = mock_cp_cls.return_value
        mock_cp.list_active_checkpoints.return_value = [
            {
                "job_id": "cp-2",
                "collector_name": "HNCollector",
                "status": "failed",
                "created_at": "2024-01-01T00:00:00",
                "updated_at": "2024-01-01T01:00:00",
                "error_count": 2,
                "progress_data": {"items_processed": 0},
                "last_error": "Network timeout",
            }
        ]

        cmd_checkpoint_list(self._make_args())
        out = capsys.readouterr().out
        assert "Network timeout" in out


# ---------------------------------------------------------------------------
# cmd_checkpoint_cleanup tests
# ---------------------------------------------------------------------------

class TestCmdCheckpointCleanup:
    @patch("cli.CheckpointManager")
    @patch("cli.Database")
    def test_prints_count(self, mock_db_cls, mock_cp_cls, capsys):
        mock_cp = mock_cp_cls.return_value
        mock_cp.cleanup_old_checkpoints.return_value = 5

        args = MagicMock()
        args.db = "test.db"
        args.days = 7

        cmd_checkpoint_cleanup(args)
        out = capsys.readouterr().out
        assert "5" in out


# ---------------------------------------------------------------------------
# cmd_stats tests
# ---------------------------------------------------------------------------

class TestCmdStats:
    @patch("cli.Database")
    def test_shows_stats(self, mock_db_cls, capsys):
        mock_db = mock_db_cls.return_value
        mock_db.get_run_stats.return_value = {
            "total_runs": 10,
            "successful_runs": 8,
            "failed_runs": 2,
            "avg_duration_ms": 1500,
        }

        args = MagicMock()
        args.db = "test.db"
        args.collector = None

        cmd_stats(args)
        out = capsys.readouterr().out
        assert "10" in out
        assert "1.50s" in out

    @patch("cli.Database")
    def test_shows_stats_no_avg_duration(self, mock_db_cls, capsys):
        mock_db = mock_db_cls.return_value
        mock_db.get_run_stats.return_value = {
            "total_runs": 0,
            "successful_runs": 0,
            "failed_runs": 0,
        }

        args = MagicMock()
        args.db = "test.db"
        args.collector = None

        cmd_stats(args)
        out = capsys.readouterr().out
        assert "Total runs: 0" in out


# ---------------------------------------------------------------------------
# main() tests
# ---------------------------------------------------------------------------

class TestMain:
    @patch("sys.argv", ["cli.py"])
    def test_no_command_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    @patch("sys.argv", ["cli.py", "backfill"])
    def test_backfill_no_subcommand_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    @patch("sys.argv", ["cli.py", "checkpoint"])
    def test_checkpoint_no_subcommand_exits(self):
        with pytest.raises(SystemExit) as exc_info:
            main()
        assert exc_info.value.code == 1

    @patch("cli.cmd_stats")
    @patch("sys.argv", ["cli.py", "--db", "mydb.db", "stats"])
    def test_stats_command_invokes_cmd_stats(self, mock_cmd_stats):
        main()
        mock_cmd_stats.assert_called_once()

    @patch("cli.cmd_backfill_create")
    @patch("sys.argv", ["cli.py", "backfill", "create", "RSSCollector", "2024-01-01", "2024-01-07"])
    def test_backfill_create_invokes_cmd(self, mock_cmd):
        main()
        mock_cmd.assert_called_once()

    @patch("cli.cmd_backfill_list")
    @patch("sys.argv", ["cli.py", "backfill", "list"])
    def test_backfill_list_invokes_cmd(self, mock_cmd):
        main()
        mock_cmd.assert_called_once()

    @patch("cli.cmd_checkpoint_cleanup")
    @patch("sys.argv", ["cli.py", "checkpoint", "cleanup"])
    def test_checkpoint_cleanup_invokes_cmd(self, mock_cmd):
        main()
        mock_cmd.assert_called_once()

    @patch("cli.cmd_checkpoint_list")
    @patch("sys.argv", ["cli.py", "checkpoint", "list"])
    def test_checkpoint_list_invokes_cmd(self, mock_cmd):
        main()
        mock_cmd.assert_called_once()
