"""Tests for install_claude_hook.py and for the optional sync endpoint's configuration."""
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import install_claude_hook as install  # noqa: E402


class TestRegisterClaudeHook(unittest.TestCase):
    CMD = '"/usr/bin/python3" "/src/devcard/hook/devcard_capture.py"'

    def _settings(self, tmp, content=None):
        path = os.path.join(tmp, ".claude", "settings.json")
        if content is not None:
            os.makedirs(os.path.dirname(path))
            with open(path, "w", encoding="utf-8") as f:
                json.dump(content, f)
        return path

    def _entries(self, path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)["hooks"]["PostToolUse"]

    def test_registers_into_a_missing_settings_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp)
            self.assertEqual(install.register_claude_hook(path, self.CMD), "registered")
            self.assertEqual(self._entries(path)[0]["hooks"][0]["command"], self.CMD)

    def test_keeps_other_hooks_and_settings(self):
        other = {"matcher": "Bash", "hooks": [{"type": "command", "command": "lint"}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp, {"model": "x", "hooks": {"PostToolUse": [other]}})
            install.register_claude_hook(path, self.CMD)
            with open(path, encoding="utf-8") as f:
                settings = json.load(f)
            self.assertEqual(settings["model"], "x")
            self.assertEqual(settings["hooks"]["PostToolUse"][0], other)
            self.assertEqual(len(settings["hooks"]["PostToolUse"]), 2)

    def test_a_second_run_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp, {})
            install.register_claude_hook(path, self.CMD)
            with open(path, encoding="utf-8") as f:
                before = f.read()
            self.assertEqual(install.register_claude_hook(path, self.CMD), "unchanged")
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), before)

    def test_a_moved_clone_repoints_the_entry_instead_of_adding_one(self):
        # The old path would otherwise stay registered and fail silently.
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp, {})
            install.register_claude_hook(path, '"python" "/old/place/hook/devcard_capture.py"')
            self.assertEqual(install.register_claude_hook(path, self.CMD), "updated")
            entries = self._entries(path)
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["hooks"][0]["command"], self.CMD)

    def test_an_entry_from_an_older_devcard_is_upgraded(self):
        # Claude Code reads `timeout` in seconds: 3000 let a stuck hook hold a
        # tool call for 50 minutes. The old matcher missed the PowerShell tool.
        old = {"matcher": "Edit|Write|Bash", "hooks": [{"type": "command", "command": self.CMD, "timeout": 3000}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp, {"hooks": {"PostToolUse": [old]}})
            self.assertEqual(install.register_claude_hook(path, self.CMD), "updated")
            upgraded = self._entries(path)
            fresh = os.path.join(tmp, "fresh.json")
            install.register_claude_hook(fresh, self.CMD)
            self.assertEqual(upgraded, self._entries(fresh))
            self.assertIn("PowerShell", upgraded[0]["matcher"].split("|"))
            self.assertLessEqual(upgraded[0]["hooks"][0]["timeout"], 60)

    def test_choices_the_user_made_in_our_entry_are_kept(self):
        custom = {"matcher": "Edit", "hooks": [{"type": "command", "command": self.CMD, "timeout": 7}]}
        shared = {"matcher": "Edit|Write|Bash", "hooks": [
            {"type": "command", "command": self.CMD, "timeout": 7}, {"type": "command", "command": "lint"}]}
        for entry in (custom, shared):
            with tempfile.TemporaryDirectory() as tmp:
                path = self._settings(tmp, {"hooks": {"PostToolUse": [entry]}})
                self.assertEqual(install.register_claude_hook(path, self.CMD), "unchanged")
                self.assertEqual(self._entries(path), [entry])

    def test_an_entry_with_separate_args_is_repointed_not_duplicated(self):
        # A second entry would count every edit twice.
        entry = {"matcher": "Edit|Write|Bash", "hooks": [
            {"type": "command", "command": "/old/python", "args": ["-S", "/old/devcard_capture.py"], "async": True}]}
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp, {"hooks": {"PostToolUse": [entry]}})
            self.assertEqual(install.register_claude_hook(path, self.CMD), "updated")
            self.assertEqual(self._entries(path), [{"matcher": "Edit|Write|Bash|PowerShell", "hooks": [
                {"type": "command", "command": "/usr/bin/python3",
                 "args": ["-S", "/src/devcard/hook/devcard_capture.py"], "async": True}]}])
            self.assertEqual(install.register_claude_hook(path, self.CMD), "unchanged")

    def test_empty_hook_sections_and_non_ascii_settings_survive(self):
        for hooks in (None, {}, {"PostToolUse": None}):
            with tempfile.TemporaryDirectory() as tmp:
                path = self._settings(tmp, {"statusLine": "ação", "hooks": hooks})
                self.assertEqual(install.register_claude_hook(path, self.CMD), "registered")
                self.assertEqual(len(self._entries(path)), 1)
                with open(path, encoding="utf-8") as f:
                    self.assertIn("ação", f.read())

    @unittest.skipIf(os.name == "nt", "symlinks and permission bits are POSIX here")
    def test_a_symlinked_private_settings_file_stays_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            real = self._settings(tmp, {})
            os.chmod(real, 0o600)
            link = os.path.join(tmp, "link.json")
            os.symlink(real, link)
            install.register_claude_hook(link, self.CMD)
            self.assertTrue(os.path.islink(link))
            self.assertEqual(len(self._entries(real)), 1)
            self.assertEqual(os.stat(real).st_mode & 0o777, 0o600)

    def test_keeps_the_first_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self._settings(tmp, {"original": True})
            install.register_claude_hook(path, '"python" "/a/devcard_capture.py"')
            install.register_claude_hook(path, self.CMD)
            with open(path + ".devcard-backup", encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"original": True})


class TestWorkerUrlConfig(unittest.TestCase):
    """The hook's endpoint is local config, and there is no built-in fallback."""

    def test_env_var_wins(self):
        import devcard_lib as lib
        with mock.patch.dict(os.environ, {"DEVCARD_WORKER_URL": "https://env.example/ingest"}):
            self.assertEqual(lib._load_worker_url(), "https://env.example/ingest")

    def test_config_file_is_used_when_there_is_no_env_var(self):
        import devcard_lib as lib
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "worker-url")
            with open(path, "w", encoding="utf-8") as f:
                f.write("https://file.example/ingest\n")
            with mock.patch.dict(os.environ, {"DEVCARD_WORKER_URL": ""}), \
                    mock.patch.object(lib, "WORKER_URL_PATH", path):
                self.assertEqual(lib._load_worker_url(), "https://file.example/ingest")

    def test_unconfigured_means_empty_not_somebody_elses_worker(self):
        import devcard_lib as lib
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"DEVCARD_WORKER_URL": ""}), \
                    mock.patch.object(lib, "WORKER_URL_PATH", os.path.join(tmp, "absent")):
                self.assertEqual(lib._load_worker_url(), "")


if __name__ == "__main__":
    unittest.main()
