from __future__ import annotations

import copy
import os
import threading
import time
from pathlib import Path

import yaml

# libyaml's C loader is ~10x faster than the pure-Python one; same results for our files.
_Loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
_cache: dict[str, tuple[tuple[int, int], object]] = {}
_lock = threading.Lock()


def read_yaml(path: str | Path) -> object:
    """Parsed YAML file, remembered until the file changes (by modification time and size).
    The app re-reads the same strategy, portfolio and config files on every click, which adds up
    on a NAS. Returns a fresh copy, so callers can change the result freely."""
    path = os.fspath(path)
    st = os.stat(path)
    stamp = (st.st_mtime_ns, st.st_size)
    with _lock:
        hit = _cache.get(path)
    # A file changed in the last two seconds is always read again: some file systems only keep
    # whole-second times, so a quick second save of the same size could otherwise look unchanged.
    if hit is None or hit[0] != stamp or time.time() - st.st_mtime < 2:
        with open(path, encoding="utf-8") as f:
            data = yaml.load(f, Loader=_Loader)  # noqa: S506 - CSafeLoader / SafeLoader only
        with _lock:
            if len(_cache) > 5000:
                _cache.clear()
            _cache[path] = (stamp, data)
        hit = (stamp, data)
    return copy.deepcopy(hit[1])


def load_config(path: str | Path = "config.yaml") -> dict:
    return read_yaml(path)
