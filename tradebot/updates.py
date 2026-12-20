"""App updates on the NAS: what GitHub has published, and how far an update has got.

The updater container (Watchtower, see docker-compose.yml) downloads the new image and
restarts the app. It reports no progress itself, so the app works it out:

- How much to download: the layers of the new image that the running image doesn't have
  (usually only the code layer, a few MB; the Python packages layer when requirements change).
- A state file in runs/ (kept across the restart) with when the update started, from which
  version and to which one. After the restart the new app sees its own version and reports
  the update as done.

The download part of the progress bar is an estimate from the size and the time elapsed.
"""
from __future__ import annotations

import json
import os
import platform
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

IMAGE = "nannolo45/trading-bot"            # ghcr.io image the NAS runs (docker-compose.yml)
STATE = Path("runs") / "update_state.json"
SPEED_MB_S = 5.0                           # assumed download speed for the estimate
SETUP_S = 15                               # checking the registry before the download starts
RESTART_S = 45                             # stopping the old app, starting the new one
GIVE_UP_S = 15 * 60                        # after this the update counts as failed

MANIFEST_TYPES = ", ".join([
    "application/vnd.oci.image.index.v1+json", "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json", "application/vnd.docker.distribution.manifest.v2+json"])


def version_key(tag: str) -> tuple:
    return tuple(int(x) for x in tag.split("."))


def _registry() -> str:
    return os.environ.get("REGISTRY_URL", "https://ghcr.io")


def _get(path: str, token: str | None = None, accept: str | None = None):
    headers = {}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if accept:
        headers["Accept"] = accept
    with urllib.request.urlopen(urllib.request.Request(_registry() + path, headers=headers), timeout=5) as r:
        return json.load(r)


def _token() -> str:
    return _get(f"/token?scope=repository:{IMAGE}:pull")["token"]


def latest_published() -> str | None:
    """Newest version GitHub has built (highest version tag of the image), or None if unknown."""
    try:
        tags = _get(f"/v2/{IMAGE}/tags/list", _token()).get("tags", [])
        versions = [t for t in tags if re.fullmatch(r"\d+(\.\d+)*", t)]
        return max(versions, key=version_key) if versions else None
    except Exception:  # offline, GitHub down: just don't show it
        return None


def _arch() -> str:
    m = platform.machine().lower()
    return "arm64" if m in ("aarch64", "arm64") else "amd64"


def layers(ref: str, token: str) -> dict[str, int]:
    """digest -> compressed size of each layer of image tag `ref` for this machine's CPU."""
    m = _get(f"/v2/{IMAGE}/manifests/{ref}", token, MANIFEST_TYPES)
    if "manifests" in m:  # multi-arch index: pick ours
        digest = next(x["digest"] for x in m["manifests"]
                      if x.get("platform", {}).get("architecture") == _arch())
        m = _get(f"/v2/{IMAGE}/manifests/{digest}", token, MANIFEST_TYPES)
    return {layer["digest"]: layer["size"] for layer in m["layers"]}


def running_refs(version: str) -> list[str]:
    """Image tags that may hold the running app: its exact build if known, then its version."""
    build = os.environ.get("APP_BUILD", "")
    return ([f"sha-{build[:7]}"] if build else []) + [version]


def download_mb(version: str, target: str = "latest") -> float | None:
    """MB the NAS has to download to go from the running app to image tag `target`, or None if unknown."""
    try:
        token = _token()
        new = layers(target, token)
    except Exception:
        return None
    for ref in running_refs(version):
        try:
            have = layers(ref, token)
        except Exception:
            continue
        return sum(size for d, size in new.items() if d not in have) / 1e6
    return None


# --- state across the restart ---------------------------------------------------------

def start(from_version: str, target: str | None, mb: float | None) -> dict:
    state = {"started": time.time(), "from": from_version, "build": os.environ.get("APP_BUILD", ""),
             "target": target, "mb": mb}
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps(state))
    return state


def read() -> dict | None:
    try:
        return json.loads(STATE.read_text())
    except (OSError, ValueError):
        return None


def clear() -> None:
    STATE.unlink(missing_ok=True)


def progress(state: dict, version: str, build: str = "", now: float | None = None) -> tuple[float, str, str]:
    """(fraction 0..1, what is happening, status) for an update started with `start`.
    status: "running", "done" (this app is the new version) or "failed" (gave up)."""
    now = time.time() if now is None else now
    elapsed = now - state["started"]
    new_build = bool(build) and bool(state.get("build")) and build != state["build"]
    if version != state["from"] or new_build:
        return 1.0, f"Updated to version {version}.", "done"
    if elapsed > GIVE_UP_S:
        return 1.0, ("The update didn't finish. Open the Docker app, then Container > updater > Log, "
                     "to see why."), "failed"
    mb = state.get("mb")
    download_s = max(10.0, (mb if mb is not None else 250.0) / SPEED_MB_S)
    size = f" (about {mb:.0f} MB)" if mb is not None and mb >= 1 else (" (under 1 MB)" if mb is not None else "")
    if elapsed < SETUP_S:
        return 0.05 + 0.05 * elapsed / SETUP_S, "Checking for the new version...", "running"
    t = elapsed - SETUP_S
    if t < download_s:
        return 0.10 + 0.65 * t / download_s, f"Downloading {'version ' + state['target'] if state.get('target') else 'the new version'}{size}...", "running"
    t -= download_s
    # Restarting: the page loses its connection for a moment, then comes back on the new version.
    return min(0.95, 0.75 + 0.20 * t / RESTART_S), "Restarting the app on the new version...", "running"
