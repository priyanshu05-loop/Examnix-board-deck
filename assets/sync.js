// Examnix-Boarddeck account + progress sync layer.
// Boarddeck runs inside Examnix at /boarddeck and signs in with Examnix only:
//   · institute staff / teachers → Examnix email sign-in (examnix_session cookie)
//   · students → institute-issued access code (examnix_student cookie)
// Progress lives in localStorage and is merged with the Examnix database per account.
// The Paper / DPP generator script is served by Examnix only to owners, admins and teachers.
(function () {
  const ACCOUNT_KEY = 'boarddeck_account_v1';
  const api = (path) => '/api/platform?__platformPath=' + encodeURIComponent(path);

  let access = null;
  let syncStatus = { mode: 'guest', label: 'Not signed in', email: null, lastSyncedAt: null, error: null };
  let pushTimer = null;
  let pulling = false;
  let generatorPromise = null;
  const listeners = new Set();

  function emit() {
    const snap = window.BoardDeckSync.getStatus();
    listeners.forEach(fn => { try { fn(snap); } catch (e) {} });
  }

  function nowLabel() {
    return new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  function setStatus(patch) {
    syncStatus = { ...syncStatus, ...patch };
    emit();
  }

  async function request(path, init) {
    const resp = await fetch(api(path), {
      credentials: 'same-origin',
      ...(init || {}),
      headers: { 'Content-Type': 'application/json', ...((init && init.headers) || {}) }
    });
    let body = null;
    try { body = await resp.json(); } catch (_) {}
    if (!resp.ok) {
      const err = new Error((body && body.error) || ('Request failed (' + resp.status + ').'));
      err.status = resp.status;
      throw err;
    }
    return body;
  }

  function mergeProgress(localState, cloudData) {
    if (!cloudData || typeof cloudData !== 'object') return localState;
    const localTs = Number(localState.updatedAt || 0);
    const cloudTs = Number(cloudData.updatedAt || 0);
    const cloudNewer = cloudTs > localTs;

    const mergeMap = (key) => {
      const a = localState[key] || {};
      const b = cloudData[key] || {};
      return cloudNewer ? { ...a, ...b } : { ...b, ...a };
    };

    return {
      mastery: mergeMap('mastery'),
      attempts: mergeMap('attempts'),
      revealed: mergeMap('revealed'),
      notes: mergeMap('notes'),
      mockAttempts: mergeMap('mockAttempts'),
      mockRevealed: mergeMap('mockRevealed'),
      theme: cloudNewer ? (cloudData.theme || localState.theme || 'dark') : (localState.theme || cloudData.theme || 'dark'),
      sidebarCollapsed: cloudNewer ? !!(cloudData.sidebarCollapsed ?? localState.sidebarCollapsed) : !!(localState.sidebarCollapsed ?? cloudData.sidebarCollapsed),
      lastActive: cloudNewer ? (cloudData.lastActive || localState.lastActive || null) : (localState.lastActive || cloudData.lastActive || null),
      updatedAt: Math.max(localTs, cloudTs, Date.now())
    };
  }

  // Loads assets for the generator from Examnix; the server refuses anyone who may not generate.
  function loadGenerator() {
    if (generatorPromise) return generatorPromise;
    generatorPromise = new Promise((resolve, reject) => {
      const s = document.createElement('script');
      s.src = api('/boarddeck/paper.js');
      s.onload = () => resolve(true);
      s.onerror = () => { generatorPromise = null; reject(new Error('Paper generator could not be loaded.')); };
      document.head.appendChild(s);
    });
    return generatorPromise;
  }

  async function pushState(payload, retried) {
    const res = await request('/boarddeck/progress', { method: 'PUT', body: JSON.stringify({ data: payload }) });
    if (res && res.stale && res.data && !retried && window.__getBoardDeckState) {
      // Another device saved newer progress: merge it in, then save the merged result.
      const merged = mergeProgress(window.__getBoardDeckState(), res.data);
      if (window.__applyMergedCloudState) window.__applyMergedCloudState(merged);
      await pushState(merged, true);
    }
  }

  window.BoardDeckSync = {
    onChange(fn) { listeners.add(fn); return () => listeners.delete(fn); },

    getStatus() {
      return {
        ...syncStatus,
        user: access,
        access,
        configured: true
      };
    },

    getAccess() { return access; },
    canGenerate() { return !!(access && access.canGenerate); },
    loadGenerator,

    signInUrls() {
      const next = encodeURIComponent('/boarddeck');
      return {
        staff: '/platform/sign-in?next=' + next,
        student: '/student/portal?next=' + next
      };
    },

    // Resolves { ok: true, access } or { ok: false, status, error }.
    async init() {
      try {
        const res = await request('/boarddeck/access');
        access = (res && res.access) || null;
        if (!access) {
          setStatus({ mode: 'signed_out', label: 'Sign in required', email: null, error: null });
          return { ok: false, status: 401, error: 'Sign in required.' };
        }
      } catch (err) {
        access = null;
        setStatus({
          mode: err.status === 401 ? 'signed_out' : 'error',
          label: err.status === 401 ? 'Sign in required' : 'Connection error',
          email: null,
          error: String(err.message || err)
        });
        return { ok: false, status: err.status || 0, error: String(err.message || err) };
      }

      // A different account on this browser: drop the previous person's cached progress.
      try {
        const prev = localStorage.getItem(ACCOUNT_KEY);
        if (prev && prev !== access.accountId && window.__resetBoardDeckState) window.__resetBoardDeckState();
        localStorage.setItem(ACCOUNT_KEY, access.accountId);
      } catch (_) {}

      setStatus({ mode: 'connected', label: 'Synced', email: access.name, error: null });
      if (access.canGenerate) loadGenerator().catch(() => {});
      await this.pullAndMerge();
      return { ok: true, access };
    },

    async pullAndMerge() {
      if (!access || !window.__getBoardDeckState || pulling) return;
      pulling = true;
      setStatus({ mode: 'syncing', label: 'Syncing...', error: null });
      try {
        const res = await request('/boarddeck/progress');
        const merged = mergeProgress(window.__getBoardDeckState(), (res && res.data) || {});
        if (window.__applyMergedCloudState) window.__applyMergedCloudState(merged);
        await pushState(merged);
        setStatus({ mode: 'connected', label: 'Synced', email: access.name, lastSyncedAt: nowLabel(), error: null });
      } catch (err) {
        setStatus({ mode: 'error', label: 'Sync Error', error: String(err.message || err) });
      } finally {
        pulling = false;
      }
    },

    schedulePush() {
      if (!access || !window.__getBoardDeckState) return;
      clearTimeout(pushTimer);
      setStatus({ mode: 'syncing', label: 'Saving...' });
      pushTimer = setTimeout(async () => {
        try {
          await pushState(window.__getBoardDeckState());
          setStatus({ mode: 'connected', label: 'Synced', email: access.name, lastSyncedAt: nowLabel(), error: null });
        } catch (err) {
          setStatus({ mode: 'error', label: 'Sync Error', error: String(err.message || err) });
        }
      }, 900);
    },

    // Signs out of Examnix itself (one login for both apps), then returns to Examnix.
    async signOut() {
      const path = access && access.kind === 'student' ? '/student/logout' : '/auth/logout';
      try { await request(path, { method: 'POST', body: '{}' }); } catch (_) {}
      try { localStorage.removeItem(ACCOUNT_KEY); } catch (_) {}
      if (window.__resetBoardDeckState) window.__resetBoardDeckState();
      window.location.assign('/');
    }
  };
})();
