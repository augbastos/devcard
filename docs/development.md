# Development and CI

## Running the tests

```bash
python scripts/run_tests.py                            # all Python modules, parallel processes
python -m unittest discover -s hook -p "test_*.py"    # hook, git integration, installer
python -m unittest discover -s tests -t .              # devcard package: renderer, publish, init
pipx run ruff==0.16.7 check .                          # Python lint (rules in ruff.toml)
```

devcard is standard library only, so there is nothing to install for it
(on Windows, `pip install tzdata` for the tests that render in a fixed timezone).
`python -m devcard ...` runs the command line from a checkout.

CI runs the Python modules in separate processes, up to the CPU count in the
same job. The runner cuts a large module into slices, each in its own process, and on
Windows, where starting git is slow, three jobs share the suite (`--part 1/3` to
`--part 3/3`). Each module keeps its existing fixtures and assertions; temporary
repositories and databases are independent, HTTP tests use ephemeral ports,
and process-local mocks cannot leak into another module. The runner prints
per-process elapsed time and fails if any process fails or cannot start. Use
`python scripts/run_tests.py --jobs 1` for a sequential timing comparison.
`CI passed` aggregates all CI jobs. Dependency
caches use the pinned CI requirements; only
superseded pull-request runs are cancelled.

## Golden files

`tests/golden/` holds 46 reference SVGs, and `tests/golden/fixtures.json` the
events and variants behind them. `tests/test_golden.py` loads the events into a
real hook database, renders every variant with the clock pinned, and compares
(normalising whitespace).

After a deliberate renderer change, rewrite them from the repository root and
commit them with it:

```bash
python scripts/regenerate_goldens.py    # every SVG, plus the hashes of the opt-in lines
```

The Python suite builds throwaway git repositories and runs real `git` against
them — the merge and hook-installation behaviour it pins is behaviour of git,
which a mock would only have agreed with. Publishing uses temporary bare
repositories; hook integration covers merges, worktrees, `core.hooksPath`,
husky and paths with spaces.

The oldest supported Python is `MIN_PYTHON` in `devcard/cli.py`. A test fails if
`pyproject.toml`, `ruff.toml`, the README or CI's matrix disagree.

## What CI checks

| Workflow | Check | Why it exists |
|---|---|---|
| `CI` | `Safety` | Scans PR commits and checks critical paths using the base revision's policy. |
| `CI` | `Hooks (Ubuntu, Python 3.11)`, `Hooks (Ubuntu, Python 3.14)`, `Hooks (Windows, Python 3.11, part 1 of 3)` and the other Windows parts for 3.11 and 3.14 | Hook, installer and package suites across the supported matrix. |
| `CI` | `Package (pipx)` | Installs the package, renders a card and imports the hook modules with `python -S`. |
| `CI` | `Lint` | Ruff correctness rules and bugbear. |
| `CI` | `Secrets scan` | Gitleaks over the whole history. |
| `CI` | `Dependency review` | Rejects PR dependencies with known vulnerabilities of moderate severity or higher. |
| `CI` | `Owner approval` | Runs only when Safety leaves the change to the owner. |
| `CI` | `CI passed` | Requires every CI job to succeed. Only Safety and Dependency review may skip outside pull requests, and Owner approval when nobody asks for it. |
| `CodeQL` | `codeql (actions)`, `codeql (javascript-typescript)`, `codeql (python)` | Static analysis, kept in a separate workflow. |

Configure required checks as **`Safety` and `CI passed`** after the new checks
exist on the default branch. Retire the previous check requirements during
that migration; changing requirements before the new checks exist blocks PRs.
The weekly security schedule is preserved.

Safety executes the base revision's `.github/scripts/safety.sh`. The initial
migration uses the PR copy only when the base has no script yet. Changes to
the script, `.github/safety-critical.txt` or `.github/workflows/ci.yml` require
owner review: once the other jobs pass, `Owner approval` waits in the
`owner-approval` environment, and `CI passed` waits for it. A Dependabot update
that only moves actions to official release commits does not wait. Optional
critical-path rules are read from the base revision; API failures fail the check.

How the workflows are kept safe:

- every `uses:` is a full commit SHA, with the release in a comment, and
  Dependabot updates both;
- the default token is read-only; a job asks for exactly the scope it uses;
- `persist-credentials: false` on every checkout;
- nothing from a pull request is interpolated into a shell script — values reach
  `run:` through environment variables;
- no job holding a write token runs contributor code: `codeql` checks it out
  only to analyse it, without building (`build-mode: none`).

## The README card block

The README embeds the maintainer's card as a single image. `devcard publish`
refreshes that image on the maintainer's machine, so the README itself does not
change. For per-language tooltips, see [docs/hover-in-a-readme.md](hover-in-a-readme.md).
