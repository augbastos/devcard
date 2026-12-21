# devcard — notes for coding agents

An embeddable SVG card built from real coding activity. A local Python hook
captures events into SQLite. The `devcard` package folds them into per-machine
aggregates, renders the card on the machine, and commits it to the orphan branch
`devcard-data` of a public repository the user owns. Public repository, MIT.

```
Claude Code PostToolUse hook ─┐                                   ┌─ machines/<source_id>.json (this machine only)
                              ├─> local SQLite ─> devcard publish ┤  + every other machine's file, merged
git post-commit hook ─────────┘   (offline-first)  (≤ 1 per 15 min) └─> card.svg, card-dark.svg ─> one commit on devcard-data
```

The Cloudflare Worker that used to draw the card was removed from the repository.
The hook can still sync to one that is already deployed (`worker-url` in
`~/.claude/devcard/`), only with all required category grants; partial consent
holds those events locally. Do not break that sync.

This file holds what stays true. What changed and when belongs in `CHANGELOG.md`,
commits and pull requests — not here.

## Where things are

| Path | What |
|---|---|
| `hook/devcard_lib.py` | Local schema, event parsing, identity (`source_id`), sync. The core of the client. |
| `hook/devcard_capture.py` | Claude Code hook entrypoint. Hot path: parse, insert, maybe spawn the syncer. |
| `hook/devcard_sync.py` | Detached syncer: drains, then drains once more when the throttle window closes. |
| `hook/devcard_git_hook.py`, `hook/install_git_hook.py` | git mode: per-commit capture, and its installer. |
| `hook/install_claude_hook.py` | Registers the capture hook in Claude Code's settings.json. |
| `devcard/data.py` | Per-machine aggregate from the local SQLite, merge across machines, heatmap/streak. |
| `devcard/render.py`, `svg.py`, `themes.py`, `strings.py`, `jsfmt.py` | Pure renderers. |
| `hook/devcard_activity.py` | Per-agent attribution helpers and active-time estimate from event gaps. |
| `hook/devcard_usage.py` | Tokens and API-equivalent cost from local Claude Code / Codex logs; price table in `devcard/prices.json`. |
| `devcard/serve.py`, `devcard/dashboard/` | `devcard serve`: read-only local dashboard on 127.0.0.1. |
| `devcard/publish.py` | `render`/`publish`: git plumbing in a private bare repo, debounce, lease, avatar cache. |
| `devcard/cli.py`, `config.py` | `devcard init/render/publish/status`; `~/.claude/devcard/config.json`. |
| `pyproject.toml` | `pipx install git+https://github.com/augbastos/devcard`. Ships `devcard/` plus the hook modules as top-level modules. |
| `tests/` | The package's suite; `tests/golden/` holds the reference SVGs and the events behind them. |
| `docs/` | Counting rules, privacy and security, limitations, the serverless guide. |

## Commands

```bash
python -m unittest discover -s hook -p "test_*.py"   # hook and git integration
python -m unittest discover -s tests -t .             # devcard package (golden SVGs, publish, init)
pipx run ruff==0.16.7 check .                         # lint (rules in ruff.toml)
python -m devcard --help                              # the CLI from a checkout
python scripts/regenerate_goldens.py                  # rewrite the golden SVGs, on purpose only
```

The Python floor is `MIN_PYTHON` in `devcard/cli.py`. Tests fail if CI's matrix,
the README, `ruff.toml`'s target version or `pyproject.toml` disagree.

## Invariants — never break these

- **No project name, path, file name or code content reaches a Worker, the card or
  the `devcard-data` branch.** The sync payload and a machine file are both SQL
  projections without `project_key`.
  Tests assert this on the serialized bytes. Any new field must keep it true.
- **The renderer matches the golden SVGs** in `tests/golden/`, checked by
  `tests/test_golden.py`. Regenerate on purpose — never edit a golden file by hand.
- **A machine updates its own `machines/<source_id>.json`.** Others' valid files are
  carried over byte for byte when they match the current consent allowlist;
  revocation scrubs denied fields across machines. The push is a `--force-with-lease` against the
  commit that was read. Counts are summed across machines; `repo_count` is the
  maximum, never the sum.
- **Publishing never uses the user's git identity or global config**, and never
  creates repositories, gists or any branch but `devcard-data`.
- **`INGEST_TOKEN` is never printed, logged, committed or put in a URL or body.**
  It lives in `~/.claude/devcard/token` or `DEVCARD_INGEST_TOKEN`. Read it into a
  variable; never echo it.
- **Event identity is `(source_id, client_event_id)`**, never the rowid alone.
  `source_id` is random (`secrets.token_hex`) — never derived from hostname,
  username, MAC or a path. It namespaces the rowids of one `events.db`, so a
  newly created database retires it; keeping it would put restarted rowids on
  keys a Worker already holds, which discards them as duplicates.
- **The namespace belongs to the event.** A local row keeps the `source_id` it was
  stamped with forever; one batch may mix `legacy` and the current id. Re-sending
  a backlog under a new id double-counts, so do not "simplify" this into a
  per-batch field.
- **No source id, or no Worker URL, means send nothing.** Never fall back to
  `legacy` or to a default endpoint. Events wait and are retried.
- **`edit`/`write` and `diff` are different units.** One agent tool call vs. one
  per-commit, per-language aggregate. Never sum them into "code edits".
- **Capture modes are exclusive per machine** (`~/.claude/devcard/mode`). Both at
  once counts the same lines twice.
- **Every dynamic string in SVG or embed HTML goes through `escape_xml`.** The card
  is strict XML: HTML entities such as `&middot;` break it.
- **Hooks never block or fail the tool or the commit.** Errors go to
  `~/.claude/devcard/errors.log`; missing-config failures are throttled to one
  line an hour.

## Rules for tests

- **A test must never touch `~/.claude/devcard/`.** Redirect `DB_PATH`,
  `ERROR_LOG_PATH`, `SOURCE_ID_PATH`, `GITHUB_CACHE_PATH`, `CONFIG_PATH` (and for
  the package, `devcard.config.HOME` — `tests/helpers.Home` does all of it), and set
  `WORKER_INGEST_URL`/`INGEST_TOKEN` to stand-ins. Paths are read from the module
  at call time for exactly this reason — do not turn them back into default
  arguments, which bind at import and make patching a no-op.
- git behaviour is tested against real temporary repositories, not mocks.
- Publishing is tested against temporary local bare repositories only. Package
  tests stub the GitHub API repo count and the avatar download; a subprocess test
  strips `GH_*`/`GITHUB_*` tokens from its environment.

## Gotchas

- Hooks fail silently by design — debugging starts at `~/.claude/devcard/errors.log`.
- Cloudflare's edge rejects urllib's default User-Agent; the hook sends
  `devcard-hook/1.0`.
- `git rev-parse --git-path hooks/post-commit` answers relative to the directory
  it ran in. Join it onto that directory, not the process cwd.
- `repo_count` defaults to public GitHub repositories through local `gh`.
  Private repositories and the local-root fallback require `repo_count_private`
  consent. Legacy combined caches cannot supply the public count. The raw
  count of recorded working directories is never published.
- Opening the hook database when it does not exist yet retires `source_id`
  (`init_db`). Read the machine id only after the database is open, or the first
  publish names a file that the next publish abandons.
- git exports `GIT_DIR`, `GIT_INDEX_FILE` and friends to hooks. A publish started
  from the post-commit hook inherits them, so `publish._Repo` strips them
  (`REPO_ENV_VARS`) — otherwise its commands land in the user's project.
- The hooks run as `python -S <dir>/<hook>.py`: no site-packages, only the
  script's directory on `sys.path`. That is why pyproject installs the hook
  modules next to the `devcard` package, and why `lib.auto_publish` falls back
  to the parent directory in a checkout.
- An SVG inside `<img>` receives no pointer events, and GitHub strips every
  element that could carry them — hence the split card and
  `docs/hover-in-a-readme.md`.

## Repository rules

- `main` is protected: pull request, squash merge, required checks (`Safety`,
  `CI passed`). No direct pushes, no force pushes.
- Every pull request carries an AI-use disclosure: tick the AI-use box in the
  template. Disclosure goes only through the template checkbox, never a commit trailer.
- Actions are pinned by commit SHA with the version in a comment; keep it that way.
- Never commit `worker/` (a clone from before it was removed may still hold a
  deployment's config), `.dev.vars*`, `.env*`, `*.db` or `docs/superpowers/`.
- Prefer existing tools and platform features over custom code, and keep the
  architecture above: no framework, no extra services, no second database.

Agent/usage publication requires the corresponding consent category. Agent
consent includes `active_minutes`; usage keeps daily agent/model-family buckets
and Decimal cost sums. Card lines additionally require `card.show_agents` or
`card.show_usage`; display settings alone never authorize machine JSON.
