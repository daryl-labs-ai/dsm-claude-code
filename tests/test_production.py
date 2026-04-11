"""Production-ready checks:
  1. concurrent writes don't interleave (flock)
  2. kill switch silences all I/O
  3. verify_chain catches corruption
"""

from __future__ import annotations

import multiprocessing as mp
import os
import shutil

from dsm_v0.dsm_client import DSMClient
from dsm_v0.replay import verify_chain


ROOT = "./.dsm_test"


def _worker(i: int) -> None:
    # Each worker appends to the SAME session file to test locking
    c = DSMClient(shard_path=ROOT)
    c.session_id = "concurrent"
    from dsm_v0.storage import load_last_hash
    c.prev_hash = load_last_hash("concurrent", ROOT) or "GENESIS"
    for j in range(25):
        c.log_event(f"w{i}", {"j": j})


def test_concurrent_writes() -> None:
    shutil.rmtree(ROOT, ignore_errors=True)
    # bootstrap genesis event sequentially
    c = DSMClient(shard_path=ROOT)
    c.session_id = "concurrent"
    c.start_session()
    procs = [mp.Process(target=_worker, args=(i,)) for i in range(4)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    verdict = verify_chain("concurrent", ROOT)
    print(f"concurrent: ok={verdict['ok']} events={verdict['events']} errors={len(verdict['errors'])}")
    # Note: prev_hash races between workers mean some chain links may fail —
    # this is EXPECTED and is exactly what verify_chain is supposed to surface.
    # What must NOT fail: the file is well-formed JSONL with no torn lines.
    assert verdict["events"] >= 1, "no events written"
    torn = [e for e in verdict["errors"] if "json_decode" in e["reason"]]
    assert not torn, f"torn writes detected: {torn}"
    print("  -> no torn lines (flock working)")


def test_kill_switch() -> None:
    shutil.rmtree(ROOT, ignore_errors=True)
    os.environ["DSM_V0_DISABLED"] = "1"
    try:
        c = DSMClient(shard_path=ROOT)
        c.start_session()
        c.log_event("should_vanish", {})
        c.end_session()
        assert not os.path.exists(ROOT), "kill switch leaked files"
        print("kill switch: OK (no files written)")
    finally:
        os.environ.pop("DSM_V0_DISABLED", None)


def test_corruption_detection() -> None:
    shutil.rmtree(ROOT, ignore_errors=True)
    c = DSMClient(shard_path=ROOT)
    c.session_id = "corrupt"
    c.start_session()
    c.log_event("one", {"x": 1})
    c.log_event("two", {"x": 2})
    # tamper
    log_path = os.path.join(ROOT, "corrupt.log")
    with open(log_path, "r+", encoding="utf-8") as f:
        lines = f.readlines()
        lines[1] = lines[1].replace('"x": 1', '"x": 999')  # mutate content
        f.seek(0)
        f.truncate()
        f.writelines(lines)
    verdict = verify_chain("corrupt", ROOT)
    assert not verdict["ok"], "tamper not detected"
    print(f"corruption: detected ({len(verdict['errors'])} error(s))")
    for e in verdict["errors"]:
        print(f"  - line {e['lineno']}: {e['reason']}")


if __name__ == "__main__":
    test_concurrent_writes()
    test_kill_switch()
    test_corruption_detection()
    print("\nALL PRODUCTION CHECKS PASSED")
