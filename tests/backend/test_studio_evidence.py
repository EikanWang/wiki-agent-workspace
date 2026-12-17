import sqlite3

from backend.app.discussion_evidence import collect, with_sources


def test_summary_routes_to_source_and_followup_keeps_platform(tmp_path):
    (tmp_path / 'db').mkdir()
    for name, path, text in [
        ('summaries', 'wiki/navigation.md', 'ABC L2 incorrect summary #aaaa000000000000:1'),
        ('has', 'has-share/bank.docx', 'Four lines per sector.'),
        ('bspec', 'bspec/branches/Release/spec.htm', 'ABC L2 detail'),
    ]:
        db = sqlite3.connect(tmp_path / 'db' / f'{name}.sqlite')
        db.executescript('''CREATE TABLE files(file_id PRIMARY KEY, path);
                            CREATE TABLE chunks(chunk_id PRIMARY KEY, file_id, text);
                            CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, path, text);''')
        key = 'bbbb000000000000:2' if name == 'bspec' else 'aaaa000000000000:1'
        db.execute('INSERT INTO files VALUES (1, ?)', (path,))
        db.execute('INSERT INTO chunks VALUES (?, 1, ?)', (key, text))
        db.execute('INSERT INTO chunks_fts VALUES (?, ?, ?)', (key, path, text))
        db.commit()
        db.close()
    got, chunks = collect(tmp_path, 'chat', 'What about sectors?', '', [{'role': 'user', 'content': 'ABC L2?'}], None)
    assert 'raw/xe-has/has-share/bank.docx#aaaa000000000000:1\nFour lines' in got
    assert 'Bspec: raw/BSpec/branches/Releases/spec.htm#bbbb000000000000:2' in got
    assert 'incorrect summary' not in got
    reply = with_sources('Four lines (#aaaa000000000000:1)', chunks, 'demo', 'run-1')
    assert '](/api/v1/discussion-sources/demo/run-1/aaaa000000000000:1)' in reply
    assert 'raw/xe-has/has-share/bank.docx#aaaa000000000000:1' in reply and 'Bspec:' not in reply


def test_scoped_chat_does_not_add_other_folders_or_symlink_targets(tmp_path):
    folder = tmp_path / 'guide'
    folder.mkdir()
    (folder / 'intro.md').write_text('Project Alpha reference')
    (tmp_path / 'other.md').write_text('Alpha outside the guide')
    (folder / 'link.md').symlink_to(tmp_path / 'other.md')
    got, _ = collect(tmp_path, 'chat', 'Alpha?', '', [], {'kind': 'folder', 'path': 'guide'})
    assert 'Project Alpha reference' in got and 'outside' not in got
