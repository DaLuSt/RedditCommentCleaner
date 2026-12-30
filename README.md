# RedditCommentCleaner v1.8.0

Bulk-delete your Reddit comments and posts. Each item is edited to `"."` before deletion to prevent content-scraping tools from capturing the original text.

Available in five forms:

| Mode | Description |
|------|-------------|
| **CLI** | Interactive terminal scripts (`redditcleaner.cli.comment_cleaner`, `redditcleaner.cli.post_cleaner`) |
| **Web app** | Browser dashboard — filter, select, and delete items visually |
| **Android** | Native Kotlin app with OAuth PKCE flow (`android/`) |
| **GitHub Pages prototype** | Zero-backend browser dashboard, same OAuth PKCE flow (`docs/`) |
| **CI/CD** | Automated weekly GitHub Actions run (score < 1, or score == 1 + older than 14 days) |

---

## Requirements

- Python 3.11+

```bash
pip install -e .            # CLI + CI only (praw)
pip install -e ".[web]"     # + Flask web app (flask, flask-wtf)
pip install -e ".[dev]"     # + test/lint tooling (pytest, pytest-mock, ruff, flask, flask-wtf)
```

This registers three console scripts: `reddit-clean-comments`, `reddit-clean-posts`, `reddit-weekly-cleanup`. Each module is also runnable directly with `python -m`.

---

## Reddit API setup

1. Go to <https://www.reddit.com/prefs/apps>
2. Click **Create application** → select **script**
3. Fill in a name, description, and any URL (e.g. this repo) for the redirect fields
4. Click **Create app** — note the **client ID** (under the app name) and **client secret**

![Reddit app credentials](https://user-images.githubusercontent.com/130249301/234361938-e09c0f87-e6b8-4b6b-9916-593b4bbcf35d.png)

---

## CLI scripts

Both scripts accept a `--dry-run` flag to preview which items would be deleted without making any changes:

```bash
python -m redditcleaner.cli.comment_cleaner --dry-run
python -m redditcleaner.cli.post_cleaner --dry-run
```

### `redditcleaner.cli.comment_cleaner` — delete comments

```bash
python -m redditcleaner.cli.comment_cleaner
# or, after install: reddit-clean-comments
```

If `Credentials.txt` is present in the current directory it is read automatically; otherwise you are prompted. The file must contain exactly four lines:

```
<client_id>
<client_secret>
<username>
<password>
```

**Deletion modes:**

| Option | Criteria |
|--------|----------|
| 1 | All comments older than N days |
| 2 | All comments with score ≤ 0 |
| 3 | Score ≤ 1, no replies, older than 7 days |

Each deleted comment is appended to `deleted_comments.txt` as a JSON line.

---

### `redditcleaner.cli.post_cleaner` — delete posts

```bash
python -m redditcleaner.cli.post_cleaner
# or, after install: reddit-clean-posts
```

Same credential handling as above. Prompts for an age threshold and deletes all posts older than that many days. Logs to `deleted_posts.txt`.

---

## Web app

```bash
pip install -e ".[web]"
python -m redditcleaner.web.app
# Open http://localhost:5000
```

1. Log in with your Reddit API credentials (never written to disk)
2. Click **Load Items** to fetch all your comments and posts
3. Use the **filter panel** (score ≤ N, age ≥ N days) or tick items manually
4. Click **Delete Selected** — deleted rows disappear from the table in-place

Logs are written to `deleted_comments.txt` / `deleted_posts.txt` in the current working directory (or `LOG_DIR`, if set).

---

## Android app

A native Kotlin app that mirrors the web app. Uses Reddit's **OAuth 2.0 PKCE** flow (no client secret needed).

See [`android/SETUP.md`](android/SETUP.md) for full build and run instructions.

**Quick start:**
1. Register an **installed app** at <https://www.reddit.com/prefs/apps> with redirect URI `redditcommentcleaner://auth`
2. Add your client ID to `android/local.properties` (never committed): `reddit.client_id=YOUR_ID`
3. Build: `cd android && ./gradlew assembleDebug`

**Play Store release:** see [`android/SETUP.md`](android/SETUP.md) for signing config, ProGuard, and the privacy policy requirement.

---

## GitHub Pages prototype

A static, backend-free dashboard served from `docs/` via GitHub Pages — no Flask process, no server of any kind. It uses the same OAuth 2.0 PKCE flow as the Android app, calling `oauth.reddit.com` directly from the browser (Reddit's OAuth endpoints allow cross-origin requests — see [issue #77](https://github.com/DaLuSt/RedditCommentCleaner/issues/77)).

**Status: prototype.** Verified with a headless-browser test against mocked Reddit API responses; not yet tested end-to-end against a live Reddit account. See [`docs/README.md`](docs/README.md) for setup steps and known limitations. It can't replace the weekly automated cleanup below — a static page can't run unattended on a schedule.

---

## Weekly automated cleanup (GitHub Actions)

The workflow at `.github/workflows/weekly-cleanup.yml` runs every **Sunday at 00:00 UTC** and can also be triggered manually from the **Actions** tab.

**Deletion criteria (either condition triggers deletion):**
- `score < 1` (any age)
- `score == 1` AND older than 14 days

**Privacy:** this workflow runs in a public repository's Actions log. It never prints or writes item content, titles, subreddits, links, ids, or the Reddit username to the log — only counts and error types — and it does not write or upload `deleted_comments.txt` / `deleted_posts.txt`. Those per-item logs are a feature of the local CLI scripts and the web app only.

### Setup

Add these secrets in **Settings → Secrets and variables → Actions**:

| Secret | Value |
|--------|-------|
| `REDDIT_CLIENT_ID` | Your script app client ID |
| `REDDIT_CLIENT_SECRET` | Your script app client secret |
| `REDDIT_USERNAME` | Your Reddit username |
| `REDDIT_PASSWORD` | Your Reddit password |

### Running locally

`weekly_cleanup` also reads from `Credentials.txt` as a fallback when env vars are absent, so you can run it locally the same way as the other CLI scripts. Note that, unlike the CLI scripts, it never writes `deleted_comments.txt` / `deleted_posts.txt` — by design, since it's meant to be safe to run in a public repository's CI:

```bash
python -m redditcleaner.ci.weekly_cleanup
# or, after install: reddit-weekly-cleanup
```

---

## Output files

| File | Created by | Format |
|------|-----------|--------|
| `deleted_comments.txt` | CLI scripts, web app | JSON lines — one object per deleted comment |
| `deleted_posts.txt` | CLI scripts, web app | JSON lines — one object per deleted post |

Both files are excluded from git (`.gitignore`). They are never written by `weekly_cleanup` or uploaded as workflow artifacts, since that workflow runs in this public repository's Actions log.

---

## Development

```bash
pip install -e ".[dev]"
pytest tests/       # test suite
ruff check .         # lint
```

`.github/workflows/ci.yml` runs both on every push and pull request to `main`.
