#!/usr/bin/env python3
"""Hook: PreToolUse — Claude Code is about to invoke a tool."""
from _dsm_common import read_hook_payload, safe_log


def _truncate(v, limit=1500):
    s = repr(v)
    return s if len(s) <= limit else s[:limit] + f"...<+{len(s)-limit}B>"


def main() -> None:
    payload = read_hook_payload()
    tool_name = payload.get("tool_name") or payload.get("tool") or "unknown"
    tool_input = payload.get("tool_input") or payload.get("input") or {}
    safe_log(
        "tool_exec:call",
        {"tool": tool_name, "input": _truncate(tool_input)},
    )


if __name__ == "__main__":
    main()
