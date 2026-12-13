// First boot: create the password. Nothing else on this computer opens
// until this is done (the server refuses every other request).
const $ = (id) => document.getElementById(id);
const p1 = $('p1'), p2 = $('p2'), go = $('go'), err = $('e');

function update() {
  const a = p1.value, b = p2.value;
  const longEnough = a.length >= 8;
  $('h1').textContent = longEnough ? 'Good.' : (a ? `${8 - a.length} more character${8 - a.length === 1 ? '' : 's'} needed.` : 'At least 8 characters. A short sentence is easy to remember.');
  $('h1').className = 'hint' + (longEnough ? ' ok' : '');
  const match = b.length > 0 && a === b;
  $('h2').textContent = b ? (match ? 'They match.' : "They don't match yet.") : '';
  $('h2').className = 'hint' + (match ? ' ok' : '');
  go.disabled = !(longEnough && match && a.length <= 1024);
  err.textContent = '';
}
p1.addEventListener('input', update);
p2.addEventListener('input', update);

$('f').addEventListener('submit', async (e) => {
  e.preventDefault();
  if (go.disabled) return;
  go.disabled = true; go.textContent = 'Setting up…';
  try {
    const r = await fetch('/api/setup', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password: p1.value, confirm: p2.value, auto_lock_minutes: +$('al').value }),
    });
    const d = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(d.error || ('setup failed (' + r.status + ')'));
    p1.value = p2.value = '';
    location.replace('/');
  } catch (ex) {
    err.textContent = ex.message;
    go.textContent = 'Start Micron OS'; update();
  }
});
