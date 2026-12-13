# Micron OS tests

None of these change your real files or system. Linux tests run in
throwaway Docker containers; preview tests use the preview's sample folder.

| Suite | What it checks | Run it |
|---|---|---|
| `test_security_units.py` | lock, sessions, Files jail, ad blocker safety | `python -I tests/test_security_units.py .` |
| `api_check.py` | the preview's API (Files, Trash, settings) | start the preview (`python tools/preview.py reset`, then `start --no-open`), then `python -I tests/api_check.py 8710 .preview/home` |
| `security_api_check.py` | the preview's security (lock, cross-site, rebinding) | with the preview running: `python -I tests/security_api_check.py 8710` |
| `linux/` | real Linux: two accounts, ad blocker, systemd units | see below |
| `hw/hardware_checks.py` | first-boot password setup, brightness, battery, volume keys, Wi-Fi, Bluetooth | see below |

Run each preview suite once on fresh sample data (`preview.py reset` first):
they move and trash sample files.

Real Linux (needs internet for apt inside the container):

```bash
docker run --rm -v "$PWD:/src:ro" -v "$PWD/tests:/tests:ro" ubuntu:24.04 bash /tests/linux/run.sh
```

First boot and hardware (no network; stand-in nmcli, bluetoothctl and wpctl
in `hw/fakebin`, and a fake /sys). Any image with Python 3.11+ works; the
image project's builder image is one:

```bash
docker run --rm --network none -v "$PWD:/src:ro" -v "$PWD/tests/hw:/t:ro" micronos-builder python3 -I /t/hardware_checks.py /src /t
```

`hw/demo.py` runs the same stand-in setup with a browser-viewable server on
127.0.0.1:8712 (`-p 127.0.0.1:8712:8712`), starting at first-boot setup.
