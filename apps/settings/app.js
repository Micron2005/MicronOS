'use strict';
const SECTIONS = [['appearance', 'Appearance'], ['taskbar', 'Taskbar'], ['apps', 'Apps'],
                  ['security', 'Lock & security'], ['adblock', 'Ad blocker'], ['wifi', 'Wi-Fi'], ['bluetooth', 'Bluetooth'],
                  ['sound', 'Sound'], ['display', 'Display'], ['power', 'Battery & power'], ['about', 'About']];
const main = document.getElementById('main');
let S = null, cur = Micron.params.section || 'appearance';
function h(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'text') e.textContent = v; else if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v); else if (v !== false && v != null) e.setAttribute(k, v);
  }
  for (const k of kids) if (k) e.append(k);
  return e;
}
function card(title, text, ...kids) { return h('section', { class: 'card' }, h('h2', { text: title }), text ? h('p', { text }) : null, ...kids); }
async function change(patch, note) {
  try { S = await Micron.api('/api/settings', patch); Micron.settingsChanged(S); render(); flash(note); }
  catch (e) { Micron.toast('Setting not changed: ' + e.message, 'error'); }
}
function flash(note) { const t = h('span', { class: 'saved', role: 'status', text: '✓ Saved' + (note ? ' — ' + note : '') }); main.querySelector('h1').append(t); setTimeout(() => t.remove(), 2500); }
function choice(key, options, label) {
  const g = h('div', { class: 'opts', role: 'radiogroup', 'aria-label': label });
  for (const [val, text, swatch] of options) {
    const b = h('button', { class: 'opt', role: 'radio', 'aria-checked': String(S[key] === val), onclick: () => change({ [key]: val }) });
    if (swatch) b.append(h('span', { class: 'sw', style: 'background:' + swatch, 'aria-hidden': 'true' }));
    b.append(document.createTextNode(text)); g.append(b);
  }
  g.addEventListener('keydown', (e) => {
    const bs = [...g.children], i = bs.indexOf(document.activeElement);
    if (e.key === 'ArrowRight' || e.key === 'ArrowDown') { e.preventDefault(); bs[(i + 1) % bs.length].focus(); }
    if (e.key === 'ArrowLeft' || e.key === 'ArrowUp') { e.preventDefault(); bs[(i - 1 + bs.length) % bs.length].focus(); }
  });
  return g;
}
function check(key, text) {
  const c = h('input', { type: 'checkbox', onchange: (e) => change({ [key]: e.target.checked }) }); c.checked = !!S[key];
  return h('label', { class: 'check' }, c, document.createTextNode(text));
}

const VIEWS = {
  appearance() {
    const acc = Micron.accents[S.theme] || Micron.accents.graphite;
    return [
      card('Theme', 'Graphite is the default. Paper is a light theme for bright rooms.',
        choice('theme', [['graphite', 'Graphite (dark)'], ['paper', 'Paper (light)']], 'Theme')),
      card('Accent', 'Used sparingly: the active window, focus rings, and running apps.',
        choice('accent', [['brass', 'Brass', acc.brass], ['steel', 'Steel', acc.steel], ['copper', 'Copper', acc.copper], ['sage', 'Sage', acc.sage]], 'Accent colour')),
      card('Text size', 'Scales text across the desktop and every app.',
        choice('text_size', [[90, '90%'], [100, '100%'], [110, '110%'], [125, '125%']], 'Text size')),
      card('Motion and clock', null, check('reduce_motion', 'Reduce motion (no window animations)'), check('clock_24h', 'Use a 24-hour clock')),
      wallpaperCard(),
    ];
  },
  taskbar() {
    const box = card('Pinned apps', 'Pinned apps stay on the taskbar even when they are closed. You can also pin from the Micron menu (☆) or by right-clicking a taskbar button.');
    const list = h('div');
    Micron.api('/api/apps').then((d) => {
      for (const a of d.apps.sort((x, y) => x.name.localeCompare(y.name))) {
        const on = S.pinned.includes(a.id);
        const c = h('input', { type: 'checkbox', 'aria-label': 'Pin ' + a.name, onchange: (e) => change({ pinned: e.target.checked ? S.pinned.concat(a.id) : S.pinned.filter((x) => x !== a.id) }) });
        c.checked = on;
        list.append(h('label', { class: 'line check' }, c, h('span', { class: 'grow', text: a.name })));
      }
    });
    box.append(list); return [box];
  },
  apps() {
    const inst = card('Installed apps', 'Files and Settings are part of Micron OS. Everything else came preinstalled and can be uninstalled; an uninstalled app is kept aside so you can put it back.');
    const gone = card('Uninstalled apps', null);
    Micron.api('/api/apps').then((d) => {
      for (const a of d.apps.sort((x, y) => x.name.localeCompare(y.name))) {
        const ico = h('span', { class: 'ico', 'aria-hidden': 'true' }); if (a.icon_url) ico.style.setProperty('--icon', `url("${a.icon_url}")`);
        const right = a.system ? h('span', { class: 'faint', text: 'Part of Micron OS' })
          : h('button', { class: 'btn danger', text: 'Uninstall', onclick: () => uninstall(a) });
        const sub = a.kind === 'native' ? (a.available ? 'Native Linux app' : 'Native Linux app — ' + a.unavailable_reason) : (a.description || '');
        inst.append(h('div', { class: 'line' }, ico, h('div', { class: 'grow' }, h('div', { text: a.name }), h('div', { class: 'faint', style: 'font-size:.76rem', text: sub })), right));
      }
      if (!d.uninstalled.length) gone.append(h('p', { text: 'None. Apps you uninstall appear here.' }));
      for (const a of d.uninstalled) gone.append(h('div', { class: 'line' }, h('span', { class: 'grow', text: a.name }),
        h('button', { class: 'btn', text: 'Reinstall', onclick: () => reinstall(a) })));
    }).catch((e) => inst.append(h('p', { text: 'Could not list apps: ' + e.message })));
    return [inst, gone];
  },
  security() {
    const MARK = { ok: '✓', warn: '!', na: '–' };
    const rep = card('Security check', 'What protects this computer right now, read from the system each time you open this page.');
    const list = h('div', { class: 'report', role: 'list' }); rep.append(list);
    const ev = card('Recent security events', 'Unlocks, wrong passwords, lock changes and refused connections. Kept on this computer only.');
    const evl = h('div', { class: 'events' }); ev.append(evl);
    Micron.api('/api/security').then((d) => {
      for (const it of d.report) {
        list.append(h('div', { class: 'rep ' + it.status, role: 'listitem' },
          h('span', { class: 'mark', 'aria-label': { ok: 'OK', warn: 'Needs attention', na: 'Not checked here' }[it.status], text: MARK[it.status] }),
          h('div', { class: 'grow' }, h('strong', { text: it.label }), h('span', { class: 'd', text: ' ' + it.detail }),
            it.fix ? h('div', { class: 'fix mono', text: it.fix }) : null)));
      }
      if (!d.events.length) evl.append(h('p', { text: 'Nothing yet.' }));
      for (const e of d.events.slice(0, 15)) evl.append(h('div', { class: 'line' }, h('span', { class: 'mono t', text: e.t }),
        h('span', { class: 'grow', text: e.kind.replace(/-/g, ' ') + (e.detail ? ' — ' + e.detail : '') + (e.origin ? ' (' + e.origin + ')' : '') })));
    }).catch((e) => list.append(h('div', { class: 'note warn', text: 'Could not read the security state: ' + e.message })));

    const box = card('Lock password', 'Asked for before the desktop opens and whenever it locks. Checked by the server and stored only as a salted hash; wrong guesses make it wait longer each time. Changing it needs the current password.');
    const state = h('p', { text: 'Checking…' });
    const inp = (ph, ac) => h('input', { class: 'input', type: 'password', autocomplete: ac, placeholder: ph, 'aria-label': ph });
    const curp = inp('Current password', 'current-password'), pw = inp('New password (8+ characters)', 'new-password'), pw2 = inp('Type the new password again', 'new-password');
    const setb = h('button', { class: 'btn primary', text: 'Set lock' }), rem = h('button', { class: 'btn danger', text: 'Remove lock', hidden: true });
    curp.hidden = true;
    box.append(state, h('div', { class: 'opts' }, curp, pw, pw2, setb, rem));
    const auto = card('Auto-lock', 'Locks the desktop after this long without a key press or mouse movement. Your windows stay open behind the lock.');
    auto.append(choice('auto_lock_minutes', [[1, '1 min'], [5, '5 min'], [10, '10 min'], [15, '15 min'], [30, '30 min'], [60, '1 hour'], [0, 'Never']], 'Auto-lock after'));
    fetch('/api/session').then((r) => r.json()).then((d) => {
      state.textContent = d.locked ? 'The lock is on.' : 'No lock is set — anyone at this screen can use the desktop.';
      rem.hidden = curp.hidden = !d.locked; if (d.required) rem.hidden = true;
      if (d.required && d.locked) state.textContent = 'The lock is on. Micron OS always keeps a password on this computer; you can change it here.';
      setb.textContent = d.locked ? 'Change password' : 'Set lock';
      if (!d.locked) auto.append(h('div', { class: 'note', text: 'Auto-lock starts working once a lock password is set.' }));
    });
    setb.onclick = async () => {
      if (pw.value.length < 8) { Micron.toast('Use at least 8 characters.', 'error'); return; }
      if (pw.value !== pw2.value) { Micron.toast('The two new passwords do not match.', 'error'); return; }
      try { await Micron.api('/api/setlock', { password: pw.value, current: curp.value }); Micron.toast('Lock set. Every other session was signed out.'); Micron.lockChanged(); render(); }
      catch (e) { Micron.toast('Lock not changed: ' + e.message, 'error'); }
    };
    rem.onclick = async () => {
      if (!curp.value) { Micron.toast('Type the current password first.', 'error'); curp.focus(); return; }
      if (!confirm('Remove the lock? Anyone at this screen will be able to use the desktop.')) return;
      try { await Micron.api('/api/setlock', { password: '', current: curp.value }); Micron.toast('Lock removed.'); Micron.lockChanged(); render(); }
      catch (e) { Micron.toast('Lock not removed: ' + e.message, 'error'); }
    };
    return [rep, box, auto, ev];
  },
  adblock() {
    const box = card('Ad and tracker blocker', 'Free and built in. It blocks known ad, tracker and malware domains for every app on this computer, not just one browser, using a public list (StevenBlack/hosts) that updates weekly. Google Chrome also gets uBlock Origin Lite for in-page clean-up. No account, no subscription.');
    const body = h('div'); box.append(body);
    const allow = card('Allowed sites', 'If a site you trust breaks, add it here (one per line, like example.com). Its subdomains are allowed too.');
    async function show(waitFor) {
      let d;
      try { d = await Micron.api('/api/adblock'); } catch (e) { body.replaceChildren(h('div', { class: 'note warn', text: e.message })); return; }
      if (!d.available) { body.replaceChildren(h('div', { class: 'note warn', text: d.reason })); allow.hidden = true; return; }
      const sw = h('input', { type: 'checkbox', 'aria-label': 'Block ads and trackers' }); sw.checked = d.enabled;
      body.replaceChildren(h('label', { class: 'check' }, sw, document.createTextNode('Block ads and trackers')),
        h('p', { class: 'mono', text: d.enabled ? `${d.domains.toLocaleString()} domains blocked · list updated ${d.updated || 'unknown'}` : 'Off — nothing is blocked.' }));
      sw.onchange = () => request({ enabled: sw.checked }, sw.checked);
      const ta = h('textarea', { class: 'input mono', rows: 5, 'aria-label': 'Allowed sites', spellcheck: 'false' }); ta.value = d.allow.join('\n');
      const save = h('button', { class: 'btn', text: 'Save allowed sites', onclick: () => request({ allow: ta.value.split(/\s+/).filter(Boolean) }, d.enabled) });
      allow.replaceChildren(allow.firstChild, allow.children[1], ta, h('div', { class: 'opts' }, save)); allow.hidden = false;
      if (waitFor !== undefined) body.append(h('p', { class: 'note', text: 'Applying…' }));
    }
    // The change is made by a system service, not by this page. Only report
    // success once /etc/hosts actually says so.
    async function request(patch, want) {
      try { await Micron.api('/api/adblock', patch); } catch (e) { Micron.toast('Not changed: ' + e.message, 'error'); return; }
      await show(want);
      for (let i = 0; i < 40; i++) {
        await new Promise((r) => setTimeout(r, 1500));
        const d = await Micron.api('/api/adblock').catch(() => null);
        if (d && d.enabled === want && (patch.allow === undefined || i > 1)) { await show(); Micron.toast(want ? `Blocking ${d.domains.toLocaleString()} ad and tracker domains.` : 'Ad blocker off.'); return; }
      }
      await show(); Micron.toast('The system has not applied it yet. Check journalctl -u micronos-adblock-apply.', 'error');
    }
    show();
    return [box, allow];
  },
  sound() {
    const box = card('Volume', null);
    Micron.api('/api/system').then((d) => {
      const s = d.sound;
      if (!s.available) { box.append(h('div', { class: 'note warn', text: s.reason })); return; }
      const out = h('span', { class: 'mono', text: s.volume + '%' });
      const r = h('input', { type: 'range', min: 0, max: 100, step: 1, value: s.volume, 'aria-label': 'Volume' });
      r.oninput = () => { out.textContent = r.value + '%'; };
      r.onchange = async () => { try { const n = await Micron.api('/api/system/volume', { volume: +r.value }); r.value = n.volume; out.textContent = n.volume + '%' + (n.muted ? ' (muted)' : ''); } catch (e) { Micron.toast('Volume not changed: ' + e.message, 'error'); } };
      const mute = h('button', { class: 'btn', text: s.muted ? 'Unmute' : 'Mute' });
      mute.onclick = async () => { try { const n = await Micron.api('/api/system/mute', {}); mute.textContent = n.muted ? 'Unmute' : 'Mute'; out.textContent = n.volume + '%' + (n.muted ? ' (muted)' : ''); } catch (e) { Micron.toast('Mute not changed: ' + e.message, 'error'); } };
      if (s.muted) out.textContent += ' (muted)';
      box.append(h('p', { text: `Read from the system (${s.backend}). The value shown is what the system reports after each change. The volume keys on your keyboard work too.` }), h('div', { class: 'opts' }, r, out, mute));
    });
    return [box];
  },
  display() {
    const box = card('Brightness', null);
    Micron.api('/api/hardware').then((d) => {
      const b = d.brightness;
      if (!b.available) { box.append(h('div', { class: 'note', text: b.reason })); return; }
      const out = h('span', { class: 'mono', text: b.percent + '%' });
      const r = h('input', { type: 'range', min: 5, max: 100, step: 1, value: b.percent, 'aria-label': 'Brightness' });
      let busy = false, again = false;
      const send = async () => {
        if (busy) { again = true; return; } busy = true;
        try { const n = await Micron.api('/api/system/brightness', { percent: +r.value }); out.textContent = n.percent + '%'; }
        catch (e) { Micron.toast('Brightness not changed: ' + e.message, 'error'); }
        busy = false; if (again) { again = false; send(); }
      };
      r.oninput = () => { out.textContent = r.value + '%'; send(); };
      box.append(h('p', { text: 'The screen never goes fully dark (5% is the lowest). The brightness keys on your keyboard work too.' }), h('div', { class: 'opts' }, r, out));
      if (!b.writable) box.append(h('div', { class: 'note warn', text: 'Micron OS can read the brightness here but is not allowed to change it.' }));
    }).catch((e) => box.append(h('div', { class: 'note warn', text: 'Could not read the screen: ' + e.message })));
    return [box, card('Resolution', 'Micron OS uses your screen’s own best resolution. Text size (Appearance) scales the desktop itself.')];
  },
  wifi() {
    const box = card('Wi-Fi', null), list = h('div'), top = h('div', { class: 'opts' });
    box.append(top, list);
    const status = h('p', { text: 'Checking…' });
    async function load(rescan) {
      list.replaceChildren(h('p', { text: rescan ? 'Looking for networks…' : 'Loading…' }));
      let d;
      try { d = await Micron.api('/api/wifi/networks' + (rescan ? '' : '?rescan=0')); }
      catch (e) { list.replaceChildren(h('div', { class: 'note warn', text: 'The network service did not answer: ' + e.message })); return; }
      top.replaceChildren(); list.replaceChildren();
      if (!d.available) { list.append(h('div', { class: 'note', text: d.reason })); return; }
      const tog = h('button', { class: 'btn', text: d.enabled ? 'Turn Wi-Fi off' : 'Turn Wi-Fi on' });
      tog.onclick = async () => { try { await Micron.api('/api/wifi/power', { on: !d.enabled }); load(true); } catch (e) { Micron.toast('Wi-Fi not changed: ' + e.message, 'error'); } };
      const scan = h('button', { class: 'btn', text: 'Look again', disabled: !d.enabled, onclick: () => load(true) });
      status.textContent = !d.enabled ? 'Wi-Fi is off.' : d.connected ? 'Connected to ' + d.network + '.' : 'Not connected.';
      top.append(status, tog, scan);
      if (!d.enabled) return;
      if (!d.networks.length) { list.append(h('p', { text: 'No networks found nearby.' })); return; }
      for (const n of d.networks) list.append(netRow(n, load));
    }
    load(true);
    return [box, card('Your privacy', 'Micron OS only connects to networks you choose. Saved Wi-Fi passwords are kept by the system on this computer and are never shown again.')];
  },
  bluetooth() {
    const box = card('Bluetooth', null), list = h('div'), top = h('div', { class: 'opts' });
    box.append(top, list);
    async function load(scan) {
      list.replaceChildren(h('p', { text: scan ? 'Looking for devices (about 8 seconds)…' : 'Loading…' }));
      let d;
      try { d = await Micron.api('/api/bluetooth/devices' + (scan ? '?scan=1' : '')); }
      catch (e) { list.replaceChildren(h('div', { class: 'note warn', text: 'The Bluetooth service did not answer: ' + e.message })); return; }
      top.replaceChildren(); list.replaceChildren();
      if (!d.available) { list.append(h('div', { class: 'note', text: d.reason })); return; }
      const tog = h('button', { class: 'btn', text: d.powered ? 'Turn Bluetooth off' : 'Turn Bluetooth on' });
      tog.onclick = async () => { try { await Micron.api('/api/bluetooth/power', { on: !d.powered }); load(false); } catch (e) { Micron.toast('Bluetooth not changed: ' + e.message, 'error'); } };
      const find = h('button', { class: 'btn', text: 'Find devices', disabled: !d.powered, onclick: () => load(true) });
      top.append(h('p', { text: d.powered ? 'Bluetooth is on.' : 'Bluetooth is off.' }), tog, find);
      if (!d.powered) return;
      if (!d.devices.length) { list.append(h('p', { text: 'No devices yet. Put your headphones, mouse or keyboard in pairing mode, then choose Find devices.' })); return; }
      for (const dev of d.devices) {
        const act = (a, label, cls) => h('button', { class: 'btn' + (cls ? ' ' + cls : ''), text: label, onclick: async (e) => {
          e.target.disabled = true;
          try { await Micron.api('/api/bluetooth/action', { action: a, address: dev.address }); load(false); }
          catch (ex) { Micron.toast(ex.message, 'error'); e.target.disabled = false; } } });
        const btns = dev.connected ? [act('disconnect', 'Disconnect')] : dev.paired ? [act('connect', 'Connect')] : [act('pair', 'Pair')];
        if (dev.paired) btns.push(act('forget', 'Forget', 'danger'));
        list.append(h('div', { class: 'line' }, h('span', { class: 'grow', text: dev.name + (dev.connected ? ' — connected' : dev.paired ? ' — paired' : '') }), ...btns));
      }
    }
    load(false);
    return [box];
  },
  power() {
    const box = card('Battery', null);
    Micron.api('/api/hardware').then((d) => {
      const b = d.battery;
      if (!b.available) { box.append(h('p', { text: b.reason })); return; }
      const kv = h('div', { class: 'kv' });
      for (const [k, v] of [['Charge', b.percent + '%'], ['Status', b.status], ['Plugged in', b.plugged ? 'Yes' : 'No']]) kv.append(h('span', { text: k }), h('span', { text: v }));
      box.append(kv);
    }).catch((e) => box.append(h('div', { class: 'note warn', text: 'Could not read the battery: ' + e.message })));
    return [box, card('Power button and lid', 'Pressing the power button shuts down cleanly. On a laptop, closing the lid puts it to sleep.')];
  },
  about() {
    const box = card('This machine', null), kv = h('div', { class: 'kv' }); box.append(kv);
    Micron.api('/api/system').then((d) => {
      const rows = [['Operating system', 'Micron OS'], ['Running as', d.mode === 'preview' ? 'Browser preview (sandboxed)' : d.mode === 'linux' ? 'Linux session' : d.host_platform],
        ['Host platform', d.host_platform], ['Machine name', d.hostname], ['Assistant', d.assistant ? 'Installed (opt-in)' : 'None installed'],
        ['Uptime', d.uptime_s != null ? Math.round(d.uptime_s / 3600) + ' h' : 'Linux session only'], ['Power controls', d.power.available ? 'Available' : d.power.reason]];
      for (const [k, v] of rows) kv.append(h('span', { text: k }), h('span', { text: v }));
    });
    return [box, card('Display', 'Resolution and scaling are set by the Linux session; Micron OS does not change them yet. Text size (Appearance) scales the desktop itself.')];
  },
};
function netRow(n, reload) {
  const bars = n.signal >= 70 ? '▂▄▆█' : n.signal >= 45 ? '▂▄▆' : n.signal >= 20 ? '▂▄' : '▂';
  const wrap = h('div'), row = h('div', { class: 'line' });
  wrap.append(row);
  const label = h('span', { class: 'grow', text: n.ssid + (n.active ? ' — connected' : n.known ? ' — saved' : '') });
  const btns = [];
  const call = async (path, body, okMsg) => {
    try { await Micron.api(path, body); if (okMsg) Micron.toast(okMsg); reload(false); }
    catch (e) { Micron.toast(e.message, 'error'); reload(false); }
  };
  if (n.active) btns.push(h('button', { class: 'btn', text: 'Disconnect', onclick: () => call('/api/wifi/disconnect', {}) }));
  else if (n.known || !n.secure) btns.push(h('button', { class: 'btn', text: 'Connect', onclick: (e) => { e.target.disabled = true; e.target.textContent = 'Connecting…'; call('/api/wifi/connect', { ssid: n.ssid }, 'Connected to ' + n.ssid); } }));
  else btns.push(h('button', { class: 'btn', text: 'Connect…', onclick: () => {
    if (wrap.querySelector('input')) { wrap.querySelector('input').focus(); return; }
    const pw = h('input', { class: 'input', type: 'password', autocomplete: 'off', placeholder: 'Wi-Fi password', 'aria-label': 'Password for ' + n.ssid });
    const go = h('button', { class: 'btn primary', text: 'Join' });
    const join = () => { if (pw.value.length < 8) { Micron.toast('Wi-Fi passwords are at least 8 characters.', 'error'); return; } go.disabled = true; go.textContent = 'Connecting…'; const v = pw.value; pw.value = ''; call('/api/wifi/connect', { ssid: n.ssid, password: v }, 'Connected to ' + n.ssid); };
    go.onclick = join; pw.onkeydown = (e) => { if (e.key === 'Enter') join(); };
    wrap.append(h('div', { class: 'opts', style: 'margin:.2rem 0 .7rem 2.6rem' }, pw, go)); pw.focus();
  } }));
  if (n.known) btns.push(h('button', { class: 'btn danger', text: 'Forget', onclick: () => { if (confirm('Forget ' + n.ssid + '? You’ll need its password to join again.')) call('/api/wifi/forget', { ssid: n.ssid }); } }));
  row.append(h('span', { class: 'mono', 'aria-label': 'signal ' + n.signal + '%', text: bars }), h('span', { text: n.secure ? '🔒' : '', style: 'width:1.2em;text-align:center', 'aria-label': n.secure ? 'secured' : 'open network' }), label, ...btns);
  return wrap;
}
function wallpaperCard() {
  const file = h('input', { type: 'file', accept: 'image/*', hidden: true });
  const choose = h('button', { class: 'btn', text: 'Choose picture…', onclick: () => file.click() });
  const clear = h('button', { class: 'btn', text: 'Use plain graphite', onclick: async () => {
    try { await Micron.api('/api/wallpaper/clear', {}); Micron.settingsChanged(S); flash(); } catch (e) { Micron.toast(e.message, 'error'); } } });
  file.onchange = async () => {
    const f = file.files[0]; if (!f) return;
    const r = await fetch('/api/wallpaper', { method: 'POST', headers: { 'Content-Type': f.type }, body: f });
    if (r.ok) { Micron.settingsChanged(S); flash(); } else { const d = await r.json().catch(() => ({})); Micron.toast('Wallpaper not set: ' + (d.error || r.status), 'error'); }
  };
  return card('Wallpaper', 'A picture behind the desktop, stored on this machine.', h('div', { class: 'opts' }, choose, clear, file));
}
async function uninstall(a) {
  const rm = a.native && a.native.remove_hint;
  const msg = a.kind === 'native'
    ? `Remove ${a.name} from Micron OS menus and the taskbar?\n\nThis only hides its launcher — Reinstall brings it back. The program itself stays installed on Linux` + (rm ? `; to remove it completely, run:\n  ${rm}` : '.')
    : `Uninstall ${a.name}? It is moved aside, not deleted — Reinstall brings it back.`;
  if (!confirm(msg)) return;
  try { await Micron.api('/api/apps/uninstall', { id: a.id }); S = await Micron.api('/api/settings'); Micron.appsChanged(); Micron.toast(`${a.name} uninstalled.`); render(); }
  catch (e) { Micron.toast('Not uninstalled: ' + e.message, 'error'); }
}
async function reinstall(a) {
  try { await Micron.api('/api/apps/restore', { id: a.id }); Micron.appsChanged(); Micron.toast(`${a.name} reinstalled.`); render(); }
  catch (e) { Micron.toast('Not reinstalled: ' + e.message, 'error'); }
}
function render() {
  const nav = document.getElementById('nav'); nav.replaceChildren();
  for (const [id, label] of SECTIONS) nav.append(h('button', { text: label, 'aria-current': id === cur ? 'page' : false, onclick: () => { cur = id; render(); main.focus(); } }));
  main.replaceChildren(h('h1', { text: SECTIONS.find((s) => s[0] === cur)[1] }), ...VIEWS[cur]());
  Micron.setTitle(SECTIONS.find((s) => s[0] === cur)[1] + ' — Settings'); Micron.setState({ section: cur });
}
document.addEventListener('micron:navigate', (e) => { if (VIEWS[e.detail.section]) { cur = e.detail.section; render(); } });
if (!VIEWS[cur]) cur = 'appearance';
Micron.api('/api/settings').then((s) => { S = s; render(); });
