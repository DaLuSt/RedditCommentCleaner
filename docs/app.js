/**
 * RedditCommentCleaner — static/client-side prototype.
 *
 * Runs entirely in the browser: OAuth2 PKCE login ("installed app" — no
 * client secret), then direct calls to oauth.reddit.com to list, edit, and
 * delete comments/posts. No server of any kind is involved — see
 * docs/README.md for the CORS findings that make this possible, and its
 * caveats.
 *
 * This mirrors src/redditcleaner/web/app.py + templates/dashboard.html as
 * closely as practical, adapted for a direct-to-Reddit, no-backend flow.
 */

const REDDIT_AUTHORIZE_URL = 'https://www.reddit.com/api/v1/authorize';
const REDDIT_TOKEN_URL     = 'https://www.reddit.com/api/v1/access_token';
const REDDIT_API_BASE      = 'https://oauth.reddit.com';
const OAUTH_SCOPES         = 'identity history edit';
const OAUTH_DURATION       = 'temporary'; // no refresh token kept — simpler + safer for a prototype

let state = {
  comments: [],
  posts: [],
  selected: new Set(),
  sortCol: { comments: 'created_utc', posts: 'created_utc' },
  sortDir: { comments: -1, posts: -1 }, // -1 = desc (newest first)
  accessToken: null,
  tokenExpiresAt: 0,
  username: null,
};

// ── Config (client ID is not secret for an installed app — it's fine to
//    keep it in localStorage so Setup only has to be done once) ──────────

function getRedirectUri() {
  // The page's own URL, stripped of any query string (the OAuth redirect
  // lands back on this same page with ?code=...&state=...).
  return location.origin + location.pathname;
}

function getClientId() {
  return localStorage.getItem('rcc_client_id') || '';
}

function saveClientId() {
  const val = document.getElementById('cfg-client-id').value.trim();
  if (!val) { toast('error', 'Enter a client ID first.'); return; }
  localStorage.setItem('rcc_client_id', val);
  toast('success', 'Saved. You can log in now.');
  document.getElementById('setup-details').open = false;
}

// ── PKCE helpers (Web Crypto API — no external libraries) ───────────────

function base64url(buffer) {
  let str = '';
  const bytes = new Uint8Array(buffer);
  for (const b of bytes) str += String.fromCharCode(b);
  return btoa(str).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function randomString(length) {
  const arr = new Uint8Array(length);
  crypto.getRandomValues(arr);
  return base64url(arr.buffer).slice(0, length);
}

async function sha256(text) {
  const data = new TextEncoder().encode(text);
  return crypto.subtle.digest('SHA-256', data);
}

async function generatePkce() {
  const verifier = randomString(64);
  const challenge = base64url(await sha256(verifier));
  return { verifier, challenge };
}

// ── OAuth2 login / callback ───────────────────────────────────────────────

async function login() {
  const clientId = getClientId();
  if (!clientId) {
    toast('error', 'Set your Reddit app client ID in Setup first.');
    document.getElementById('setup-details').open = true;
    return;
  }

  const { verifier, challenge } = await generatePkce();
  const oauthState = randomString(32);
  sessionStorage.setItem('rcc_pkce_verifier', verifier);
  sessionStorage.setItem('rcc_oauth_state', oauthState);

  const url = new URL(REDDIT_AUTHORIZE_URL);
  url.searchParams.set('client_id', clientId);
  url.searchParams.set('response_type', 'code');
  url.searchParams.set('state', oauthState);
  url.searchParams.set('redirect_uri', getRedirectUri());
  url.searchParams.set('duration', OAUTH_DURATION);
  url.searchParams.set('scope', OAUTH_SCOPES);
  url.searchParams.set('code_challenge', challenge);
  url.searchParams.set('code_challenge_method', 'S256');

  location.href = url.toString();
}

async function handleOAuthCallback() {
  const params = new URLSearchParams(location.search);
  const code = params.get('code');
  const oauthError = params.get('error');

  if (!code && !oauthError) return false; // not a callback — show the normal login screen

  history.replaceState({}, document.title, location.pathname); // strip ?code=... from the URL

  if (oauthError) {
    showLoginError('Reddit OAuth error: ' + oauthError);
    return true;
  }

  const expectedState = sessionStorage.getItem('rcc_oauth_state');
  const verifier = sessionStorage.getItem('rcc_pkce_verifier');
  sessionStorage.removeItem('rcc_oauth_state');
  sessionStorage.removeItem('rcc_pkce_verifier');

  if (params.get('state') !== expectedState) {
    showLoginError('OAuth state mismatch — possible CSRF attempt. Please try logging in again.');
    return true;
  }
  if (!verifier) {
    showLoginError('Lost the PKCE verifier (did you reload mid-login?). Please try again.');
    return true;
  }

  setLoader(true, 'Exchanging code for a token…');
  try {
    const body = new URLSearchParams({
      grant_type: 'authorization_code',
      code,
      redirect_uri: getRedirectUri(),
      client_id: getClientId(),
      code_verifier: verifier,
    });
    const resp = await fetchWithRetry(REDDIT_TOKEN_URL, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: body.toString(),
    });
    if (!resp.ok) {
      const text = await resp.text();
      throw new Error(`Token exchange failed (HTTP ${resp.status}): ${text.slice(0, 200)}`);
    }
    const tokenData = await resp.json();
    state.accessToken = tokenData.access_token;
    state.tokenExpiresAt = Date.now() + tokenData.expires_in * 1000;
    sessionStorage.setItem('rcc_access_token', state.accessToken);
    sessionStorage.setItem('rcc_token_expires_at', String(state.tokenExpiresAt));

    await fetchWhoAmI();
    showApp();
  } catch (e) {
    showLoginError('Login failed: ' + e.message);
  } finally {
    setLoader(false);
  }
  return true;
}

function restoreSession() {
  const token = sessionStorage.getItem('rcc_access_token');
  const expiresAt = Number(sessionStorage.getItem('rcc_token_expires_at') || 0);
  const username = sessionStorage.getItem('rcc_username');
  if (token && expiresAt > Date.now() && username) {
    state.accessToken = token;
    state.tokenExpiresAt = expiresAt;
    state.username = username;
    showApp();
    return true;
  }
  return false;
}

function logout() {
  sessionStorage.removeItem('rcc_access_token');
  sessionStorage.removeItem('rcc_token_expires_at');
  sessionStorage.removeItem('rcc_username');
  location.reload();
}

// ── Reddit API helpers ───────────────────────────────────────────────────

/** fetch() wrapper that retries once on HTTP 429, respecting Retry-After. */
async function fetchWithRetry(url, options, retriesLeft = 2) {
  const resp = await fetch(url, options);
  if (resp.status === 429 && retriesLeft > 0) {
    const retryAfter = Number(resp.headers.get('Retry-After')) || 2;
    await new Promise(r => setTimeout(r, retryAfter * 1000));
    return fetchWithRetry(url, options, retriesLeft - 1);
  }
  return resp;
}

function authHeaders() {
  return { Authorization: `Bearer ${state.accessToken}` };
}

async function fetchWhoAmI() {
  const resp = await fetchWithRetry(`${REDDIT_API_BASE}/api/v1/me`, { headers: authHeaders() });
  if (!resp.ok) throw new Error(`Could not fetch identity (HTTP ${resp.status})`);
  const me = await resp.json();
  state.username = me.name;
  sessionStorage.setItem('rcc_username', state.username);
}

async function fetchAllListing(path) {
  const results = [];
  let after = null;
  do {
    const url = new URL(`${REDDIT_API_BASE}${path}`);
    url.searchParams.set('limit', '100');
    if (after) url.searchParams.set('after', after);
    const resp = await fetchWithRetry(url.toString(), { headers: authHeaders() });
    if (!resp.ok) throw new Error(`Failed to fetch ${path} (HTTP ${resp.status})`);
    const page = await resp.json();
    results.push(...page.data.children.map(c => c.data));
    after = page.data.after;
  } while (after);
  return results;
}

async function redditPost(path, formFields) {
  const body = new URLSearchParams(formFields);
  return fetchWithRetry(`${REDDIT_API_BASE}${path}`, {
    method: 'POST',
    headers: { ...authHeaders(), 'Content-Type': 'application/x-www-form-urlencoded' },
    body: body.toString(),
  });
}

/** Reddit can return HTTP 200 with a non-empty json.errors array on failure. */
function apiErrorsFrom(responseBody) {
  return responseBody && responseBody.json && Array.isArray(responseBody.json.errors)
    ? responseBody.json.errors
    : [];
}

async function editAndDelete(fullname, isSelf = true) {
  // Link posts have no editable body (is_self === false) — editing one
  // fails, so skip straight to delete. Comments have no is_self concept
  // and are always edited.
  if (isSelf) {
    const editResp = await redditPost('/api/editusertext', { thing_id: fullname, text: '.' });
    if (!editResp.ok) throw new Error(`edit failed (HTTP ${editResp.status})`);
    const editBody = await editResp.json().catch(() => ({}));
    const editErrors = apiErrorsFrom(editBody);
    if (editErrors.length > 0) throw new Error(`edit rejected: ${JSON.stringify(editErrors[0])}`);
  }

  const delResp = await redditPost('/api/del', { id: fullname });
  if (!delResp.ok) throw new Error(`delete failed (HTTP ${delResp.status})`);
  const delBody = await delResp.json().catch(() => ({}));
  const delErrors = apiErrorsFrom(delBody);
  if (delErrors.length > 0) throw new Error(`delete rejected: ${JSON.stringify(delErrors[0])}`);
}

// ── Data loading ─────────────────────────────────────────────────────────

async function loadItems() {
  setLoader(true, 'Fetching your Reddit history…');
  try {
    const [rawComments, rawPosts] = await Promise.all([
      fetchAllListing(`/user/${state.username}/comments`),
      fetchAllListing(`/user/${state.username}/submitted`),
    ]);

    state.comments = rawComments.map(c => ({
      id: c.name,
      body: (c.body || '').slice(0, 300),
      score: c.score,
      subreddit: c.subreddit,
      created_utc: c.created_utc,
      created_date: new Date(c.created_utc * 1000).toISOString().slice(0, 10),
      permalink: 'https://reddit.com' + c.permalink,
    }));
    state.posts = rawPosts.map(p => ({
      id: p.name,
      title: p.title,
      score: p.score,
      subreddit: p.subreddit,
      created_utc: p.created_utc,
      created_date: new Date(p.created_utc * 1000).toISOString().slice(0, 10),
      num_comments: p.num_comments,
      is_self: p.is_self,
      permalink: 'https://reddit.com' + p.permalink,
    }));
    state.selected.clear();
    renderTable('comments');
    renderTable('posts');
    updateStats();
    toast('success', `Loaded ${state.comments.length} comments and ${state.posts.length} posts.`);
  } catch (e) {
    toast('error', 'Failed to load items: ' + e.message);
  } finally {
    setLoader(false);
  }
}

// ── Rendering (same logic as the Flask dashboard's dashboard.html) ───────

function renderTable(type) {
  const items = sorted(type);
  const tbody = document.getElementById('tbody-' + type);
  tbody.innerHTML = '';

  if (items.length === 0) {
    const cols = type === 'comments' ? 6 : 7;
    tbody.innerHTML = `<tr><td colspan="${cols}" class="empty">No ${type} found.</td></tr>`;
    return;
  }

  items.forEach(item => {
    const tr = document.createElement('tr');
    tr.dataset.id = item.id;
    if (state.selected.has(item.id)) tr.classList.add('selected');

    const scoreClass = item.score < 0 ? 'score-neg' : item.score <= 1 ? 'score-low' : 'score-pos';
    const content = type === 'comments' ? esc(item.body) : esc(item.title);
    const extraCols = type === 'posts' ? `<td>${item.num_comments}</td>` : '';

    tr.innerHTML = `
      <td><input type="checkbox" class="row-cb" data-id="${item.id}"
          ${state.selected.has(item.id) ? 'checked' : ''}
          onchange="toggleRow(this)"></td>
      <td style="white-space:nowrap">${item.created_date}</td>
      <td style="white-space:nowrap">r/${esc(item.subreddit)}</td>
      <td class="score ${scoreClass}">${item.score}</td>
      <td class="body" title="${esc(item.body || item.title)}">${content}</td>
      ${extraCols}
      <td><a href="${item.permalink}" target="_blank" rel="noopener">↗ view</a></td>
    `;
    tbody.appendChild(tr);
  });
}

function sorted(type) {
  const col = state.sortCol[type];
  const dir = state.sortDir[type];
  return [...state[type]].sort((a, b) => {
    const av = a[col], bv = b[col];
    if (typeof av === 'string') return dir * av.localeCompare(bv);
    return dir * (av - bv);
  });
}

function sortTable(type, col) {
  if (state.sortCol[type] === col) {
    state.sortDir[type] *= -1;
  } else {
    state.sortCol[type] = col;
    state.sortDir[type] = -1;
  }
  const tableId = 'tbl-' + type;
  document.querySelectorAll(`#${tableId} th`).forEach(th => {
    th.classList.remove('sorted');
    const icon = th.querySelector('.sort-icon');
    if (icon) icon.textContent = '↕';
  });
  document.querySelectorAll(`#${tableId} th`).forEach(th => {
    if (th.getAttribute('onclick') && th.getAttribute('onclick').includes(`'${col}'`)) {
      th.classList.add('sorted');
      const icon = th.querySelector('.sort-icon');
      if (icon) icon.textContent = state.sortDir[type] === 1 ? '↑' : '↓';
    }
  });
  renderTable(type);
}

// ── Selection ────────────────────────────────────────────────────────────

function toggleRow(cb) {
  const id = cb.dataset.id;
  if (cb.checked) {
    state.selected.add(id);
    cb.closest('tr').classList.add('selected');
  } else {
    state.selected.delete(id);
    cb.closest('tr').classList.remove('selected');
  }
  updateStats();
}

function toggleAll(type, masterCb) {
  sorted(type).forEach(item => {
    if (masterCb.checked) state.selected.add(item.id);
    else state.selected.delete(item.id);
  });
  renderTable(type);
  updateStats();
}

function selectAll() {
  [...state.comments, ...state.posts].forEach(item => state.selected.add(item.id));
  renderTable('comments');
  renderTable('posts');
  updateStats();
}

function deselectAll() {
  state.selected.clear();
  renderTable('comments');
  renderTable('posts');
  updateStats();
}

function applyFilter() {
  const maxScore = parseInt(document.getElementById('f-score').value, 10);
  const minAgeDays = parseInt(document.getElementById('f-age').value, 10) || 0;
  const cutoffUtc = Date.now() / 1000 - minAgeDays * 86400;

  let matched = 0;
  [...state.comments, ...state.posts].forEach(item => {
    if (item.score <= maxScore && item.created_utc < cutoffUtc) {
      state.selected.add(item.id);
      matched++;
    }
  });
  renderTable('comments');
  renderTable('posts');
  updateStats();
  toast('success', `Selected ${matched} item(s) matching the filter.`);
}

// ── Deletion — edit to "." then delete, one item at a time, removing each
//    from the UI only after its own deletion actually succeeds (see repo
//    issues #58/#60/#61 for why this ordering matters) ───────────────────

async function deleteSelected() {
  const selectedComments = state.comments.filter(c => state.selected.has(c.id));
  const selectedPosts    = state.posts.filter(p => state.selected.has(p.id));
  const total = selectedComments.length + selectedPosts.length;
  if (total === 0) return;

  if (!confirm(
    `You are about to permanently delete:\n` +
    `  • ${selectedComments.length} comment(s)\n` +
    `  • ${selectedPosts.length} post(s)\n\n` +
    `Each item will be overwritten with "." before deletion.\n` +
    `This cannot be undone. Continue?`
  )) return;

  let done = 0;
  const errors = [];

  for (const item of selectedComments) {
    setLoader(true, `Deleting ${done + 1}/${total}…`);
    try {
      await editAndDelete(item.id);
      state.comments = state.comments.filter(c => c.id !== item.id);
      state.selected.delete(item.id);
    } catch (e) {
      errors.push(`Comment ${item.id}: ${e.message}`);
    }
    done++;
    renderTable('comments');
    updateStats();
  }

  for (const item of selectedPosts) {
    setLoader(true, `Deleting ${done + 1}/${total}…`);
    try {
      await editAndDelete(item.id, item.is_self);
      state.posts = state.posts.filter(p => p.id !== item.id);
      state.selected.delete(item.id);
    } catch (e) {
      errors.push(`Post ${item.id}: ${e.message}`);
    }
    done++;
    renderTable('posts');
    updateStats();
  }

  setLoader(false);
  const succeeded = total - errors.length;
  let msg = `Deleted ${succeeded}/${total} item(s).`;
  if (errors.length > 0) {
    msg += ` ${errors.length} error(s) — check console.`;
    console.error('Deletion errors:', errors);
  }
  toast(errors.length > 0 ? 'error' : 'success', msg);
}

// ── UI helpers ───────────────────────────────────────────────────────────

function showLoginError(msg) {
  const el = document.getElementById('login-error');
  el.textContent = msg;
  el.style.display = 'block';
}

function showApp() {
  document.getElementById('login-screen').style.display = 'none';
  document.getElementById('app-screen').classList.add('visible');
  document.getElementById('whoami').textContent = 'u/' + state.username;
  updateTokenExpiryDisplay();
  setInterval(updateTokenExpiryDisplay, 30000);
}

function updateTokenExpiryDisplay() {
  const el = document.getElementById('token-expiry');
  const remainingMs = state.tokenExpiresAt - Date.now();
  if (remainingMs <= 0) {
    el.textContent = 'Session expired — please log out and back in.';
    el.style.color = 'var(--negative)';
    return;
  }
  const mins = Math.floor(remainingMs / 60000);
  el.textContent = `Session expires in ${mins} min`;
}

function updateStats() {
  document.getElementById('stat-comments').textContent = state.comments.length;
  document.getElementById('stat-posts').textContent = state.posts.length;
  const n = state.selected.size;
  document.getElementById('sel-count').textContent = `${n} item${n !== 1 ? 's' : ''} selected`;
  document.getElementById('delete-btn').disabled = n === 0;
}

function showTab(type, btn) {
  document.querySelectorAll('.tab-panel').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + type).classList.add('active');
  btn.classList.add('active');
}

function setLoader(visible, msg) {
  const el = document.getElementById('loader');
  el.classList.toggle('visible', visible);
  if (msg) document.getElementById('loader-msg').textContent = msg;
}

let toastTimer;
function toast(type, msg) {
  const el = document.getElementById('toast');
  el.className = `show ${type}`;
  el.textContent = msg;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 5000);
}

function esc(str) {
  if (!str) return '';
  return str.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

// ── Boot ─────────────────────────────────────────────────────────────────

(async function init() {
  document.getElementById('redirect-uri-display').textContent = getRedirectUri();
  document.getElementById('cfg-client-id').value = getClientId();
  updateStats();

  const wasCallback = await handleOAuthCallback();
  if (!wasCallback) restoreSession();
})();
