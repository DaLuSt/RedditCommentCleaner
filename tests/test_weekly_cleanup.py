"""Tests for weekly_cleanup.py — _should_delete, _load_credentials, and main()."""

import os
import time
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import praw
import pytest

from redditcleaner.ci.weekly_cleanup import (
    AGE_THRESHOLD_DAYS,
    _load_credentials,
    _should_delete,
    main,
)

# ── Helpers ───────────────────────────────────────────────────────────────────

def _item(score: int, age_days: int) -> SimpleNamespace:
    """Build a fake PRAW item with the given score and age."""
    now_utc = datetime.now(UTC)
    created_utc = now_utc.timestamp() - age_days * 86400
    return SimpleNamespace(score=score, created_utc=created_utc)


_SECRET_COMMENT_BODY = "super secret comment body nobody should see"
_SECRET_SUBREDDIT = "myEmbarrassingSubreddit"
_SECRET_POST_TITLE = "My extremely private post title"
_SECRET_USERNAME = "totally-private-username"


def _fake_comment(score=0, age_days=0):
    comment = MagicMock()
    comment.created_utc = time.time() - age_days * 86400
    comment.score = score
    comment.subreddit = _SECRET_SUBREDDIT
    comment.body = _SECRET_COMMENT_BODY
    comment.id = "secretid1"
    return comment


def _fake_submission(score=0, age_days=0):
    submission = MagicMock()
    submission.created_utc = time.time() - age_days * 86400
    submission.score = score
    submission.subreddit = _SECRET_SUBREDDIT
    submission.title = _SECRET_POST_TITLE
    submission.id = "secretid2"
    return submission


def _fake_reddit(comments, submissions):
    reddit = MagicMock()
    reddit.user.me.return_value = _SECRET_USERNAME
    reddit.redditor.return_value.comments.new.return_value = comments
    reddit.redditor.return_value.submissions.new.return_value = submissions
    return reddit


# ── _should_delete ────────────────────────────────────────────────────────────

class TestShouldDelete:
    def test_score_zero_is_deleted(self):
        assert _should_delete(_item(score=0, age_days=0)) is True

    def test_score_negative_is_deleted(self):
        assert _should_delete(_item(score=-5, age_days=0)) is True

    def test_score_one_old_enough_is_deleted(self):
        assert _should_delete(_item(score=1, age_days=AGE_THRESHOLD_DAYS + 1)) is True

    def test_score_one_too_new_is_kept(self):
        assert _should_delete(_item(score=1, age_days=AGE_THRESHOLD_DAYS - 1)) is False

    def test_score_one_exactly_threshold_is_kept(self):
        # boundary: age == threshold (not strictly greater) → keep
        assert _should_delete(_item(score=1, age_days=AGE_THRESHOLD_DAYS)) is False

    def test_score_two_is_always_kept(self):
        assert _should_delete(_item(score=2, age_days=365)) is False

    def test_high_score_old_is_kept(self):
        assert _should_delete(_item(score=100, age_days=1000)) is False


# ── _load_credentials ─────────────────────────────────────────────────────────

class TestLoadCredentials:
    _ENV_VARS = {
        "REDDIT_CLIENT_ID":     "id123",
        "REDDIT_CLIENT_SECRET": "secret456",
        "REDDIT_USERNAME":      "testuser",
        "REDDIT_PASSWORD":      "hunter2",
    }

    def test_reads_from_env_vars(self):
        with patch.dict(os.environ, self._ENV_VARS, clear=False):
            result = _load_credentials()
        assert result == ("id123", "secret456", "testuser", "hunter2")

    def test_reads_from_credentials_file(self, tmp_path, monkeypatch):
        cred_file = tmp_path / "Credentials.txt"
        cred_file.write_text("fileid\nfilesecret\nfileuser\nfilepass\n", encoding="utf-8")

        # Clear env vars so file fallback is triggered
        monkeypatch.delenv("REDDIT_CLIENT_ID",     raising=False)
        monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
        monkeypatch.delenv("REDDIT_USERNAME",       raising=False)
        monkeypatch.delenv("REDDIT_PASSWORD",       raising=False)

        with patch("redditcleaner.ci.weekly_cleanup.os.path.join", return_value=str(cred_file)), \
             patch("redditcleaner.ci.weekly_cleanup.os.path.exists", return_value=True):
            result = _load_credentials()

        assert result == ("fileid", "filesecret", "fileuser", "filepass")

    def test_raises_when_nothing_configured(self, monkeypatch):
        monkeypatch.delenv("REDDIT_CLIENT_ID",     raising=False)
        monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
        monkeypatch.delenv("REDDIT_USERNAME",       raising=False)
        monkeypatch.delenv("REDDIT_PASSWORD",       raising=False)

        with patch("redditcleaner.ci.weekly_cleanup.os.path.exists", return_value=False):
            with pytest.raises(RuntimeError, match="Reddit credentials not found"):
                _load_credentials()

    def test_partial_env_vars_falls_through_to_file(self, tmp_path, monkeypatch):
        """Only some env vars set → should not use env, must fall back to file."""
        monkeypatch.setenv("REDDIT_CLIENT_ID", "partial")
        monkeypatch.delenv("REDDIT_CLIENT_SECRET", raising=False)
        monkeypatch.delenv("REDDIT_USERNAME",       raising=False)
        monkeypatch.delenv("REDDIT_PASSWORD",       raising=False)

        cred_file = tmp_path / "Credentials.txt"
        cred_file.write_text("a\nb\nc\nd\n", encoding="utf-8")

        with patch("redditcleaner.ci.weekly_cleanup.os.path.join", return_value=str(cred_file)), \
             patch("redditcleaner.ci.weekly_cleanup.os.path.exists", return_value=True):
            result = _load_credentials()

        assert result == ("a", "b", "c", "d")


# ── main() privacy behavior ───────────────────────────────────────────────────

class TestMainDoesNotLeakContent:
    """This script runs in a public repo's Actions log — it must never print or
    persist item content, titles, subreddits, ids, or the username."""

    def _run(self, monkeypatch, tmp_path, *, dry_run, comments=(), submissions=()):
        monkeypatch.chdir(tmp_path)
        reddit = _fake_reddit(list(comments), list(submissions))
        with patch("redditcleaner.ci.weekly_cleanup._load_credentials", return_value=("i", "s", "u", "p")), \
             patch("redditcleaner.ci.weekly_cleanup.praw.Reddit", return_value=reddit):
            main(dry_run=dry_run)

    def test_deleting_comment_and_post_prints_no_identifying_content(self, monkeypatch, tmp_path, capsys):
        comment = _fake_comment(score=-5)
        submission = _fake_submission(score=-5)
        self._run(monkeypatch, tmp_path, dry_run=False, comments=[comment], submissions=[submission])

        out = capsys.readouterr().out
        assert _SECRET_COMMENT_BODY not in out
        assert _SECRET_SUBREDDIT not in out
        assert _SECRET_POST_TITLE not in out
        assert _SECRET_USERNAME not in out
        assert comment.id not in out
        assert submission.id not in out

    def test_dry_run_prints_no_identifying_content(self, monkeypatch, tmp_path, capsys):
        comment = _fake_comment(score=-5)
        submission = _fake_submission(score=-5)
        self._run(monkeypatch, tmp_path, dry_run=True, comments=[comment], submissions=[submission])

        out = capsys.readouterr().out
        assert _SECRET_COMMENT_BODY not in out
        assert _SECRET_SUBREDDIT not in out
        assert _SECRET_POST_TITLE not in out
        assert _SECRET_USERNAME not in out

    def test_deletion_error_prints_no_identifying_content(self, monkeypatch, tmp_path, capsys):
        comment = _fake_comment(score=-5)
        comment.edit.side_effect = praw.exceptions.RedditAPIException(
            ["RATELIMIT", "you are doing that too much", None]
        )
        self._run(monkeypatch, tmp_path, dry_run=False, comments=[comment], submissions=[])

        out = capsys.readouterr().out
        assert _SECRET_COMMENT_BODY not in out
        assert comment.id not in out
        assert "RedditAPIException" in out

    def test_does_not_write_deletion_log_files(self, monkeypatch, tmp_path):
        comment = _fake_comment(score=-5)
        submission = _fake_submission(score=-5)
        self._run(monkeypatch, tmp_path, dry_run=False, comments=[comment], submissions=[submission])

        assert not (tmp_path / "deleted_comments.txt").exists()
        assert not (tmp_path / "deleted_posts.txt").exists()
