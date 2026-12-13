'use strict';
// ===== state ==================================================================
const S = { apps: [], byId: {}, settings: null, system: null, wins: new Map(), order: [],
            active: null, seq: 0, locked: false, projects: [] };
const $ = (s, r = document) => r.querySelector(s);
const desk = $('#desktop');
const MIN_W = 320, MIN_H = 200;
const api = Micron.api;

function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') e.className = v;
    else if (k === 'text') e.textContent = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids) if (k) e.append(k);
  return e;
}
function iconEl(app) {
  const i = el('span', { class: 'ico', 'aria-hidden': 'true' });
  if (app && app.icon_url) i.style.setProperty('--icon', `url("${app.icon_url}")`);
  else i.style.setProperty('--icon', 'url("data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 24 24%27%3E%3Crect x=%274%27 y=%274%27 width=%2716%27 height=%2716%27 rx=%273%27/%3E%3C/svg%3E")');
  return i;
}

// ===== toasts and dialogs =====================================================
function toast(text, kind = 'info', ms = 5200) {
  const t = el('div', { class: 'toast ' + kind, text });
  $('#toasts').append(t);
  setTimeout(() => t.remove(), ms);
}
function dialog({ title, text, list, input, value = '', ok = 'OK', cancel = 'Cancel', danger }) {
  return new Promise((resolve) => {
    const d = $('#dlg'), f = $('#dlg-form');
    f.replaceChildren();
    f.append(el('h2', { text: title }));
    if (text) f.append(el('p', { text }));
    if (list && list.length) { const ul = el('ul'); for (const li of list) ul.append(el('li', { text: li })); f.append(ul); }
    let inp = null;
    if (input) { inp = el('input', { class: 'input', 'aria-label': input, placeholder: input }); inp.value = value; f.append(inp); }
    const row = el('div', { class: 'row' });
    // Cancel is type=button so Enter (implicit submit) always means the main action
    if (cancel) row.append(el('button', { class: 'btn', type: 'button', text: cancel, onclick: () => d.close('cancel') }));
    row.append(el('button', { class: 'btn ' + (danger ? 'danger' : 'primary'), value: 'ok', text: ok }));
    f.append(row);
    d.onclose = () => { resolve(d.returnValue === 'ok' ? (inp ? inp.value.trim() : true) : null); };
    d.returnValue = '';
    d.showModal();
    (inp || row.lastChild).focus();
  });
}

// ===== geometry ===============================================================
function deskSize() { return { w: desk.clientWidth, h: desk.clientHeight }; }
function clampRect(r) {
  const d = deskSize();
  const w = Math.round(Math.min(Math.max(r.w || 0, MIN_W), d.w));
  const h = Math.round(Math.min(Math.max(r.h || 0, MIN_H), d.h));
  const x = Math.round(Math.min(Math.max(r.x || 0, 120 - w), d.w - 120));
  const y = Math.round(Math.min(Math.max(r.y || 0, 0), d.h - 36));
  return { x, y, w, h };
}
function defaultRect() {
  const d = deskSize(), n = S.wins.size % 6;
  const w = Math.min(940, Math.round(d.w * 0.7)), h = Math.min(640, Math.round(d.h * 0.8));
  return clampRect({ x: Math.round((d.w - w) / 2) - 60 + n * 30, y: Math.round((d.h - h) / 2) - 40 + n * 28, w, h });
}
function rectFor(win) {
  const d = deskSize(), half = Math.floor(d.w / 2);
  if (win.state === 'maximized') return { x: 0, y: 0, w: d.w, h: d.h };
  if (win.state === 'left') return { x: 0, y: 0, w: half, h: d.h };
  if (win.state === 'right') return { x: half, y: 0, w: d.w - half, h: d.h };
  return win.rect;
}
// Icons are built as DOM nodes, never parsed from HTML strings, so the page
// can run under Trusted Types (no HTML-to-code sinks at all).
const SVGNS = 'http://www.w3.org/2000/svg';
function svgIcon(shapes, size = 12) {
  const s = document.createElementNS(SVGNS, 'svg'); s.setAttribute('viewBox', `0 0 ${size} ${size}`);
  for (const [tag, attrs] of shapes) { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); s.append(e); }
  return s;
}
const ICON_MAX = () => svgIcon([['rect', { x: 1.5, y: 1.5, width: 9, height: 9 }]]);
const ICON_RESTORE = () => svgIcon([['rect', { x: 1.5, y: 3.5, width: 7, height: 7 }], ['path', { d: 'M3.5 3.5v-2h7v7h-2' }]]);
// The only script this page ever adds at runtime is the opt-in assistant
// button; the policy refuses every other URL.
const TT = window.trustedTypes ? trustedTypes.createPolicy('micron', {
  createScriptURL: (u) => { if (u === '/shell/assistant.js') return u; throw new TypeError('script not allowed: ' + u); },
}) : null;
function paint(win) {
  const r = rectFor(win), s = win.el.style;
  s.left = r.x + 'px'; s.top = r.y + 'px'; s.width = r.w + 'px'; s.height = r.h + 'px';
  win.el.dataset.state = win.state;
  const mx = win.el.querySelector('.max'), big = win.state !== 'normal';
  mx.replaceChildren(big ? ICON_RESTORE() : ICON_MAX());
  mx.setAttribute('aria-label', big ? 'Restore' : 'Maximize');
  mx.title = big ? 'Restore down' : 'Maximize';
}
function setState(win, state) {
  win.state = state; win.minimized = false; win.el.classList.remove('min');
  paint(win); focusWin(win, { content: false });
}
addEventListener('resize', () => { for (const w of S.wins.values()) { w.rect = clampRect(w.rect); paint(w); } });

// ===== windows ================================================================
function winTitle(win) { return win.title || win.app.name; }
function topVisible(except) {
  for (let i = S.order.length - 1; i >= 0; i--) {
    const w = S.wins.get(S.order[i]);
    if (w && w !== except && !w.minimized) return w;
  }
  return null;
}
function focusWin(win, { content = true } = {}) {
  if (!win) { S.active = null; for (const w of S.wins.values()) w.el.classList.remove('active'); renderTasks(); return; }
  if (win.minimized) { win.minimized = false; win.el.classList.remove('min'); }
  S.order = S.order.filter((id) => id !== win.id).concat(win.id);
  S.order.forEach((id, i) => { const w = S.wins.get(id); if (w) w.el.style.zIndex = 10 + i; });
  S.active = win;
  for (const w of S.wins.values()) w.el.classList.toggle('active', w === win);
  if (content) { try { win.frame.focus(); win.frame.contentWindow.focus(); } catch (e) {} }
  renderTasks();
}
function minimizeWin(win) {
  win.minimized = true; win.el.classList.add('min');
  if (S.active === win) {
    const next = topVisible(win);
    if (next) focusWin(next); else { focusWin(null); }
  }
  renderTasks();
  const btn = $(`.task[data-app="${win.app.id}"]`);
  if (btn && document.activeElement && document.activeElement.closest && document.activeElement.closest('.win') === win.el) btn.focus();
}
async function closeWin(win, { force = false } = {}) {
  let unsaved = false;
  try { unsaved = !!win.frame.contentWindow.micronUnsaved; } catch (e) {}
  if (unsaved && !force) {
    const ok = await dialog({ title: `Close ${winTitle(win).replace(/^• /, '')}?`, text: 'It has unsaved changes, which will be lost.', ok: 'Close without saving', danger: true });
    if (!ok) return;
  }
  win.el.remove(); S.wins.delete(win.id); S.order = S.order.filter((id) => id !== win.id);
  if (S.active === win) { const next = topVisible(); if (next) focusWin(next); else { focusWin(null); $('#micron-btn').focus(); } }
  renderTasks();
}
function restoreFocus(win) { if (win.minimized) { win.minimized = false; win.el.classList.remove('min'); } focusWin(win); }
function winByFrameWindow(src) { for (const w of S.wins.values()) if (w.frame.contentWindow === src) return w; return null; }

function appUrl(app, params) {
  const q = new URLSearchParams(params || {}).toString();
  return '/apps/' + encodeURIComponent(app.id) + '/' + (q ? '?' + q : '');
}
function openApp(id, params = {}, opts = {}) {
  const app = S.byId[id];
  if (!app) { toast(`“${id}” is not installed. Settings › Apps can put removed apps back.`, 'error'); return null; }
  if (app.kind === 'native') { launchNative(app); return null; }
  params = Object.fromEntries(Object.entries(params || {}).filter(([, v]) => typeof v === 'string'));
  const key = opts.forceNew ? app.id + '|#' + (S.seq + 1)
    : app.multi_instance ? app.id + '|' + (params.path || '') : app.id;
  for (const w of S.wins.values()) {
    if (w.key !== key) continue;
    if (!app.multi_instance && Object.keys(params).length) {
      w.params = { ...params };
      w.frame.contentWindow.postMessage({ micron: 'navigate', params }, location.origin);
    }
    if (opts.rect) w.rect = clampRect(opts.rect);
    if (opts.state && opts.state !== 'minimized') w.state = opts.state;
    paint(w); restoreFocus(w);
    if (opts.state === 'minimized') minimizeWin(w);
    return w;
  }
  const win = { id: 'w' + (++S.seq), key, app, params: { ...params }, title: '', state: 'normal',
                minimized: false, rect: clampRect(opts.rect || defaultRect()) };
  if (opts.state && opts.state !== 'minimized') win.state = opts.state;
  const bar = el('header', { class: 'win-bar', tabindex: '0',
    'aria-label': `${app.name} title bar. Arrow keys: left or right to snap, up to maximize, down to restore or minimize.` },
    iconEl(app), el('span', { class: 'win-title', text: app.name }));
  const ctl = el('div', { class: 'win-ctl' },
    el('button', { class: 'min', 'aria-label': 'Minimize', title: 'Minimize',
      onclick: () => minimizeWin(win) }),
    el('button', { class: 'max', onclick: () => setState(win, win.state === 'normal' ? 'maximized' : 'normal') }),
    el('button', { class: 'close', 'aria-label': 'Close', title: 'Close', onclick: () => closeWin(win) }));
  ctl.children[0].replaceChildren(svgIcon([['path', { d: 'M1.5 6.5h9' }]]));
  ctl.children[2].replaceChildren(svgIcon([['path', { d: 'M2 2l8 8M10 2l-8 8' }]]));
  bar.append(ctl);
  const frame = el('iframe', { title: app.name, src: appUrl(app, params) });
  win.el = el('section', { class: 'win', role: 'dialog', 'aria-label': app.name }, bar, frame);
  for (const dir of ['n', 's', 'e', 'w', 'ne', 'nw', 'se', 'sw']) win.el.append(el('div', { class: 'rz ' + dir, 'data-dir': dir }));
  win.frame = frame; win.bar = bar;
  desk.append(win.el);
  S.wins.set(win.id, win);
  wireWindow(win);
  paint(win); focusWin(win, { content: false });
  frame.addEventListener('load', () => {
    try {
      const cw = frame.contentWindow;
      cw.addEventListener('keydown', onKey, true);
      for (const t of ACTIVITY) cw.addEventListener(t, activity, { capture: true, passive: true });
      cw.addEventListener('pointerdown', () => { if (S.active !== win) focusWin(win, { content: false }); }, true);
      if (S.active === win && !opts.noFocus) cw.focus();
    } catch (e) { /* not same-origin: nothing to wire */ }
  });
  if (opts.state === 'minimized') minimizeWin(win);
  return win;
}
async function launchNative(app) {
  if (!app.available) { toast(`${app.name}: ${app.unavailable_reason || 'not available here.'}`, 'error', 7000); return; }
  try { await api('/api/apps/launch', { id: app.id }); toast(`${app.name} opened as a native Linux window. Micron OS window controls don't apply to it.`); }
  catch (e) { toast(`${app.name}: ${e.message}`, 'error', 7000); }
}

function wireWindow(win) {
  const { el: w, bar } = win;
  w.addEventListener('pointerdown', () => { if (S.active !== win) focusWin(win, { content: false }); }, true);
  bar.addEventListener('dblclick', (e) => { if (!e.target.closest('button')) setState(win, win.state === 'normal' ? 'maximized' : 'normal'); });
  bar.addEventListener('keydown', (e) => {
    if (e.target !== bar || e.altKey || e.ctrlKey || e.metaKey) return;
    const k = e.key;
    if (k === 'ArrowLeft') setState(win, win.state === 'right' ? 'normal' : 'left');
    else if (k === 'ArrowRight') setState(win, win.state === 'left' ? 'normal' : 'right');
    else if (k === 'ArrowUp') setState(win, 'maximized');
    else if (k === 'ArrowDown') { if (win.state === 'normal') minimizeWin(win); else setState(win, 'normal'); }
    else if (k === 'Enter') { try { win.frame.contentWindow.focus(); } catch (er) {} }
    else return;
    e.preventDefault();
    if (!win.minimized) bar.focus();
  });
  // drag, with snapping to the left/right halves and the top (maximize)
  bar.addEventListener('pointerdown', (e) => {
    if (e.button !== 0 || e.target.closest('button')) return;
    let sx = e.clientX, sy = e.clientY, r0 = { ...rectFor(win) }, moved = false, snap = null;
    const deskTop = desk.getBoundingClientRect().top;
    bar.setPointerCapture(e.pointerId);
    const move = (ev) => {
      if (!moved && Math.hypot(ev.clientX - sx, ev.clientY - sy) < 4) return;
      if (!moved) {
        moved = true; document.body.classList.add('dragging');
        if (win.state !== 'normal') {      // pull a snapped/maximized window back to its own size
          const ratio = (sx - r0.x) / r0.w;
          win.state = 'normal';
          win.rect = { ...win.rect, x: Math.round(sx - ratio * win.rect.w), y: 0 };
          r0 = { ...win.rect };
        }
      }
      win.rect = clampRect({ ...r0, x: r0.x + ev.clientX - sx, y: r0.y + ev.clientY - sy });
      paint(win);
      snap = ev.clientX <= 6 ? 'left' : ev.clientX >= innerWidth - 7 ? 'right' : (ev.clientY - deskTop) <= 2 ? 'maximized' : null;
      showSnap(snap);
    };
    const up = () => {
      bar.removeEventListener('pointermove', move); bar.removeEventListener('pointerup', up);
      bar.removeEventListener('pointercancel', up);
      document.body.classList.remove('dragging'); showSnap(null);
      if (moved && snap) setState(win, snap);
    };
    bar.addEventListener('pointermove', move); bar.addEventListener('pointerup', up);
    bar.addEventListener('pointercancel', up);
  });
  // resize from any edge or corner
  for (const h of w.querySelectorAll('.rz')) {
    h.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault(); h.setPointerCapture(e.pointerId);
      const dir = h.dataset.dir, sx = e.clientX, sy = e.clientY, r0 = { ...win.rect };
      document.body.classList.add('dragging');
      const move = (ev) => {
        const dx = ev.clientX - sx, dy = ev.clientY - sy, r = { ...r0 };
        if (dir.includes('e')) r.w = Math.max(MIN_W, r0.w + dx);
        if (dir.includes('s')) r.h = Math.max(MIN_H, r0.h + dy);
        if (dir.includes('w')) { r.w = Math.max(MIN_W, r0.w - dx); r.x = r0.x + r0.w - r.w; }
        if (dir.includes('n')) { r.h = Math.max(MIN_H, r0.h - dy); r.y = Math.max(0, r0.y + r0.h - r.h); }
        win.rect = r; paint(win);
      };
      const up = () => { h.removeEventListener('pointermove', move); h.removeEventListener('pointerup', up);
        document.body.classList.remove('dragging'); win.rect = clampRect(win.rect); paint(win); };
      h.addEventListener('pointermove', move); h.addEventListener('pointerup', up);
    });
  }
}
function showSnap(kind) {
  const s = $('#snap');
  if (!kind) { s.hidden = true; return; }
  const d = deskSize(), half = Math.floor(d.w / 2);
  const r = kind === 'left' ? [0, 0, half, d.h] : kind === 'right' ? [half, 0, d.w - half, d.h] : [0, 0, d.w, d.h];
  Object.assign(s.style, { left: r[0] + 6 + 'px', top: r[1] + 6 + 'px', width: r[2] - 12 + 'px', height: r[3] - 12 + 'px' });
  s.hidden = false;
}
// a click inside an app frame focuses its window
addEventListener('blur', () => setTimeout(() => {
  const a = document.activeElement;
  if (a && a.tagName === 'IFRAME') { const w = [...S.wins.values()].find((x) => x.frame === a); if (w && S.active !== w) focusWin(w, { content: false }); }
}, 0));

// ===== taskbar ================================================================
function winsOf(appId) { return S.order.map((id) => S.wins.get(id)).filter((w) => w && w.app.id === appId); }
function taskIds() {
  const ids = (S.settings ? S.settings.pinned : []).filter((id) => S.byId[id]);
  for (const id of S.order) { const w = S.wins.get(id); if (w && !ids.includes(w.app.id)) ids.push(w.app.id); }
  return ids;
}
function renderTasks() {
  const box = $('#tasks');
  const focused = document.activeElement && document.activeElement.dataset ? document.activeElement.dataset.app : null;
  box.replaceChildren();
  for (const id of taskIds()) {
    const app = S.byId[id], ws = winsOf(id);
    const running = ws.length > 0, minimized = running && ws.every((w) => w.minimized);
    const active = running && S.active && S.active.app.id === id && !S.active.minimized;
    const pinned = S.settings.pinned.includes(id);
    const stateText = active ? 'active' : minimized ? 'minimized' : running ? 'running' : 'not running';
    let label = `${app.name}, ${pinned ? 'pinned, ' : ''}${stateText}${ws.length > 1 ? `, ${ws.length} windows` : ''}`;
    if (app.kind === 'native') label = `${app.name}, ${pinned ? 'pinned, ' : ''}native Linux app${app.available ? '' : ' — ' + (app.unavailable_reason || 'unavailable')}`;
    const b = el('button', { class: 'task' + (running ? ' running' : '') + (minimized ? ' minimized' : '') + (active ? ' active' : '')
        + (app.kind === 'native' && !app.available ? ' unavailable' : ''),
      'data-app': id, 'aria-label': label, title: label, 'aria-pressed': active ? 'true' : 'false' },
      iconEl(app), el('span', { class: 'lbl', text: app.name }), el('span', { class: 'pip' }));
    if (app.kind === 'native') b.append(el('span', { class: 'ext', 'aria-hidden': 'true', text: '↗' }));
    if (ws.length > 1) b.append(el('span', { class: 'count', text: ws.length }));
    b.addEventListener('click', () => taskClick(id));
    b.addEventListener('contextmenu', (e) => { e.preventDefault(); appContext(id, e.clientX, e.clientY); });
    box.append(b);
  }
  if (focused) { const again = box.querySelector(`.task[data-app="${focused}"]`); if (again) again.focus(); }
}
function taskClick(id) {
  const app = S.byId[id], ws = winsOf(id);
  if (!ws.length) { openApp(id); return; }
  const activeHere = S.active && S.active.app.id === id && !S.active.minimized;
  if (ws.length === 1) { const w = ws[0]; if (activeHere) minimizeWin(w); else restoreFocus(w); return; }
  if (activeHere) {                    // several windows: cycle through them
    const i = ws.indexOf(S.active); restoreFocus(ws[(i + ws.length - 1) % ws.length]);
  } else restoreFocus(ws[ws.length - 1]);
}
$('#tasks').addEventListener('keydown', (e) => {
  const btns = [...$('#tasks').querySelectorAll('.task')], i = btns.indexOf(document.activeElement);
  if (i < 0) return;
  let j = null;
  if (e.key === 'ArrowRight') j = (i + 1) % btns.length;
  else if (e.key === 'ArrowLeft') j = (i - 1 + btns.length) % btns.length;
  else if (e.key === 'Home') j = 0; else if (e.key === 'End') j = btns.length - 1;
  else if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
    const r = btns[i].getBoundingClientRect(); e.preventDefault(); appContext(btns[i].dataset.app, r.left, r.top); return;
  }
  if (j !== null) { e.preventDefault(); btns[j].focus(); }
});

// ===== context menu ===========================================================
function appContext(id, x, y) {
  const app = S.byId[id], ws = winsOf(id), pinned = S.settings.pinned.includes(id), m = $('#ctx');
  m.replaceChildren();
  const item = (text, fn) => m.append(el('button', { role: 'menuitem', text, onclick: () => { hideCtx(); fn(); } }));
  if (!ws.length || app.multi_instance) item(app.kind === 'native' ? `Open ${app.name}` : (ws.length ? 'New window' : 'Open'), () => openApp(id, {}, { forceNew: !!(app.multi_instance && ws.length) }));
  item(pinned ? 'Unpin from taskbar' : 'Pin to taskbar', () => setPinned(id, !pinned));
  if (ws.length) item(ws.length > 1 ? `Close all ${ws.length} windows` : 'Close window', () => ws.forEach(closeWin));
  if (app.removable) item('Uninstall…', () => openApp('settings', { section: 'apps' }));
  m.hidden = false;
  const r = m.getBoundingClientRect();
  m.style.left = Math.min(x, innerWidth - r.width - 6) + 'px';
  m.style.top = Math.max(6, Math.min(y - r.height - 4, innerHeight - r.height - 6)) + 'px';
  m.querySelector('button').focus();
}
function hideCtx() { $('#ctx').hidden = true; }
$('#ctx').addEventListener('keydown', (e) => {
  const items = [...$('#ctx').querySelectorAll('button')], i = items.indexOf(document.activeElement);
  if (e.key === 'Escape') { hideCtx(); e.stopPropagation(); }
  else if (e.key === 'ArrowDown') { e.preventDefault(); items[(i + 1) % items.length].focus(); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); items[(i - 1 + items.length) % items.length].focus(); }
});
addEventListener('pointerdown', (e) => {
  if (!e.target.closest('#ctx')) hideCtx();
  if (!e.target.closest('#power-pop') && !e.target.closest('#m-power')) hidePower();
  if (!$('#menu').hidden && !e.target.closest('#menu') && !e.target.closest('#micron-btn') && !e.target.closest('#ctx') && !e.target.closest('#power-pop')) closeMenu(false);
});
async function setPinned(id, on) {
  const pinned = S.settings.pinned.filter((x) => x !== id);
  if (on) pinned.push(id);
  try { S.settings = await api('/api/settings', { pinned }); broadcastSettings(); renderTasks(); renderMenu(); }
  catch (e) { toast('Could not change the taskbar: ' + e.message, 'error'); }
}

// ===== Micron menu ============================================================
function openMenu() {
  hideCtx();
  $('#menu').hidden = false; $('#micron-btn').setAttribute('aria-expanded', 'true');
  $('#m-q').value = ''; renderMenu(); loadProjects();
  $('#m-q').focus();
}
function closeMenu(refocus = true) {
  $('#menu').hidden = true; $('#micron-btn').setAttribute('aria-expanded', 'false'); hidePower();
  if (refocus) $('#micron-btn').focus();
}
function toggleMenu() { $('#menu').hidden ? openMenu() : closeMenu(); }
$('#micron-btn').addEventListener('click', toggleMenu);
function matches(q, ...fields) { q = q.toLowerCase(); return !q || fields.some((f) => (f || '').toLowerCase().includes(q)); }
function renderMenu() {
  const q = $('#m-q').value.trim(), list = $('#m-apps');
  list.replaceChildren();
  const apps = S.apps.filter((a) => matches(q, a.name, a.description, (a.keywords || []).join(' ')))
    .sort((a, b) => a.name.localeCompare(b.name));
  for (const app of apps) {
    const pinned = S.settings.pinned.includes(app.id);
    const desc = app.kind === 'native' && !app.available ? (app.unavailable_reason || 'Unavailable here') : (app.description || '');
    const row = el('li', { class: 'm-row' + (app.kind === 'native' && !app.available ? ' unavailable' : '') },
      el('button', { class: 'm-open', 'data-app': app.id, 'aria-label': `${app.name}. ${desc}`,
        onclick: () => { closeMenu(false); openApp(app.id); },
        oncontextmenu: (e) => { e.preventDefault(); appContext(app.id, e.clientX, e.clientY); } },
        iconEl(app), el('span', { class: 'txt' }, el('span', { class: 't', text: app.name + (app.kind === 'native' ? '  ↗' : '') }),
          el('span', { class: 'd', text: desc }))),
      el('button', { class: 'm-side', 'aria-pressed': pinned ? 'true' : 'false',
        'aria-label': (pinned ? 'Unpin ' : 'Pin ') + app.name + (pinned ? ' from' : ' to') + ' taskbar',
        title: pinned ? 'Unpin from taskbar' : 'Pin to taskbar', text: pinned ? '★' : '☆',
        onclick: () => setPinned(app.id, !pinned) }));
    list.append(row);
  }
  if (!apps.length) list.append(el('li', { class: 'm-empty', text: `No apps match “${q}”.` }));
  renderProjects();
}
function renderProjects() {
  const q = $('#m-q').value.trim(), list = $('#m-projects');
  list.replaceChildren();
  const ps = S.projects.filter((p) => matches(q, p.name, p.folder));
  for (const p of ps) {
    list.append(el('li', { class: 'm-row' },
      el('button', { class: 'm-open', onclick: () => { closeMenu(false); restoreProject(p); } },
        el('span', { class: 'txt' }, el('span', { class: 't', text: p.name }),
          el('span', { class: 'd', text: `${p.windows.length} window${p.windows.length === 1 ? '' : 's'} · ${p.folder ? '~/' + p.folder : 'Home'} · ${p.saved}` }))),
      el('button', { class: 'm-side', 'aria-label': `Delete project ${p.name}`, title: 'Delete project (your files are not touched)', text: '✕',
        onclick: () => deleteProject(p) })));
  }
  if (!ps.length) list.append(el('li', { class: 'm-empty', text: q ? 'No projects match.' : 'No saved projects yet. Arrange some windows, then save the layout.' }));
}
$('#m-q').addEventListener('input', renderMenu);
$('#menu').addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); return; }
  const rows = [...$('#menu').querySelectorAll('.m-open')], i = rows.indexOf(document.activeElement);
  if (e.key === 'ArrowDown') { e.preventDefault(); (rows[i + 1] || rows[0]).focus(); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); if (i <= 0) $('#m-q').focus(); else rows[i - 1].focus(); }
  else if (e.key === 'Enter' && document.activeElement === $('#m-q')) { e.preventDefault(); if (rows[0]) rows[0].click(); }
});
$('#m-settings').onclick = () => { closeMenu(false); openApp('settings'); };
$('#m-lock').onclick = () => lockNow();

// power: real only in the Linux session; otherwise the reason is shown
function hidePower() { $('#power-pop').hidden = true; $('#m-power').setAttribute('aria-expanded', 'false'); }
$('#m-power').onclick = () => {
  const pop = $('#power-pop');
  if (!pop.hidden) { hidePower(); return; }
  const p = (S.system && S.system.power) || { available: false, reason: 'Checking…' };
  pop.replaceChildren();
  for (const [act, label] of [['restart', 'Restart'], ['shutdown', 'Shut down'], ['logout', 'Log out']]) {
    pop.append(el('button', { role: 'menuitem', text: label, disabled: !p.available, onclick: () => power(act, label) }));
  }
  if (!p.available) pop.append(el('div', { class: 'note', text: p.reason }));
  pop.hidden = false; $('#m-power').setAttribute('aria-expanded', 'true');
  const r = $('#m-power').getBoundingClientRect(), pr = pop.getBoundingClientRect();
  pop.style.left = Math.min(r.left, innerWidth - pr.width - 8) + 'px';
  pop.style.top = (r.top - pr.height - 6) + 'px';
  const first = pop.querySelector('button:not(:disabled)'); if (first) first.focus();
};
$('#power-pop').addEventListener('keydown', (e) => { if (e.key === 'Escape') { e.stopPropagation(); hidePower(); $('#m-power').focus(); } });
async function power(act, label) {
  hidePower();
  const ok = await dialog({ title: `${label} this machine?`, text: 'Unsaved work in open apps will be lost.', ok: label, danger: true });
  if (!ok) return;
  try { await api('/api/power', { action: act }); toast(`${label} requested.`); }
  catch (e) { toast(`${label} did not happen: ${e.message}`, 'error', 8000); }
}

// ===== projects ===============================================================
async function loadProjects() {
  try { S.projects = (await api('/api/projects')).projects || []; } catch (e) { S.projects = []; }
  renderProjects();
}
$('#m-saveproj').onclick = async () => {
  closeMenu(false);
  const shellWins = S.order.map((id) => S.wins.get(id)).filter(Boolean);
  if (!shellWins.length) { toast('Open some windows first — a project saves a folder and the windows around it.'); return; }
  const files = shellWins.filter((w) => w.app.id === 'files').pop();
  const folder = files ? (files.params.path || '') : '';
  const name = await dialog({ title: 'Save this layout as a project',
    text: `Saves ${shellWins.length} window${shellWins.length === 1 ? '' : 's'}, where they sit, and the folder ${folder ? '~/' + folder : '(Home)'}. Your files are not copied or changed.`,
    input: 'Project name', value: folder ? folder.split('/').pop() : '', ok: 'Save' });
  if (!name) return;
  const windows = shellWins.map((w) => ({ app: w.app.id, params: w.params, geom: w.rect,
    state: w.minimized ? 'minimized' : w.state }));
  try { await api('/api/projects/save', { name, folder, windows }); toast(`Project “${name}” saved.`); loadProjects(); }
  catch (e) { toast('Could not save the project: ' + e.message, 'error'); }
};
async function deleteProject(p) {
  const ok = await dialog({ title: `Delete project “${p.name}”?`, text: 'Only the saved layout is removed. No files are touched.', ok: 'Delete', danger: true });
  if (!ok) return;
  try { await api('/api/projects/delete', { name: p.name }); loadProjects(); } catch (e) { toast(e.message, 'error'); }
}
async function pathExists(path) {
  const parts = path.split('/'), name = parts.pop(), parent = parts.join('/');
  try { const d = await api('/api/files/list?path=' + encodeURIComponent(parent)); return d.entries.some((x) => x.name === name); }
  catch (e) { return false; }
}
async function restoreProject(p) {
  const problems = []; let restored = 0;
  if (p.folder && !(await pathExists(p.folder))) problems.push(`The project folder ~/${p.folder} no longer exists.`);
  for (const w of p.windows) {
    const app = S.byId[w.app];
    if (!app) { problems.push(`${w.app}: that app is not installed, so its window was skipped.`); continue; }
    if (app.kind === 'native') { problems.push(`${app.name} is a native Linux window; Micron OS cannot place it.`); continue; }
    const path = w.params && w.params.path;
    if (path && !(await pathExists(path))) { problems.push(`${app.name}: ~/${path} no longer exists, so that window was skipped.`); continue; }
    const r = openApp(app.id, w.params || {}, { rect: w.geom, state: w.state, noFocus: true });
    if (r) restored++;
  }
  const top = topVisible(); if (top) focusWin(top);
  if (problems.length) dialog({ title: `Restored ${restored} of ${p.windows.length} windows from “${p.name}”`, text: 'These could not be restored:', list: problems, cancel: null });
  else toast(`Project “${p.name}” restored: ${restored} window${restored === 1 ? '' : 's'}.`);
}

// ===== messages from apps =====================================================
addEventListener('message', (e) => {
  if (e.origin !== location.origin || !e.data || typeof e.data.micron !== 'string') return;
  const m = e.data, win = winByFrameWindow(e.source);
  if (m.micron === 'open' && typeof m.app === 'string') openApp(m.app, m.params || {});
  else if (m.micron === 'title' && win) { win.title = String(m.title || '').slice(0, 120); win.el.querySelector('.win-title').textContent = winTitle(win); win.el.setAttribute('aria-label', winTitle(win)); }
  else if (m.micron === 'state' && win) { win.params = Object.fromEntries(Object.entries(m.params || {}).filter(([, v]) => typeof v === 'string')); if (win.app.multi_instance) win.key = win.app.id + '|' + (win.params.path || ''); }
  else if (m.micron === 'toast') toast(String(m.text || '').slice(0, 300), m.kind === 'error' ? 'error' : 'info');
  else if (m.micron === 'settings-changed' && m.settings) { S.settings = m.settings; Micron.apply(S.settings); broadcastSettings(win); renderTasks(); tick(); loadLock(); }
  else if (m.micron === 'apps-changed') loadApps(true);
  else if (m.micron === 'locked') showLock();
  else if (m.micron === 'lock-changed') loadLock();
});
function broadcastSettings(except) {
  for (const w of S.wins.values()) if (w !== except) w.frame.contentWindow.postMessage({ micron: 'settings', settings: S.settings }, location.origin);
}

// ===== keyboard ===============================================================
// Alt+M menu, Alt+` next window. Deliberately not the Windows key, Alt+Tab,
// Alt+F4, Ctrl+Esc or any browser shortcut: the preview runs on Windows.
function onKey(e) {
  if (LOCK.up) return;                       // nothing works behind the lock
  if (hwKey(e)) return;                      // volume and brightness keys
  if (e.altKey && !e.ctrlKey && !e.metaKey && (e.key === 'm' || e.key === 'M' || e.code === 'KeyM')) {
    e.preventDefault(); toggleMenu();
  } else if (e.altKey && !e.ctrlKey && (e.code === 'Backquote' || e.key === '`')) {
    e.preventDefault(); cycleWindows(e.shiftKey);
  } else if (e.key === 'Escape' && !$('#menu').hidden) { e.preventDefault(); closeMenu(); }
}
addEventListener('keydown', onKey, true);
function cycleWindows(back) {
  // forward: the window at the bottom of the stack comes to the top, so
  // repeated presses visit every window (minimized ones included)
  if (!S.order.length) return;
  let w;
  if (!back) w = S.wins.get(S.order[0]);
  else {
    if (S.active) S.order = [S.active.id].concat(S.order.filter((id) => id !== S.active.id));
    w = S.wins.get(S.order[S.order.length - 1]);
  }
  if (w) { restoreFocus(w); w.bar.focus(); }
}

// ===== hardware keys, on-screen level and tray icons ==========================
// The keyboard's volume and brightness keys arrive as these key names. Each
// press asks the system to change, then shows what the system now reports.
const HW_KEYS = {
  AudioVolumeUp: ['/api/system/volume/step', { delta: 5 }, 'sound'],
  AudioVolumeDown: ['/api/system/volume/step', { delta: -5 }, 'sound'],
  AudioVolumeMute: ['/api/system/mute', {}, 'sound'],
  MonBrightnessUp: ['/api/system/brightness/step', { delta: 10 }, 'brightness'],
  MonBrightnessDown: ['/api/system/brightness/step', { delta: -10 }, 'brightness'],
  BrightnessUp: ['/api/system/brightness/step', { delta: 10 }, 'brightness'],
  BrightnessDown: ['/api/system/brightness/step', { delta: -10 }, 'brightness'],
};
const OSD = { t: 0, busy: false };
function hwKey(e) {
  const k = HW_KEYS[e.key];
  if (!k) return false;
  e.preventDefault();
  if (OSD.busy) return true;               // one change at a time; held keys repeat anyway
  OSD.busy = true;
  api(k[0], k[1]).then((st) => {
    if (k[2] === 'sound') { showOsd('Volume', st.muted ? 0 : st.volume, st.muted ? 'Muted' : st.volume + '%'); S.hw && (S.hw.sound = st); renderTray(); }
    else showOsd('Brightness', st.percent, st.percent + '%');
  }).catch((err) => showOsd(k[2] === 'sound' ? 'Volume' : 'Brightness', null, err.message))
    .finally(() => { OSD.busy = false; });
  return true;
}
function showOsd(label, value, text) {
  const o = $('#osd');
  o.querySelector('.k').textContent = label;
  o.querySelector('.bar').hidden = value == null;
  o.querySelector('.bar i').style.width = (value || 0) + '%';
  o.querySelector('.v').textContent = text;
  o.hidden = false; clearTimeout(OSD.t); OSD.t = setTimeout(() => { o.hidden = true; }, 1600);
}
const ICON = {
  wifi: () => svgIcon([['path', { d: 'M1.5 6a9.5 9.5 0 0 1 13 0M3.8 8.6a6.2 6.2 0 0 1 8.4 0M6 11.1a3 3 0 0 1 4 0' }], ['circle', { cx: 8, cy: 13.4, r: 0.6, fill: 'currentColor' }]], 16),
  wifiOff: () => svgIcon([['path', { d: 'M1.5 6a9.5 9.5 0 0 1 13 0M3.8 8.6a6.2 6.2 0 0 1 8.4 0M2 2l12 12', opacity: 0.8 }]], 16),
  sound: () => svgIcon([['path', { d: 'M2 6h2.5L8 3v10L4.5 10H2zM10.5 5.5a3.5 3.5 0 0 1 0 5M12.5 3.5a6.3 6.3 0 0 1 0 9' }]], 16),
  mute: () => svgIcon([['path', { d: 'M2 6h2.5L8 3v10L4.5 10H2zM10.5 6l4 4M14.5 6l-4 4' }]], 16),
  bat: (p, c) => svgIcon([['rect', { x: 1.5, y: 4.5, width: 11.5, height: 7, rx: 1 }], ['path', { d: 'M14.5 7v2' }],
    ['rect', { x: 3, y: 6, width: Math.max(0.5, 8.5 * p / 100).toFixed(1), height: 4, fill: 'currentColor', stroke: 'none' }]]
    .concat(c ? [['path', { d: 'M7.8 5.2 6 8.2h2.2L6.6 10.9', stroke: 'var(--surface)', 'stroke-width': 1.2 }]] : []), 16),
};
function setIcon(btn, svg, text, title) {
  btn.replaceChildren(svg, ...(text ? [document.createTextNode(text)] : []));
  btn.title = title; btn.setAttribute('aria-label', title); btn.hidden = false;
}
function renderTray() {
  const hw = S.hw; if (!hw) return;
  const w = hw.wifi, s = hw.sound, b = hw.battery;
  if (w && w.available) setIcon($('#hw-wifi'), w.connected ? ICON.wifi() : ICON.wifiOff(), '',
    !w.enabled ? 'Wi-Fi is off' : w.connected ? 'Wi-Fi: ' + w.network : 'Wi-Fi: not connected');
  else $('#hw-wifi').hidden = true;
  if (s && s.available) setIcon($('#hw-sound'), s.muted || !s.volume ? ICON.mute() : ICON.sound(), '',
    s.muted ? 'Sound: muted' : 'Volume ' + s.volume + '%');
  else $('#hw-sound').hidden = true;
  if (b && b.available) {
    setIcon($('#hw-bat'), ICON.bat(b.percent, b.charging), b.percent + '%',
      'Battery ' + b.percent + '%' + (b.charging ? ', charging' : b.plugged ? ', plugged in' : ''));
    $('#hw-bat').classList.toggle('low', b.percent <= 15 && !b.plugged);
  } else $('#hw-bat').hidden = true;
}
async function loadHardware() {
  if (LOCK.up) return;
  try { S.hw = await api('/api/hardware'); } catch (e) { return; }
  const b = S.hw.battery;
  if (b && b.available && !b.plugged && b.percent <= 10 && !S.warnedLow) {
    S.warnedLow = true; toast(`Battery is at ${b.percent}%. Plug in soon.`, 'error', 9000);
  }
  if (b && b.plugged) S.warnedLow = false;
  renderTray();
}
$('#hw-wifi').onclick = () => openApp('settings', { section: 'wifi' });
$('#hw-sound').onclick = () => openApp('settings', { section: 'sound' });
$('#hw-bat').onclick = () => openApp('settings', { section: 'power' });

// ===== system, apps, clock, wallpaper ========================================
async function loadApps(fromChange) {
  const before = new Set(S.apps.map((a) => a.id));
  try { const d = await api('/api/apps'); S.apps = d.apps || []; } catch (e) { toast('Could not list apps: ' + e.message, 'error'); return; }
  S.byId = Object.fromEntries(S.apps.map((a) => [a.id, a]));
  for (const w of [...S.wins.values()]) if (!S.byId[w.app.id]) { closeWin(w, { force: true }); if (fromChange) toast(`${w.app.name} was uninstalled; its window closed.`); }
  if (fromChange) { try { S.settings = await api('/api/settings'); } catch (e) {} }
  renderTasks(); if (!$('#menu').hidden) renderMenu();
  return before;
}
async function loadSystem() {
  try { S.system = await api('/api/system'); } catch (e) { S.system = null; return; }
  const mode = $('#mode');
  if (S.system.mode === 'preview') {
    mode.hidden = false; mode.textContent = 'Preview';
    mode.title = 'Browser preview: power, sound and native Linux apps are switched off, and Files only sees the sample workspace.';
  }
  $('#m-who').textContent = `${S.system.hostname} · ${S.system.mode === 'preview' ? 'browser preview' : S.system.mode === 'linux' ? 'Linux session' : S.system.host_platform}`;
  if (S.system.assistant) {          // optional, opt-in integration lives in its own file
    const s = document.createElement('script'); s.src = TT ? TT.createScriptURL('/shell/assistant.js') : '/shell/assistant.js'; document.body.append(s);
  }
}
async function loadLock() {
  try { const d = await (await fetch('/api/session')).json(); S.locked = !!d.locked; LOCK.idle = d.idle_s | 0; } catch (e) {}
  $('#m-lock').hidden = !S.locked;
  $('#m-lock').title = S.locked ? 'Lock now (your windows stay open)' : '';
}

// ===== lock screen and auto-lock ===============================================
// The server is what enforces this: locking revokes the session there, and an
// idle session expires there too. This screen is how the desktop shows it,
// without closing windows or losing unsaved text.
const ACTIVITY = ['keydown', 'pointerdown', 'pointermove', 'wheel'];
const LOCK = { idle: 0, last: Date.now(), pinged: Date.now(), up: false };
function activity() { LOCK.last = Date.now(); }
for (const t of ACTIVITY) addEventListener(t, activity, { capture: true, passive: true });
setInterval(async () => {
  if (!S.locked || LOCK.up) return;
  const now = Date.now();
  if (LOCK.idle && now - LOCK.last > LOCK.idle * 1000) { lockNow(); return; }
  if (LOCK.last > LOCK.pinged && now - LOCK.pinged > 45000) {   // tell the server you are here
    LOCK.pinged = now; try { await api('/api/session/ping', {}); } catch (e) {}
  }
}, 5000);
async function lockNow() { try { await fetch('/api/logout', { method: 'POST' }); } catch (e) {} showLock(); }
function lsClock() {
  const now = new Date(), h24 = S.settings && S.settings.clock_24h;
  $('#ls-clock').replaceChildren(document.createTextNode(now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: !h24 })),
    el('small', { text: now.toLocaleDateString([], { weekday: 'long', day: 'numeric', month: 'long' }) }));
}
function showLock() {
  if (LOCK.up) return;
  LOCK.up = true;
  if ($('#dlg').open) $('#dlg').close('cancel');
  closeMenu(false); hidePower(); hideCtx();     // nothing left open to come back after unlock
  for (const c of document.body.children) if (c.id !== 'lockscreen') c.inert = true;
  document.body.classList.add('locked');
  lsClock(); LOCK.clock = setInterval(lsClock, 15000);
  $('#ls-err').textContent = ''; $('#lockscreen').hidden = false; $('#ls-pw').focus();
}
function hideLock() {
  LOCK.up = false; LOCK.last = LOCK.pinged = Date.now(); clearInterval(LOCK.clock);
  for (const c of document.body.children) c.inert = false;
  document.body.classList.remove('locked'); $('#lockscreen').hidden = true; $('#ls-pw').value = '';
  if (S.active) focusWin(S.active, { content: true });
}
$('#ls-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const r = await fetch('/api/login', { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ password: $('#ls-pw').value }) }).catch(() => null);
  if (r && r.ok) { hideLock(); return; }
  const d = r ? await r.json().catch(() => ({})) : {};
  $('#ls-err').textContent = !r ? 'Micron OS did not answer.' : r.status === 429 ? d.error : 'Incorrect password.';
  $('#ls-pw').select();
});
document.addEventListener('micron:locked', showLock);
function tick() {
  const now = new Date(), h24 = S.settings && S.settings.clock_24h;
  const c = $('#clock');
  c.replaceChildren(document.createTextNode(now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: !h24 })),
    el('small', { text: now.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short' }) }));
}
function loadWallpaper() {
  fetch('/wallpaper?ts=' + Date.now()).then((r) => {
    const wp = $('#wallpaper');
    if (r.status === 200) { wp.style.backgroundImage = `url(/wallpaper?ts=${Date.now()})`; wp.classList.add('on'); }
    else wp.classList.remove('on');
  }).catch(() => {});
}
document.addEventListener('micron:settings', () => loadWallpaper());

async function welcome() {
  const go = await dialog({ title: 'Welcome to Micron OS',
    text: 'Your apps live in the Micron menu at the bottom left (or press Alt+M). Running and pinned apps sit on the taskbar. Drag a window to the left or right edge to snap it; double-click its title bar to maximize. Micron OS has no assistant installed and does not need one. Your password locks the screen; change it any time in Settings › Lock & security.',
    ok: 'Get started', cancel: 'Open Settings' });
  try { S.settings = await api('/api/settings', { welcomed: true }); } catch (e) {}
  if (go === null) openApp('settings');
}

(async function boot() {
  try { S.settings = await api('/api/settings'); Micron.apply(S.settings); }
  catch (e) { S.settings = { pinned: [], clock_24h: false }; toast('Settings could not be loaded: ' + e.message, 'error'); }
  tick(); setInterval(tick, 15000);
  await loadApps();
  loadSystem(); loadLock(); loadWallpaper();
  loadHardware(); setInterval(loadHardware, 30000);
  if (!S.settings.welcomed) welcome();
})();
