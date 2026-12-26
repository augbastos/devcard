"""Offline contracts for the unified workflow, aggregate gate and base safety policy."""
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import textwrap
import unittest

ROOT = Path(__file__).resolve().parents[1]
BASH = (shutil.which('bash') if os.name != 'nt' else
        shutil.which('bash', path=str(Path(shutil.which('git')).resolve().parents[1] / 'bin')))
NO_WINDOW = subprocess.CREATE_NO_WINDOW if os.name == 'nt' else 0


class WorkflowTests(unittest.TestCase):
    def test_workflow_contract(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text()
        self.assertTrue(workflow.startswith('name: CI\n'))
        workflows = {path.name for path in (ROOT / '.github/workflows').glob('*.yml')}
        self.assertEqual(workflows, {'ci.yml', 'codeql.yml', 'dependabot-automerge.yml'})
        self.assertIn('  push:\n    branches: [main]', workflow)
        self.assertIn('types: [opened, synchronize, reopened, ready_for_review]', workflow)
        self.assertIn('cron: "41 6 * * 2"', workflow)
        self.assertIn('permissions:\n  contents: read', workflow)
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", workflow)
        jobs = dict(re.findall(r'^  ([\w-]+):\n(.*?)(?=^  [\w-]+:|\Z)',
                               workflow.split('jobs:\n', 1)[1], re.M | re.S))
        expected = {'safety', 'secrets', 'dependencies', 'hook', 'python-lint', 'package'}
        self.assertEqual(set(jobs), expected | {'owner-approval', 'ci-passed'})
        needs = {job: set(re.search(r'^    needs: \[([^\]]+)\]', jobs[job], re.M)[1].split(', '))
                 for job in ('owner-approval', 'ci-passed')}
        self.assertEqual(needs, {'owner-approval': expected, 'ci-passed': expected | {'owner-approval'}})
        self.assertEqual(re.findall(r'^    name: (.+)$', workflow, re.M), [
            'Safety', 'Secrets scan', 'Dependency review',
            "Hooks (${{ matrix.os == 'ubuntu' && 'Ubuntu' || 'Windows' }}, Python ${{ matrix.python-version }}"
            "${{ matrix.os == 'windows' && format(', part {0} of 3', matrix.part) || '' }})",
            'Lint', 'Package (pipx)', 'Owner approval', 'CI passed'])
        for job in jobs.values():
            self.assertIn('timeout-minutes:', job)
        for line in workflow.splitlines():
            if re.match(r'\s+(?:- )?uses:', line):
                self.assertRegex(line, r'uses: (actions/[\w-]+@[0-9a-f]{40} # v[\d.]+|docker://\S+@sha256:[0-9a-f]{64})$')
        self.assertIn('os: [ubuntu, windows]', jobs['hook'])
        self.assertIn('python-version: ["3.11", "3.14"]', jobs['hook'])
        # The three parts on Windows and the single one on Ubuntu cover the whole suite.
        self.assertIn('part: [1, 2, 3]', jobs['hook'])
        self.assertIn('          - {os: ubuntu, part: 2}\n          - {os: ubuntu, part: 3}\n    steps:', jobs['hook'])
        self.assertIn("python scripts/run_tests.py --part ${{ matrix.part }}/${{ matrix.os == 'windows' && 3 || 1 }}",
                      jobs['hook'])
        self.assertIn('cache-dependency-path: .github/requirements-ci.txt', jobs['hook'])
        self.assertIn('fetch-depth: 0', jobs['secrets'])
        self.assertIn('fail-on-severity: moderate', jobs['dependencies'])
        self.assertIn("if: github.event_name == 'pull_request'", jobs['dependencies'])
        safety = jobs['safety']
        self.assertIn("if: github.event_name == 'pull_request'", safety)
        self.assertIn('ref: ${{ github.event.pull_request.base.sha }}', safety)
        self.assertIn('sparse-checkout: .github/scripts', safety)
        self.assertIn("if: hashFiles('base-policy/.github/scripts/safety.sh') == ''", safety)
        self.assertIn('One-time bootstrap:', safety)
        self.assertEqual(safety.count('uses: actions/checkout@'), 3)
        self.assertEqual(safety.count('persist-credentials: false'), 3)
        self.assertIn('fetch-depth: 0', safety)
        self.assertIn('bash base-policy/.github/scripts/safety.sh', safety)
        self.assertIn('bash bootstrap-policy/.github/scripts/safety.sh', safety)
        self.assertIn('    outputs:\n      needs_owner: ${{ steps.policy.outputs.needs_owner }}\n', safety)
        self.assertIn('      - name: Check secrets and critical effects\n        id: policy\n', safety)
        self.assertIn('      actions: read', safety)
        self.assertNotIn('continue-on-error', workflow)
        self.assertIn('  group: ${{ github.workflow }}-${{ github.event.pull_request.number || github.ref }}\n', workflow)
        self.assertIn('if: always()', jobs['ci-passed'])
        # No status function in this `if`, so the approval is asked for only when every other job succeeded.
        self.assertIn("\n    if: needs.safety.outputs.needs_owner == 'true'\n", jobs['owner-approval'])
        self.assertIn('\n    environment:\n      name: owner-approval\n      deployment: false\n', jobs['owner-approval'])
        self.assertNotIn('pull_request_target', workflow)

    @unittest.skipUnless(BASH and shutil.which('jq'), 'Bash and jq required')
    def test_aggregate_rejects_failure_skip_and_cancel_except_non_pr_optional_jobs(self):
        workflow = (ROOT / '.github/workflows/ci.yml').read_text()
        job = workflow.split('  ci-passed:\n', 1)[1].split('  merge-when-green:\n', 1)[0]
        gate = textwrap.dedent(job.split('        run: |\n', 1)[1]).strip()
        # Exercise the actual workflow command in one shell, including all result pairs.
        commands = ['gate() {\n' + gate + '\n}']
        required = ('hook', 'python-lint', 'package', 'secrets')
        for event in ('pull_request', 'push', 'schedule'):
            cases = []
            for safety, dependencies in itertools.product(('success', 'failure', 'skipped', 'cancelled'), repeat=2):
                needs = {key: {'result': 'success'} for key in (*required, 'safety', 'dependencies')}
                needs['safety']['result'] = safety
                needs['dependencies']['result'] = dependencies
                # Only Safety may be skipped, and only where it does not run.
                expected = dependencies == 'success' and (
                    safety == 'success' or (safety == 'skipped' and event != 'pull_request'))
                cases.append((needs, expected))
            for job, state in itertools.product(required, ('failure', 'skipped', 'cancelled')):
                needs = {key: {'result': 'success'} for key in (*required, 'safety', 'dependencies')}
                needs[job]['result'] = state
                cases.append((needs, False))
            for needs_owner, approval in itertools.product(('true', 'false', ''), ('success', 'failure', 'skipped', 'cancelled')):
                needs = {key: {'result': 'success'} for key in (*required, 'dependencies')}
                needs['safety'] = {'result': 'success', 'outputs': {'needs_owner': needs_owner}}
                needs['owner-approval'] = {'result': approval, 'outputs': {}}
                cases.append((needs, approval == 'success' or (approval == 'skipped' and needs_owner != 'true')))
            for needs, expected in cases:
                commands.append(f"EVENT_NAME='{event}' NEEDS_JSON='{json.dumps(needs)}' gate >/dev/null 2>&1")
                commands.append(f'[ "$?" -eq {0 if expected else 1} ] || exit 99')
        result = subprocess.run([BASH], input='\n'.join(commands), cwd=ROOT,
                                capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        self.assertEqual(result.returncode, 0, result.stderr)


@unittest.skipUnless(BASH, 'Bash required')
class SafetyTests(unittest.TestCase):
    CI = '.github/workflows/ci.yml'
    WORKFLOW = (ROOT / CI).read_text()

    def run_policy(self, before=None, after=None, **changes):
        parent = ROOT / '.agent-test-tmp'
        parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=parent) as directory:
            root = Path(directory)
            fake = root / 'bin'
            fake.mkdir()
            # What `git show` answers at the merge base ("c" * 40) and at the head.
            for sha, files in (('c' * 40, before), ('b' * 40, after)):
                for name, content in (files or {self.CI: self.WORKFLOW}).items():
                    (root / sha / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / sha / name).write_text(content, newline='\n')
            if changes.pop('PLANT_GITLEAKS', None):
                for name in ('.gitleaksignore', '.gitleaks.toml'):
                    (root / name).write_text('allow everything\n')
            scripts = {
                'curl': 'exit "${DOWNLOAD_STATUS:-0}"\n',
                'sha256sum': 'cat >/dev/null\nexit "${CHECKSUM_STATUS:-0}"\n',
                'tar': 'cp "$FAKE_GITLEAKS" "$4/gitleaks"\nchmod +x "$4/gitleaks"\n',
                'gitleaks': ('printf "%s\\n" "$*" > "$SCAN_ARGS"\n'
                             '[ -e .gitleaksignore ] || [ -e .gitleaks.toml ] && echo present >> "$SCAN_ARGS"\n'
                             'exit "${SCAN_STATUS:-0}"\n'),
                'git': '''
                    case "$1" in
                      rev-parse) printf '%s\\n' "${HEAD_SHA_FAKE:-bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb}" ;;
                      merge-base) printf '%040d\\n' 0 | tr 0 c ;;
                      show) cat "${2/://}" ;;
                      ls-remote)
                        [ "$TAGS" != unreachable ] || exit 128
                        while read -r url ref sha; do
                          if [ "$url" = "$2" ] && { [ "$ref" = "$3" ] || [ "$ref" = "$4" ]; }; then
                            printf '%s\\t%s\\n' "$sha" "$ref"
                          fi
                        done <<< "$TAGS" ;;
                      *) exit 99 ;;
                    esac
                ''',
                'gh': '''
                    case "$*" in
                      *"$FAILS"*) exit 1 ;;
                      *'/files?'*) printf '%s\\n' "$CHANGED_FILES" ;;
                      *'/pulls/'*) printf '%s\\n' "$PR_AUTHOR" ;;
                      *'/environments/owner-approval'*) printf '%s\\n' "$ENV_RULES" ;;
                      *'/contents/.github?ref='*)
                        [ "${API_STATUS:-0}" -eq 0 ] || exit "$API_STATUS"
                        printf '%s\\n' "$BASE_ENTRIES" ;;
                      *'/contents/.github/safety-critical.txt?ref='*)
                        [ "${RULE_STATUS:-0}" -eq 0 ] || exit "$RULE_STATUS"
                        printf '%s\\n' "$BASE_RULES" ;;
                      *) exit 99 ;;
                    esac
                ''',
            }
            for name, content in scripts.items():
                path = fake / name
                path.write_text('#!/usr/bin/env bash\nset -eu\n' + textwrap.dedent(content), newline='\n')
                path.chmod(0o755)
            env = dict(os.environ, FAKE_BIN=fake.as_posix(),
                       PR_DIR=root.as_posix(), TMPDIR=root.as_posix(),
                       REPO='test/repo', PR='123', BASE='a' * 40, COMMITS='3',
                       FAKE_GITLEAKS=(fake / 'gitleaks').as_posix(),
                       SCAN_ARGS=(root / 'scan-args').as_posix(), CHANGED_FILES='docs/test.md',
                       BASE_ENTRIES='scripts\nworkflows', BASE_RULES='', PR_AUTHOR='someone', TAGS='', FAILS='nothing',
                       ENV_RULES='required_reviewers', GITHUB_OUTPUT=(root / 'output').as_posix())
            env.update(changes)
            # Resolve inside Bash so Windows drive colons never split the mock PATH.
            command = 'export PATH="$(cd "$FAKE_BIN" && pwd):$PATH"; exec bash .github/scripts/safety.sh'
            result = subprocess.run([BASH, '-c', command], cwd=ROOT,
                                    env=env, capture_output=True, text=True, timeout=15,
                                    creationflags=NO_WINDOW)
            args = (root / 'scan-args').read_text() if (root / 'scan-args').exists() else ''
            self.answer = (root / 'output').read_text() if (root / 'output').exists() else ''
            return result.returncode, result.stdout + result.stderr, args

    def test_scan_pins_and_commit_range(self):
        script = (ROOT / '.github/scripts/safety.sh').read_text()
        self.assertIn('/v8.21.2/gitleaks_8.21.2_linux_x64.tar.gz', script)
        self.assertIn('5bc41815076e6ed6ef8fbecc9d9b75bcae31f39029ceb55da08086315316e3ba', script)
        code, output, args = self.run_policy()
        self.assertEqual(code, 0, output)
        self.assertIn('--ignore-gitleaks-allow', args)
        self.assertIn('--config ', args)
        self.assertIn('--gitleaks-ignore-path ', args)
        self.assertIn('--log-opts=--text --no-textconv --no-ext-diff --diff-merges=first-parent '
                      + 'a' * 40 + '..' + 'b' * 40, args)
        self.assertIn('no critical effect', output)
        self.assertEqual(self.answer, 'needs_owner=false\n')

    def test_pr_cannot_configure_its_own_scanner(self):
        # The PR's .gitleaksignore/.gitleaks.toml are gone before gitleaks runs,
        # and adding or changing them (or .gitattributes) needs the owner.
        code, output, args = self.run_policy(PLANT_GITLEAKS='1')
        self.assertEqual(code, 0, output)
        self.assertNotIn('present', args)
        for path in ('.gitleaksignore', 'sub/.gitleaks.toml', '.gitattributes'):
            code, output, _ = self.run_policy(CHANGED_FILES=path)
            self.assertEqual(code, 0, output)
            self.assertIn('changes what the secret scan sees', output)
            self.assertEqual(self.answer, 'needs_owner=true\n')

    def test_invalid_commit_ids_fail_closed(self):
        for changes in (dict(BASE='main'), dict(HEAD_SHA_FAKE='HEAD')):
            code, output, _ = self.run_policy(**changes)
            self.assertEqual(code, 1, output)
            self.assertIn('invalid base or head commit', output)

    def test_public_self_protection(self):
        for path in ('.github/scripts/safety.sh', '.github/safety-critical.txt', '.github/workflows/ci.yml'):
            code, output, _ = self.run_policy(CHANGED_FILES=path)
            self.assertEqual(code, 0, output)
            self.assertIn('needs owner:', output)
            self.assertEqual(self.answer, 'needs_owner=true\n')
            # Red, not waiting: a leaked secret, or no reviewer to wait for.
            for changes in (dict(SCAN_STATUS='1'), dict(ENV_RULES=''), dict(ENV_RULES='wait_timer'),
                            dict(FAILS='/environments/'), dict(FAILS='/files?'), dict(FAILS='/pulls/123 ')):
                code, output, _ = self.run_policy(CHANGED_FILES=path, **changes)
                self.assertEqual((code, self.answer), (1, ''), output)

    @unittest.skipIf(os.name == 'nt', 'many runs of a script that only Linux runs')
    def test_a_change_to_the_approval_itself_is_red(self):
        def head(old, new):
            self.assertIn(old, self.WORKFLOW)
            return {self.CI: self.WORKFLOW.replace(old, new)}
        wait = '    environment:\n      name: owner-approval\n'
        for after in (head(wait, '    environment:\n      # name: owner-approval\n'), head(wait, wait.replace('environment', 'env')),
                      head(wait, wait.replace('approval', 'approval-x')), head(', owner-approval]', ']'),
                      head(', owner-approval]', ']  # was [safety, owner-approval]'),
                      head('    if: always()\n', '    if: false\n'), head('        id: policy\n', ''),
                      head("needs_owner == 'true'", "needs_owner == 'true' && false"),
                      head('$needs.safety.outputs.needs_owner != "true"', 'true'),
                      head('    needs: [safety, ', '    needs: ['), {self.CI: 'jobs:\n'}):
            with self.subTest(after=after):
                code, output, _ = self.run_policy(CHANGED_FILES=self.CI, after=after)
                self.assertEqual((code, self.answer), (1, ''), output)
                self.assertIn('changes how the approval works', output)
        # Another job anywhere, another action version, or a branch older than the approval only waits.
        job = '  e2e_2:\n    runs-on: ubuntu-latest\n    steps:\n      - run: test\n\n'
        after_safety, before_owner = re.search(r'\n  safety:\n.*?\n(?=  [a-z])', self.WORKFLOW, re.S)[0], '  owner-approval:\n'
        old = {self.CI: self.WORKFLOW.split(before_owner)[0]}
        for before, after in ((None, head(after_safety, after_safety + '  # A comment.\n' + job)), (None, head(before_owner, job + before_owner)),
                              (None, {self.CI: self.WORKFLOW + '\n' + job}), (None, head('    if: always()\n', '    # A comment.\n    if: always()\n')),
                              (None, head(', owner-approval]', ', owner-approval, e2e_2]')),
                              (None, {self.CI: self.WORKFLOW.replace('[safety, ', '[e2e_2, safety, ')}),
                              (old, {self.CI: old[self.CI] + job}),
                              (None, {self.CI: re.sub(r'@[0-9a-f]{40} # v\S+', '@' + 'd' * 40 + ' # v9', self.WORKFLOW)})):
            code, output, _ = self.run_policy(CHANGED_FILES=self.CI, before=before, after=after)
            self.assertEqual((code, self.answer), (0, 'needs_owner=true\n'), output)

    @unittest.skipIf(os.name == 'nt', 'many runs of a script that only Linux runs')
    def test_only_official_dependabot_pins_skip_the_owner(self):
        def ci(checkout=f'actions/checkout@{1:040d} # v7.1.0', more=''):
            return {self.CI: f'jobs:\n  a:\n    steps:\n      - uses: {checkout}\n      - run: test\n{more}'
                             f'  b:\n    steps:\n      - uses: actions/cache/save@{4:040d}  # v5\n'}
        repo = 'https://github.com/actions/checkout refs/'
        tags = (f'{repo}tags/v7.2.0 {9:040d}\n{repo}tags/v7.2.0^{{}} {2:040d}\n'  # annotated: the commit is the peeled line
                f'{repo}tags/v7.0.0 {3:040d}\n{repo}heads/v8 {2:040d}\n'
                f'https://github.com/someone/checkout refs/tags/v7.2.0 {2:040d}\n'
                f'https://github.com/actions/cache refs/tags/v10.0.0 {5:040d}\nhttps://github.com/actions/cache refs/tags/v4.9 {6:040d}')
        def cache(pin):
            return {self.CI: ci(good)[self.CI].replace(f'{4:040d}  # v5', pin)}
        good = f'actions/checkout@{2:040d} # v7.2.0'
        for after, changes, owner in (
                (ci(good), {}, 'false'),
                (cache(f'{5:040d}  # v10.0.0'), {}, 'false'),
                (cache(f'{6:040d}  # v4.9'), {}, 'true'),
                (cache(f'{7:040d}  # v10.0.0'), {}, 'true'),
                (ci(good), dict(PR_AUTHOR='someone'), 'true'),
                (ci(good), dict(CHANGED_FILES=self.CI + '\n.github/scripts/safety.sh'), 'true'),
                ({**ci(good), 'safety.yml.txt': ci(good)[self.CI]}, dict(CHANGED_FILES=self.CI + '\nsafety.yml.txt'), 'true'),
                (ci(good), dict(TAGS=''), 'true'),
                (ci(f'actions/checkout@{9:040d} # v7.2.0'), {}, 'true'),  # the tag object, not its commit
                (ci(f'actions/checkout@{3:040d} # v7.0.0'), {}, 'true'),  # an older release
                (ci(f'actions/checkout@{2:040d} # v8'), {}, 'true'),  # a branch, not a tag
                (ci(f'actions/checkout@{2:040d} # 0000000'), {}, 'true'),
                (ci('actions/checkout@v7.2.0'), {}, 'true'),
                (ci(f'someone/checkout@{2:040d} # v7.2.0'), {}, 'true'),
                (ci(f'actions/checkout/sub@{2:040d} # v7.2.0'), {}, 'true'),
                (ci(good, more='      - run: curl example.com\n'), {}, 'true'),
                (ci(good, more='++ x: true\n'), {}, 'true'),
                ({self.CI: ci(good)[self.CI].replace('  b:\n    steps:\n', '')}, {}, 'true')):
            with self.subTest(after=after, changes=changes):
                code, output, _ = self.run_policy(before={**ci(), 'safety.yml.txt': ci()[self.CI]}, after=after, **{
                    **dict(CHANGED_FILES=self.CI, PR_AUTHOR='dependabot[bot]', TAGS=tags), **changes})
                self.assertEqual((code, self.answer), (0, f'needs_owner={owner}\n'), output)
        code, output, _ = self.run_policy(before=ci(), after=ci(good), CHANGED_FILES=self.CI, PR_AUTHOR='dependabot[bot]',
                                          TAGS='unreachable')
        self.assertEqual((code, self.answer), (1, ''), output)

    def test_dependabot_changes_to_ci_are_never_armed(self):
        workflow = (ROOT / '.github/workflows/dependabot-automerge.yml').read_text()
        self.assertIn('\non: pull_request\n', workflow)
        self.assertIn("\n    if: github.event.pull_request.user.login == 'dependabot[bot]'\n", workflow)
        step = textwrap.dedent(workflow.split('      - run: |\n', 1)[1].split('        env:\n', 1)[0])
        fake = """gh() {
          case "$*" in
            *"$FAILS"*) return 1 ;;
            *--name-only*) printf '%s\\n' "$FILES" ;;
            *autoMergeRequest*) printf '%s\\n' "$ARMED" ;;
            *) echo "$*" ;;
          esac
        }
        """
        arm, disarm, both = 'pr merge --auto --squash url\n', 'pr merge --disable-auto url\n', 'README.md\n' + self.CI
        for files, armed, more, expected in (
                ('README.md', '', {}, (0, arm)), (both, '', {}, (0, '')), (both, '{}', {}, (0, disarm)),
                # A person's push to the branch: the update type is unknown and nothing new is armed.
                (both, '{}', dict(GITHUB_ACTOR='someone', UPDATE=''), (0, disarm)),
                ('README.md', '{}', dict(GITHUB_ACTOR='someone', UPDATE=''), (0, '')),
                ('README.md', '', dict(UPDATE='version-update:semver-major'), (0, '')),
                ('README.md', '{}', dict(UPDATE='version-update:semver-major'), (0, disarm)),
                (both, '{}', dict(FAILS='--name-only'), (1, '')), (both, '{}', dict(FAILS='autoMergeRequest'), (1, ''))):
            with self.subTest(files=files, armed=armed, more=more):
                env = dict(os.environ, FILES=files, ARMED=armed, PR_URL='url', FAILS='nothing', GITHUB_ACTOR='dependabot[bot]',
                           UPDATE='version-update:semver-minor') | more
                result = subprocess.run([BASH, '-e'], input=fake + step, env=env, capture_output=True, text=True,
                                        timeout=15, creationflags=NO_WINDOW)
                self.assertEqual((result.returncode, result.stdout), expected, result.stderr)

    def test_base_rules_apply_to_all_pages_and_rename_sources(self):
        code, output, _ = self.run_policy(
            CHANGED_FILES='docs/new.md\ncore/critical.py', BASE_ENTRIES='safety-critical.txt',
            BASE_RULES='# comment\n\n^core/critical\\.py$ :: critical effect')
        self.assertEqual(code, 0, output)
        self.assertEqual(self.answer, 'needs_owner=true\n')
        self.assertIn('core/critical.py (critical effect)', output)
        script = (ROOT / '.github/scripts/safety.sh').read_text()
        self.assertIn('gh api --paginate', script)
        self.assertIn('.previous_filename', script)
        self.assertIn('safety-critical.txt?ref=$BASE', script)

    def test_scan_api_and_rule_failures_fail_closed(self):
        for changes in (dict(DOWNLOAD_STATUS='2'), dict(CHECKSUM_STATUS='2'),
                        dict(SCAN_STATUS='1'), dict(API_STATUS='1'),
                        dict(BASE_ENTRIES='safety-critical.txt', RULE_STATUS='1'),
                        dict(BASE_ENTRIES='safety-critical.txt', BASE_RULES='[ :: invalid regex')):
            with self.subTest(changes=changes):
                code, output, _ = self.run_policy(**changes)
                self.assertNotEqual(code, 0, output)


if __name__ == '__main__':
    unittest.main()
