"""Tests for the Flask web application (web/app.py)."""

from unittest.mock import MagicMock, patch

import praw
import pytest

from redditcleaner.web.app import app as flask_app


@pytest.fixture
def client():
    flask_app.config["TESTING"] = True
    flask_app.config["SECRET_KEY"] = "test-secret"
    flask_app.config["WTF_CSRF_ENABLED"] = False
    with flask_app.test_client() as c:
        yield c


@pytest.fixture
def authed_client(client):
    """A test client with a valid-looking session."""
    with flask_app.test_request_context():
        with client.session_transaction() as sess:
            sess["username"]      = "testuser"
            sess["client_id"]     = "cid"
            sess["client_secret"] = "csecret"
            sess["password"]      = "pw"
    return client


# ── / (index) ─────────────────────────────────────────────────────────────────

class TestIndex:
    def test_shows_login_page_without_session(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_redirects_to_dashboard_with_session(self, authed_client):
        resp = authed_client.get("/")
        assert resp.status_code == 302
        assert "/dashboard" in resp.headers["Location"]


# ── /logout ───────────────────────────────────────────────────────────────────

class TestLogout:
    def test_clears_session_and_redirects(self, authed_client):
        resp = authed_client.get("/logout")
        assert resp.status_code == 302
        # After logout the session should be gone → / shows login again
        resp2 = authed_client.get("/")
        assert resp2.status_code == 200

    def test_logout_without_session_still_redirects(self, client):
        resp = client.get("/logout")
        assert resp.status_code == 302


# ── /dashboard ────────────────────────────────────────────────────────────────

class TestDashboard:
    def test_redirects_to_index_without_session(self, client):
        resp = client.get("/dashboard")
        assert resp.status_code == 302
        assert "/" in resp.headers["Location"]

    def test_accessible_with_session(self, authed_client):
        resp = authed_client.get("/dashboard")
        assert resp.status_code == 200


# ── /api/items ────────────────────────────────────────────────────────────────

class TestApiItems:
    def test_returns_401_without_session(self, client):
        resp = client.get("/api/items")
        assert resp.status_code == 401
        assert resp.get_json()["error"] == "Not authenticated"

    def test_returns_items_with_session(self, authed_client):
        mock_comment = MagicMock()
        mock_comment.id          = "abc"
        mock_comment.body        = "hello world"
        mock_comment.score       = 5
        mock_comment.subreddit   = MagicMock(__str__=lambda s: "python")
        mock_comment.created_utc = 1700000000.0
        mock_comment.permalink   = "/r/python/comments/abc/hello"

        mock_reddit = MagicMock()
        mock_reddit.redditor.return_value.comments.new.return_value  = [mock_comment]
        mock_reddit.redditor.return_value.submissions.new.return_value = []

        with patch("redditcleaner.web.app.praw.Reddit", return_value=mock_reddit):
            resp = authed_client.get("/api/items")

        assert resp.status_code == 200
        data = resp.get_json()
        assert len(data["comments"]) == 1
        assert data["comments"][0]["id"] == "abc"
        assert data["posts"] == []


# ── /api/delete ───────────────────────────────────────────────────────────────

class TestApiDelete:
    def test_returns_401_without_session(self, client):
        resp = client.post("/api/delete", json={"comment_ids": [], "post_ids": []})
        assert resp.status_code == 401

    def test_deletes_comment(self, authed_client, tmp_path, monkeypatch):
        monkeypatch.setattr("redditcleaner.web.app.DELETED_COMMENTS_FILE", str(tmp_path / "deleted_comments.txt"))
        monkeypatch.setattr("redditcleaner.web.app.DELETED_POSTS_FILE",    str(tmp_path / "deleted_posts.txt"))

        mock_comment = MagicMock()
        mock_comment.created_utc = 1700000000.0
        mock_comment.score       = -1
        mock_comment.name        = "t1_abc123"
        mock_comment.subreddit   = "testsubreddit"
        mock_comment.permalink   = "/r/testsubreddit/comments/abc/test/abc123/"
        mock_comment.body        = "bad comment"

        mock_reddit = MagicMock()
        mock_reddit.comment.return_value = mock_comment

        with patch("redditcleaner.web.app.praw.Reddit", return_value=mock_reddit):
            resp = authed_client.post("/api/delete", json={"comment_ids": ["abc"], "post_ids": []})

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["deleted_comments"] == 1
        assert data["deleted_posts"]    == 0
        assert data["deleted_comment_ids"] == ["abc"]
        assert data["deleted_post_ids"]    == []
        mock_comment.edit.assert_called_once_with(".")
        mock_comment.delete.assert_called_once()

    def test_mixed_success_and_failure_reports_only_succeeded_ids(self, authed_client, tmp_path, monkeypatch):
        monkeypatch.setattr("redditcleaner.web.app.DELETED_COMMENTS_FILE", str(tmp_path / "deleted_comments.txt"))
        monkeypatch.setattr("redditcleaner.web.app.DELETED_POSTS_FILE",    str(tmp_path / "deleted_posts.txt"))

        def _comment(name, fails=False):
            c = MagicMock()
            c.created_utc = 1700000000.0
            c.score       = -1
            c.name        = name
            c.subreddit   = "testsubreddit"
            c.permalink   = f"/r/testsubreddit/comments/{name}/"
            c.body        = "comment body"
            if fails:
                c.edit.side_effect = praw.exceptions.RedditAPIException(["ERR", "bad", None])
            return c

        good = _comment("t1_good")
        bad = _comment("t1_bad", fails=True)

        mock_reddit = MagicMock()
        mock_reddit.comment.side_effect = lambda cid: {"good": good, "bad": bad}[cid]

        with patch("redditcleaner.web.app.praw.Reddit", return_value=mock_reddit):
            resp = authed_client.post("/api/delete", json={"comment_ids": ["good", "bad"], "post_ids": []})

        data = resp.get_json()
        assert data["deleted_comment_ids"] == ["good"]
        assert len(data["errors"]) == 1
        assert "bad" in data["errors"][0]

    def test_failed_delete_is_not_logged(self, authed_client, tmp_path, monkeypatch):
        monkeypatch.setattr("redditcleaner.web.app.DELETED_COMMENTS_FILE", str(tmp_path / "deleted_comments.txt"))
        monkeypatch.setattr("redditcleaner.web.app.DELETED_POSTS_FILE",    str(tmp_path / "deleted_posts.txt"))

        mock_comment = MagicMock()
        mock_comment.created_utc = 1700000000.0
        mock_comment.score       = -1
        mock_comment.name        = "t1_abc123"
        mock_comment.subreddit   = "testsubreddit"
        mock_comment.permalink   = "/r/testsubreddit/comments/abc/test/abc123/"
        mock_comment.body        = "bad comment"
        mock_comment.edit.side_effect = praw.exceptions.RedditAPIException(["ERR", "bad", None])

        mock_reddit = MagicMock()
        mock_reddit.comment.return_value = mock_comment

        with patch("redditcleaner.web.app.praw.Reddit", return_value=mock_reddit):
            resp = authed_client.post("/api/delete", json={"comment_ids": ["abc"], "post_ids": []})

        assert resp.status_code == 200
        data = resp.get_json()
        assert data["deleted_comments"] == 0
        assert data["deleted_comment_ids"] == []
        assert len(data["errors"]) == 1
        # The edit/delete failed, so nothing should have been logged as deleted.
        assert (tmp_path / "deleted_comments.txt").read_text(encoding="utf-8") == ""

    def test_delete_error_does_not_leak_raw_exception_text(self, authed_client, tmp_path, monkeypatch):
        """Only the exception type, never its message, should reach the browser."""
        monkeypatch.setattr("redditcleaner.web.app.DELETED_COMMENTS_FILE", str(tmp_path / "deleted_comments.txt"))
        monkeypatch.setattr("redditcleaner.web.app.DELETED_POSTS_FILE",    str(tmp_path / "deleted_posts.txt"))

        secret_detail = "internal reddit api detail that should not reach the browser"
        mock_comment = MagicMock()
        mock_comment.created_utc = 1700000000.0
        mock_comment.score       = -1
        mock_comment.name        = "t1_abc123"
        mock_comment.subreddit   = "testsubreddit"
        mock_comment.permalink   = "/r/testsubreddit/comments/abc/test/abc123/"
        mock_comment.body        = "bad comment"
        mock_comment.edit.side_effect = praw.exceptions.RedditAPIException(["RATELIMIT", secret_detail, None])

        mock_reddit = MagicMock()
        mock_reddit.comment.return_value = mock_comment

        with patch("redditcleaner.web.app.praw.Reddit", return_value=mock_reddit):
            resp = authed_client.post("/api/delete", json={"comment_ids": ["abc"], "post_ids": []})

        data = resp.get_json()
        assert secret_detail not in resp.get_data(as_text=True)
        assert "RedditAPIException" in data["errors"][0]
