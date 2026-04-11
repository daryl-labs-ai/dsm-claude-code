#!/usr/bin/env python3
"""Hook: Stop / SubagentStop — Claude Code finished producing a response.

In addition to logging a `final_output` event, this hook performs V1
transcript enrichment: it reads the transcript JSONL at `transcript_path`
and appends any new assistant `text` blocks as `llm_response` DSM events,
using a per-session cursor so it never re-ingests the same entry.
"""
from _dsm_common import (
    SHARD_PATH,
    _derive_session_id,
    read_hook_payload,
    safe_log,
)


def main() -> None:
    payload = read_hook_payload()
    transcript_path = payload.get("transcript_path")

    safe_log(
        "final_output",
        {
            "stop_hook_active": payload.get("stop_hook_active", False),
            "transcript_path": transcript_path,
            "raw_keys": list(payload.keys()),
        },
    )

    # V1 enrichment: ingest new llm_response events from the transcript.
    try:
        import os
        if os.environ.get("DSM_V0_DISABLED") == "1":
            return
        if not transcript_path:
            return
        from dsm_v0.transcript import ingest_transcript

        dsm_sid = _derive_session_id()
        result = ingest_transcript(dsm_sid, transcript_path, shard_path=SHARD_PATH)
        safe_log("transcript_ingest", result)
    except Exception as e:
        safe_log("transcript_ingest_error", {"error": repr(e)})


if __name__ == "__main__":
    main()
