"""Replay and hardened hash-chain verification."""

from __future__ import annotations

from .hashing import compute_hash
from .storage import iter_events

REQUIRED_FIELDS = ("session_id", "timestamp", "event_type", "content", "prev_hash", "hash")


def verify_chain(session_id: str, base_path: str = ".dsm/shards") -> dict:
    """Walk the chain from GENESIS to tip. Returns a structured verdict.

    {
      "ok": bool,
      "events": int,
      "tip_hash": str | None,
      "errors": [{"lineno": int, "reason": str}, ...],
    }
    """
    prev = "GENESIS"
    count = 0
    errors: list[dict] = []
    tip: str | None = None

    for lineno, event in iter_events(session_id, base_path):
        if isinstance(event, dict) and event.get("__corrupt__"):
            errors.append({"lineno": lineno, "reason": f"json_decode: {event.get('error')}"})
            continue
        missing = [f for f in REQUIRED_FIELDS if f not in event]
        if missing:
            errors.append({"lineno": lineno, "reason": f"missing_fields: {missing}"})
            continue
        if event["prev_hash"] != prev:
            errors.append(
                {"lineno": lineno, "reason": f"prev_hash_mismatch expected={prev[:12]} got={event['prev_hash'][:12]}"}
            )
            # continue chain from claimed prev to surface further errors
        recomputed = compute_hash(
            {k: event[k] for k in ("session_id", "timestamp", "event_type", "content", "prev_hash")}
        )
        if recomputed != event["hash"]:
            errors.append(
                {"lineno": lineno, "reason": f"hash_mismatch expected={recomputed[:12]} got={event['hash'][:12]}"}
            )
        prev = event["hash"]
        tip = event["hash"]
        count += 1

    return {"ok": not errors, "events": count, "tip_hash": tip, "errors": errors}


def replay_session(session_id: str, base_path: str = ".dsm/shards") -> None:
    verdict = verify_chain(session_id, base_path)
    print(f"== Replaying session {session_id} ==")
    for lineno, event in iter_events(session_id, base_path):
        if isinstance(event, dict) and event.get("__corrupt__"):
            print(f"  [{lineno:04d}] !! CORRUPT LINE: {event.get('error')}")
            continue
        etype = event.get("event_type", "?")
        content = event.get("content")
        print(f"  [{lineno:04d}] [{etype}] -> {content}")
    if verdict["ok"]:
        tip = verdict["tip_hash"] or ""
        print(f"== Integrity OK — {verdict['events']} events, tip={tip[:12]} ==")
    else:
        print(f"== Integrity FAILED — {len(verdict['errors'])} error(s) ==")
        for err in verdict["errors"]:
            print(f"   - line {err['lineno']}: {err['reason']}")


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("usage: python -m dsm_v0.replay <session_id> [shard_path]")
        sys.exit(1)
    replay_session(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else ".dsm/shards")
