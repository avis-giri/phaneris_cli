"""Keeping the client up to date: at most once a day, ask the server which client version is the newest (`cli_latest`
in /api/health) and, when it is newer than this one, upgrade with pipx and run the same command again.

Never in the middle of the window, never with --json or when not run from a terminal (scripts), never more than once a
day. Off with PHANERIS_NO_UPDATE=1 or `phaneris config auto-update off`. When the server cannot be reached nothing is
said and the command runs as it is.
"""

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from . import __version__, store

DAY = 24 * 60 * 60
INSTALL = "git+https://github.com/avis-giri/phaneris_cli"
PIPX_COMMAND = ["pipx", "upgrade", "phaneris-cli"]


def parse(version):
    """(0, 9, 5) from "0.9.5"; anything after the numbers (a "rc1", "+local") is ignored; None when unreadable."""
    parts = []
    for piece in str(version or "").strip().lstrip("v").split("."):
        digits = ""
        for ch in piece:
            if not ch.isdigit():
                break
            digits += ch
        if not digits:
            break
        parts.append(int(digits))
        if len(digits) < len(piece):
            break
    return tuple(parts) or None


def newer(latest, current):
    """True when `latest` is a later version than `current`."""
    a, b = parse(latest), parse(current)
    if a is None or b is None:
        return False
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) > b + (0,) * (width - len(b))


def enabled(cfg, env=None):
    env = os.environ if env is None else env
    if env.get("PHANERIS_NO_UPDATE", "") not in ("", "0"):
        return False
    return cfg.get("auto_update", True) is not False


def due(cfg, now):
    try:
        last = float(cfg.get("update_checked_at") or 0)
    except (TypeError, ValueError):
        last = 0
    return now - last >= DAY


def by_pipx(prefix=None):
    """True when this copy runs from a pipx environment (…/pipx/venvs/phaneris-cli)."""
    p = os.path.normcase(prefix or sys.prefix).replace("\\", "/")
    return "/pipx/venvs/" in p or "/pipx/.cache/" in p


def latest(server, timeout=3):
    """The newest client version the server knows of, or None (offline, an older server, anything unexpected)."""
    try:
        headers = {"User-Agent": f"phaneris-cli/{__version__}", "Accept": "application/json"}
        req = urllib.request.Request(server.rstrip("/") + "/api/health", headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as res:  # noqa: S310  the server URL is https or this machine
            value = json.loads(res.read() or b"{}").get("cli_latest")
        return value if isinstance(value, str) and parse(value) else None
    except (urllib.error.URLError, OSError, ValueError, TimeoutError, AttributeError):
        return None


def by_hand(pipx):
    return "pipx upgrade phaneris-cli" if pipx else f'python3 -m pip install --upgrade "{INSTALL}"'


def check(argv, server, *, as_json=False, window=False, interactive=None, env=None, now=None, fetch=latest, run=subprocess.run,
          execv=os.execve, prefix=None, err=None):  # fmt: skip
    """Check for a newer client and update when there is one. Returns what happened, for tests:
    "off", "skip", "not due", "offline", "current", "told" (printed the command to run) or "updated" (re-ran)."""
    env = dict(os.environ if env is None else env)
    err = err or sys.stderr
    if as_json or window:
        return "skip"
    if interactive is None:
        interactive = sys.stdin.isatty() and sys.stderr.isatty()
    if not interactive:
        return "skip"
    cfg = store.read_config()
    if not enabled(cfg, env):
        return "off"
    t = time.time() if now is None else now
    if not due(cfg, t):
        return "not due"
    cfg["update_checked_at"] = t
    store.write_config(cfg)
    new = fetch(server)
    if new is None:
        return "offline"
    if not newer(new, __version__):
        return "current"
    pipx = by_pipx(prefix)
    if not pipx:
        print(f"phaneris {new} is out (this is {__version__}). Update with: {by_hand(False)}", file=err)
        return "told"
    print(f"Updating phaneris {__version__} to {new} ...", file=err)
    try:
        done = run(PIPX_COMMAND, capture_output=True, text=True, check=False, timeout=300)  # noqa: S603, S607
        ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        print(f"The update did not finish; carrying on with {__version__}. Update with: {by_hand(True)}", file=err)
        return "told"
    # the same command again, with the new version; the child does not check again
    env["PHANERIS_NO_UPDATE"] = "1"
    execv(sys.executable, [sys.executable, "-m", "phaneris_cli", *argv], env)
    return "updated"  # only reached when execv is replaced in tests
