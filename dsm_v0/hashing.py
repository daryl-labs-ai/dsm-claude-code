import hashlib
import json


def compute_hash(event):
    canonical = json.dumps(
        {
            "session_id": event["session_id"],
            "timestamp": event["timestamp"],
            "event_type": event["event_type"],
            "content": event["content"],
            "prev_hash": event["prev_hash"],
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode()).hexdigest()
