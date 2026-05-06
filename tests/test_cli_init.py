"""Tests for ``dsm_cli.main.init`` and the ``dsm-claude-code init`` CLI.

Style and runner match the rest of the test suite (stdlib unittest + a
``__main__`` block that runs ``unittest.main()``). The kernel and the hook
scripts are NOT touched.
"""

from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

# Make the repo importable when this file is run directly as
# ``python -m tests.test_cli_init`` from a source checkout.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from dsm_cli.main import HOOK_FILES, SUCCESS_MESSAGE, init, main  # noqa: E402


class InitFunctionTests(unittest.TestCase):
    """Direct calls to ``dsm_cli.main.init``."""

    def test_creates_expected_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            result = init(project, python_exe="/usr/bin/python3")

            # 1. dsm_logs/ exists
            self.assertTrue(
                (project / "dsm_logs").is_dir(),
                "dsm_logs/ must be created",
            )

            # 2. .dsm/shards/ exists (real shard destination used by hooks)
            self.assertTrue(
                (project / ".dsm" / "shards").is_dir(),
                ".dsm/shards/ must be created",
            )

            # 3. claude_hooks/*.py copied (5 files)
            hooks_dir = project / "claude_hooks"
            self.assertTrue(hooks_dir.is_dir(), "claude_hooks/ must be created")
            for name in HOOK_FILES:
                self.assertTrue(
                    (hooks_dir / name).is_file(),
                    f"missing hook: {name}",
                )
            self.assertEqual(
                sorted(p.name for p in hooks_dir.iterdir()),
                sorted(HOOK_FILES),
                "claude_hooks/ should contain exactly the shipped hooks",
            )
            self.assertEqual(set(result["hooks_written"]), set(HOOK_FILES))

            # 4. .claude/settings.json well-formed and references local hooks
            settings_path = project / ".claude" / "settings.json"
            self.assertTrue(settings_path.is_file())
            settings = json.loads(settings_path.read_text())
            self.assertIn("hooks", settings)

            expected_events = {
                "UserPromptSubmit",
                "PreToolUse",
                "PostToolUse",
                "Stop",
                "SubagentStop",
            }
            self.assertEqual(set(settings["hooks"].keys()), expected_events)

            for event_name, entries in settings["hooks"].items():
                self.assertIsInstance(entries, list)
                self.assertTrue(entries, f"{event_name} entries empty")
                for entry in entries:
                    for hook in entry["hooks"]:
                        cmd = hook["command"]
                        self.assertIn("$CLAUDE_PROJECT_DIR/claude_hooks/", cmd)
                        self.assertIn("/usr/bin/python3", cmd)

            # PreToolUse and PostToolUse keep the wildcard matcher
            for event in ("PreToolUse", "PostToolUse"):
                for entry in settings["hooks"][event]:
                    self.assertEqual(entry.get("matcher"), "*")

    def test_idempotent(self):
        """Running init twice on the same dir is a no-op (no error, same state)."""
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            init(project, python_exe="/usr/bin/python3")
            # second pass must not raise; files should still exist
            init(project, python_exe="/usr/bin/python3")
            for name in HOOK_FILES:
                self.assertTrue((project / "claude_hooks" / name).is_file())
            self.assertTrue((project / ".claude" / "settings.json").is_file())

    def test_uses_sys_executable_by_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            init(Path(tmp))
            settings = json.loads(
                (Path(tmp) / ".claude" / "settings.json").read_text()
            )
            cmd = settings["hooks"]["UserPromptSubmit"][0]["hooks"][0]["command"]
            self.assertTrue(
                cmd.startswith(sys.executable + " "),
                f"settings.json should bake sys.executable into hook command, got: {cmd}",
            )


class CliEntryPointTests(unittest.TestCase):
    """Cover the argparse layer (``dsm_cli.main.main``)."""

    def test_main_init_returns_zero_and_prints_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = main(["init", "--dir", tmp])
            self.assertEqual(rc, 0)
            self.assertEqual(buf.getvalue().strip(), SUCCESS_MESSAGE)
            self.assertTrue((Path(tmp) / "dsm_logs").is_dir())
            self.assertTrue((Path(tmp) / ".dsm" / "shards").is_dir())
            self.assertTrue((Path(tmp) / "claude_hooks").is_dir())
            self.assertTrue((Path(tmp) / ".claude" / "settings.json").is_file())

    def test_main_init_default_dir_is_cwd(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = os.getcwd()
            try:
                os.chdir(tmp)
                buf = io.StringIO()
                with redirect_stdout(buf):
                    rc = main(["init"])
                self.assertEqual(rc, 0)
                self.assertTrue((Path(tmp) / "dsm_logs").is_dir())
                self.assertTrue((Path(tmp) / "claude_hooks").is_dir())
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
