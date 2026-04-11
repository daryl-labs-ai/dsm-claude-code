#!/usr/bin/env python3
"""Hook: PostToolUse — a tool invocation just finished."""
from _dsm_common import read_hook_payload, safe_log


def _truncate(v, limit=1500):
    s = repr(v)
    return s if len(s) <= limit else s[:limit] + f"...<+{len(s)-limit}B>"


def main() -> None:
    payload = read_hook_payload()
    tool_name = payload.get("tool_name") or payload.get("tool") or "unknown"
    tool_input = payload.get("tool_input") or payload.get("input") or {}
    tool_response = payload.get("tool_response") or payload.get("output") or {}
    error = payload.get("error")

    if error:
        safe_log("error", {"tool": tool_name, "error": _truncate(error), "input": _truncate(tool_input)})
    else:
        safe_log(
            "tool_exec:return",
            {"tool": tool_name, "input": _truncate(tool_input), "output": _truncate(tool_response)},
        )


if __name__ == "__main__":
    main()
