# Micron OS

A calm, dark desktop for Linux: one Micron menu, a taskbar, windows you can
snap side by side, and real apps for your files. It ships with **no AI**:
no assistant, no model download, no account or API key on first boot. An
assistant such as Alfred is a separate program you can opt in to later
(docs/ASSISTANT.md).

## Try it in a browser preview (any OS with Python 3.10+)

The preview runs on this computer only (127.0.0.1) and works in a
throwaway folder of sample files, `.preview/home`. It never touches your
real files.

    python tools/preview.py start      # starts it and opens your browser
    python tools/preview.py status     # is it running, and where
    python tools/preview.py stop       # stops it
    python tools/preview.py reset      # stops it and deletes the sample folder

`start --port 8711` picks another port; `start --no-open` skips opening
the browser. The log is `.preview/server.log`.

In the preview, power, sound, Google Chrome, Terminal and "open with the
system app" are switched off and say so. They need the Linux session.

### Things to try

- **Alt+M** opens the Micron menu. Type to search, then Enter to open.
- Open **Files**. Copy (Ctrl+C), paste (Ctrl+V), rename (F2), or
  Move to Trash (Delete). Trash has Restore; there is no permanent delete.
- Double-click a text file to open it in **Text Editor**, which saves with
  Ctrl+S.
- Drag a window's title bar to the left or right edge to snap it, or to the
  top to maximize it. Double-click a title bar to maximize or restore.
- **Alt+`** cycles through windows (add Shift to go backwards). On a
  focused title bar: ← / → snap, ↑ maximizes, ↓ restores, then minimizes,
  and Enter goes into the window.
- Taskbar: a click opens an app, brings back a minimized one, or
  minimizes the active one. Right-click (or Shift+F10) gives Pin, Unpin
  and Close.
- **Settings** has theme, accent, text size, motion, clock, taskbar pins,
  uninstalling and reinstalling apps, and a lock password. Changes are
  saved on the server, so they survive a restart.
- **Projects** (in the Micron menu) saves the open windows and their
  folder, then reopens them later. Anything it can't bring back is listed
  by name with the reason.

## On Linux

    ./deploy/install-micronos.sh core      # the shell server at boot (127.0.0.1 only)
    ./deploy/install-micronos.sh chrome    # Google Chrome, removable
    ./deploy/install-micronos.sh adblock   # free ad and tracker blocker for every app
    ./deploy/install-micronos.sh session   # boot straight into Micron OS (cage)
    ./deploy/install-micronos.sh harden    # firewall + automatic security updates

These roles have **not been tested** in this pass. The `chrome` role is
new. Read `deploy/install-micronos.sh` before running it.

Apps marked ↗ (Google Chrome, Terminal) are native Linux programs. They
open in their own windows, not inside the shell. Uninstalling one in
Settings only hides its launcher; the program stays installed until you
remove it with apt.

## Security model (summary)

- Only this computer can reach the desktop (127.0.0.1). On Linux, only
  your own account can, too.
- Websites can't drive it: cross-site requests and DNS-rebinding tricks
  get 403.
- Injected code can't run. The strict CSP allows only Micron OS's own
  script files, and Trusted Types block the HTML-to-code paths.
- The lock is checked on the server, with slowed guessing and real
  sessions. Locking and auto-lock revoke access; your windows stay open
  behind the lock screen.
- The Linux service is sandboxed: it can never gain privileges, and power
  goes through a narrow polkit rule instead of sudo.
- There's a free, built-in ad and tracker blocker for every app, plus
  uBlock Origin Lite in Chrome (`./deploy/install-micronos.sh adblock`).
- Settings > Lock & security shows a live security check and a log of
  security events.

See SECURITY.md for every layer and the honest list of what is missing.

## Layout

    run_server.py       HTTP server, security checks, routes
    micron_files.py     Files: jailed file operations, Trash
    micron_system.py    settings, app registry, native launch, sound, power, projects
    micron_lock.py      lock password and server-side sessions
    micron_security.py  security log, other-account check, security report
    micron_adblock.py   ad blocker (its privileged half runs as a sandboxed service)
    shell/              the desktop (index.html) and the app kit (micron-app.*)
    apps/<id>/          one folder per app: app.json, index.html, icon.svg
    extras/             the old AI apps, kept aside and not loaded
    tools/preview.py    the browser preview
    deploy/             Linux install roles and the systemd unit

Background: MICRONOS.md (history and direction), OWNERSHIP.md (the road
off the distro), docs/IMAGE.md (building an image).
