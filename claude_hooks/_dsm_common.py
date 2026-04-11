"""Shared helper for DSM V0 hooks.

Design goals:
    - NEVER fail Claude Code: any exception is swallowed.
    - NEVER block: exits 0 in all paths.
    - A single DSM session per Claude Code run, identified by a
      deterministic session_id derived from $CLAUDE_SESSION_ID if present,
      otherwise from the parent PID + start time.
    - Honor DSM_V0_DISABLED=1 kill switch (handled inside dsm_v0 too).
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

# Make dsm_v0 importable regardless of where Claude Code launches the hook
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

SHARD_PATH = str(REPO_ROOT / ".dsm" / "shards")
_SESSION_STATE_FILE = REPO_ROOT / ".dsm" / "current_session.json"


def _derive_session_id() -> str:
    sid = os.environ.get("CLAUDE_SESSION_ID") or os.environ.get("CLAUDE_CODE_SESSION_ID")
    if sid:
        return sid
    # Fallback: stable for the life of the Claude Code process tree
    ppid = os.getppid()
    return f"cc-{ppid}"


def _load_session_state() -> dict:
    try:
        return json.loads(_SESSION_STATE_FILE.read_text())
    except Exception:
        return {}


def _save_session_state(state: dict) -> None:
    try:
        _SESSION_STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        _SESSION_STATE_FILE.write_text(json.dumps(state))
    except Exception:
        pass


def get_or_create_client():
    """Return a DSMClient bound to the current Claude Code session, starting
    the session on first use. Returns None on any failure."""
    if os.environ.get("DSM_V0_DISABLED") == "1":
        return None
    try:
        from dsm_v0.dsm_client import DSMClient
    except Exception:
        return None

    try:
        sid = _derive_session_id()
        client = DSMClient(shard_path=SHARD_PATH)
        client.session_id = sid  # stable ID across hook invocations
        state = _load_session_state()
        if state.get("session_id") != sid or not state.get("started"):
            client.start_session()
            _save_session_state({"session_id": sid, "started": True, "t0": time.time()})
        else:
            # Continue: set prev_hash from disk so the chain stays linked
            from dsm_v0.storage import load_last_hash
            client.prev_hash = load_last_hash(sid, SHARD_PATH) or "GENESIS"
        return client
    except Exception:
        return None


def read_hook_payload() -> dict:
    """Claude Code passes the hook event as JSON on stdin. Robust to empty."""
    try:
        raw = sys.stdin.read()
        if not raw:
            return {}
        return json.loads(raw)
    except Exception:
        return {}


def safe_log(event_type: str, content: dict) -> None:
    try:
        client = get_or_create_client()
        if client is None:
            return
        client.log_event(event_type, content)
    except Exception:
        # Hooks must never crash Claude Code
        pass
