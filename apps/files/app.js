'use strict';
const $ = (s) => document.querySelector(s);
const enc = encodeURIComponent;
const ICON = { folder: '/apps/files/icon.svg' };
const FILE_ICON = 'data:image/svg+xml,' + enc('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" stroke-width="1.6"><path d="M6 3h8.5L19 7.5V21H6z"/><path d="M14 3v5h5"/></svg>');
const TRASH_ICON = 'data:image/svg+xml,' + enc('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" stroke-width="1.6" stroke-linecap="round"><path d="M4 7h16M9 7V4.5h6V7M6.5 7l1 13h9l1-13M10 11v5M14 11v5"/></svg>');
const HOME_ICON = 'data:image/svg+xml,' + enc('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="#000" stroke-width="1.6" stroke-linejoin="round"><path d="M3.5 11L12 4l8.5 7M6 9.5V20h12V9.5"/></svg>');
let cur = null, view = 'folder', entries = [], sel = -1, clip = null, hist = [], fut = [], sys = null;

function say(t, err) { $('#msg').textContent = t; $('#msg').style.color = err ? 'var(--danger)' : ''; }
function human(n) { if (n == null) return ''; const u = ['B', 'KB', 'MB', 'GB']; let i = 0; while (n >= 1024 && i < 3) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + ' ' + u[i]; }
function when(t) { if (!t) return ''; const d = new Date(typeof t === 'number' ? t * 1000 : t); return isNaN(d) ? String(t) : d.toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' }); }
function join(a, b) { return a ? a + '/' + b : b; }
function ico(url) { const i = document.createElement('span'); i.className = 'ico'; i.setAttribute('aria-hidden', 'true'); i.style.setProperty('--icon', `url("${url}")`); return i; }
function selected() { return view === 'folder' ? entries[sel] : null; }

async function load(path, { push = true, keepSel = null } = {}) {
  try {
    const d = await Micron.api('/api/files/list?path=' + enc(path || ''));
    if (push && cur !== null && view === 'folder' && d.path !== cur) { hist.push(cur); fut = []; }
    if (push && view === 'trash') { fut = []; }
    view = 'folder'; cur = d.path; entries = d.entries;
    sel = keepSel ? Math.max(0, entries.findIndex((e) => e.name === keepSel)) : (entries.length ? 0 : -1);
    render();
    Micron.setState({ path: cur });
    Micron.setTitle((cur ? cur.split('/').pop() : 'Home') + ' — Files');
    say('');
  } catch (e) { say('Cannot open ' + (path ? '~/' + path : 'Home') + ': ' + e.message, true); }
}
async function showTrash() {
  try {
    const d = await Micron.api('/api/files/trash');
    if (view === 'folder' && cur !== null) { hist.push(cur); fut = []; }
    view = 'trash'; entries = d.items; sel = entries.length ? 0 : -1;
    render(); Micron.setTitle('Trash — Files'); say('');
  } catch (e) { say('Cannot open the Trash: ' + e.message, true); }
}
function crumbs() {
  const c = $('#crumbs'); c.replaceChildren();
  const add = (label, path) => { const b = document.createElement('button'); b.textContent = label; b.onclick = () => load(path); c.append(b); };
  if (view === 'trash') { const b = document.createElement('button'); b.textContent = 'Trash'; c.append(b); return; }
  add('Home', '');
  let acc = '';
  for (const part of (cur || '').split('/').filter(Boolean)) {
    const s = document.createElement('span'); s.className = 'sep'; s.textContent = '›'; c.append(s);
    acc = join(acc, part); add(part, acc);
  }
}
async function places() {
  const p = $('#places'); p.replaceChildren();
  const add = (label, icon, fn, on) => { const b = document.createElement('button'); b.append(ico(icon), document.createTextNode(label)); b.onclick = fn; if (on) b.classList.add('on'); p.append(b); };
  add('Home', HOME_ICON, () => load(''), view === 'folder' && cur === '');
  try {
    const d = await Micron.api('/api/files/list?path=');
    for (const e of d.entries.filter((x) => x.dir)) add(e.name, ICON.folder, () => load(e.name), view === 'folder' && (cur === e.name || (cur || '').startsWith(e.name + '/')));
  } catch (e) {}
  add('Trash', TRASH_ICON, showTrash, view === 'trash');
}
function render() {
  const list = $('#list');
  list.classList.toggle('trashview', view === 'trash');
  list.replaceChildren();
  const head = document.createElement('div'); head.className = 'head'; head.setAttribute('aria-hidden', 'true');
  for (const [t, c] of view === 'trash' ? [['Name'], ['Was in'], ['Moved to Trash']] : [['Name'], ['Modified'], ['Size', 'num']]) {
    const sp = document.createElement('span'); sp.textContent = t; if (c) sp.className = c; head.append(sp);
  }
  list.append(head);
  entries.forEach((e, i) => {
    const r = document.createElement('div');
    r.className = 'row' + (i === sel ? ' sel' : '') + (clip && clip.op === 'cut' && view === 'folder' && clip.path === join(cur, e.name) ? ' cut' : '');
    r.setAttribute('role', 'option'); r.setAttribute('aria-selected', i === sel ? 'true' : 'false');
    r.tabIndex = i === sel ? 0 : -1; r.dataset.i = i; r.dataset.dir = e.dir ? '1' : '0';
    const name = document.createElement('span'); name.className = 'name';
    const label = document.createElement('span'); label.textContent = e.name;
    name.append(ico(e.dir ? ICON.folder : FILE_ICON), label);
    r.append(name);
    const c2 = document.createElement('span'), c3 = document.createElement('span');
    c2.className = 'cell'; c3.className = 'cell';
    if (view === 'trash') { c2.textContent = e.original !== null ? '~/' + (e.original.split('/').slice(0, -1).join('/') || '') : '(outside this workspace)'; c3.textContent = when(e.deleted); }
    else { c2.textContent = when(e.modified); c3.textContent = e.dir ? '' : human(e.size); c3.classList.add('num'); }
    r.append(c2, c3);
    r.setAttribute('aria-label', `${e.name}, ${e.dir ? 'folder' : (view === 'trash' ? 'in Trash' : human(e.size))}`);
    r.onclick = () => select(i);
    r.ondblclick = () => (view === 'trash' ? restore() : openEntry(i));
    list.append(r);
  });
  if (!entries.length) {
    const d = document.createElement('div'); d.className = 'empty';
    d.textContent = view === 'trash' ? 'The Trash is empty.' : 'This folder is empty.'; list.append(d);
  }
  crumbs(); places(); buttons(); status();
}
function select(i, focus = true) {
  if (i < 0 || i >= entries.length) return;
  sel = i;
  for (const r of document.querySelectorAll('.row')) {
    const on = +r.dataset.i === i; r.classList.toggle('sel', on); r.tabIndex = on ? 0 : -1; r.setAttribute('aria-selected', on);
    if (on && focus) { if (document.hasFocus()) r.focus(); r.scrollIntoView({ block: 'nearest' }); }
  }
  buttons(); status();
}
function buttons() {
  const t = view === 'trash', has = sel >= 0;
  $('#acts').hidden = t; for (const b of $('#acts').querySelectorAll('button')) b.hidden = t;
  for (const s of $('#acts').querySelectorAll('.tb-sep')) s.hidden = t;
  $('#restore').hidden = !t; $('#restore').disabled = !has;
  for (const id of ['rename', 'copy', 'cut', 'trash']) $('#' + id).disabled = !has;
  $('#paste').disabled = !clip;
  $('#back').disabled = !hist.length; $('#fwd').disabled = !fut.length;
  $('#up').disabled = t || !cur;
}
function status() {
  const n = entries.length;
  $('#count').textContent = `${n} item${n === 1 ? '' : 's'}` + (sel >= 0 ? ` · “${entries[sel].name}” selected` : '');
  $('#clip').textContent = clip ? `Clipboard: ${clip.op === 'cut' ? 'cut' : 'copy'} ${clip.name}` : '';
}

async function openEntry(i) {
  const e = entries[i]; if (!e) return;
  const path = join(cur, e.name);
  if (e.dir) return load(path);
  if (e.kind === 'text') return Micron.open('editor', { path });
  if (e.kind === 'image') return Micron.open('viewer', { path });
  if (!sys) { try { sys = await Micron.api('/api/system'); } catch (x) {} }
  if (sys && sys.mode === 'linux') {
    try { await Micron.api('/api/files/open-native', { path }); say(`Opened ${e.name} with the system's default app.`); }
    catch (x) { say(x.message, true); }
  } else say(`No Micron app opens “${e.name}”. In the Linux session it opens with the system's default app.`, true);
}
function startRename() {
  const e = selected(); if (!e) return;
  const row = document.querySelector(`.row[data-i="${sel}"]`), label = row.querySelector('.name span:last-child');
  const inp = document.createElement('input'); inp.className = 'input'; inp.value = e.name; inp.setAttribute('aria-label', 'New name');
  label.replaceWith(inp); inp.focus();
  const dot = e.dir ? -1 : e.name.lastIndexOf('.'); inp.setSelectionRange(0, dot > 0 ? dot : e.name.length);
  let done = false;
  const finish = async (commit) => {
    if (done) return; done = true;
    const name = inp.value.trim();
    if (!commit || !name || name === e.name) { render(); select(sel); return; }
    try { const r = await Micron.api('/api/files/rename', { path: join(cur, e.name), name }); await load(cur, { push: false, keepSel: r.path.split('/').pop() }); say(`Renamed “${e.name}” to “${name}”.`); }
    catch (x) { render(); select(sel); say('Rename failed: ' + x.message, true); }
  };
  inp.addEventListener('keydown', (k) => { k.stopPropagation(); if (k.key === 'Enter') finish(true); if (k.key === 'Escape') finish(false); });
  inp.addEventListener('blur', () => finish(true));
}
function setClip(op) { const e = selected(); if (!e) return; clip = { op, path: join(cur, e.name), name: e.name }; render(); select(sel); say(`${op === 'cut' ? 'Cut' : 'Copied'} “${e.name}”. Open a folder and Paste.`); }
async function paste() {
  if (!clip || view !== 'folder') return;
  try {
    const r = await Micron.api(clip.op === 'cut' ? '/api/files/move' : '/api/files/copy', { path: clip.path, dest: cur });
    const name = r.path.split('/').pop();
    say(`${clip.op === 'cut' ? 'Moved' : 'Copied'} “${clip.name}” to ${cur ? '~/' + cur : 'Home'}${name !== clip.name ? ` as “${name}”` : ''}.`);
    if (clip.op === 'cut') clip = null;
    await load(cur, { push: false, keepSel: name });
  } catch (x) { say('Paste failed: ' + x.message, true); }
}
async function toTrash() {
  const e = selected(); if (!e) return;
  try { await Micron.api('/api/files/trash', { path: join(cur, e.name) }); const keep = entries[sel + 1] || entries[sel - 1]; await load(cur, { push: false, keepSel: keep ? keep.name : null }); say(`Moved “${e.name}” to the Trash. Open Trash to restore it.`); }
  catch (x) { say('Could not move to Trash: ' + x.message, true); }
}
async function restore() {
  const e = entries[sel]; if (view !== 'trash' || !e) return;
  try { const r = await Micron.api('/api/files/restore', { id: e.id }); say(`Restored “${e.name}” to ~/${r.path}.`); await showTrashInPlace(); }
  catch (x) { say('Restore failed: ' + x.message, true); }
}
async function showTrashInPlace() { const d = await Micron.api('/api/files/trash'); entries = d.items; sel = Math.min(sel, entries.length - 1); render(); if (sel >= 0) select(sel); }
async function newFolder() {
  if (view !== 'folder') return;
  let name = 'New folder', n = 1;
  while (entries.some((e) => e.name === name)) name = `New folder (${++n})`;
  try { const r = await Micron.api('/api/files/mkdir', { parent: cur, name }); await load(cur, { push: false, keepSel: r.path.split('/').pop() }); startRename(); }
  catch (x) { say('Could not create the folder: ' + x.message, true); }
}

$('#back').onclick = () => { if (!hist.length) return; const p = hist.pop(); fut.push(view === 'trash' ? cur : cur); load(p, { push: false }); };
$('#fwd').onclick = () => { if (!fut.length) return; const p = fut.pop(); hist.push(cur); load(p, { push: false }); };
$('#up').onclick = () => { if (cur) load(cur.split('/').slice(0, -1).join('/')); };
$('#newfolder').onclick = newFolder; $('#rename').onclick = startRename;
$('#copy').onclick = () => setClip('copy'); $('#cut').onclick = () => setClip('cut');
$('#paste').onclick = paste; $('#trash').onclick = toTrash; $('#restore').onclick = restore;

document.addEventListener('keydown', (e) => {
  if (e.target.tagName === 'INPUT') return;
  const ctrl = e.ctrlKey || e.metaKey, k = e.key;
  if (k === 'ArrowDown') { e.preventDefault(); select(Math.min(entries.length - 1, sel + 1)); }
  else if (k === 'ArrowUp') { e.preventDefault(); select(Math.max(0, sel - 1)); }
  else if (k === 'Home' && !ctrl) { e.preventDefault(); select(0); }
  else if (k === 'End' && !ctrl) { e.preventDefault(); select(entries.length - 1); }
  else if (k === 'Enter') { e.preventDefault(); view === 'trash' ? restore() : openEntry(sel); }
  else if (k === 'Backspace') { e.preventDefault(); if (view === 'trash') $('#back').click(); else $('#up').click(); }
  else if (view !== 'folder') return;
  else if (k === 'F2') { e.preventDefault(); startRename(); }
  else if (k === 'Delete') { e.preventDefault(); toTrash(); }
  else if (ctrl && !e.shiftKey && (k === 'c' || k === 'C')) { e.preventDefault(); setClip('copy'); }
  else if (ctrl && (k === 'x' || k === 'X')) { e.preventDefault(); setClip('cut'); }
  else if (ctrl && (k === 'v' || k === 'V')) { e.preventDefault(); paste(); }
  else if (ctrl && e.shiftKey && (k === 'n' || k === 'N')) { e.preventDefault(); newFolder(); }
});
document.addEventListener('micron:navigate', (e) => { if (typeof e.detail.path === 'string') load(e.detail.path); });
// take keyboard focus only if this window already has it (never steal it from a dialog)
load(Micron.params.path || '', { push: false }).then(() => { const r = document.querySelector('.row.sel'); if (r && document.hasFocus()) r.focus(); });
addEventListener('focus', () => { const a = document.activeElement; if (!a || a === document.body) { const r = document.querySelector('.row.sel'); if (r) r.focus(); } });
