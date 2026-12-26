# Micron OS

**A desktop environment and install image built on Ubuntu, where the AI assistant is a replaceable part instead of the foundation.**

![The Micron OS shell](docs/images/shell.jpg)

Micron OS boots a machine into its own shell, with its own windows, apps, settings and lock screen. It works fully without AI. If you want an assistant, you install one that implements a small interface, and the OS hosts it.

## Design ideas

- **The assistant is a plug-in.** The whole contract is one short file, [`assistant_api.py`](assistant_api.py). Only `name` and `chat` are required. My own assistant, [F.L.I.N.T.](https://github.com/Micron2005/Alfred), is a separate project built to it.
- **Apps are folders.** An app is an `app.json` and an `index.html`. Add the folder to install it, or delete the folder to remove it. There is no build step or registry.
- **No server dependencies.** The [server](run_server.py) uses only Python's standard library, so the part everything relies on stays small.
- **Security that's honest about its limits.** The server listens on localhost by default. Passwords are stored as salted PBKDF2 hashes and sessions are signed. [SECURITY.md](SECURITY.md) explains what this does and does not protect against.

## What's included

- **Shell:** draggable windows, a dock, themes, wallpaper, and a login screen
- **Apps:** Files, Editor, Calculator, Browser, Map, Terminal and Claude, plus Mentor and Coach when an assistant is installed
- **Install image:** scripts that turn an Ubuntu ISO into a Micron OS installer, with first-boot setup

## Tech

Python (standard library) · HTML, CSS and JavaScript · Bash · systemd · Ubuntu autoinstall

## Try it

You can run the shell on an existing machine without installing the OS. It needs Python 3.11+.

```bash
git clone https://github.com/Micron2005/MicronOS.git
cd MicronOS
python3 run_server.py --port 8710
```

Then open http://localhost:8710.

To build the installer, see [docs/IMAGE.md](docs/IMAGE.md). **Installing it erases the disk you choose.**

## Status

An early personal project. The shell and apps run today, and the install image is in progress. [OWNERSHIP.md](OWNERSHIP.md) lays out the plan for relying less on Ubuntu over time.

## More

- [MICRONOS.md](MICRONOS.md): design history and decisions
- [docs/ASSISTANT.md](docs/ASSISTANT.md): writing your own assistant
