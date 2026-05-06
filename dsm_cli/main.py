"""CLI entry point: ``dsm-claude-code init``.

This module installs the DSM audit-trail hooks into a user project. It does
NOT modify any existing repo file; it only reads the ``claude_hooks``
package data and writes new files under ``<project_dir>``.

Behaviour of ``init`` (in ``project_dir``, default = current working dir):

    1. ensure ``./dsm_logs/`` exists
    2. ensure ``./.dsm/shards/`` exists  (real shard destination used by hooks)
    3. copy every ``claude_hooks/*.py`` from the installed package into
       ``./claude_hooks/``
    4. write ``./.claude/settings.json`` with the same five hook entries as
       the upstream repo, but pointing at the local ``./claude_hooks/`` and
       using ``sys.executable`` so the hooks run with the Python that has
       ``dsm_v0`` installed.
    5. print: ``DSM audit trail active. Run Claude Code to start recording.``
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from importlib import resources
from pathlib import Path
from typing import Optional, Sequence

# The five hook scripts shipped with the package. Order is documentation, not
# logic-bearing — we copy whichever .py files are present in the installed
# claude_hooks package, but require this exact set to exist.
HOOK_FILES: tuple[str, ...] = (
    "_dsm_common.py",
    "on_prompt.py",
    "pre_tool.py",
    "post_tool.py",
    "on_stop.py",
)

SUCCESS_MESSAGE = (
    "DSM audit trail active.\n"
    "Logs are written to:\n"
    "  ./.dsm/shards/\n"
    "(dsm_logs/ is a placeholder for future UX improvements)"
)


def _settings_template(python_exe: str) -> dict:
    """Build the ``.claude/settings.json`` content.

    Mirrors the structure of the in-repo ``.claude/settings.json`` exactly;
    only the command path changes:

        python3 $CLAUDE_PROJECT_DIR/claude_hooks/X.py
            -> <python_exe> $CLAUDE_PROJECT_DIR/claude_hooks/X.py
    """
    def cmd(script: str) -> str:
        return f"{python_exe} $CLAUDE_PROJECT_DIR/claude_hooks/{script}"

    return {
        "hooks": {
            "UserPromptSubmit": [
                {"hooks": [{"type": "command", "command": cmd("on_prompt.py")}]}
            ],
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [{"type": "command", "command": cmd("pre_tool.py")}],
                }
            ],
            "PostToolUse": [
                {
                    "matcher": "*",
                    "hooks": [{"type": "command", "command": cmd("post_tool.py")}],
                }
            ],
            "Stop": [
                {"hooks": [{"type": "command", "command": cmd("on_stop.py")}]}
            ],
            "SubagentStop": [
                {"hooks": [{"type": "command", "command": cmd("on_stop.py")}]}
            ],
        }
    }


def _copy_hooks(target_dir: Path) -> list[Path]:
    """Copy all shipped hooks into ``target_dir``. Returns destination paths.

    Reads the hook scripts via ``importlib.resources`` so this works whether
    the package is installed from a wheel, an editable install, or a source
    checkout. Bytes are read directly (rather than going through
    ``as_file``) so the implementation is robust to namespace packages
    backed by a ``MultiplexedPath``.
    """
    target_dir.mkdir(parents=True, exist_ok=True)
    pkg = resources.files("claude_hooks")
    written: list[Path] = []
    for name in HOOK_FILES:
        ref = pkg / name
        if not ref.is_file():
            raise FileNotFoundError(
                f"dsm-claude-code is broken: hook {name!r} missing from "
                f"the installed claude_hooks package"
            )
        dest = target_dir / name
        dest.write_bytes(ref.read_bytes())
        written.append(dest)
    return written


def init(project_dir: Path, python_exe: Optional[str] = None) -> dict:
    """Initialise the DSM audit trail in ``project_dir``.

    Parameters
    ----------
    project_dir : Path
        Target project root. Will be resolved to an absolute path.
    python_exe : str, optional
        Python interpreter to bake into ``.claude/settings.json``. Defaults
        to ``sys.executable`` (the Python that's running this CLI), so the
        hooks run with the same env that has ``dsm_v0`` installed.

    Returns
    -------
    dict with keys ``project_dir``, ``logs_dir``, ``shards_dir``,
    ``hooks_dir``, ``settings_path``, ``hooks_written`` — useful for tests
    and for callers that want to print a richer report.
    """
    project_dir = Path(project_dir).resolve()
    python_exe = python_exe or sys.executable

    logs_dir = project_dir / "dsm_logs"
    shards_dir = project_dir / ".dsm" / "shards"
    hooks_dir = project_dir / "claude_hooks"
    claude_dir = project_dir / ".claude"
    settings_path = claude_dir / "settings.json"

    # 1. dsm_logs/  (per spec; user-visible "logs landed here" sentinel)
    logs_dir.mkdir(parents=True, exist_ok=True)

    # 2. .dsm/shards/  (real shard destination used by the hooks)
    shards_dir.mkdir(parents=True, exist_ok=True)

    # 3. claude_hooks/*.py
    written = _copy_hooks(hooks_dir)

    # 4. .claude/settings.json
    claude_dir.mkdir(parents=True, exist_ok=True)
    settings = _settings_template(python_exe)
    settings_path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")

    return {
        "project_dir": project_dir,
        "logs_dir": logs_dir,
        "shards_dir": shards_dir,
        "hooks_dir": hooks_dir,
        "settings_path": settings_path,
        "hooks_written": [p.name for p in written],
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="dsm-claude-code",
        description=(
            "DSM audit trail for Claude Code: hook-native, append-only, "
            "hash-chained event log."
        ),
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_init = sub.add_parser(
        "init",
        help="Install DSM hooks and settings into the current project.",
        description=(
            "Initialise the DSM audit trail in the target project directory: "
            "create dsm_logs/ and .dsm/shards/, copy claude_hooks/*.py from "
            "the installed package, and write .claude/settings.json with "
            "matching hook registrations."
        ),
    )
    p_init.add_argument(
        "--dir",
        default=".",
        help="Target project directory (default: current working directory).",
    )

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.cmd == "init":
        try:
            init(Path(args.dir))
        except Exception as exc:  # surface the failure cleanly
            print(f"dsm-claude-code: init failed: {exc}", file=sys.stderr)
            return 1
        print(SUCCESS_MESSAGE)
        return 0

    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
