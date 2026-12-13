// Micron OS app helper. Every app (and the shell) loads this.
//   Micron.api(path[, body])   GET, or POST JSON; throws Error(message) on failure
//   Micron.open(appId, params) ask the shell to open/focus an app window
//   Micron.setTitle(text)      this window's title
//   Micron.setState(params)    what this window is showing (saved into Projects)
//   Micron.toast(text)         a desktop notice
//   Micron.params              this window's launch parameters
// Messages only ever go to, and are only accepted from, this same origin.
(function () {
  const ACCENTS = {
    graphite: { brass: '#c2a46a', steel: '#9aaebf', copper: '#c98f6f', sage: '#9fb496' },
    paper:    { brass: '#8a6d36', steel: '#4d6276', copper: '#95573a', sage: '#56704f' },
  };
  function apply(s) {
    if (!s) return;
    const r = document.documentElement;
    const theme = ACCENTS[s.theme] ? s.theme : 'graphite';
    r.dataset.theme = theme;
    r.style.setProperty('--accent', ACCENTS[theme][s.accent] || ACCENTS[theme].brass);
    r.style.fontSize = (s.text_size || 100) + '%';
    r.dataset.motion = s.reduce_motion ? 'reduce' : 'full';
    Micron.settings = s;
    document.dispatchEvent(new CustomEvent('micron:settings', { detail: s }));
  }
  async function api(path, body) {
    const opt = body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) };
    const r = await fetch(path, opt);
    let d = {};
    try { d = await r.json(); } catch (e) { /* non-JSON */ }
    if (r.status === 401 && d.error === 'locked') {       // the session ended: bring the lock down
      if (window.parent !== window) window.parent.postMessage({ micron: 'locked' }, location.origin);
      else document.dispatchEvent(new CustomEvent('micron:locked'));
    }
    if (!r.ok) { const err = new Error(d.error || ('Request failed (' + r.status + ')')); err.status = r.status; throw err; }
    return d;
  }
  const inShell = window.parent !== window;
  function post(msg) { if (inShell) window.parent.postMessage(Object.assign({ micron: '' }, msg), location.origin); }
  const params = Object.fromEntries(new URLSearchParams(location.search));
  window.Micron = {
    settings: null, apply, api, params, accents: ACCENTS, inShell,
    open: (app, p) => post({ micron: 'open', app, params: p || {} }),
    lockChanged: () => post({ micron: 'lock-changed' }),
    setTitle: (title) => { document.title = title; post({ micron: 'title', title }); },
    setState: (p) => post({ micron: 'state', params: p || {} }),
    toast: (text, kind) => post({ micron: 'toast', text, kind: kind || 'info' }),
    settingsChanged: (s) => { apply(s); post({ micron: 'settings-changed', settings: s }); },
    appsChanged: () => post({ micron: 'apps-changed' }),
  };
  window.addEventListener('message', (e) => {
    if (e.origin !== location.origin || !e.data) return;
    if (e.data.micron === 'settings') apply(e.data.settings);
    if (e.data.micron === 'navigate') document.dispatchEvent(new CustomEvent('micron:navigate', { detail: e.data.params || {} }));
  });
  api('/api/settings').then(apply).catch(() => {});
})();
