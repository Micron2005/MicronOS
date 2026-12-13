"""Shared state for the stand-in system tools. Every call's arguments are
appended to argv.log so the test can prove no password was on a command line."""
import json, os, sys
from pathlib import Path
D = Path(os.environ["FAKE_HW"])
def load(name, default):
    p = D / f"{name}.json"
    return json.loads(p.read_text()) if p.exists() else default
def save(name, data):
    (D / f"{name}.json").write_text(json.dumps(data))
def log_argv():
    with open(D / "argv.log", "a") as f:
        f.write(json.dumps(sys.argv) + "\n")
def die(msg, code=1):
    print(msg, file=sys.stderr); sys.exit(code)
