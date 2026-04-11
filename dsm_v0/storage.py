"""Append-only shard storage with fsync + advisory file lock.

Design:
    - Open in append mode (O_APPEND is atomic per-write on POSIX)
    - fcntl.flock exclusive lock around every write for multi-process safety
    - fsync on both the file and the parent directory after each append
    - Writes are one JSON object per line (JSONL)
    - Reads are non-locking (append-only log → safe to tail-read)
"""

from __future__ import annotations

import json
import os
from pathlib import Path

try:
    import fcntl  # POSIX only
    _HAS_FLOCK = True
except ImportError:  # pragma: no cover
    _HAS_FLOCK = False


def _get_file(session_id: str, base_path: str) -> str:
    os.makedirs(base_path, exist_ok=True)
    return os.path.join(base_path, f"{session_id}.log")


def _fsync_dir(path: str) -> None:
    try:
        dfd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass  # best-effort; Linux-only semantics


def append_event(session_id: str, event: dict, base_path: str) -> None:
    file_path = _get_file(session_id, base_path)
    line = json.dumps(event) + "\n"
    with open(file_path, "a", encoding="utf-8") as f:
        if _HAS_FLOCK:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX)
        try:
            f.write(line)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        finally:
            if _HAS_FLOCK:
                fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    _fsync_dir(base_path)


def load_last_hash(session_id: str, base_path: str) -> str | None:
    file_path = _get_file(session_id, base_path)
    if not os.path.exists(file_path):
        return None
    last = None
    with open(file_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                last = line
    if not last:
        return None
    try:
        return json.loads(last).get("hash")
    except json.JSONDecodeError:
        return None


def iter_events(session_id: str, base_path: str):
    file_path = _get_file(session_id, base_path)
    if not os.path.exists(file_path):
        return
    with open(file_path, "r", encoding="utf-8") as f:
        for lineno, raw in enumerate(f):
            raw = raw.strip()
            if not raw:
                continue
            try:
                yield lineno, json.loads(raw)
            except json.JSONDecodeError as e:
                yield lineno, {"__corrupt__": True, "error": str(e), "raw": raw}
