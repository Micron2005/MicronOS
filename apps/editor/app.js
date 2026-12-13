'use strict';
const path = document.getElementById('path'), ta = document.getElementById('ta'), st = document.getElementById('status');
let saved = '', openPath = '';
function name() { return openPath ? openPath.split('/').pop() : 'Untitled'; }
function mark() {
  const dirty = ta.value !== saved;
  window.micronUnsaved = dirty;          // the shell asks before closing an unsaved window
  document.getElementById('dirty').textContent = dirty ? 'Unsaved changes' : '';
  Micron.setTitle((dirty ? '• ' : '') + name() + ' — Text Editor');
}
async function open_(p) {
  p = (p ?? path.value).trim();
  if (!p) { st.textContent = 'Type a path to open, relative to Home.'; return; }
  try {
    const d = await Micron.api('/api/files/read?path=' + encodeURIComponent(p));
    if (d.binary) { st.textContent = `“${p}” is not a text file.`; return; }
    ta.value = saved = d.text; openPath = path.value = d.path;
    st.textContent = `Opened ~/${d.path}` + (d.truncated ? ' (first 2 MB only — saving would cut the rest, so Save is off)' : '');
    document.getElementById('savebtn').disabled = !!d.truncated;
    Micron.setState({ path: d.path }); mark(); if (document.hasFocus()) ta.focus();
  } catch (e) { st.textContent = e.status === 404 ? `~/${p} does not exist yet. Type, then Save to create it.` : 'Cannot open: ' + e.message; openPath = p; mark(); }
}
async function save_() {
  const p = path.value.trim();
  if (!p) { st.textContent = 'Type a path to save to, e.g. Documents/note.txt'; path.focus(); return; }
  try {
    const d = await Micron.api('/api/files/write', { path: p, text: ta.value });
    saved = ta.value; openPath = d.path; Micron.setState({ path: d.path });
    st.textContent = `Saved ~/${d.path} (${d.bytes} bytes)`; mark();
  } catch (e) { st.textContent = 'Save failed: ' + e.message; }
}
document.getElementById('openbtn').onclick = () => open_();
document.getElementById('savebtn').onclick = save_;
path.addEventListener('keydown', (e) => { if (e.key === 'Enter') open_(); });
ta.addEventListener('input', mark);
ta.addEventListener('keydown', (e) => { if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); document.execCommand('insertText', false, '\t'); } });
addEventListener('keydown', (e) => { if ((e.ctrlKey || e.metaKey) && (e.key === 's' || e.key === 'S')) { e.preventDefault(); save_(); } });
addEventListener('beforeunload', (e) => { if (ta.value !== saved) { e.preventDefault(); e.returnValue = ''; } });
if (Micron.params.path) { path.value = Micron.params.path; open_(Micron.params.path); } else { mark(); if (document.hasFocus()) path.focus(); }
addEventListener('focus', () => { if (document.activeElement === document.body) (openPath ? ta : path).focus(); });
