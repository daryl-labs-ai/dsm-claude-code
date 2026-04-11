import os
import time
import uuid

from .hashing import compute_hash
from .storage import append_event, load_last_hash


def _disabled() -> bool:
    return os.environ.get("DSM_V0_DISABLED") == "1"


class DSMClient:
    def __init__(self, shard_path: str = ".dsm/shards"):
        self.session_id: str = str(uuid.uuid4())
        self.prev_hash: str = "GENESIS"
        self.shard_path: str = shard_path
        self.disabled: bool = _disabled()

    def start_session(self) -> None:
        if self.disabled:
            return
        self.prev_hash = load_last_hash(self.session_id, self.shard_path) or "GENESIS"
        self.log_event("session_start", {"msg": "session started"})

    def log_event(self, event_type: str, content) -> None:
        if self.disabled:
            return
        event = {
            "session_id": self.session_id,
            "timestamp": time.time(),
            "event_type": event_type,
            "content": content,
            "prev_hash": self.prev_hash,
        }
        event_hash = compute_hash(event)
        event["hash"] = event_hash
        append_event(self.session_id, event, self.shard_path)
        self.prev_hash = event_hash

    def end_session(self) -> None:
        if self.disabled:
            return
        self.log_event("session_end", {"msg": "session ended"})
