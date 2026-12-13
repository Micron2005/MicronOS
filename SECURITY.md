# Security posture

Honest version, because a false sense of security is worse than none.
No computer anywhere is unhackable. The aim is a hard target: every layer
below has to be beaten separately, and attempts get logged.

## What is actually achievable

No system is "unhackable" — anyone who claims that is selling something. What
IS achievable: make Micron OS a hard target, so a casual attacker moves on and
a serious one has to work and gets noticed. That is the real goal, and it is
worth doing.

Security here is layers, not a password box:

1. THE DOOR — the Micron OS server binds to 127.0.0.1, so nothing on the
   network can reach it unless you deliberately change --host and open the
   firewall. 127.0.0.1 is shared by every account on the computer, so on
   Linux the server also asks the kernel which account owns each incoming
   connection (/proc/net/tcp) and refuses everyone but the owner. If it
   can't tell, it refuses.

2. NO SIDE DOORS FROM THE BROWSER — any web page you visit runs on this
   machine too. Every request that changes something must come from the
   shell's own origin (Origin / Sec-Fetch-Site), and the Host header must be
   a loopback name (this stops DNS rebinding). Before this check existed, any
   website could write files in your home folder or press the power button.

3. NO INJECTED CODE — the Content-Security-Policy allows only script FILES
   served by Micron OS itself: no inline script, no eval, no scripts from
   other sites, and pages may only talk to their own server. Trusted Types
   switch off the HTML-to-code paths (innerHTML, script.src, javascript:
   links). Tested in the browser: injected HTML, script text, eval, a
   foreign script, a javascript: link and sending data to another site were
   all blocked.

4. THE LOCK — a salted PBKDF2 hash (600,000 rounds), checked on the server.
   Wrong guesses are slowed: after 5, each attempt waits longer, up to 5
   minutes. Sessions live only in the server's memory. Locking revokes the
   session, so a copied cookie stops working. Auto-lock (default 10 minutes)
   is enforced by the server, and the lock screen keeps your windows open
   behind it. Changing or removing the password needs the current one and
   ends every other session.

5. FILES STAY IN THEIR LANE — the file API is jailed to the home folder and
   refuses hidden paths (.ssh, .config, .bashrc, .gnupg, ...), including
   through symlinks. Delete means Trash, with restore. User files are served
   with a sandbox policy, so an HTML or SVG file can't run script as the
   shell.

6. THE SERVICE IS BOXED IN — deploy/micronos.service runs the server with
   NoNewPrivileges (no sudo, no setuid, ever), no capabilities, a read-only
   system (it can write only to the owner's home), and no access to kernel
   settings, modules, logs or the clock. Restart and shut down use a polkit
   rule that allows exactly those two actions for exactly one account. That
   replaces passwordless `sudo systemctl`, which was effectively root.

7. ADS AND TRACKERS BLOCKED — install role `adblock`: a free, public
   blocklist (StevenBlack/hosts) in /etc/hosts covers every app, and Chrome
   gets uBlock Origin Lite. Each name is blocked for IPv4 and IPv6. The
   privileged helper accepts only well-formed
   names and maps them to 0.0.0.0 itself, so a tampered list can't redirect
   a site. It refuses to block update servers, runs sandboxed from a
   root-owned copy, and reads the desktop's on/off request without following
   links, opening FIFOs or accepting hard links or root-owned files.

8. THE OS ITSELF — role `harden`: firewall (deny incoming), automatic
   security updates, and kernel hardening (deploy/sysctl-micronos.conf:
   hidden kernel addresses, root-only BPF and dmesg, ptrace limits, spoofed
   packets dropped). Role `session`: the kiosk browser has no developer
   tools, about:config or add-ons, so nobody can peek behind the lock.

9. NO RESIDENT AI — nothing downloads a model, asks for an API key, or loads
   assistant code unless the owner opts in.

10. YOU CAN SEE IT — Settings > Lock & security shows a live security check
    (firewall, updates, disk encryption, Secure Boot, lock, auto-lock, ad
    blocker, and more) with the fix for anything that needs attention. It
    also has a log of unlocks, wrong passwords, lock changes and refused
    connections.

## Known gaps (honest list)

- Disk encryption and Secure Boot can't be added by a script after
  installation. The security check shows whether they are on. Encryption
  means reinstalling with "Encrypt the disk" chosen. Without it, anyone
  holding the drive can read it. This is the biggest remaining gap for a
  laptop.
- The install role `sudo` (passwordless apt-get and systemctl) is
  effectively passwordless root. It exists only for Alfred's os.apply, warns,
  and asks for YES. Micron OS no longer needs it for anything.
- Styles still allow 'unsafe-inline' (style attributes). Styles can't run
  code, but CSS injection can still leak some page data. Closing this is the
  next CSP step.
- Tested on real Linux (a throwaway Ubuntu 24.04 container, December
  2026): other accounts and root are refused; Files, Trash and lock-file
  permissions work; Terminal really launches as the owner; power, sound and
  a missing Chrome fail honestly. The ad blocker downloads the real list,
  blocks over IPv4 and IPv6 without slowing lookups, turns off cleanly, and
  refuses symlink, hard-link, FIFO and junk requests. systemd accepts every
  unit file, and the polkit rule allows only restart and shut down for the
  owner.
- NOT yet tested on a real installed machine: the sandbox being enforced by
  a running systemd, polkit actually allowing restart and shut down, apps
  launching through `systemd-run --user`, Chrome adding uBlock Origin Lite,
  the kernel settings, the kiosk Firefox policy and the cage session.

- Anyone who can run programs as YOUR account can read ~/.micron and your
  files directly. The lock protects the screen, not the account.

## What a password should and should not do

A login on the SHELL is worth having — it stops someone who walks up to an
unlocked screen from using it as you. Micron OS's lock is:
  - checked on the SERVER, never in browser JavaScript (which anyone bypasses)
  - a salted hash on disk, never the password itself
  - rate-limited: after 5 wrong guesses each attempt waits longer (up to
    5 minutes), and passwords must be at least 8 characters
  - backed by server-side sessions that locking and auto-lock really end
  - understood for what it is: a lock on the front door, not armor. It does
    not encrypt anything and does not stop a determined remote attacker. The
    localhost bind and the OS firewall do that.

## Viruses

On Linux, for a single-user home machine, the honest picture: drive-by
viruses are rare compared to Windows, and the real risks are (a) running
untrusted downloaded scripts as sudo, and (b) an unpatched network service.
Micron OS addresses both — it does not download-and-run anything on its own,
and it keeps the network surface tiny. Antivirus (clamav) is available but is
not the main event; updates and a small attack surface are.

## The rule that outranks all of this

The owner is never locked out of his own house. Every control here fails
OPEN for the owner and CLOSED for everyone else. A security measure that
could permanently lock you out of your own machine is a bug, not a feature.
