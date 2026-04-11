"""V1 transcript enrichment tests."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

from dsm_v0.dsm_client import DSMClient
from dsm_v0.replay import verify_chain
from dsm_v0.transcript import ingest_transcript, iter_assistant_texts

ROOT = "./.dsm_v1_test"
SHARD = f"{ROOT}/shards"
TRANSCRIPT = f"{ROOT}/transcript.jsonl"


def _write_transcript(entries: list[dict]) -> None:
    Path(TRANSCRIPT).parent.mkdir(parents=True, exist_ok=True)
    with open(TRANSCRIPT, "w") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")


def _make_assistant(uuid: str, ts: str, blocks: list[dict]) -> dict:
    return {
        "type": "assistant",
        "uuid": uuid,
        "timestamp": ts,
        "message": {"role": "assistant", "content": blocks},
    }


def _make_user(uuid: str, ts: str, text: str) -> dict:
    return {"type": "user", "uuid": uuid, "timestamp": ts, "message": {"role": "user", "content": text}}


def test_skip_thinking_and_tool_use() -> None:
    shutil.rmtree(ROOT, ignore_errors=True)
    entries = [
        _make_user("u1", "2026-04-11T00:00:00Z", "hello"),
        _make_assistant(
            "a1",
            "2026-04-11T00:00:01Z",
            [
                {"type": "thinking", "thinking": "SECRET REASONING", "signature": "x"},
                {"type": "text", "text": "Hi! I will help."},
                {"type": "tool_use", "id": "t1", "name": "Bash", "input": {"command": "ls"}},
            ],
        ),
        _make_assistant(
            "a2",
            "2026-04-11T00:00:02Z",
            [{"type": "text", "text": "Done."}],
        ),
    ]
    _write_transcript(entries)

    # Bootstrap DSM session
    c = DSMClient(shard_path=SHARD)
    c.session_id = "sess-1"
    c.start_session()

    result = ingest_transcript("sess-1", TRANSCRIPT, shard_path=SHARD)
    assert result["ingested"] == 2, f"expected 2, got {result}"
    verdict = verify_chain("sess-1", SHARD)
    assert verdict["ok"], verdict
    # Ensure thinking never leaked
    log = Path(SHARD) / "sess-1.log"
    assert "SECRET REASONING" not in log.read_text()
    print(f"skip_thinking: OK ({result['ingested']} llm_response ingested, thinking excluded)")


def test_cursor_idempotency() -> None:
    # Re-running ingest must NOT duplicate
    r1 = ingest_transcript("sess-1", TRANSCRIPT, shard_path=SHARD)
    assert r1["ingested"] == 0, f"cursor broken: {r1}"
    print("cursor_idempotency: OK (re-ingest yields 0)")


def test_incremental_append() -> None:
    # Append a new assistant entry and re-ingest
    entries = [
        _make_user("u1", "2026-04-11T00:00:00Z", "hello"),
        _make_assistant("a1", "2026-04-11T00:00:01Z", [{"type": "text", "text": "Hi!"}]),
        _make_assistant("a2", "2026-04-11T00:00:02Z", [{"type": "text", "text": "Done."}]),
        _make_assistant("a3", "2026-04-11T00:00:03Z", [{"type": "text", "text": "One more."}]),
    ]
    _write_transcript(entries)
    r = ingest_transcript("sess-1", TRANSCRIPT, shard_path=SHARD)
    assert r["ingested"] == 1, f"expected 1 new, got {r}"
    verdict = verify_chain("sess-1", SHARD)
    assert verdict["ok"], verdict
    print(f"incremental_append: OK (1 new event, chain still valid, {verdict['events']} total)")


def test_no_transcript() -> None:
    r = ingest_transcript("sess-1", "/nonexistent", shard_path=SHARD)
    assert r.get("ingested") == 0
    print("no_transcript: OK (graceful)")


if __name__ == "__main__":
    test_skip_thinking_and_tool_use()
    test_cursor_idempotency()
    test_incremental_append()
    test_no_transcript()
    print("\nALL V1 TRANSCRIPT TESTS PASSED")
