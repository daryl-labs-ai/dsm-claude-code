"""dsm-claude-code CLI — bootstraps the DSM audit trail in a user project.

This package only exposes a thin command-line interface. It does not modify
or wrap the kernel (``dsm_v0``) or the hook scripts (``claude_hooks``); it
only copies the hook scripts into the user's project and writes a matching
``.claude/settings.json``.
"""

__version__ = "0.1.0"
