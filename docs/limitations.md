# Known limitations

Stated rather than hidden. Each of these is a decision or a real gap, not a
to-do list.

- **Active time is an event-based estimate, not editor or wall-clock time.**
  Sessions use a 15-minute idle threshold and 2-minute tail. Concurrent agents
  and machine totals add independently, so summed hours can exceed elapsed time.
- **Usage estimates depend on available transcripts and bundled rates.**
  Unknown prices show “—”; a partially priced total is not displayed as a
  complete estimate. Restart the dashboard to scan newer logs. Machine merges
  sum usage and cannot deduplicate transcripts copied across machines.
  [Counting and pricing details](usage-and-cost.md).

- **Squash merges can double-count** in `git` mode if the squashed branch's own
  commits were captured on the same machine. A squash commit is
  indistinguishable from hand-written work — see
  [what the numbers mean](counting.md#merge-commits).
- **`git commit --amend` double-counts** in `git` mode: `post-commit` runs
  again and the amended commit's whole diff is read a second time. `claude`
  mode does filter it.
- **`git rebase` and `git cherry-pick` double-count** in `git` mode when the
  commits they copy were captured on the same machine: `post-commit` runs again
  for each copy. `git rebase --apply` does not run it.
- **A client that commits without invoking git never fires the hook.** `git`
  mode hooks git's own `post-commit`, so a GUI built on libgit2 commits
  silently and the card stays flat.
- **The two capture modes are exclusive per machine.** Running both would count
  the same lines twice; `~/.claude/devcard/mode` is what keeps the git hook
  quiet on a Claude Code machine.
- **The serverless card is near-live, not live**: up to 15 minutes between
  publishes, then up to 5 minutes of `raw.githubusercontent.com` caching
  (`max-age=300`). These SVGs are not proxied through GitHub's image proxy — see
  [the serverless card](serverless.md#how-fresh-the-card-is). It publishes only
  when a hook fires, so the "updated" date and the heatmap's "today" do not move
  on days you do not code.
- **README hover is opt-in and limited.** It works on the `full` and `wide`
  layouts only, and the README block is refreshed at most once a day, so its
  widths and tooltip text can lag the card by up to a day
  ([details](hover-in-a-readme.md)).
- **Pinned repositories show no star count** on the serverless card — that
  would take a GitHub API call per pin at every publish.
- **Publishing force-pushes `devcard-data`**, so a ruleset that forbids
  force-pushes on that branch makes it fail.
- **Raw events are never deleted.** Deliberate: the card's lifetime totals are
  computed from them. Delete `~/.claude/devcard/events.db` to drop a machine's
  history.
- **The repo count includes private repositories if you opt in**
  (`devcard privacy --grant repo_count_private`), while the card's `N repos →`
  link goes to your public profile, so a visitor then sees a shorter list than
  the number — see [privacy and security](privacy-and-security.md).
- **Links inside the card don't click** when embedded via `<img>` — a browser
  limitation of anything loaded that way. Wrapping the image in a link makes
  the whole card clickable, if that is enough.
- **The hoverable bar's proportions are refreshed at most once a day.** The
  images follow each publish; the widths and tooltip text live in your README, so
  they stay old while branch protection rejects the update — see
  [hover in a README](hover-in-a-readme.md).
