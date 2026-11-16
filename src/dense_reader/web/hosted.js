// Hosted shell: owner sign-in (authorization code with PKCE), library, and private media.
// Configuration comes from config.js (window.DENSE_READER_CONFIG), written at publish time.
(() => {
  const config = window.DENSE_READER_CONFIG;
  const REFRESH_KEY = 'dense-reader:refresh-token';
  const PKCE_KEY = 'dense-reader:pkce';
  const KEEP_DOWNLOADS = 10;
  const accountStatus = document.querySelector('#account-status');
  const accountButton = document.querySelector('#account-button');
  let accessToken = null;
  let accessExpiresAt = 0;

  class SignInNeeded extends Error {}

  function show(text, buttonLabel, onClick) {
    accountStatus.textContent = text;
    accountButton.hidden = !buttonLabel;
    accountButton.textContent = buttonLabel || '';
    accountButton.onclick = onClick || null;
  }
  function base64url(bytes) {
    let text = '';
    bytes.forEach((byte) => { text += String.fromCharCode(byte); });
    return btoa(text).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
  }
  function randomString(size) {
    const bytes = new Uint8Array(size);
    crypto.getRandomValues(bytes);
    return base64url(bytes);
  }
  async function sha256(text) {
    return new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text)));
  }
  // The refresh token is kept so listening survives a browser restart (decision
  // 2026-11-15); the access token stays in memory. The page's content security
  // policy allows no inline or third-party script that could read it.
  function readRefresh() {
    try { return localStorage.getItem(REFRESH_KEY); } catch (_) { return null; }
  }
  function writeRefresh(token) {
    try {
      if (token) localStorage.setItem(REFRESH_KEY, token);
      else localStorage.removeItem(REFRESH_KEY);
    } catch (_) {}
  }

  async function beginSignIn() {
    const verifier = randomString(48);
    const state = randomString(24);
    sessionStorage.setItem(PKCE_KEY, JSON.stringify({ verifier, state }));
    const query = new URLSearchParams({
      response_type: 'code',
      client_id: config.clientId,
      redirect_uri: config.redirectUri,
      scope: config.scope,
      state,
      code_challenge: base64url(await sha256(verifier)),
      code_challenge_method: 'S256',
    });
    location.assign(`${config.signInDomain}/oauth2/authorize?${query}`);
  }
  async function tokenRequest(params) {
    const response = await fetch(`${config.signInDomain}/oauth2/token`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({ client_id: config.clientId, ...params }),
    });
    if (!response.ok) {
      const error = new Error(`Sign-in service answered ${response.status}`);
      error.status = response.status;
      throw error;
    }
    return response.json();
  }
  function acceptTokens(tokens) {
    accessToken = tokens.access_token;
    accessExpiresAt = Date.now() + (Number(tokens.expires_in) - 60) * 1000;
    if (tokens.refresh_token) writeRefresh(tokens.refresh_token);
  }
  async function completeSignIn(params) {
    // Remove the one-time code from the address bar before anything else.
    history.replaceState(null, '', config.redirectUri);
    let saved = null;
    try { saved = JSON.parse(sessionStorage.getItem(PKCE_KEY) || 'null'); } catch (_) {}
    sessionStorage.removeItem(PKCE_KEY);
    if (params.has('error')) throw new SignInNeeded();
    if (!saved || !params.get('state') || saved.state !== params.get('state')) throw new SignInNeeded();
    acceptTokens(await tokenRequest({
      grant_type: 'authorization_code',
      code: params.get('code'),
      redirect_uri: config.redirectUri,
      code_verifier: saved.verifier,
    }));
  }
  async function getAccessToken() {
    if (accessToken && Date.now() < accessExpiresAt) return accessToken;
    const refresh = readRefresh();
    if (!refresh) throw new SignInNeeded();
    try {
      acceptTokens(await tokenRequest({ grant_type: 'refresh_token', refresh_token: refresh }));
    } catch (error) {
      if (error.status === 400) {
        writeRefresh(null);
        throw new SignInNeeded();
      }
      throw error;
    }
    return accessToken;
  }
  // Calls the private API. `allow` lists non-success statuses the caller handles itself.
  async function call(path, { method = 'GET', body, allow = [] } = {}) {
    for (let attempt = 0; attempt < 2; attempt += 1) {
      const headers = { Authorization: `Bearer ${await getAccessToken()}` };
      if (body !== undefined) headers['Content-Type'] = 'application/json';
      const response = await fetch(config.apiEndpoint + path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: 'no-store',
      });
      if (response.status === 401 && attempt === 0) {
        accessToken = null;
        continue;
      }
      if (!response.ok && !allow.includes(response.status)) {
        throw new Error(`Library service answered ${response.status}`);
      }
      return response;
    }
    throw new SignInNeeded();
  }
  async function api(path, options) {
    const response = await call(path, options);
    return response.status === 204 ? null : response.json();
  }

  // Reading position and notes, kept by the API. Position saves name the revision they
  // replace; a newer save from another device comes back as a conflict for the player.
  function createStore(documentId, version, saved) {
    const base = `/documents/${encodeURIComponent(documentId)}`;
    let revision = saved.revision || 0;
    return {
      version,
      position: saved.position,
      async savePosition(position) {
        const response = await call(`${base}/position`, { method: 'PUT', body: { position, revision }, allow: [409] });
        const result = await response.json();
        revision = result.revision;
        return response.status === 409 ? { conflict: result.position } : {};
      },
      listNotes: async () => (await api(`${base}/notes`)).notes,
      addNote: async (note) => (await api(`${base}/notes`, { method: 'POST', body: note })).note,
      updateNote: async (id, changes) =>
        (await api(`${base}/notes/${encodeURIComponent(id)}`, { method: 'PATCH', body: changes })).note,
      async deleteNote(id) {
        await api(`${base}/notes/${encodeURIComponent(id)}`, { method: 'DELETE' });
      },
    };
  }
  function signOut() {
    writeRefresh(null);
    accessToken = null;
    const query = new URLSearchParams({ client_id: config.clientId, logout_uri: config.redirectUri });
    location.assign(`${config.signInDomain}/logout?${query}`);
  }

  // Media for the player: short-lived links from the API, with upcoming files
  // downloaded into memory so an expiring link cannot stall playback later.
  function createMedia(documentId, details) {
    let urls = details.urls;
    let expiresAt = Date.now() + (details.expires_in - 300) * 1000;
    let refreshing = null;
    const downloads = new Map();
    const pending = new Map();
    function refresh() {
      if (!refreshing) {
        refreshing = api(`/documents/${encodeURIComponent(documentId)}`)
          .then((fresh) => {
            urls = fresh.urls;
            expiresAt = Date.now() + (fresh.expires_in - 300) * 1000;
          })
          .finally(() => { refreshing = null; });
      }
      return refreshing;
    }
    async function download(path) {
      if (Date.now() > expiresAt) await refresh();
      let response = await fetch(urls[path]);
      if (response.status === 403) {
        await refresh();
        response = await fetch(urls[path]);
      }
      if (!response.ok) throw new Error(`media ${response.status}`);
      return URL.createObjectURL(await response.blob());
    }
    function prune(keep) {
      for (const [path, objectUrl] of downloads) {
        if (downloads.size <= KEEP_DOWNLOADS) break;
        if (keep.has(path)) continue;
        URL.revokeObjectURL(objectUrl);
        downloads.delete(path);
      }
    }
    return {
      url: (path) => downloads.get(path) || urls[path],
      prefetch(paths) {
        const keep = new Set(paths);
        for (const path of paths) {
          if (downloads.has(path) || pending.has(path) || !urls[path]) continue;
          pending.set(path, download(path)
            .then((objectUrl) => { downloads.set(path, objectUrl); prune(keep); })
            .catch(() => {})
            .finally(() => pending.delete(path)));
        }
      },
      recover: refresh,
    };
  }

  async function openLibrary() {
    show('Loading your library…');
    const library = await api('/library');
    if (!library.documents.length) {
      show('No documents are published yet.', 'Sign out', signOut);
      return;
    }
    const wanted = new URLSearchParams(location.hash.slice(1)).get('doc');
    const entry = library.documents.find((item) => item.id === wanted) || library.documents[0];
    show(`Loading ${entry.title}…`);
    const details = await api(`/documents/${encodeURIComponent(entry.id)}`);
    const [response, saved] = await Promise.all([
      fetch(details.urls[details.data_path]),
      api(`/documents/${encodeURIComponent(entry.id)}/position`),
    ]);
    if (!response.ok) throw new Error(`Document download answered ${response.status}`);
    const data = await response.json();
    show('Signed in', 'Sign out', signOut);
    document.body.classList.remove('loading');
    startPlayer(data, createMedia(entry.id, details), createStore(entry.id, details.version, saved));
  }

  async function main() {
    const params = new URLSearchParams(location.search);
    try {
      if (params.has('code') || params.has('error')) await completeSignIn(params);
      if (!accessToken && !readRefresh()) {
        show('Sign in to open your library.', 'Sign in', beginSignIn);
        return;
      }
      await openLibrary();
    } catch (error) {
      if (error instanceof SignInNeeded) {
        show('Please sign in.', 'Sign in', beginSignIn);
        return;
      }
      show(`Something went wrong: ${error.message}`, 'Try again', () => location.reload());
    }
  }
  main();
})();
