"""Stress test / red-team harness for DSM V0+V1.

Simulates real Claude Code sessions by invoking the hook scripts exactly
as the harness would (JSON on stdin, separate subprocess), then validates
invariants. Reports PASS/FAIL per scenario.

Not a unit test — a break-it suite.
"""

from __future__ import annotations

import json
import os
import random
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
HOOKS = REPO / "claude_hooks"
STRESS_ROOT = REPO / ".dsm_stress"


def _run_hook(script: str, payload: dict, env_extra: dict | None = None, timeout: float = 5.0):
    env = os.environ.copy()
    env["DSM_V0_ROOT"] = str(STRESS_ROOT / "shards")  # unused by common but safe
    env["CLAUDE_PROJECT_DIR"] = str(REPO)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        ["python3", str(HOOKS / script)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=env,
        timeout=timeout,
    )


def _fresh(root: Path) -> None:
    shutil.rmtree(root, ignore_errors=True)
    root.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------------------
# Helpers: simulate a session by running hooks and bypassing _dsm_common's
# default shard path. Since _dsm_common hardcodes SHARD_PATH via REPO/.dsm,
# we redirect by patching an env var, or simply using a standalone DSMClient
# path for the direct (non-hook) scenarios. For true hook tests, we use the
# real SHARD_PATH at .dsm/shards and clean between scenarios.
# ---------------------------------------------------------------------------

REAL_SHARD = REPO / ".dsm" / "shards"
REAL_DSM = REPO / ".dsm"


def clean_real_dsm():
    shutil.rmtree(REAL_DSM, ignore_errors=True)


def simulate_session_via_hooks(scenario_name: str, steps: list[dict], session_suffix: str):
    """Run a sequence of hook events as if Claude Code were executing.

    Each step is a dict: {"hook": "on_prompt"|"pre_tool"|"post_tool"|"on_stop", "payload": {...}}
    We force a stable session id via CLAUDE_SESSION_ID so multiple hook
    invocations land in the same shard log.
    """
    env_extra = {"CLAUDE_SESSION_ID": f"stress-{session_suffix}"}
    for step in steps:
        r = _run_hook(f"{step['hook']}.py", step["payload"], env_extra=env_extra)
        if r.returncode != 0:
            print(f"  [!] hook {step['hook']} returncode={r.returncode} stderr={r.stderr[:200]}")
    return f"stress-{session_suffix}"


def load_log(session_id: str) -> list[dict]:
    p = REAL_SHARD / f"{session_id}.log"
    if not p.exists():
        return []
    events = []
    for line in p.read_text().splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError as e:
            events.append({"__corrupt__": True, "error": str(e), "raw": line})
    return events


# ---------------------------------------------------------------------------
# Reporter
# ---------------------------------------------------------------------------

RESULTS: list[dict] = []


def record(name: str, passed: bool, observations: str, issues: str = ""):
    RESULTS.append({"name": name, "pass": passed, "obs": observations, "issues": issues})
    icon = "PASS" if passed else "FAIL"
    print(f"[{icon}] {name}")
    if observations:
        for line in observations.strip().splitlines():
            print(f"       {line}")
    if issues:
        print(f"       ISSUES: {issues}")


# ---------------------------------------------------------------------------
# 1. Multiple real sessions
# ---------------------------------------------------------------------------


def scenario_multiple_sessions():
    from dsm_v0.replay import verify_chain

    clean_real_dsm()
    n_sessions = 10
    for i in range(n_sessions):
        if i == 0:
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": "simple ping"}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]
        elif i == 1:
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": "multi-step reasoning request"}},
                {"hook": "pre_tool", "payload": {"tool_name": "Read", "tool_input": {"file_path": "/tmp/a"}}},
                {"hook": "post_tool", "payload": {"tool_name": "Read", "tool_input": {"file_path": "/tmp/a"}, "tool_response": {"content": "hello"}}},
                {"hook": "pre_tool", "payload": {"tool_name": "Bash", "tool_input": {"command": "pwd"}}},
                {"hook": "post_tool", "payload": {"tool_name": "Bash", "tool_response": {"stdout": "/tmp"}}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]
        elif i == 2:
            # many tools
            steps = [{"hook": "on_prompt", "payload": {"prompt": "do many things"}}]
            for k in range(15):
                steps.append({"hook": "pre_tool", "payload": {"tool_name": f"Tool{k}", "tool_input": {"i": k}}})
                steps.append({"hook": "post_tool", "payload": {"tool_name": f"Tool{k}", "tool_response": {"ok": True, "i": k}}})
            steps.append({"hook": "on_stop", "payload": {"stop_hook_active": False}})
        elif i == 3:
            # long output
            big = "x" * 50_000
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": big}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]
        elif i == 4:
            # unicode / emoji / special chars
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": "émoji 🔥 中文 \"quote\" \\backslash \n newline"}},
                {"hook": "pre_tool", "payload": {"tool_name": "Write", "tool_input": {"content": "líne\twith\ttabs"}}},
                {"hook": "post_tool", "payload": {"tool_name": "Write", "tool_response": {"bytes": 42}}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]
        elif i == 5:
            # tool error path
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": "break a tool"}},
                {"hook": "pre_tool", "payload": {"tool_name": "Bash", "tool_input": {"command": "false"}}},
                {"hook": "post_tool", "payload": {"tool_name": "Bash", "error": "non-zero exit"}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]
        elif i == 6:
            # empty payload
            steps = [
                {"hook": "on_prompt", "payload": {}},
                {"hook": "pre_tool", "payload": {}},
                {"hook": "post_tool", "payload": {}},
                {"hook": "on_stop", "payload": {}},
            ]
        elif i == 7:
            # nested / structured tool input
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": "nested data"}},
                {"hook": "pre_tool", "payload": {"tool_name": "Edit", "tool_input": {"a": {"b": {"c": [1, 2, 3]}}}}},
                {"hook": "post_tool", "payload": {"tool_name": "Edit", "tool_response": {"nested": {"deep": True}}}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]
        elif i == 8:
            # many rapid events (serial, same session)
            steps = [{"hook": "on_prompt", "payload": {"prompt": "rapid"}}]
            for k in range(50):
                steps.append({"hook": "pre_tool", "payload": {"tool_name": "Rapid", "tool_input": {"k": k}}})
                steps.append({"hook": "post_tool", "payload": {"tool_name": "Rapid", "tool_response": {"k": k}}})
            steps.append({"hook": "on_stop", "payload": {"stop_hook_active": False}})
        else:
            # 9: two separate user turns in same session
            steps = [
                {"hook": "on_prompt", "payload": {"prompt": "first turn"}},
                {"hook": "pre_tool", "payload": {"tool_name": "A"}},
                {"hook": "post_tool", "payload": {"tool_name": "A", "tool_response": {"ok": 1}}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
                {"hook": "on_prompt", "payload": {"prompt": "second turn"}},
                {"hook": "pre_tool", "payload": {"tool_name": "B"}},
                {"hook": "post_tool", "payload": {"tool_name": "B", "tool_response": {"ok": 2}}},
                {"hook": "on_stop", "payload": {"stop_hook_active": False}},
            ]

        sid = simulate_session_via_hooks(f"s{i}", steps, session_suffix=str(i))
        events = load_log(sid)
        verdict = verify_chain(sid, str(REAL_SHARD))
        passed = verdict["ok"] and len(events) > 0 and not any(e.get("__corrupt__") for e in events)
        obs = f"session={sid} events={verdict['events']} tip={(verdict['tip_hash'] or '')[:12]}"
        issues = "" if passed else f"errors={verdict['errors']}"
        record(f"session_{i}", passed, obs, issues)


# ---------------------------------------------------------------------------
# 2. Transcript ingestion validation
# ---------------------------------------------------------------------------


def scenario_transcript_ingestion():
    from dsm_v0.dsm_client import DSMClient
    from dsm_v0.replay import verify_chain
    from dsm_v0.transcript import ingest_transcript

    _fresh(STRESS_ROOT / "t_shards")
    shard = str(STRESS_ROOT / "t_shards")

    # Build a synthetic transcript with mixed block types
    transcript = STRESS_ROOT / "transcript.jsonl"
    entries = []
    for k in range(20):
        entries.append({
            "type": "assistant",
            "uuid": f"a{k}",
            "timestamp": f"2026-04-11T00:00:{k:02d}Z",
            "message": {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": f"SECRET-{k}", "signature": "x"},
                    {"type": "text", "text": f"visible response {k}"},
                    {"type": "tool_use", "id": f"t{k}", "name": "Bash", "input": {"cmd": f"c{k}"}},
                ],
            },
        })
    transcript.write_text("\n".join(json.dumps(e) for e in entries) + "\n")

    sid = "t-sess"
    c = DSMClient(shard_path=shard)
    c.session_id = sid
    c.start_session()

    r1 = ingest_transcript(sid, str(transcript), shard_path=shard)
    r2 = ingest_transcript(sid, str(transcript), shard_path=shard)

    log_text = (Path(shard) / f"{sid}.log").read_text()
    has_thinking_leak = "SECRET-" in log_text
    verdict = verify_chain(sid, shard)

    passed = (
        r1["ingested"] == 20
        and r2["ingested"] == 0
        and not has_thinking_leak
        and verdict["ok"]
    )
    obs = (
        f"first_pass={r1['ingested']} second_pass={r2['ingested']} "
        f"thinking_leak={has_thinking_leak} chain_ok={verdict['ok']}"
    )
    issues = ""
    if not passed:
        if r1["ingested"] != 20:
            issues += f" first_pass expected 20 got {r1['ingested']};"
        if r2["ingested"] != 0:
            issues += f" second_pass not idempotent;"
        if has_thinking_leak:
            issues += " THINKING LEAKED;"
    record("transcript_ingestion", passed, obs, issues)


# ---------------------------------------------------------------------------
# 3. Failure injection
# ---------------------------------------------------------------------------


def scenario_malformed_transcript():
    from dsm_v0.dsm_client import DSMClient
    from dsm_v0.replay import verify_chain
    from dsm_v0.transcript import ingest_transcript

    _fresh(STRESS_ROOT / "mal_shards")
    shard = str(STRESS_ROOT / "mal_shards")
    transcript = STRESS_ROOT / "mal_transcript.jsonl"

    good = {
        "type": "assistant", "uuid": "g1", "timestamp": "2026",
        "message": {"role": "assistant", "content": [{"type": "text", "text": "ok"}]},
    }
    transcript.write_text(
        json.dumps(good) + "\n"
        + "{this is not json\n"
        + json.dumps({"type": "assistant", "uuid": "g2", "message": {}}) + "\n"  # missing content
        + json.dumps({"type": "assistant", "uuid": "g3", "message": {"content": "not a list"}}) + "\n"
        + json.dumps({"type": "assistant", "uuid": "g4", "message": {"content": [{"type": "text"}]}}) + "\n"  # text missing
        + json.dumps({"type": "user", "uuid": "u1", "message": {"role": "user", "content": "hi"}}) + "\n"
        + json.dumps(good) + "\n"  # duplicate uuid to test dedup wobble
    )

    sid = "mal-sess"
    c = DSMClient(shard_path=shard)
    c.session_id = sid
    c.start_session()
    try:
        r = ingest_transcript(sid, str(transcript), shard_path=shard)
        crashed = False
    except Exception as e:
        crashed = True
        r = {"error": repr(e)}
    verdict = verify_chain(sid, shard)
    passed = not crashed and verdict["ok"]
    obs = f"crashed={crashed} result={r} chain_ok={verdict['ok']} events={verdict['events']}"
    record("malformed_transcript", passed, obs, "" if passed else str(verdict["errors"]))


def scenario_kill_during_write():
    """Spawn a child that logs in a tight loop; kill it with SIGKILL mid-write.
    Verify chain is still readable and any last-line truncation is detected."""
    from dsm_v0.replay import verify_chain

    _fresh(STRESS_ROOT / "kill_shards")
    shard = str(STRESS_ROOT / "kill_shards")
    script = f"""
import sys, time
sys.path.insert(0, {str(REPO)!r})
from dsm_v0.dsm_client import DSMClient
c = DSMClient(shard_path={shard!r})
c.session_id = 'kill-sess'
c.start_session()
for i in range(100000):
    c.log_event('spam', {{'i': i, 'payload': 'x'*200}})
"""
    proc = subprocess.Popen([sys.executable, "-c", script])
    time.sleep(0.35)
    proc.send_signal(signal.SIGKILL)
    proc.wait()

    verdict = verify_chain("kill-sess", shard)
    # Read raw file to see if last line is a clean full JSON
    log = Path(shard) / "kill-sess.log"
    raw = log.read_text()
    last_byte_newline = raw.endswith("\n")
    torn = [e for e in verdict["errors"] if "json_decode" in e["reason"]]

    # Pass criteria: reader didn't crash; if there's a torn line at EOF it is
    # FLAGGED by verify_chain (not silently accepted).
    passed = verdict["events"] >= 1 and (not torn or last_byte_newline is False)
    obs = (
        f"events={verdict['events']} errors={len(verdict['errors'])} "
        f"last_newline={last_byte_newline} torn_detected={len(torn)}"
    )
    record("kill_during_write", passed, obs, "" if passed else f"unexpected: {verdict['errors']}")


def scenario_tool_exception_in_hook():
    """Feed a hook a payload that causes an internal exception — verify the
    hook still exits 0 and doesn't crash the harness."""
    clean_real_dsm()
    # Pass payload with a non-serializable shape (nested self-ref impossible via JSON,
    # but we can give it a weird key). Also give malformed JSON to stdin.
    results = []
    # 1. empty stdin
    r = subprocess.run(
        ["python3", str(HOOKS / "on_prompt.py")],
        input="",
        text=True,
        capture_output=True,
        env={**os.environ, "CLAUDE_SESSION_ID": "exc-1"},
    )
    results.append(("empty_stdin", r.returncode))
    # 2. malformed JSON
    r = subprocess.run(
        ["python3", str(HOOKS / "pre_tool.py")],
        input="{not json",
        text=True,
        capture_output=True,
        env={**os.environ, "CLAUDE_SESSION_ID": "exc-2"},
    )
    results.append(("malformed_json", r.returncode))
    # 3. payload with missing fields
    r = subprocess.run(
        ["python3", str(HOOKS / "post_tool.py")],
        input=json.dumps({"random": "garbage"}),
        text=True,
        capture_output=True,
        env={**os.environ, "CLAUDE_SESSION_ID": "exc-3"},
    )
    results.append(("garbage_payload", r.returncode))

    passed = all(rc == 0 for _, rc in results)
    obs = " ".join(f"{n}=rc{rc}" for n, rc in results)
    record("hook_resilience", passed, obs, "" if passed else "non-zero returncode")


# ---------------------------------------------------------------------------
# 4. Concurrency sanity check
# ---------------------------------------------------------------------------


def _conc_worker(i: int, shard_path: str):
    import sys as _sys
    _sys.path.insert(0, str(REPO))
    from dsm_v0.dsm_client import DSMClient
    from dsm_v0.storage import load_last_hash
    c = DSMClient(shard_path=shard_path)
    c.session_id = "conc"
    c.prev_hash = load_last_hash("conc", shard_path) or "GENESIS"
    for j in range(100):
        c.log_event(f"w{i}", {"j": j, "blob": "y" * 80})


def scenario_concurrency():
    import multiprocessing as mp
    from dsm_v0.replay import verify_chain

    _fresh(STRESS_ROOT / "conc_shards")
    shard = str(STRESS_ROOT / "conc_shards")

    from dsm_v0.dsm_client import DSMClient
    c = DSMClient(shard_path=shard)
    c.session_id = "conc"
    c.start_session()

    procs = [mp.Process(target=_conc_worker, args=(i, shard)) for i in range(8)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()

    verdict = verify_chain("conc", shard)
    torn = [e for e in verdict["errors"] if "json_decode" in e["reason"]]
    forks = [e for e in verdict["errors"] if "prev_hash_mismatch" in e["reason"] or "hash_mismatch" in e["reason"]]
    # Expected: many events, no torn lines, verify_chain reports forks (not silent)
    passed = verdict["events"] >= 800 and not torn
    obs = (
        f"events={verdict['events']} torn_lines={len(torn)} "
        f"forks_detected={len(forks)} (expected>0)"
    )
    record("concurrency_no_torn_writes", passed, obs, "" if passed else f"torn={torn}")


# ---------------------------------------------------------------------------
# 5. Kill switch
# ---------------------------------------------------------------------------


def scenario_kill_switch():
    clean_real_dsm()
    env_extra = {"DSM_V0_DISABLED": "1", "CLAUDE_SESSION_ID": "kill-sw"}
    rc_set = []
    for step in [
        ("on_prompt", {"prompt": "killed"}),
        ("pre_tool", {"tool_name": "X"}),
        ("post_tool", {"tool_name": "X", "tool_response": {}}),
        ("on_stop", {}),
    ]:
        r = _run_hook(f"{step[0]}.py", step[1], env_extra=env_extra)
        rc_set.append(r.returncode)

    dsm_exists = REAL_DSM.exists()
    passed = all(rc == 0 for rc in rc_set) and not dsm_exists
    obs = f"returncodes={rc_set} .dsm_exists={dsm_exists}"
    record("kill_switch", passed, obs, "" if passed else "files leaked")


# ---------------------------------------------------------------------------
# Extra: direct DSMClient stress (10k events) + chain verify
# ---------------------------------------------------------------------------


def scenario_long_chain():
    from dsm_v0.dsm_client import DSMClient
    from dsm_v0.replay import verify_chain

    _fresh(STRESS_ROOT / "long_shards")
    shard = str(STRESS_ROOT / "long_shards")
    c = DSMClient(shard_path=shard)
    c.session_id = "long"
    c.start_session()
    t0 = time.time()
    N = 10000
    for i in range(N):
        c.log_event("tick", {"i": i})
    dt = time.time() - t0
    v = verify_chain("long", shard)
    passed = v["ok"] and v["events"] == N + 1
    obs = f"events={v['events']} dt={dt:.2f}s rate={(N+1)/dt:.0f}/s tip={(v['tip_hash'] or '')[:12]}"
    record("long_chain_10k", passed, obs, "" if passed else str(v["errors"])[:200])


# ---------------------------------------------------------------------------
# Extra: tamper detection on real session file
# ---------------------------------------------------------------------------


def scenario_tamper_detection():
    from dsm_v0.dsm_client import DSMClient
    from dsm_v0.replay import verify_chain

    _fresh(STRESS_ROOT / "tamper_shards")
    shard = str(STRESS_ROOT / "tamper_shards")
    c = DSMClient(shard_path=shard)
    c.session_id = "tamp"
    c.start_session()
    for i in range(5):
        c.log_event(f"e{i}", {"v": i})

    p = Path(shard) / "tamp.log"
    lines = p.read_text().splitlines()
    # Mutate line 3 content but leave hash intact
    victim = json.loads(lines[3])
    victim["content"]["v"] = 9999
    lines[3] = json.dumps(victim)
    p.write_text("\n".join(lines) + "\n")

    v = verify_chain("tamp", shard)
    detected = not v["ok"] and any("hash_mismatch" in e["reason"] for e in v["errors"])
    passed = detected
    obs = f"ok={v['ok']} errors={len(v['errors'])} first={v['errors'][0] if v['errors'] else None}"
    record("tamper_detection", passed, obs, "" if passed else "tampering went undetected")


# ---------------------------------------------------------------------------
# Run all
# ---------------------------------------------------------------------------


def main() -> None:
    print("=" * 72)
    print("DSM V0+V1 STRESS SUITE")
    print("=" * 72)
    # Ensure a clean slate: wipe stress root AND the real .dsm/ used by hooks
    shutil.rmtree(STRESS_ROOT, ignore_errors=True)
    STRESS_ROOT.mkdir(parents=True, exist_ok=True)
    clean_real_dsm()

    scenario_multiple_sessions()
    scenario_transcript_ingestion()
    scenario_malformed_transcript()
    scenario_kill_during_write()
    scenario_tool_exception_in_hook()
    scenario_concurrency()
    scenario_kill_switch()
    scenario_long_chain()
    scenario_tamper_detection()

    print()
    print("=" * 72)
    total = len(RESULTS)
    failed = [r for r in RESULTS if not r["pass"]]
    print(f"SUMMARY: {total - len(failed)}/{total} passed")
    if failed:
        print("FAILURES:")
        for r in failed:
            print(f"  - {r['name']}: {r['issues']}")
    print("=" * 72)

    # Persist report
    (STRESS_ROOT / "report.json").write_text(json.dumps(RESULTS, indent=2, default=str))
    sys.exit(0 if not failed else 1)


if __name__ == "__main__":
    main()
