"""V1 — Transcript enrichment.

Claude Code writes a JSONL transcript per session. Hooks capture user prompts
and tool activity, but NOT the assistant text ("llm_response"). This module
parses the transcript incrementally to extract only the assistant-visible
text blocks and appends them to the DSM chain.

Design constraints:
    - No re-parsing: a per-session cursor tracks the last ingested entry uuid.
    - Reasoning boundary: `thinking` blocks are IGNORED on purpose. We only
      emit what the user actually saw.
    - No duplication: tool_use / user messages are already logged via hooks,
      so we DO NOT re-ingest them here. Only `text` blocks become DSM events.
    - Non-destructive: this never modifies the transcript.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterator

from .dsm_client import DSMClient
from .storage import load_last_hash

CURSOR_DIR_NAME = "cursors"


def _cursor_path(dsm_session_id: str, shard_path: str) -> Path:
    return Path(shard_path).parent / CURSOR_DIR_NAME / f"{dsm_session_id}.json"


def _load_cursor(dsm_session_id: str, shard_path: str) -> dict:
    p = _cursor_path(dsm_session_id, shard_path)
    if not p.exists():
        return {"last_uuid": None, "lineno": 0}
    try:
        return json.loads(p.read_text())
    except Exception:
        return {"last_uuid": None, "lineno": 0}


def _save_cursor(dsm_session_id: str, shard_path: str, cursor: dict) -> None:
    p = _cursor_path(dsm_session_id, shard_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(cursor))


def _validate_cursor(cursor: dict, transcript_path: str) -> dict:
    """Invalidate cursor if the transcript was rotated or replaced.

    Reset to genesis if:
      - last_uuid is not found in the file within the first `lineno` lines
      - the file has fewer lines than `lineno`

    This prevents silent data loss when shard logs are rotated but the
    cursor directory (which lives outside the shard dir) is not.
    """
    last_uuid = cursor.get("last_uuid")
    if not last_uuid:
        return cursor
    last_lineno = int(cursor.get("lineno") or 0)
    if last_lineno <= 0:
        return cursor
    try:
        seen = False
        lines_read = 0
        with open(transcript_path, "r", encoding="utf-8") as f:
            for i, raw in enumerate(f):
                if i >= last_lineno:
                    break
                lines_read += 1
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    entry = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if entry.get("uuid") == last_uuid:
                    seen = True
                    break
        if not seen or lines_read < last_lineno:
            return {"last_uuid": None, "lineno": 0}
    except OSError:
        return {"last_uuid": None, "lineno": 0}
    return cursor


def iter_assistant_texts(transcript_path: str, start_lineno: int = 0) -> Iterator[dict]:
    """Yield each assistant `text` block encountered, in order.

    Each yielded dict contains: {lineno, uuid, timestamp, text}.
    Skips `thinking` and `tool_use` blocks by design.
    """
    if not transcript_path or not os.path.exists(transcript_path):
        return
    with open(transcript_path, "r", encoding="utf-8") as f:
        for lineno, raw in enumerate(f):
            if lineno < start_lineno:
                continue
            raw = raw.strip()
            if not raw:
                continue
            try:
                entry = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if entry.get("type") != "assistant":
                continue
            msg = entry.get("message") or {}
            blocks = msg.get("content")
            if not isinstance(blocks, list):
                continue
            for block in blocks:
                if not isinstance(block, dict):
                    continue
                if block.get("type") != "text":
                    continue
                yield {
                    "lineno": lineno,
                    "uuid": entry.get("uuid"),
                    "timestamp": entry.get("timestamp"),
                    "text": block.get("text", ""),
                }


def ingest_transcript(
    dsm_session_id: str,
    transcript_path: str,
    shard_path: str = ".dsm/shards",
    truncate: int = 4000,
) -> dict:
    """Append new `llm_response` events to the DSM chain since last cursor.

    Returns: {"ingested": N, "cursor": {...}}
    Safe to call repeatedly — idempotent via cursor.
    """
    if not transcript_path or not os.path.exists(transcript_path):
        return {"ingested": 0, "reason": "no_transcript"}

    cursor = _load_cursor(dsm_session_id, shard_path)
    cursor = _validate_cursor(cursor, transcript_path)
    start_lineno = cursor.get("lineno", 0)
    last_uuid = cursor.get("last_uuid")

    client = DSMClient(shard_path=shard_path)
    client.session_id = dsm_session_id
    client.prev_hash = load_last_hash(dsm_session_id, shard_path) or "GENESIS"

    ingested = 0
    last_lineno = start_lineno
    for item in iter_assistant_texts(transcript_path, start_lineno=start_lineno):
        # Deduplication guard: if we re-see the exact last uuid+text, skip.
        if item["uuid"] == last_uuid and ingested == 0:
            last_lineno = max(last_lineno, item["lineno"] + 1)
            continue
        text = item["text"] or ""
        if truncate and len(text) > truncate:
            text = text[:truncate] + f"...<+{len(text)-truncate}B>"
        client.log_event(
            "llm_response",
            {
                "text": text,
                "transcript_uuid": item["uuid"],
                "transcript_ts": item["timestamp"],
            },
        )
        last_uuid = item["uuid"]
        last_lineno = item["lineno"] + 1
        ingested += 1

    cursor = {"last_uuid": last_uuid, "lineno": last_lineno}
    _save_cursor(dsm_session_id, shard_path, cursor)
    return {"ingested": ingested, "cursor": cursor}
