# dsm-claude-code

**A hook-native, append-only, hash-chained audit trail for Claude Code runs.**

Every prompt, tool call, tool result, and assistant response is recorded in a tamper-evident log that you can replay and verify. It plugs into Claude Code through native hooks — no fork, no patch, no wrapper around the CLI.

This is **V0 + V1**. Scope is intentionally small. It does what it says, and the things it does not do are listed below.

---

## What it is

- A ~500-LoC Python module (`dsm_v0/`) that logs events to append-only JSONL shards with a SHA-256 hash chain.
- Four hook scripts (`claude_hooks/`) wired to Claude Code's `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, and `Stop` / `SubagentStop` events.
- A transcript enrichment layer (V1) that reads Claude Code's session JSONL and extracts only the assistant-visible text blocks as `llm_response` events — thinking blocks are never recorded.
- A replay CLI and a `verify_chain()` function with structured error reporting.

No external dependencies. Stdlib only.

---

## How it works

```
Claude Code runtime
    │
    ├─ UserPromptSubmit ──► on_prompt.py  ──► user_prompt
    ├─ PreToolUse       ──► pre_tool.py   ──► tool_exec:call
    ├─ PostToolUse      ──► post_tool.py  ──► tool_exec:return | error
    └─ Stop             ──► on_stop.py    ──► final_output
                                            └► transcript.ingest_transcript()
                                                └► llm_response × N
```

Each event is one JSON object per line in `.dsm/shards/<session>.log`:

```json
{
  "session_id": "cc-12345",
  "timestamp": 1775916469.245,
  "event_type": "user_prompt",
  "content": {"text": "hello"},
  "prev_hash": "50390b5db843...",
  "hash": "472dcc68acec..."
}
```

`hash = sha256(prev_hash ‖ canonical_json(event_sans_hash))`. Genesis = the literal string `"GENESIS"`.

Writes use `O_APPEND` + `fcntl.flock` + `fsync(file)` + `fsync(dir)` for durability under concurrent writers and abrupt termination.

The V1 transcript cursor lives at `.dsm/cursors/<session>.json` and is validated against the current transcript on every ingest — if the transcript was rotated or replaced, the cursor is reset.

---

## Install / setup

Requires Python ≥ 3.9 and a POSIX system (uses `fcntl`).

```bash
git clone <this-repo> dsm-claude-code
cd dsm-claude-code
```

The `.claude/settings.json` in this repo registers the hooks relative to `$CLAUDE_PROJECT_DIR`. To enable them inside a Claude Code session from this directory, run `/hooks` and approve the four entries.

Sanity check:

```bash
python -m tests.test_dsm_v0        # minimal V0 round-trip
python -m tests.test_transcript    # V1 transcript ingestion + idempotency
python -m tests.test_production    # fsync + flock + kill-switch + tamper
python -m tests.stress             # full 18-scenario stress suite
```

Replay a session:

```bash
python -m dsm_v0.replay <session_id> .dsm/shards
```

Kill switch (disables all logging without code changes):

```bash
export DSM_V0_DISABLED=1
```

---

## Guarantees (what it does)

- **Append-only writes.** `O_APPEND` + single-write-call + `fsync` on file and parent dir.
- **Torn-write resistance.** 8 processes × 100 writes produce zero torn JSON lines; verified in the stress suite.
- **Tamper-evident.** Any single-byte mutation of a recorded event produces a `hash_mismatch` error at the exact line, reported by `verify_chain()`.
- **Chain verification with structured errors.** `verify_chain()` returns `{ok, events, tip_hash, errors: [{lineno, reason}]}`. Errors include `missing_fields`, `prev_hash_mismatch`, `hash_mismatch`, `json_decode`.
- **Reasoning boundary.** `thinking` blocks from the transcript are never recorded. Only blocks of `type: "text"` become `llm_response` events.
- **Cursor idempotency.** Running the transcript ingest twice on the same transcript yields zero new events.
- **Rotation safety.** If the transcript is replaced or shrunk, the cursor is detected as stale and reset — no silent skip.
- **Kill switch.** `DSM_V0_DISABLED=1` turns every DSM call into a no-op, including in the hooks. No files are created.
- **Fail-safe hooks.** Every hook script catches its own exceptions and always exits 0. A DSM failure never crashes Claude Code.
- **Zero intrusion.** No modification to Claude Code itself. All integration is through native hooks and a local directory.

---

## Non-goals (what it does NOT do)

- ❌ **Not a linear multi-process chain.** If two processes write to the same session file concurrently, `verify_chain()` will correctly report forks. Linearizing multi-writer chains would require a lease server, which is out of scope.
- ❌ **Not a reasoning logger.** `thinking` blocks are intentionally excluded. The goal is "what the user saw and what the agent did", not "what the model thought".
- ❌ **Not a distributed store.** Shards are local files. No replication, no remote sync, no cloud backend.
- ❌ **Not an experiment tracker.** Not a replacement for W&B/MLflow.
- ❌ **Not a framework.** No plugins, no abstract base classes, no configuration DSL.
- ❌ **Not a redaction layer.** Content is written as received. If you log secrets, you store secrets.

---

## Stress-tested

The suite in `tests/stress.py` runs 18 scenarios end-to-end, including simulated Claude Code sessions through the actual hook scripts, real-world transcript parsing, failure injection, and concurrency checks.

| #  | Scenario                     | What it covers                                        | Result |
|----|------------------------------|-------------------------------------------------------|--------|
| 1  | `session_0`                  | Single prompt, no tool                                | PASS   |
| 2  | `session_1`                  | Prompt + two tool calls with results                  | PASS   |
| 3  | `session_2`                  | 15 rapid tool calls in one turn                       | PASS   |
| 4  | `session_3`                  | 50 KB user prompt payload                             | PASS   |
| 5  | `session_4`                  | Emoji, CJK, quotes, backslashes, newlines, tabs       | PASS   |
| 6  | `session_5`                  | `PostToolUse` with `error` field                      | PASS   |
| 7  | `session_6`                  | Every hook called with empty JSON                     | PASS   |
| 8  | `session_7`                  | Deeply nested tool input / output                     | PASS   |
| 9  | `session_8`                  | 50 serial tool calls in one session                   | PASS   |
| 10 | `session_9`                  | Two user turns in the same session                    | PASS   |
| 11 | `transcript_ingestion`       | 20 assistant entries with thinking + text + tool_use  | PASS — zero thinking leak verified |
| 12 | `malformed_transcript`       | Broken JSON, missing fields, wrong types, dup uuids   | PASS — no crash |
| 13 | `kill_during_write`          | `SIGKILL` on a subprocess mid-append loop             | PASS — 2000+ clean events, zero torn lines |
| 14 | `hook_resilience`            | Empty stdin / malformed JSON / garbage payload        | PASS — all hooks exit 0 |
| 15 | `concurrency_no_torn_writes` | 8 processes × 100 writes, same session                | PASS — zero torn lines, forks correctly surfaced |
| 16 | `kill_switch`                | `DSM_V0_DISABLED=1` through all four hooks            | PASS — no files created |
| 17 | `long_chain_10k`             | 10,000 sequential events                              | PASS — chain valid, ~10k events/s |
| 18 | `tamper_detection`           | Mutate one byte of a recorded event                   | PASS — `hash_mismatch` at exact line |

**3 consecutive full runs: 18/18, 18/18, 18/18.**

### Bug found and fixed during stress testing

A silent-data-loss path was discovered and closed during this phase:

> **Rotation cursor bug.** The V1 transcript cursor was stored at `<shard_path>.parent/cursors/` — outside the shard directory — and keyed only on `session_id`. If an operator rotated or wiped shard logs without also wiping the cursor directory, a subsequent ingest of a different transcript would silently skip every event up to the stale cursor line. Reproduced, then fixed with a `_validate_cursor()` pass that checks whether `last_uuid` still appears within the first `lineno` lines of the current transcript — if not, the cursor resets to genesis. Idempotency on unchanged transcripts is preserved. Fix is local to `dsm_v0/transcript.py`, no storage or API change.

This is the kind of bug the stress phase was there to catch: a plausible operator action that would have silently corrupted the audit trail without raising any error.

---

## File layout

```
dsm-claude-code/
├── README.md                    # this file
├── .gitignore
├── .claude/
│   └── settings.json            # hook registration (uses $CLAUDE_PROJECT_DIR)
├── dsm_v0/
│   ├── __init__.py
│   ├── dsm_client.py            # DSMClient: start/log/end + kill switch
│   ├── hashing.py               # canonical JSON + sha256
│   ├── storage.py               # append-only + flock + fsync(file+dir)
│   ├── replay.py                # replay_session() + verify_chain()
│   ├── transcript.py            # V1 cursor-based transcript ingest
│   └── utils.py
├── claude_hooks/
│   ├── _dsm_common.py           # stable session id, fail-safe wrapper
│   ├── on_prompt.py             # UserPromptSubmit  → user_prompt
│   ├── pre_tool.py              # PreToolUse        → tool_exec:call
│   ├── post_tool.py             # PostToolUse       → tool_exec:return | error
│   └── on_stop.py               # Stop/SubagentStop → final_output + transcript ingest
└── tests/
    ├── test_dsm_v0.py
    ├── test_production.py
    ├── test_transcript.py
    └── stress.py                # 18-scenario break-it suite
```

---

## Status

**V0 + V1, stress-validated.** Scope frozen. Future work (hardening multi-writer linearization, transcript-level richer extraction, CI, packaging) is explicitly out of this repo's scope until the V0+V1 surface has been used in anger.

## License

MIT — see [LICENSE](LICENSE).
