#!/usr/bin/env python3
"""Register devcard's capture hook in Claude Code's settings.json.

Used by both installers: `devcard init` (the serverless card) and install.py
(the legacy Worker). Kept beside the hook so a pipx install carries it.
"""
import json
import os
import shlex
import shutil


MATCHER = "Edit|Write|Bash|PowerShell"
TIMEOUT = 15  # seconds: a cold Python start plus SQLite's 5 s wait for a lock
# What earlier versions registered: 3000 was meant as milliseconds.
OLD_MATCHER, OLD_TIMEOUT = "Edit|Write|Bash", 3000


def write_atomic(path, text):
    """Replace a file in one step, so a crash cannot leave it half-written.

    A symlinked file stays a symlink, and the new file keeps the old one's
    permissions: settings.json can hold secrets in `env`.
    """
    path = os.path.realpath(path)
    tmp = f"{path}.devcard-tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        if os.path.exists(path):
            shutil.copymode(path, tmp)
        f.write(text)
    os.replace(tmp, path)


def write_settings(path, settings):
    write_atomic(path, json.dumps(settings, indent=2, ensure_ascii=False) + "\n")


def is_capture_hook(hook):
    """Whether a hook entry runs devcard's capture, as one command line or with separate `args`."""
    return "devcard_capture" in f"{hook.get('command', '')} {hook.get('args', '')}"


def register_claude_hook(settings_path, command):
    """Add devcard's PostToolUse entry, or repoint the one already there.

    Updating in place matters on a re-run from a different place — a moved
    clone, a new Python: leaving the old entry would keep calling a path that
    no longer exists, and the hook fails silently by design. The defaults of an
    earlier version are upgraded too; anything the user changed is kept.
    """
    settings = {}
    if os.path.exists(settings_path):
        backup = settings_path + ".devcard-backup"
        # Keep the FIRST backup: on a re-run the current file already contains
        # devcard's entry, so overwriting would destroy the only copy of the
        # settings from before devcard ever touched them.
        if not os.path.exists(backup):
            shutil.copy2(settings_path, backup)
        with open(settings_path, encoding="utf-8") as f:
            settings = json.load(f)

    hooks = settings["hooks"] = settings.get("hooks") or {}
    post = hooks["PostToolUse"] = hooks.get("PostToolUse") or []
    before = json.dumps(post)
    status = "registered"
    for entry in post:
        ours = [hook for hook in entry.get("hooks", []) if is_capture_hook(hook)]
        for hook in ours:
            status = "updated"
            if hook.get("args"):
                hook["command"], script = shlex.split(command)
                hook["args"] = [script if "devcard_capture" in str(arg) else arg for arg in hook["args"]]
            else:
                hook["command"] = command
            if hook.get("timeout") == OLD_TIMEOUT:
                hook["timeout"] = TIMEOUT
        # A matcher shared with someone else's hook is not ours to widen.
        if ours and ours == entry.get("hooks") and entry.get("matcher") == OLD_MATCHER:
            entry["matcher"] = MATCHER
    if status == "registered":
        post.append({"matcher": MATCHER, "hooks": [{"type": "command", "command": command, "timeout": TIMEOUT}]})
    elif json.dumps(post) == before:
        return "unchanged"
    os.makedirs(os.path.dirname(settings_path), exist_ok=True)
    write_settings(settings_path, settings)
    return status
