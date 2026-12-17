"""Collect marked additions in period reports, including reports written with the old prompts."""

import re

from markdown_it import MarkdownIt

from . import store

_HEADING = re.compile(r"(?:🆕\s*)?what['’]s new\s*:?$", re.I)
_MARK = re.compile(r"(🆕|➕)[ \t]*\*\*([^*\n]{2,120})\*\*")
_BULLET = re.compile(r"^\s*(?:[-*+]|\d+[.)])\s+")
_LINK = re.compile(r"\[[^\]\n]+\]\([^)\n]+\)")


def _summary(names: list[str], extensions: list[str]) -> str:
    parts = []
    for group, noun in ((names, 'new addition'), (extensions, 'extension')):
        if group:
            examples = ', '.join(group[:3]) + (' and more' if len(group) > 3 else '')
            parts.append(f"{len(group)} {noun}{'s' if len(group) != 1 else ''}: {examples}")
    return '**Summary:** ' + '; '.join(parts) + '.'


def _merge_references(entry: str, block: str, mark: re.Match) -> str:
    for link in _LINK.findall(block):
        if link not in entry:
            entry += ' ' + link
    origin = re.match(r'\s*\*\(extends .+?\)\*', block[mark.end():])
    if origin and '*(extends ' not in entry:
        key = store.new_key(mark[2])
        entry = _MARK.sub(lambda old: old[0] + origin[0] if store.new_key(old[2]) == key else old[0], entry)
    return entry


def consolidate(text: str, *, reclassified: bool = False) -> str:
    """Run after the baseline check: extensions keep their origin, but don't count as new."""
    if '🆕' not in text and '➕' not in text:
        return text
    lines = text.splitlines()
    # Use Markdown block boundaries so wrapped descriptions, links and sublists travel with a bullet.
    blocks = {}
    headings = {}
    for token in MarkdownIt().parse(text):
        if not token.map:
            continue
        start, end = token.map
        if token.type == 'heading_open' and token.level == 0:
            headings[start] = int(token.tag[1])
        if token.type in ('paragraph_open', 'list_item_open', 'fence', 'code_block'):
            blocks.setdefault(start, (end, token.type))

    body, notes, candidates = [], [], []
    body_headings = []
    had_section = False
    level = 0
    i = 0
    while i < len(lines):
        line = lines[i]
        if i in headings:
            title = line.lstrip('# ').strip(' *#')
            if _HEADING.fullmatch(title):
                had_section = True
                level = headings[i]
                i += 1
                continue
            if headings[i] <= level:
                level = 0
            if not level and headings[i] == 2 and not _MARK.search(line):
                body_headings.append(len(body))
        end, kind = blocks.get(i, (i + 1, ''))
        original = lines[i:end]
        block = '\n'.join(original).rstrip()
        i = end
        if kind not in ('fence', 'code_block') and _MARK.search(block):
            if not level and kind == 'paragraph_open' and not _MARK.match(block):
                # A sentence or table may discuss unrelated work too. Keep its context in place.
                body.append(_MARK.sub(r'**\2**', block))
                for line in original:
                    if _MARK.search(line):
                        candidates.append((False, line.strip(' |').replace(' | ', ' — ')))
            else:
                candidates.append((bool(level), _BULLET.sub('', block)))
        elif not level:
            body.extend(original)
        elif block and block not in notes and not (reclassified and block.startswith('**Summary:**')):
            notes.append(block)

    # Prefer the dedicated entries over incidental mentions. Keep additional citations and the
    # registry's first-occurrence-only extension link even if they were in a different section.
    items: list[str] = []
    seen: dict[str, int] = {}
    names, extensions = [], []
    for _, block in sorted(candidates, key=lambda pair: not pair[0]):
        def collect(m: re.Match) -> str:
            key = store.new_key(m[2])
            if key not in seen:
                seen[key] = len(items)
                (names if m[1] == '🆕' else extensions).append(m[2])
                return m[0]
            index = seen[key]
            if index < len(items):
                items[index] = _merge_references(items[index], block, m)
            return f'**{m[2]}**'

        entry = _MARK.sub(collect, block)
        if _MARK.search(entry):
            items.append('- ' + entry)

    if not items and not had_section:
        return text
    if items and sum(note.startswith('**Summary:**') for note in notes) != 1:
        notes = [note for note in notes if not note.startswith('**Summary:**')]
        notes.insert(0, _summary(names, extensions))
    # A section made entirely of moved bullets would otherwise leave an empty heading.
    end = len(body)
    for start in reversed(body_headings):
        if not any(line.strip() for line in body[start + 1:end]):
            del body[start:end]
        end = start
    title = body.pop(0) if body and body[0].startswith('# ') else ''
    heading = "## 🆕 What's new" if items or notes else ''
    rest = '\n'.join(body).strip()
    if heading and rest and not re.match(r'^#{1,2}\s', rest):
        # The reader boxes everything until the next peer heading as part of What's new.
        rest = '## Report details\n\n' + rest
    sections = [title, heading, *notes, '\n'.join(items), rest]
    return '\n\n'.join(s for s in sections if s) + '\n'
