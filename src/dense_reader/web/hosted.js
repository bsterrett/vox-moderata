// Hosted shell: owner sign-in (authorization code with PKCE), library, and private media.
// Configuration comes from config.js (window.DENSE_READER_CONFIG), written at publish time.
(() => {
  const config = window.DENSE_READER_CONFIG;
  const REFRESH_KEY = 'dense-reader:refresh-token';
  const PKCE_KEY = 'dense-reader:pkce';
  const KEEP_DOWNLOADS = 10;
  const accountStatus = document.querySelector('#account-status');
  const accountButton = document.querySelector('#account-button');
  const libraryButton = document.querySelector('#library-button');
  const LAST_DOCUMENT_KEY = 'dense-reader:last-document';
  const QUEUE_REFRESH_MS = 15000;
  let accessToken = null;
  let accessExpiresAt = 0;
  let sessionRefresh = readRefresh();
  window.addEventListener('storage', (event) => {
    if ((event.key === REFRESH_KEY || event.key === null) && readRefresh() !== sessionRefresh) location.reload();
  });

  class SignInNeeded extends Error {}
  // Signed in, but not as the owner or a reader the owner invited.
  class NoAccess extends Error {}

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
      sessionRefresh = readRefresh();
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
    if (readRefresh() !== sessionRefresh) throw new SignInNeeded();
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
      if (response.status === 403 && !allow.includes(403)) throw new NoAccess();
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
  function createStore(reader, documentId, version, saved) {
    const base = `/documents/${encodeURIComponent(documentId)}`;
    let revision = saved.revision || 0;
    return {
      version,
      storageKey: `dense-reader:${reader}:document:${documentId}`,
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

  function readLastDocument(reader) {
    try { return localStorage.getItem(`${LAST_DOCUMENT_KEY}:${reader}`); } catch (_) { return null; }
  }
  function writeLastDocument(reader, id) {
    try { localStorage.setItem(`${LAST_DOCUMENT_KEY}:${reader}`, id); } catch (_) {}
  }
  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  }
  function documentLink(id, text) {
    const link = element('a', '', text);
    link.href = `#doc=${encodeURIComponent(id)}`;
    return link;
  }
  function webAddress(url) {
    try {
      const parsed = new URL(url);
      return parsed.protocol === 'https:' || parsed.protocol === 'http:' ? parsed.href : null;
    } catch (_) {
      return null;
    }
  }

  // The page shows one document or the library; choosing another reloads the page,
  // since the player is built once per page.
  window.addEventListener('hashchange', () => location.reload());

  // The queue of sources the owner's computer prepares (decision “Queue sources from
  // the reader and process them on the owner's computer”). Each reader sees their own;
  // only the owner can approve speech above a limit, including another reader's
  // source, which the owner sees only while it waits for approval (decision 2026-12-08).
  const STATUS_LABELS = {
    queued: 'Waiting', processing: 'Processing', published: 'Ready', failed: 'Failed',
    needs_approval: 'Needs approval',
  };
  let queueTimer = null;
  let canApprove = false;
  async function queueAction(item, method, body) {
    const response = await call(`/queue/${encodeURIComponent(item.id)}`, { method, body, allow: [404, 409] });
    const conflict = response.status === 409 ? await response.json() : null;
    await refreshQueue();
    if (conflict) document.querySelector('#queue-note').textContent = conflict.error || 'The queue changed.';
  }
  function actionButton(label, onClick) {
    const button = element('button', '', label);
    button.type = 'button';
    button.addEventListener('click', () => {
      button.disabled = true;
      onClick().catch((error) => {
        document.querySelector('#queue-note').textContent = `Something went wrong: ${error.message}`;
        button.disabled = false;
      });
    });
    return button;
  }
  function renderQueue(items) {
    const list = document.querySelector('#queue-list');
    const note = document.querySelector('#queue-note');
    note.textContent = items.length ? '' :
      'Nothing in the queue. Sources you add are prepared the next time the queue is processed.';
    list.replaceChildren(...items.map((item) => {
      const row = element('li', 'queue-item');
      row.dataset.status = item.status;
      row.append(element('div', 'queue-title', item.title || item.url));
      const label = STATUS_LABELS[item.status] || item.status;
      // The owner also sees other readers' sources waiting for approval; their
      // messages are written to that reader, so describe them here instead.
      const other = item.from_another_reader === true;
      const cost = typeof item.estimate_usd === 'number' ? `; speech would cost about $${item.estimate_usd.toFixed(2)}` : '';
      const detail = other ? `Another reader's source${cost}` : item.message;
      row.append(element('div', 'queue-status', detail ? `${label} · ${detail}` : label));
      const actions = element('div', 'queue-actions');
      if (item.status === 'published' && item.document_id) actions.append(documentLink(item.document_id, 'Open'));
      if (item.status === 'needs_approval' && canApprove) {
        actions.append(actionButton('Approve', () => queueAction(item, 'PATCH', { action: 'approve' })));
      }
      if (item.status === 'failed' && !other) {
        actions.append(actionButton('Retry', () => queueAction(item, 'PATCH', { action: 'retry' })));
      }
      if (['queued', 'failed', 'needs_approval'].includes(item.status) && !other) {
        actions.append(actionButton('Remove', () => queueAction(item, 'DELETE')));
      }
      const address = webAddress(item.url);
      if (address) {
        const source = element('a', 'queue-source', 'Original');
        source.href = address;
        source.target = '_blank';
        source.rel = 'noreferrer';
        actions.append(source);
      }
      row.append(actions);
      return row;
    }));
  }
  async function refreshQueue() {
    clearTimeout(queueTimer);
    const answer = await api('/queue');
    const { items } = answer;
    canApprove = answer.can_approve === true;
    renderQueue(items);
    // Keep watching while the computer has work to do.
    if (items.some((item) => item.status === 'queued' || item.status === 'processing')) {
      queueTimer = setTimeout(() => refreshQueue().catch(() => {}), QUEUE_REFRESH_MS);
    }
  }
  async function addSource(event) {
    event.preventDefault();
    const input = document.querySelector('#source-url');
    const result = document.querySelector('#add-result');
    const button = event.currentTarget.querySelector('button');
    const url = input.value.trim();
    if (!url) {
      result.textContent = 'Paste a link first.';
      return;
    }
    button.disabled = true;
    result.textContent = 'Adding…';
    try {
      const response = await call('/queue', { method: 'POST', body: { url }, allow: [400, 409] });
      const answer = await response.json();
      if (response.status === 400 || response.status === 409) {
        result.textContent = `Not added: ${answer.error}`;
        return;
      }
      input.value = '';
      if (answer.duplicate) {
        result.textContent = answer.item.status === 'published' ? 'That source is already in your library.' :
          'That link is already in the queue.';
      } else if (answer.item.status === 'published') {
        result.textContent = 'Added. It was already prepared, so it is ready now.';
      } else {
        result.textContent = 'Added. It will be prepared the next time the queue is processed.';
      }
      await refreshQueue();
    } catch (error) {
      result.textContent = `Not added: ${error.message}`;
    } finally {
      button.disabled = false;
    }
  }
  async function showLibrary(library) {
    show('Signed in', 'Sign out', signOut);
    document.querySelector('#library').hidden = false;
    const list = document.querySelector('#document-list');
    list.replaceChildren(...(library.documents.length
      ? library.documents.map((entry) => {
        const row = element('li');
        row.append(documentLink(entry.id, entry.title));
        return row;
      })
      : [element('li', 'empty', 'Nothing is published yet.')]));
    document.querySelector('#add-source').addEventListener('submit', addSource);
    await refreshQueue();
  }

  async function openLibrary() {
    show('Loading your library…');
    const library = await api('/library');
    const reader = library.reader_sub;
    if (!reader) throw new Error('The library service must be updated to identify this reader.');
    const view = location.hash.slice(1);
    const wanted = new URLSearchParams(view).get('doc');
    const published = new Set(library.documents.map((item) => item.id));
    // An address naming a document opens it; a bare address reopens this device's
    // last document (or the only one); anything else shows the library.
    let chosen = null;
    if (wanted && published.has(wanted)) chosen = wanted;
    else if (!view) {
      const last = readLastDocument(reader);
      if (last && published.has(last)) chosen = last;
      else if (library.documents.length === 1) chosen = library.documents[0].id;
    }
    if (!chosen) {
      await showLibrary(library);
      return;
    }
    const entry = library.documents.find((item) => item.id === chosen);
    writeLastDocument(reader, entry.id);
    libraryButton.hidden = false;
    libraryButton.onclick = () => { location.hash = 'library'; };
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
    startPlayer(data, createMedia(entry.id, details), createStore(reader, entry.id, details.version, saved));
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
      if (error instanceof NoAccess) {
        show('This account has no access to the library yet.', 'Sign out', signOut);
        return;
      }
      show(`Something went wrong: ${error.message}`, 'Try again', () => location.reload());
    }
  }
  main();
})();
