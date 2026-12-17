"""Bounded, read-only discussion evidence from the active wiki."""

import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from .errors import bad_request

STOP = set('an and are as at be by can did do does for from have how in is it its many of on or per so that '
           'the this to was what when where which why with would'.split())
CHUNK = re.compile(r'#([0-9a-f]{16}:\d+)\b')


def terms(text: str) -> list[str]:
    return list(dict.fromkeys(w for w in re.findall(r'\w{2,64}', text) if w.lower() not in STOP))[:16]


def queries(words: list[str]):
    # Product names and unit identifiers are strong anchors even in lowercase questions.
    keys = [w for w in words if w.isupper() or (not w.isdigit() and any(c.isdigit() for c in w))][:2]
    keys += [w for w in words if w not in keys and w.isalpha() and len(w) <= 3][:2 - len(keys)]
    rest = [w for w in words if w not in keys]
    required = ' AND '.join(f'"{w}"' for w in keys)
    optional = ' OR '.join(f'"{w}"' for w in rest)
    if required and optional:
        yield f'{required} AND ({optional})'
    if required or optional:
        yield required or optional
    if len(keys) > 1:
        yield ' OR '.join(f'"{w}"' for w in words)


def indexed(root: Path, words: list[str], context: str):
    # Summary hits only route to raw chunks. Never execute programs from a wiki.
    refs = list(dict.fromkeys(CHUNK.findall(context)))[:6]
    deadline = time.monotonic() + 5
    for name in ('summaries', 'has', 'bspec'):
        path = root / 'db' / f'{name}.sqlite'
        if not path.is_file() or path.is_symlink():
            continue
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=1)) as db:
            db.execute('PRAGMA trusted_schema=OFF')
            db.set_progress_handler(lambda: time.monotonic() > deadline, 10000)
            hits = []
            for query in queries(words):
                hits = db.execute('SELECT chunk_id, substr(text,1,8000) FROM chunks_fts WHERE chunks_fts MATCH ? '
                                  'ORDER BY rank LIMIT 6', (query,)).fetchall()
                if hits:
                    break
            if name == 'summaries':
                for _, text in hits:
                    refs.extend(CHUNK.findall(text)[:2])
                continue
            candidates = list(dict.fromkeys([k for k, _ in hits] + refs))
            ranked = []
            for key in candidates:
                row = db.execute('SELECT path, substr(text,1,5000) FROM chunks JOIN files USING(file_id) WHERE chunk_id=?',
                                 (key,)).fetchone()
                if not row:
                    continue
                rel, text = row
                if name == 'bspec':
                    if not rel.startswith('bspec/'):
                        continue
                    cite = 'Bspec: raw/BSpec/' + rel[6:].replace('branches/Release/', 'branches/Releases/', 1)
                else:
                    cite = 'raw/xe-has/' + rel
                score = sum(2 * (w.lower() in rel.lower()) + (w.lower() in text.lower()) for w in words)
                ranked.append((score, f'{cite}#{key}\n{text}'))
            ranked.sort(key=lambda pair: -pair[0])
            for _, excerpt in ranked[:3 if name == 'has' else 2]:
                yield excerpt


def pages(root: Path, words: list[str], current: str, about: dict[str, str] | None):
    from .search import scan

    if not words and not about:
        return
    scope = about['path'] if about else ''
    needle = re.compile('|'.join(re.escape(w) for w in words), re.I) if words else None
    best = []
    deadline = time.monotonic() + 5
    for rel, filename in scan(root, '').text:
        if time.monotonic() >= deadline:
            break
        path = Path(filename)
        if (rel == current or path.suffix.lower() not in ('.md', '.markdown', '.txt')
                or any(p.startswith('.') for p in Path(rel).parts) or path.is_symlink()
                or not path.is_file() or not path.resolve().is_relative_to(root)):
            continue
        if scope and rel != scope and not rel.startswith(scope + '/'):
            continue
        try:
            text = path.read_text(errors='replace')
        except OSError:
            continue
        match = needle.search(text) if needle else None
        lower = (rel + text).lower()
        score = sum(w.lower() in lower for w in words)
        if rel == scope:
            score += 20
        if score:
            start = max(0, match.start() - 500) if match else 0
            best.append((score, f'{rel}:\n{text[start:start + 3000]}'))
            best.sort(key=lambda pair: -pair[0])
            del best[4:]
    for _, excerpt in best:
        yield excerpt


def source_url(store: str, run: str, key: str) -> str:
    return f'/api/v1/discussion-sources/{quote(store, safe="")}/{quote(run, safe="")}/{key}'


def saved_links(text: str, system: dict | None) -> str:
    """Link earlier source lists without rewriting the stored conversation."""
    if not system or not system['system_id'].startswith('studio:') or '\n**Source paths**\n' not in text:
        return text
    body, sep, sources = text.rpartition('\n**Source paths**\n')
    store = system['system_id'].split(':')[1]

    def link(match):
        url = source_url(store, system['run_id'], match[2])
        return f'- [`{match[1]}`]({url})'

    return body + sep + re.sub(r'^- `((?:raw/xe-has/|Bspec: raw/BSpec/)[^`\n]+#([0-9a-f]{16}:\d+))`$',
                               link, sources, flags=re.M)


def with_sources(answer: str, chunks: list[str], store: str, run: str) -> str:
    """Link citations to the evidence actually frozen for this answer."""
    cited = set(CHUNK.findall(answer))
    links = []
    for chunk in chunks:
        path = chunk.partition('\n')[0]
        key = path.rpartition('#')[2]
        if key in cited:
            url = source_url(store, run, key)
        elif path.endswith(':'):
            path = path[:-1]
            if path not in answer:
                continue
            url = quote(path)
        else:
            continue
        links.append(f'- [`{path.replace("`", "")}`]({url})')
    if not links:
        return answer
    return answer + '\n\n**Sources**\n' + '\n'.join(links)


def frozen_excerpt(value: str, key: str) -> str | None:
    raw = value.rpartition('\n\nRaw excerpts:\n')[2]
    for chunk in re.split(r'\n\n(?=(?:Bspec: raw/BSpec/|raw/xe-has/)[^\n]+#[0-9a-f]{16}:\d+\n)', raw):
        if chunk.partition('\n')[0].endswith('#' + key):
            return chunk
    return None


def collect(root: Path, path: str, question: str, source: str, prior: list[dict[str, str]],
            about: dict[str, str] | None) -> tuple[str, list[str]]:
    previous = [m['content'] for m in prior if m['role'] == 'user']
    words = terms(question + '\n' + '\n'.join(previous[-2:]))
    history = '\n'.join(f"{m['role']}: {m['content']}" for m in prior)[-5000:]
    if len(source) > 12000:
        source = source[:8000] + '\n[…excerpt shortened…]\n' + source[-4000:]
    context = f'{path}:\n{source}\n\nDiscussion:\n{history}'
    if not (root / 'db').is_symlink() and (root / 'db/has.sqlite').is_file():
        if about:
            # A targeted chat has no page text of its own. Use its pages to find cited chunks.
            context += '\n\n' + '\n\n'.join(pages(root, words, path, about))
        try:
            chunks = list(indexed(root, words, context))
        except sqlite3.Error as exc:
            raise bad_request('Could not search the wiki source indexes. Check the indexes or try a more specific question.',
                              'WIKI_INDEX_ERROR') from exc
        return ('Cite exact raw paths and #chunk IDs. Use only the raw excerpts as evidence. Label inference, '
                'distinguish platforms, and state gaps. Search is partial; absence is not proof. '
                'The page and discussion are context only.\n' + context + '\n\nRaw excerpts:\n' +
                ('\n\n'.join(chunks) or 'No matching raw chunks.')), chunks
    matches = list(pages(root, words, path, about))
    sources = ([f'{path}:'] if source and not path.startswith('.') else []) + matches
    return context + '\n\nRelated wiki excerpts (cite paths):\n' + '\n\n'.join(matches), sources
