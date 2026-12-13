// OPTIONAL assistant integration. Loaded by the shell ONLY when an assistant
// is installed and configured (configs/micron.toml) -- never by default, never
// in the preview. Micron OS itself works without this file. It adds one tray
// button that opens the assistant's own program in a terminal; the old built-in
// Alfred chat console is in git history (shell/index.html at 8d17f25).
(async function () {
  let name = 'Assistant';
  try { const st = await (await fetch('/api/status')).json(); name = st.assistant_name || name; } catch (e) {}
  const b = document.createElement('button');
  b.className = 'btn ghost'; b.textContent = name; b.title = 'Open ' + name + ' (installed separately)';
  b.onclick = async () => {
    const r = await fetch('/api/assistant/open', { method: 'POST' });
    if (!r.ok) { const d = await r.json().catch(() => ({})); alert(d.hint || d.error || 'Could not open ' + name); }
  };
  const tray = document.getElementById('tray');
  if (tray) tray.prepend(b);
})();
