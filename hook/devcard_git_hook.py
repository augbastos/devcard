#!/usr/bin/env python3
"""devcard git post-commit hook — agent-agnostic capture.

Runs after every `git commit` in a repo where it's installed. Reads the real
diff stats of the commit (git numstat) and records one event per language
plus one commit event, into the same local SQLite + sync pipeline the
Claude Code hook uses. Works with any coding agent (Codex, local models,
Cursor, plain typing) because it hooks git itself, not the agent.

Never blocks or fails a commit: every error is swallowed and logged.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import devcard_lib as lib

MODE_PATH = os.path.normpath(os.path.expanduser("~/.claude/devcard/mode"))


def capture_mode():
    return lib.capture_mode(MODE_PATH)


def _git(repo_dir, *args, check=False):
    # Bytes, not text: decoding with the machine's locale changes the counts.
    return subprocess.run(["git", "-C", repo_dir, *args], capture_output=True, check=check)


def head_parents(repo_dir):
    """Parent commit ids of HEAD, or None if HEAD cannot be resolved.

    `[]` means HEAD is the repository's first commit; two or more entries mean
    it is a merge.
    """
    out = _git(repo_dir, "rev-list", "--parents", "-n", "1", "HEAD")
    if out.returncode != 0:
        return None
    parts = out.stdout.split()
    return [part.decode("ascii") for part in parts[1:]] if parts else None


def _diff_of_head(repo_dir, *output):
    """HEAD's diff against its single parent, or its whole tree if it has none.

    `diff-tree` is plumbing: unlike `git diff` it ignores the user's color,
    prefix and pager settings. A merge is never routed here — see `collect`.
    """
    return _git(repo_dir, "diff-tree", "-r", "-M", "--root", "--no-commit-id",
                "--no-ext-diff", "--no-textconv", *output, "HEAD", check=True).stdout


def numstat_for_head(repo_dir):
    """Return list of (added, removed, path) for HEAD's diff."""
    rows = []
    # `-z` leaves paths unquoted and writes a rename as an empty path followed
    # by the old and the new one.
    fields = iter(_diff_of_head(repo_dir, "--numstat", "-z").split(b"\0"))
    for field in fields:
        if not field:
            continue
        added, removed, path = field.split(b"\t", 2)
        if not path:
            next(fields)
            path = next(fields)
        if added == b"-" or removed == b"-":
            continue  # binary file
        rows.append((int(added), int(removed), path.decode("utf-8", "replace")))
    return rows


def added_bytes_per_language(repo_dir):
    """Sum the byte length of added lines in HEAD's diff, grouped by language."""
    per_lang = {}
    current_lang = None
    in_hunk = False
    for line in _diff_of_head(repo_dir, "-p", "--unified=0").split(b"\n"):
        if line.startswith(b"diff --git "):
            # New file section. Resetting matters: a deletion's header is
            # `+++ /dev/null`, which names no language, so the previous file's
            # would otherwise keep collecting the next one's added bytes.
            current_lang = None
            in_hunk = False
        elif line.startswith(b"@@"):
            in_hunk = True
        elif not in_hunk:
            if line.startswith(b"+++ "):
                # Git quotes unusual paths and ends one that has spaces with a tab.
                current_lang = lib.language_for_path(line[4:].strip(b'"\t').decode("utf-8", "replace"))
        elif line.startswith(b"+") and current_lang:
            per_lang[current_lang] = per_lang.get(current_lang, 0) + len(line[1:].rstrip(b"\r"))
    return per_lang


def collect(repo_dir, parents):
    """Per-language (added, removed) lines and added bytes for HEAD.

    Merge commits contribute a commit and nothing else, so this returns empty
    maps for them.

    `git diff <first-parent> HEAD` on a merge reports every line the merged
    branch brought in — lines this hook already recorded when each of those
    commits was made. Counting them again inflated the card by the whole size
    of every branch ever merged. `git diff-tree --cc` on a clean merge is
    empty, which is the same statement: a merge introduces no content of its
    own. A merge that resolves conflicts by hand can introduce genuinely new
    lines; those are not counted either, which under-reports by a few lines
    rather than over-reporting by a whole branch. See docs/counting.md.

    (Most merges never reach this hook: git runs `post-merge`, not
    `post-commit`, when it creates the merge commit itself. The ones that do
    arrive here are `--no-commit` merges and conflict resolutions, which the
    user finishes with an explicit `git commit`.)
    """
    if parents is None or len(parents) >= 2:
        return {}, {}

    per_language = {}
    for added, removed, path in numstat_for_head(repo_dir):
        language = lib.language_for_path(path)
        if not language:
            continue
        la, lr = per_language.get(language, (0, 0))
        per_language[language] = (la + added, lr + removed)
    return per_language, added_bytes_per_language(repo_dir)


def main():
    try:
        # A machine in "claude" mode captures edits live; recording the commit
        # diff too would double-count the same lines.
        if capture_mode() not in (None, "git"):
            return

        top = _git(os.getcwd(), "rev-parse", "--show-toplevel")
        if top.returncode != 0:
            return
        project_key = top.stdout.decode("utf-8", "replace").strip()

        parents = head_parents(project_key)
        if parents is None:
            return

        import time

        now = int(time.time())
        per_language, lang_bytes = collect(project_key, parents)

        conn = lib.init_db()
        try:
            for language, (la, lr) in per_language.items():
                lib.insert_event(conn, {
                    # `diff`, not `edit`: this row is a per-commit, per-language
                    # aggregate, not one agent edit. Sharing the `edit` type
                    # made "code edits" mean two different things depending on
                    # which capture mode wrote the row.
                    "ts": now, "language": language, "lines_added": la,
                    "lines_removed": lr, "bytes_added": lang_bytes.get(language, 0),
                    "event_type": "diff", "project_key": project_key, "agent": "git",
                })
            lib.insert_event(conn, {
                "ts": now, "language": None, "lines_added": 0,
                "lines_removed": 0, "bytes_added": 0,
                "event_type": "commit", "project_key": project_key, "agent": "git",
            })
            # A full drain, not one batch. The installed hook line runs this
            # script in the background (`&`), so the commit never waits on the
            # network — and nothing else ever sends in git mode, so draining a
            # single 50-event batch per commit let an offline backlog trail
            # behind indefinitely.
            lib.sync_pending(conn)
        finally:
            conn.close()
        lib.auto_publish()
    except Exception as exc:
        lib.log_error(f"git hook failed: {exc}")


if __name__ == "__main__":
    main()
    sys.exit(0)
