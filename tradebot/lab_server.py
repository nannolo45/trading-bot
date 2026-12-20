"""Start and stop the lab's MCP server (lab_mcp.py over HTTP) from the app.

The server runs as a background process next to the app, in the same container on
the NAS. Its state lives in lab/ (a mounted folder), so it survives page reloads; with
autostart on, the app starts it again after a NAS or container restart.

The server only offers the lab tools. It can't change what the paper account trades.
"""
from __future__ import annotations

import os
import secrets
import signal
import socket
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path("lab")
STATE = ROOT / "mcp_server.yaml"
TOKEN = ROOT / "mcp_token"
LOG = ROOT / "mcp_server.log"
DEFAULT_PORT = 8765
_procs: dict[int, subprocess.Popen] = {}   # children started by this app process


def _state() -> dict:
    if not STATE.exists():
        return {}
    return yaml.safe_load(STATE.read_text(encoding="utf-8")) or {}


def _save(**changes) -> dict:
    ROOT.mkdir(exist_ok=True)
    st = {**_state(), **changes}
    STATE.write_text(yaml.safe_dump(st, sort_keys=False), encoding="utf-8")
    return st


def token(renew: bool = False) -> str:
    """The token agents need. LAB_MCP_TOKEN in .env wins; otherwise one is made and kept in lab/."""
    env = os.environ.get("LAB_MCP_TOKEN", "")
    if len(env) >= 16 and not renew:
        return env
    if renew or not TOKEN.exists():
        ROOT.mkdir(exist_ok=True)
        TOKEN.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        try:
            TOKEN.chmod(0o600)
        except OSError:
            pass
    return TOKEN.read_text(encoding="utf-8").strip()


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    p = _procs.get(pid)
    if p is not None and p.poll() is not None:   # our child and it has exited
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    proc = Path(f"/proc/{pid}")
    if proc.exists():  # Linux: make sure it's our server and not a zombie or a reused pid
        try:
            if "lab_mcp.py" not in (proc / "cmdline").read_bytes().decode(errors="ignore"):
                return False
            if (proc / "stat").read_text().split(") ")[-1].startswith("Z"):
                return False
        except OSError:
            return False
    return True


def _port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def status() -> dict:
    st = _state()
    port = int(st.get("port", DEFAULT_PORT))
    running = _alive(st.get("pid"))
    return dict(running=running, listening=running and _port_open(port), port=port,
                started=st.get("started") if running else None, autostart=bool(st.get("autostart", False)),
                pid=st.get("pid") if running else None)


def start(port: int = DEFAULT_PORT, wait: float = 8.0) -> dict:
    if status()["running"]:
        return status()
    if _port_open(port):
        raise RuntimeError(f"Port {port} is already in use by something else.")
    ROOT.mkdir(exist_ok=True)
    env = {**os.environ, "LAB_MCP_TOKEN": token()}
    log = open(LOG, "a", encoding="utf-8")
    log.write(f"\n=== {datetime.now():%Y-%m-%d %H:%M:%S} starting on port {port}\n")
    log.flush()
    p = subprocess.Popen([sys.executable, "lab_mcp.py", "--http", "--port", str(port)], env=env,
                         stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    _procs[p.pid] = p
    _save(pid=p.pid, port=port, started=datetime.now().strftime("%Y-%m-%d %H:%M"))
    end = time.time() + wait
    while time.time() < end and p.poll() is None and not _port_open(port):
        time.sleep(0.2)
    if p.poll() is not None:
        raise RuntimeError("The lab server stopped right away. Last log lines:\n" + log_tail())
    return status()


def stop(wait: float = 5.0) -> dict:
    st = _state()
    pid = st.get("pid")
    if _alive(pid):
        try:
            os.killpg(pid, signal.SIGTERM)
        except (ProcessLookupError, PermissionError):
            os.kill(pid, signal.SIGTERM)
        end = time.time() + wait
        while time.time() < end and _alive(pid):
            time.sleep(0.2)
        if _alive(pid):
            os.killpg(pid, signal.SIGKILL)
    p = _procs.pop(pid, None) if pid else None
    if p is not None:
        p.poll()
    _save(pid=None)
    return status()


def set_autostart(on: bool) -> None:
    _save(autostart=bool(on))


def ensure_autostart() -> None:
    """Called when the app starts: bring the server back after a restart if autostart is on."""
    st = status()
    if st["autostart"] and not st["running"]:
        try:
            start(st["port"])
        except RuntimeError:
            pass


def log_tail(lines: int = 15) -> str:
    return "\n".join(LOG.read_text(encoding="utf-8", errors="ignore").splitlines()[-lines:]) if LOG.exists() else ""
