import subprocess

from scripts.check_test_isolation import browser_cases, changes


def test_branch_and_local_edits(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def git(*args):
        subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.org', *args], check=True)

    git('init', '-b', 'main')
    folder = tmp_path / 'tests/backend'
    folder.mkdir(parents=True)
    module = folder / 'test_edit.py'
    module.write_text('a\nb\nc\nd\ne\n')
    git('add', '.')
    git('commit', '-m', 'initial')
    git('checkout', '-b', 'task')
    module.write_text('A\nb\nc\nd\ne\n')
    git('commit', '-am', 'first change')
    module.write_text('A\nb\nC\nd\ne\n')
    git('add', '.')
    module.write_text('A\nb\nC\nd\nE\n')
    (folder / 'test_new.py').write_text('one\ntwo\n')
    (folder / 'helper.py').write_text('ignored\n')
    assert changes('main') == {'tests/backend/test_edit.py': {1, 3, 5}, 'tests/backend/test_new.py': {1, 2}}


def test_generated_cases_are_separate_and_legacy_neighbors_excluded():
    listing = '''Listing tests:
  example.spec.ts:3:1 › old
  example.spec.ts:7:3 › group › one
  example.spec.ts:7:3 › group › two
  example.spec.ts:12:1 › unrelated
Total: 4 tests in 1 file'''
    assert list(browser_cases(listing, {'tests/frontend/example.spec.ts': {9}})) == [
        'example.spec.ts:7:3 › group › one', 'example.spec.ts:7:3 › group › two',
    ]
