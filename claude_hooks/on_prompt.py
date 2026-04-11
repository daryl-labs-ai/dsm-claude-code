#!/usr/bin/env python3
"""Hook: UserPromptSubmit — user sent a new prompt to Claude Code."""
from _dsm_common import read_hook_payload, safe_log


def main() -> None:
    payload = read_hook_payload()
    prompt = payload.get("prompt") or payload.get("user_prompt") or ""
    safe_log("user_prompt", {"text": prompt[:4000], "raw_keys": list(payload.keys())})


if __name__ == "__main__":
    main()
