"""Collect marked additions in daily summaries and period reports, including older files."""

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
    if not reclassified and '🆕' not in text and '➕' not in text:
        return text
    lines = text.splitlines()
    # A list item's range includes every descendant. Only its own paragraph decides whether
    # to move it. Nested marked items take ownership of their own lines, even under a new item.
    blocks = {}
    headings = {}
    list_ends = {}
    owner = {}
    for token in MarkdownIt().parse(text):
        if not token.map:
            continue
        start, end = token.map
        if token.type == 'heading_open' and token.level == 0:
            headings[start] = int(token.tag[1])
        if token.type == 'list_item_open':
            list_ends[start] = end
        if token.type in ('paragraph_open', 'fence', 'code_block'):
            if token.type == 'paragraph_open' and start in list_ends:
                if any(_MARK.search(line) for line in lines[start:end]):
                    stop = list_ends[start]
                    while stop > end and not lines[stop - 1].strip():
                        stop -= 1
                    for j in range(start, stop):
                        owner[j] = start
            elif token.type == 'paragraph_open' and lines[start].startswith('**Summary:**'):
                # Some writers omit both the blank line and the list prefix before the first entry.
                end = next((j for j in range(start + 1, end) if _MARK.search(lines[j])), end)
            blocks[start] = (end, token.type)

    details = {}
    for j, parent in owner.items():
        if j >= blocks[parent][0]:
            indent = len(lines[parent]) - len(lines[parent].lstrip())
            details.setdefault(parent, []).append(lines[j][indent:])

    body, notes, candidates = [], [], []
    body_headings = []
    had_section = False
    level = 0
    i = 0
    while i < len(lines):
        if i in owner and owner[i] != i:
            i += 1
            continue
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
        children = '\n'.join(details.get(i, [])).rstrip()
        bullet = i in list_ends
        i = end
        if kind not in ('fence', 'code_block') and _MARK.search(block):
            if not level and not bullet and kind == 'paragraph_open' and not _MARK.match(block):
                # A sentence or table may discuss unrelated work too. Keep its context in place.
                body.append(_MARK.sub(r'**\2**', block))
                for line in original:
                    if _MARK.search(line):
                        candidates.append((False, line.strip(' |').replace(' | ', ' — '), ''))
            else:
                candidates.append((bool(level), _BULLET.sub('', block), children))
        elif not level:
            body.extend(original)
        elif block and block not in notes:
            notes.append(block)

    # Prefer the dedicated entries over incidental mentions. Keep additional citations and the
    # registry's first-occurrence-only extension link even if they were in a different section.
    items: list[str] = []
    seen: dict[str, int] = {}
    names, extensions = [], []
    extra = False
    for dedicated, block, children in sorted(candidates, key=lambda pair: not pair[0]):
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
            extra |= not dedicated
            items.append('- ' + entry)
            index = len(items) - 1
        else:
            index = seen[store.new_key(_MARK.search(block)[2])]
        # A duplicate parent may still carry unique, unmarked sub-bullets.
        if children and children not in items[index]:
            items[index] += '\n' + children

    if not items and not had_section:
        return text
    summaries = [note for note in notes if note.startswith('**Summary:**')]
    notes = [note for note in notes if not note.startswith('**Summary:**')]
    if items:
        keep = len(summaries) == 1 and not extra and not reclassified
        notes.insert(0, summaries[0] if keep else _summary(names, extensions))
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
