"""Check changed cases alone and repeat affected tests under different schedules."""
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor


def git(*args):
    return subprocess.check_output(['git', *args], text=True)


def changes(base):
    """Include committed, staged, unstaged and new files, relative to the branch point."""
    start = git('merge-base', base, 'HEAD').strip()
    paths = ('--', 'tests/backend', 'tests/frontend')
    tracked = git('diff', '--name-only', '-z', '--diff-filter=AMR', start, *paths)
    new = git('ls-files', '-zo', '--exclude-standard', *paths)
    result = {}
    for path in sorted(set((tracked + new).split('\0')) - {''}):
        file = Path(path)
        if not ((path.startswith('tests/backend/') and (file.match('test_*.py') or file.match('*_test.py')))
                or file.match('tests/frontend/*.spec.ts')):
            continue
        diff = git('diff', '--no-color', '-U0', start, '--', path)
        lines = set()
        for n, count in re.findall(r'^@@ .*? \+(\d+)(?:,(\d+))? @@', diff, re.M):
            # A pure deletion is anchored to the preceding surviving line.
            lines.update(range(int(n), int(n) + max(1, int(count or 1))))
        result[path] = lines or set(range(1, len(file.read_text().splitlines()) + 1))
    return result


def backend(files, tmp):
    import inspect
    import pytest

    cases = []
    class Collector:
        def pytest_collection_finish(self, session):
            for item in session.items:
                path = item.nodeid.split('::')[0]
                source, start = inspect.getsourcelines(item.obj)
                changed = not files[path].isdisjoint(range(start, start + len(source)))
                cases.append((item.nodeid, changed))

    if pytest.main(['--collect-only', '-q', *files], plugins=[Collector()]):
        raise SystemExit('pytest collection failed')
    runner = ['scripts/test.sh', '-j', '1']
    for node, changed in cases:
        if changed:
            print('Standalone:', node, flush=True)
            report = tmp / 'case.xml'
            subprocess.run([*runner, node, f'--junitxml={report}'], check=True)
            if ET.parse(report).find('.//skipped') is not None:
                raise SystemExit(f'No standalone pass: {node} was skipped')
    subprocess.run([*runner, *files], check=True)
    original = [node for node, _ in cases]
    nodes = original.copy()
    random.Random(42).shuffle(nodes)
    if nodes == original:
        nodes.reverse()
    if len(nodes) > 1:
        subprocess.run([*runner, *nodes], check=True)
    subprocess.run(['scripts/test.sh', '-j', '2', *nodes], check=True)


def browser_cases(listing, files):
    """Use Playwright's test-list format; generated cases can share a source line."""
    cases = {}
    for row in listing.splitlines():
        match = re.match(r'^  (.+\.spec\.ts):(\d+):\d+ › ', row)
        if match:
            path = 'tests/frontend/' + match[1]
            cases.setdefault(path, {}).setdefault(int(match[2]), []).append(row.strip())
    for path, lines in files.items():
        if path not in cases:
            raise SystemExit(f'No Playwright cases found in {path}')
        # Attribute edits up to the next declaration to the preceding case.
        end = sys.maxsize
        for start in sorted(cases[path], reverse=True):
            if any(start <= line < end for line in lines):
                yield from cases[path][start]
            end = start


def frontend(files, tmp):
    pw = ['node_modules/.bin/playwright', 'test', '--forbid-only']
    specs = [str(Path(path).resolve()) for path in files]
    listing = subprocess.check_output([*pw, '--list', '--reporter=list', *specs], cwd='frontend', text=True,
                                      env=dict(os.environ, FORCE_COLOR='0'))
    cases = list(browser_cases(listing, files))
    port = int(os.getenv('WAW_E2E_PORT_BASE', '18800'))

    def run(lane, rows):
        folder = tmp / str(lane)
        folder.mkdir(exist_ok=True)
        env = dict(os.environ, WAW_E2E_URL=f'http://127.0.0.1:{port + lane}',
                   PWTEST_CACHE_DIR=str(folder / 'cache'), TMPDIR=str(folder), PW_ISOLATION='1')
        for row in rows:
            args = specs
            if row:
                print('Standalone:', row, flush=True)
                selection = folder / 'case.txt'
                selection.write_text(row + '\n')
                env['PLAYWRIGHT_JSON_OUTPUT_NAME'] = str(folder / 'report.json')
                args = ['--test-list', str(selection), '--reporter=list,json']
            subprocess.run([*pw, '--output', str(folder / 'output'), *args], cwd='frontend', env=env, check=True)
            if row:
                stats = json.loads((folder / 'report.json').read_text())['stats']
                if stats['expected'] != 1 or stats['skipped'] or stats['flaky']:
                    raise SystemExit(f'Expected one standalone pass: {row}: {stats}')

    run(0, [None])  # affected files together on one server
    # Each case gets a fresh server, twice, with overlapping runs even for a single new case.
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(run, [0, 1], [cases, cases[::-1]]))


if __name__ == '__main__':
    changed = changes(sys.argv[1])
    with tempfile.TemporaryDirectory(prefix='isolation-') as folder:
        for suite, check in [('backend', backend), ('frontend', frontend)]:
            files = {p: lines for p, lines in changed.items() if p.startswith(f'tests/{suite}/')}
            if files:
                check(files, Path(folder))
            else:
                print(f'No changed {suite} test files.')
