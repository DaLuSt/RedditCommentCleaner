# Static dashboard (prototype)

A version of the web dashboard that needs **no server at all** — it's two files
(`index.html` + `app.js`) that run entirely in your browser and talk to Reddit
directly, meant to be hosted on GitHub Pages. See the root
[`CLAUDE.md`](../CLAUDE.md) for how this fits into the rest of the project,
and issue [#77](https://github.com/DaLuSt/RedditCommentCleaner/issues/77) for
the background/feasibility research this came out of.

## Status: prototype, not reviewed for production use

This has not had a security review and has only been checked for correctness
by reading the code and testing Reddit's CORS headers directly (see #77) —
not by running the full login → load → delete flow against a live Reddit
account yet, since the sandbox this was built in gets blocked by Reddit's
anti-bot protection on any live request (confirmed unrelated to CORS — see
#77 for the details). **Test it yourself against a throwaway/alt account
before trusting it with an account you care about.**

## How it's different from the Flask web app

| | Flask web app (`src/redditcleaner/web/`) | This prototype |
|---|---|---|
| Hosting | Needs a Python server running | Static files, any host (GitHub Pages, S3, a laptop) |
| Auth | Username+password sent to a server-side PRAW client ("password grant") | OAuth2 **PKCE**, "installed app" — no password ever touches anything but Reddit's own login page |
| Session | Server-side Flask session | Access token in this tab's `sessionStorage` — gone when the tab closes |
| Where API calls go | Browser → Flask → Reddit | Browser → Reddit, directly |

The weekly automated cleanup (`weekly-cleanup.yml`) has no equivalent here —
there's no way to "run unattended on a schedule" from a static page. That
stays as the existing GitHub Actions workflow regardless of what the
interactive dashboard looks like.

## Setup

### 1. Register a Reddit "installed app"

1. Go to <https://www.reddit.com/prefs/apps>
2. Click **Create another app…**
3. Choose type **installed app** (not "script" — installed apps don't get a
   client secret, which is exactly what makes this safe to run client-side)
4. Set **redirect URI** to the exact URL this page will be served at, e.g.
   `https://<your-username>.github.io/RedditCommentCleaner/` — the page
   shows you the exact value to use under its "Setup" panel once you open it
5. Save — note the **client ID** (the string under the app name, *not* the
   same thing as a client secret — installed apps don't have one)

### 2. GitHub Pages deployment

Pages is configured with **Source: GitHub Actions** (Settings → Pages). The
workflow at
[`.github/workflows/pages.yml`](../.github/workflows/pages.yml) builds and
deploys everything under `docs/` on every push to `main` that touches that
folder, using GitHub's official `configure-pages` /
`upload-pages-artifact` / `deploy-pages` actions — no "deploy from a
branch" setting to maintain, and no separate build step since this is
already static HTML/JS.

### 3. Open the page and configure it

Open the GitHub Pages URL, expand **Setup**, paste in the client ID from
step 1, hit Save, then **Login with Reddit**.

## Known limitations (beyond "not yet tested end-to-end")

- **Token lifetime**: uses `duration=temporary` — the session lasts ~1 hour
  and there's no refresh token, by design (simpler and reduces how long a
  token sits in browser storage). You'll need to log in again after an hour.
- **Rate limits**: retries once on HTTP 429 (respecting `Retry-After`), same
  spirit as `utils.py`'s `_with_retry()`, but not as thorough — a sustained
  rate limit will still fail the run rather than backing off repeatedly.
- **No deletion log file**: the Flask app and CLI scripts write
  `deleted_comments.txt`/`deleted_posts.txt`. A static page has nowhere to
  write a file to — there's no audit trail of what was deleted, beyond what's
  visible in the browser console on errors.
- **CORS depends on Reddit not changing their mind.** The whole approach
  rests on `oauth.reddit.com` and `www.reddit.com/api/v1/access_token`
  continuing to send `Access-Control-Allow-Origin: *`. That's not something
  this project controls.
