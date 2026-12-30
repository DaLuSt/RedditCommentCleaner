# Security Policy

## Supported Versions

| Version | Supported |
| ------- | --------- |
| < 1.0   | &#x2717; |
| 1.0     | &#x2717; |
| 1.8.0   | &#x2713; |

## Reporting a Vulnerability

Open a **pull request** or **GitHub issue** describing the vulnerability.

For sensitive disclosures that should not be public, you can also reach the maintainer via the email address listed on the GitHub profile.

### Notes on attack surface

- **CLI scripts** communicate only with the Reddit API via PRAW. They do not open any network ports, start any servers, or call any third-party services other than Reddit.
- **Web app** (`web/app.py`) exposes a local Flask server on port 5000. It should only be run on a trusted machine and network. It is not hardened for public internet exposure.
- **Android app** uses Reddit's OAuth 2.0 PKCE flow with the official Reddit API. Tokens are stored in EncryptedSharedPreferences.
- **GitHub Pages prototype** (`docs/`) is a static page with no backend of its own; it uses the same OAuth 2.0 PKCE flow as the Android app and calls `oauth.reddit.com` directly from the browser. The access token lives only in that tab's `sessionStorage` and is never sent anywhere but Reddit. It is a prototype — see `docs/README.md` for its current status and known limitations.
- **Credentials** (Reddit password, API secret) are never written to disk by the web app or Android app; only the CLI scripts read them from `Credentials.txt`.
- **Weekly cleanup CI** (`weekly_cleanup.py`) runs in this public repository's Actions log. It never prints or persists deleted-item content, titles, subreddits, links, ids, or the Reddit username — only counts and exception type names — and it does not write or upload the per-item deletion log files that the CLI scripts and web app produce.

Always review the code of the tools you are using before running them with your account credentials.
