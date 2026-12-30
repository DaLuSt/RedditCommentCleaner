"""
Weekly automated cleanup script for GitHub Actions.

Deletion criteria (either condition triggers deletion):
    1. score < 1  (any age)
    2. score == 1 AND older than 14 days

Credential resolution order:
    1. Environment variables (REDDIT_CLIENT_ID, REDDIT_CLIENT_SECRET,
       REDDIT_USERNAME, REDDIT_PASSWORD)
    2. Credentials.txt in the current working directory (four lines: client_id,
       client_secret, username, password)

Optional environment variables:
    DRY_RUN                     set to "1" to preview deletions without making changes

Usage:
    python -m redditcleaner.ci.weekly_cleanup             # normal run
    python -m redditcleaner.ci.weekly_cleanup --dry-run   # preview only, nothing deleted

Privacy note:
    This script runs in a public repository's Actions log. It never prints or
    writes item content, titles, subreddits, links, ids, or the Reddit
    username — only counts and error types. Deletion logs with that detail
    are a feature of the local CLI scripts and the web app, not of this
    script.
"""

import argparse
import os
from datetime import UTC, datetime

import praw
import prawcore

from redditcleaner.utils import edit_and_delete

AGE_THRESHOLD_DAYS = 14


def _load_credentials():
    """Return (client_id, client_secret, username, password).

    Prefers environment variables; falls back to Credentials.txt.
    """
    client_id = os.environ.get("REDDIT_CLIENT_ID")
    client_secret = os.environ.get("REDDIT_CLIENT_SECRET")
    username = os.environ.get("REDDIT_USERNAME")
    password = os.environ.get("REDDIT_PASSWORD")

    if all([client_id, client_secret, username, password]):
        return client_id, client_secret, username, password

    cred_path = os.path.join(os.getcwd(), "Credentials.txt")
    if os.path.exists(cred_path):
        with open(cred_path, encoding="utf-8") as f:
            lines = [line.strip() for line in f.readlines()]
        if len(lines) >= 4:
            return lines[0], lines[1], lines[2], lines[3]

    raise RuntimeError(
        "Reddit credentials not found. Set REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET / "
        "REDDIT_USERNAME / REDDIT_PASSWORD environment variables, or create Credentials.txt."
    )


def _should_delete(item) -> bool:
    """Return True if item meets either deletion criterion."""
    if item.score < 1:
        return True
    age_days = (datetime.now(UTC) - datetime.fromtimestamp(item.created_utc, tz=UTC)).days
    return item.score == 1 and age_days > AGE_THRESHOLD_DAYS


def main(dry_run: bool = False):
    client_id, client_secret, username, password = _load_credentials()
    reddit = praw.Reddit(
        client_id=client_id,
        client_secret=client_secret,
        username=username,
        password=password,
        user_agent="commentCleaner",
    )

    reddit.user.me()  # verifies auth; result intentionally not printed
    print("Authenticated.")
    print(f"Criteria: score < 1  OR  (score == 1 AND older than {AGE_THRESHOLD_DAYS} days)")
    if dry_run:
        print("DRY RUN — no items will be edited or deleted\n")
    else:
        print()

    # ── Comments ──────────────────────────────────────────────────────────
    comments_deleted = 0
    print("Scanning comments…")
    for comment in reddit.redditor(username).comments.new(limit=None):
        if _should_delete(comment):
            if dry_run:
                print(f"  [DRY RUN] Would delete comment (score={comment.score})")
            else:
                try:
                    edit_and_delete(comment, "comment")
                    comments_deleted += 1
                    print(f"  Deleted comment (score={comment.score})")
                except (praw.exceptions.RedditAPIException, prawcore.exceptions.TooManyRequests) as e:
                    print(f"  Error deleting comment: {type(e).__name__}")

    # ── Posts ─────────────────────────────────────────────────────────────
    posts_deleted = 0
    print("\nScanning posts…")
    for submission in reddit.redditor(username).submissions.new(limit=None):
        if _should_delete(submission):
            if dry_run:
                print(f"  [DRY RUN] Would delete post (score={submission.score})")
            else:
                try:
                    edit_and_delete(submission, "post")
                    posts_deleted += 1
                    print(f"  Deleted post (score={submission.score})")
                except (praw.exceptions.RedditAPIException, prawcore.exceptions.TooManyRequests) as e:
                    print(f"  Error deleting post: {type(e).__name__}")

    if dry_run:
        print("\nDry run complete — nothing was deleted.")
    else:
        print(f"\nDone. Deleted {comments_deleted} comment(s) and {posts_deleted} post(s).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Weekly Reddit comment/post cleanup")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        default=os.environ.get("DRY_RUN", "0") == "1",
        help="Preview which items would be deleted without making any changes",
    )
    args = parser.parse_args()
    main(dry_run=args.dry_run)
