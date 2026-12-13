'use strict';
// A small arithmetic parser: no eval, no Function() (the OS forbids both).
function calc(src) {
  const t = src.match(/\d+(?:\.\d+)?|\.\d+|[-+*/()%]/g) || [];
  if (t.join('') !== src.replace(/\s+/g, '')) throw new Error('bad input');
  let i = 0;
  const peek = () => t[i], take = () => t[i++];
  function prim() {
    const k = take();
    if (k === '-') return -prim();
    if (k === '+') return prim();
    if (k === '(') { const v = expr(); if (take() !== ')') throw new Error('paren'); return post(v); }
    if (k !== undefined && /^[\d.]/.test(k)) return post(parseFloat(k));
    throw new Error('syntax');
  }
  function post(v) { while (peek() === '%') { take(); v /= 100; } return v; }
  function term() { let v = prim(); while (peek() === '*' || peek() === '/') { const o = take(), r = prim(); v = o === '*' ? v * r : v / r; } return v; }
  function expr() { let v = term(); while (peek() === '+' || peek() === '-') { const o = take(), r = term(); v = o === '+' ? v + r : v - r; } return v; }
  const v = expr();
  if (i !== t.length || !isFinite(v)) throw new Error('syntax');
  return Math.round(v * 1e10) / 1e10;
}
const keys = [['AC', 'fn'], ['(', 'fn'], [')', 'fn'], ['÷', 'op'], ['7'], ['8'], ['9'], ['×', 'op'],
  ['4'], ['5'], ['6'], ['−', 'op'], ['1'], ['2'], ['3'], ['+', 'op'], ['0'], ['.'], ['⌫', 'fn'], ['=', 'eq']];
const MAP = { '÷': '/', '×': '*', '−': '-' };
let expr = '', out = '0';
function render() { document.getElementById('expr').textContent = expr; document.getElementById('out').textContent = out; }
function press(k) {
  if (k === 'AC') { expr = ''; out = '0'; }
  else if (k === '⌫') { expr = expr.slice(0, -1); out = expr || '0'; }
  else if (k === '=') { try { out = String(calc(expr)); expr = out; } catch (e) { out = 'Error'; expr = ''; } }
  else { expr += MAP[k] || k; out = expr; }
  render();
}
const pad = document.getElementById('pad');
for (const [k, cls] of keys) { const b = document.createElement('button'); b.textContent = k; if (cls) b.className = cls; b.onclick = () => press(k); pad.append(b); }
addEventListener('keydown', (e) => {
  if (e.ctrlKey || e.altKey || e.metaKey) return;
  if (/^[0-9.+()%]$/.test(e.key)) press(e.key);
  else if (e.key === '*') press('×'); else if (e.key === '/') { e.preventDefault(); press('÷'); } else if (e.key === '-') press('−');
  else if (e.key === 'Enter' || e.key === '=') { e.preventDefault(); press('='); }
  else if (e.key === 'Backspace') press('⌫'); else if (e.key === 'Escape') press('AC');
});
render();
