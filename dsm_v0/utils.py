"""Small helpers — kept intentionally minimal for V0."""
import os


def shard_file_for(session_id, base_path=".dsm/shards"):
    return os.path.join(base_path, f"{session_id}.log")
