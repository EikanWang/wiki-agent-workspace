"""AI Radar items read in the app's reader, where any part of them is discussed with the agent.

A paper is its PDF (arXiv); a post, a model / dataset card, a repository's README or a release is Markdown. The copy
is kept in <snapshots>/radar/<name> and opened as the read-only document ".waw-radar/<name>" (like the PR copies
".waw-github/…": never a file in the wiki). Its sidecar <name>.json says what it is a copy of (title, link, item)."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from ..errors import ApiError
from . import settings as st
from . import store
from .sources import _gql, _id, http_get, http_get_bytes

PREFIX = ".waw-radar/"
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,160}\.(pdf|md)$")
ARXIV = re.compile(r"(?:arxiv\.org/(?:abs|pdf|html)/|huggingface\.co/papers/)(\d{4}\.\d{4,6})(?:v\d+)?", re.I)
GH_PR = re.compile(r"^https?://github\.com/([\w.-]+/[\w.-]+)/pull/(\d+)", re.I)
GH_RELEASE = re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+)/releases/tag/([^/?#]+)", re.I)
GH_REPO = re.compile(r"^https?://github\.com/([\w.-]+)/([\w.-]+?)(?:\.git)?/?(?:[?#].*)?$", re.I)
HF_CARD = re.compile(r"^https?://huggingface\.co/((?:datasets/|spaces/)?[\w.-]+/[\w.-]+)/?(?:[?#].*)?$", re.I)
HF_NOT_CARD = ("papers/", "blog/", "docs/", "api/", "learn/", "collections/", "posts/", "organizations/")
CONVERTER = 2  # a Markdown copy made by an older conversion is made again when opened
MIN_TEXT = 400  # a page whose text is shorter was not read (a script-only page, a paywall): the copy says so


def is_radar_path(rel: str) -> bool:
    return rel.replace("\\", "/").lstrip("/").startswith(PREFIX)


def library(snapshots_dir: Path) -> Path:
    return snapshots_dir / "radar"


def snapshot_path(snapshots_dir: Path, norm: str) -> Path | None:
    name = norm.replace("\\", "/").lstrip("/")[len(PREFIX):]
    if "/" in name or not NAME.match(name) or ".." in name:
        return None
    return library(snapshots_dir) / name


def meta(snapshots_dir: Path, norm: str) -> dict[str, Any]:
    p = snapshot_path(snapshots_dir, norm)
    try:
        return json.loads(p.with_name(p.name + ".json").read_text("utf-8")) if p else {}
    except (OSError, ValueError):
        return {}


def discussion_extra(snapshots_dir: Path, norm: str) -> str:
    """What the agent is told about the document: a copy of a paper / post, with where the original is."""
    m = meta(snapshots_dir, norm)
    what = "paper (its PDF)" if norm.endswith(".pdf") else "web page, converted to Markdown"
    lines = [f"This document is AI Radar's read-only copy of a {what}" + (f": \"{m['title']}\"" if m.get("title") else "") + "."]
    if m.get("url"):
        lines.append(f"The original: {m['url']}")
    if m.get("arxiv"):
        lines.append(f"It is arXiv {m['arxiv']}: the HTML version https://arxiv.org/html/{m['arxiv']} has the same text with its figures and "
                     f"is easier to search; the abstract page is https://arxiv.org/abs/{m['arxiv']}. Papers it cites can be fetched the same way.")
    lines.append("The user reads it to keep up with AI / deep learning: explain clearly and concretely (what is new, how it works, the "
                 "evidence, the limits, how it compares with earlier work), and say when something is not in the document. "
                 "Never modify this file.")
    return "\n".join(lines)


def _slug(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", t.lower()).strip("-")[:60].strip("-") or "item"


def _arxiv_of(it: dict[str, Any] | None, url: str) -> str | None:
    if it and it["id"].startswith(("arxiv:", "hf-paper:")):
        return it["id"].split(":", 1)[1]
    m = ARXIV.search(url)
    return m.group(1) if m else None


def _by_url(ctx: Any, url: str) -> dict[str, Any] | None:
    """The item a link is (a link in a digest): the latest days first."""
    want = url.rstrip("/")
    for day in store.days(ctx)[:30]:
        for x in store.items(ctx, day):
            if (x.get("url") or "").rstrip("/") == want:
                return {**x, "day": day}
    return None


def _atomic(p: Path, data: bytes) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)


async def prepare(ctx: Any, *, iid: str | None = None, url: str | None = None, refresh: bool = False) -> dict[str, Any]:
    """The reader's document for an item (or any link): {path, title, format}, or {pr: {repo, number}} for a pull request
    (the app's PR view reads those). The item is marked read."""
    it: dict[str, Any] | None = None
    if iid:
        found = store.item(ctx, iid)
        if found is None:
            raise ApiError(404, "ITEM_NOT_FOUND", "no such item")
        it = {**found, "day": found.get("day") or store.seen(ctx).get(iid)}
    elif url:
        it = _by_url(ctx, url)
    link = ((it or {}).get("url") or url or "").strip()
    if not re.match(r"^https?://[^\s/]+", link):
        raise ApiError(400, "INVALID_URL", "an http(s) link to read")
    pr = GH_PR.match(link)
    if pr:
        if it:
            store.set_marks(ctx, [it], {"read": True})
        return {"pr": {"repo": pr.group(1), "number": int(pr.group(2))}}
    aid = _arxiv_of(it, link)
    if aid and not it:  # a paper linked from a digest: its item (arXiv's or Daily Papers') names it
        it = next((x for x in (_with_item(ctx, f"arxiv:{aid}"), _with_item(ctx, f"hf-paper:{aid}")) if x), None)
    title = (it or {}).get("title") or ""
    lib = library(ctx.settings.snapshots_dir)
    pdf_link = aid is None and urlparse(link).path.lower().endswith(".pdf")
    if aid or pdf_link:
        name = f"arxiv-{aid}.pdf" if aid else f"{_slug(title or Path(urlparse(link).path).stem)}-{_id(link)[:8]}.pdf"
        p = lib / name
        if refresh or not p.is_file():
            data = await http_get_bytes(ctx, f"https://arxiv.org/pdf/{aid}" if aid else link)
            if not data.startswith(b"%PDF-"):
                raise ApiError(502, "NOT_A_PDF", f"{link} did not give a PDF")
            _atomic(p, data)
        fmt = "pdf"
    else:
        name = f"{_slug(title or urlparse(link).netloc + urlparse(link).path)}-{_id(link)[:8]}.md"
        p = lib / name
        if refresh or not p.is_file() or meta(ctx.settings.snapshots_dir, PREFIX + name).get("v") != CONVERTER:
            refresh = True
            text, found_title = await _markdown(ctx, it, link)
            title = title or found_title or link
            _atomic(p, text.encode("utf-8"))
        fmt = "markdown"
    old = meta(ctx.settings.snapshots_dir, PREFIX + name)
    title = title or old.get("title") or (f"arXiv {aid}" if aid else link)
    info = {"title": title, "url": f"https://arxiv.org/abs/{aid}" if aid else link, "item": (it or {}).get("id") or old.get("item"),
            "source": (it or {}).get("source") or old.get("source"), "kind": (it or {}).get("kind") or old.get("kind"),
            "arxiv": aid, "v": CONVERTER, "fetched_at": old.get("fetched_at") if old and not refresh else time.time()}
    _atomic(p.with_name(p.name + ".json"), json.dumps(info, ensure_ascii=False).encode("utf-8"))
    if it:
        store.set_marks(ctx, [it], {"read": True})
    return {"path": PREFIX + name, "title": title, "format": fmt, "url": info["url"]}


def _with_item(ctx: Any, iid: str) -> dict[str, Any] | None:
    x = store.item(ctx, iid)
    return {**x, "day": x.get("day") or store.seen(ctx).get(iid)} if x else None


# ---------------------------------------------------------------------- Markdown copies

def _header(it: dict[str, Any] | None, link: str, title: str, ctx: Any) -> str:
    bits = []
    if it:
        names = {s["id"]: s["name"] for s in st.load(ctx)["sources"]}
        bits.append(names.get(it.get("source") or "", it.get("source") or ""))
        if it.get("published"):
            bits.append(str(it["published"])[:10])
        if it.get("authors"):
            bits.append(", ".join(it["authors"][:6]) + (" et al." if len(it["authors"]) > 6 else ""))
    bits.append(f"[original]({link})")
    disc = ((it or {}).get("extra") or {}).get("discussion")
    if disc:
        bits.append(f"[discussion]({disc})")
    return f"# {title}\n\n> {' · '.join(b for b in bits if b)}\n\n"


def _front_matter(md: str) -> str:
    return re.sub(r"\A\ufeff?---[ \t]*\r?\n.*?\r?\n---[ \t]*\r?\n", "", md, flags=re.S)


def _html_parts(md: str, base: str) -> str:
    """The HTML in a README / card / release note (a benchmark table, centred logos, badges), as Markdown: the reader
    shows Markdown with no raw HTML. HTML blocks next to each other (blank lines between) are one part; a paragraph
    with HTML in it is turned as a whole. The Markdown around them is kept as it is."""
    from lxml import html as lh
    from markdown_it import MarkdownIt

    lines = md.split("\n")
    mdi = MarkdownIt("commonmark", {"html": True}).enable("table")
    toks = mdi.parse(md)
    spans: list[list[int]] = []
    for i, t in enumerate(toks):
        if t.level != 0 or not t.map:
            continue
        if t.type == "html_block" or (t.type == "paragraph_open" and i + 1 < len(toks)
                                      and any(c.type == "html_inline" for c in (toks[i + 1].children or []))):
            a, b = t.map
            if spans and spans[-1][2] == "html" and t.type == "html_block" and all(not x.strip() for x in lines[spans[-1][1]:a]):
                spans[-1][1] = b
            else:
                spans.append([a, b, "html" if t.type == "html_block" else "para"])
    if not spans:
        return md
    out, at = [], 0
    for a, b, kind in spans:
        out.append("\n".join(lines[at:a]))
        part = "\n".join(lines[a:b])
        html = part if kind == "html" else mdi.render(part)
        try:
            el = lh.fragment_fromstring(html, create_parent="div")
            for x in el.xpath(".//style|.//script|.//noscript|.//template|.//svg|.//iframe"):
                x.drop_tree()
            conv = re.sub(r"\n{3,}", "\n\n", _Md(base).block(el)).strip()
        except Exception:  # noqa: BLE001 — (not HTML after all) kept as it was
            conv = part
        out.append("\n" + conv + "\n" if conv else "")
        at = b
    out.append("\n".join(lines[at:]))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out))


async def _markdown(ctx: Any, it: dict[str, Any] | None, link: str) -> tuple[str, str | None]:
    title = (it or {}).get("title")
    body: str | None = None
    page_title: str | None = None
    rel = GH_RELEASE.match(link)
    repo = GH_REPO.match(link)
    card = HF_CARD.match(link)
    try:
        if rel:
            page_title = f"{rel.group(1)}/{rel.group(2)} {rel.group(3)}"
            body = await _gh_release(ctx, rel.group(1), rel.group(2), rel.group(3))
        elif repo and repo.group(1).lower() not in ("orgs", "topics", "collections", "sponsors"):
            page_title = f"{repo.group(1)}/{repo.group(2)}"
            body = await _gh_readme(ctx, repo.group(1), repo.group(2))
        elif card and not card.group(1).lower().startswith(HF_NOT_CARD):
            page_title = card.group(1)
            body = _absolute_md(await http_get(ctx, f"https://huggingface.co/{card.group(1)}/raw/main/README.md"), f"https://huggingface.co/{card.group(1)}/resolve/main/")
    except Exception:  # noqa: BLE001 — the page itself is read next
        body = None
    err = None
    if not body:
        try:
            found, body = html_to_markdown(await http_get(ctx, link), link)
            page_title = page_title or found
        except Exception as e:  # noqa: BLE001 — the copy says what could not be read
            err = str(e)[:300]
    if not body or len(re.sub(r"\W+", "", body)) < MIN_TEXT // 4:
        summary = (it or {}).get("summary") or ""
        why = f"The page could not be read here ({err})." if err else "The page has little text that could be read here (it may need a browser or a sign-in)."
        body = (f"{summary}\n\n" if summary else "") + f"*{why} Open the [original]({link}).*\n"
    title = title or page_title or link
    return _header(it, link, title, ctx) + body.strip() + "\n", page_title


def _absolute_md(md: str, base: str) -> str:
    """A README / card / release note for the reader: no front matter, its HTML as Markdown, relative links and images
    made absolute (the copy is read elsewhere)."""
    md = _html_parts(_front_matter(md.replace("\r\n", "\n")), base)
    def fix(m: re.Match[str]) -> str:
        target = m.group(2)
        if re.match(r"^(?:[a-z][a-z0-9+.-]*:|#|/)", target, re.I):
            return m.group(0) if not target.startswith("/") else f"{m.group(1)}({urljoin(base, target)})"
        return f"{m.group(1)}({urljoin(base, target)})"
    return re.sub(r"(!?\[[^\]]*\])\(([^)\s]+)\)", fix, md)


async def _gh_release(ctx: Any, owner: str, name: str, tag: str) -> str | None:
    q = "query($o:String!,$n:String!,$t:String!){ repository(owner:$o,name:$n){ release(tagName:$t){ name tagName description publishedAt } } }"
    d = await asyncio.to_thread(_gql(ctx), q, {"o": owner, "n": name, "t": tag})
    r = (((d or {}).get("repository") or {}).get("release")) or {}
    text = r.get("description")
    return _absolute_md(text, f"https://github.com/{owner}/{name}/blob/HEAD/") if text else None


README = "query($o:String!,$n:String!){ repository(owner:$o,name:$n){ description " + " ".join(
    f'f{i}: object(expression:"HEAD:{f}"){{ ... on Blob {{ text }} }}' for i, f in enumerate(("README.md", "readme.md", "README.rst", "README"))) + " } }"


async def _gh_readme(ctx: Any, owner: str, name: str) -> str | None:
    d = await asyncio.to_thread(_gql(ctx), README, {"o": owner, "n": name})
    r = (d or {}).get("repository") or {}
    text = next((r[f"f{i}"]["text"] for i in range(4) if (r.get(f"f{i}") or {}).get("text")), None)
    if not text:
        return None
    text = _absolute_md(text, f"https://github.com/{owner}/{name}/raw/HEAD/")
    return (f"*{r['description']}*\n\n" if r.get("description") else "") + text


# ---------------------------------------------------------------------- HTML → Markdown

DROP = ("//script", "//style", "//noscript", "//template", "//svg", "//iframe", "//form", "//button", "//nav", "//footer",
        "//aside", "//dialog", "//*[@aria-hidden='true']", "//*[@hidden]", "//header[not(ancestor::article)]",
        "//*[contains(concat(' ', normalize-space(@class), ' '), ' sr-only ')]")
BLOCKS = {"p", "div", "section", "article", "main", "figure", "header", "details", "summary", "dl", "dd", "dt", "address", "center"}


def html_to_markdown(text: str, base: str) -> tuple[str | None, str]:
    """(the page's title, its main text as Markdown): the article / main element, else the block with the most paragraph text."""
    from lxml import html as lh

    doc = lh.document_fromstring(text.encode("utf-8") if isinstance(text, str) else text)
    title = next((m.get("content") for m in doc.xpath("//meta[@property='og:title' or @name='twitter:title']") if m.get("content")), None)
    if not title:
        t = doc.find(".//title")
        title = t.text_content().strip() if t is not None and t.text_content() else None
    for path in DROP:
        for el in doc.xpath(path):
            if el.getparent() is not None:
                el.drop_tree()
    root = _main(doc)
    md = _Md(base).block(root)
    md = re.sub(r"[ \t]+\n", "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    if title:  # the page's own H1 repeats the title the copy's header has
        first = re.match(r"\A#{1,3} (.*)\n*", md)
        md = md[first.end():] if first and _same(first.group(1), title) else md
    return (title.strip() if title else None), md


def _same(a: str, b: str) -> bool:
    n = lambda s: re.sub(r"\W+", "", s.lower())  # noqa: E731
    return bool(n(a)) and (n(a) in n(b) or n(b) in n(a))


def _main(doc: Any) -> Any:
    def size(el: Any) -> int:
        return sum(len(p.text_content()) for p in el.iter("p", "li", "pre", "h2", "h3", "blockquote"))
    for xp in ("//article", "//main", "//*[@role='main']"):
        cands = [(size(e), e) for e in doc.xpath(xp)]
        cands = [c for c in cands if c[0] > 500]
        if cands:
            return max(cands, key=lambda c: c[0])[1]
    score: dict[Any, int] = {}
    for p in doc.iter("p"):
        par = p.getparent()
        if par is not None:
            score[par] = score.get(par, 0) + len(p.text_content())
    if score:
        best = max(score, key=lambda e: score[e])
        # a few paragraphs in a wrapper of their own: their common parent
        up = best.getparent()
        while up is not None and up.tag not in ("body", "html") and size(up) < size(best) * 1.3:
            best, up = up, up.getparent()
        return best
    body = doc.find(".//body")
    return body if body is not None else doc


class _Md:
    def __init__(self, base: str) -> None:
        self.base = base

    def url(self, v: str | None) -> str | None:
        if not v or v.startswith(("javascript:", "data:", "mailto:")):
            return None
        return urljoin(self.base, v.strip())

    def inline(self, el: Any) -> str:
        out = [_ws(el.text)]
        for c in el:
            out.append(self.node(c))
            out.append(_ws(c.tail))
        return "".join(out)

    def block(self, el: Any) -> str:
        return self.node(el)

    def node(self, el: Any) -> str:
        tag = el.tag.lower() if isinstance(el.tag, str) else ""
        if not tag:
            return ""
        if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            t = " ".join(self.inline(el).split())
            return f"\n\n{'#' * int(tag[1])} {t}\n\n" if t else ""
        if tag == "pre":
            code = el.text_content().strip("\n")
            lang = next((c[9:] for c in (el.get("class") or "").split() + " ".join(x.get("class") or "" for x in el.iter("code")).split()
                         if c.startswith("language-")), "")
            return f"\n\n```{lang}\n{code}\n```\n\n" if code.strip() else ""
        if tag == "br":
            return "  \n"
        if tag == "hr":
            return "\n\n---\n\n"
        if tag in ("strong", "b"):
            t = self.inline(el).strip()
            return f"**{t}**" if t else ""
        if tag in ("em", "i", "cite"):
            t = self.inline(el).strip()
            return f"*{t}*" if t else ""
        if tag == "code":
            t = el.text_content()
            return f"`{t}`" if t.strip() else ""
        if tag in ("sup", "sub"):
            return f"<{tag}>{el.text_content().strip()}</{tag}>"
        if tag == "a":
            t = self.inline(el).strip()
            href = self.url(el.get("href"))
            if not t:
                return ""
            return f"[{t}]({href})" if href and href.startswith("http") and "\n" not in t else t
        if tag in ("img", "picture"):
            img = el if tag == "img" else next(iter(el.iter("img")), None)
            if img is None:
                return ""
            src = self.url(img.get("src") or img.get("data-src") or (img.get("srcset") or "").split(" ")[0])
            alt = " ".join((img.get("alt") or "").split()).replace("]", "")
            return f"![{alt}]({src})" if src and src.startswith("http") else ""
        if tag in ("ul", "ol"):
            rows = []
            k = 0
            for li in el:
                if not isinstance(li.tag, str) or li.tag.lower() != "li":
                    continue
                k += 1
                t = self.block_children(li).strip()
                if not t:
                    continue
                mark = f"{k}. " if tag == "ol" else "- "
                rows.append(mark + t.replace("\n", "\n" + " " * len(mark)))
            return "\n\n" + "\n".join(rows) + "\n\n" if rows else ""
        if tag == "blockquote":
            t = self.block_children(el).strip()
            return "\n\n" + "\n".join("> " + line for line in t.split("\n")) + "\n\n" if t else ""
        if tag == "table":
            return self.table(el)
        if tag == "figcaption":
            t = " ".join(self.inline(el).split())
            return f"\n\n*{t}*\n\n" if t else ""
        if tag in BLOCKS or tag in ("li", "body", "html", "tbody"):
            t = self.block_children(el).strip()
            return f"\n\n{t}\n\n" if t else ""
        return self.inline(el)

    def block_children(self, el: Any) -> str:
        t = self.inline(el)
        return re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() if not line.startswith(("    ", "  ")) else line.rstrip() for line in t.split("\n")))

    def table(self, el: Any) -> str:
        rows = []
        for tr in el.iter("tr"):
            tds = [c for c in tr if isinstance(c.tag, str) and c.tag.lower() in ("td", "th")]
            # a cell's blocks (a benchmark and its name, a metric and its value): one line, " · " between them
            cells = [_cell(self.inline(c)) for c in tds]
            if len(tds) == 1 and (tds[0].get("colspan") or "1") != "1" and cells[0]:
                cells = [f"**{cells[0]}**"]  # a section of the table
            if cells:
                rows.append(cells)
        if not rows:
            return ""
        n = max(len(r) for r in rows)
        rows = [r + [""] * (n - len(r)) for r in rows]
        lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * n] + ["| " + " | ".join(r) + " |" for r in rows[1:]]
        return "\n\n" + "\n".join(lines) + "\n\n"


def _cell(t: str) -> str:
    """A table cell's blocks on one line: " · " between them, a label and its number ("Pass@1 **20.4**") together."""
    parts: list[str] = []
    for x in (" ".join(x.split()) for x in re.split(r"\n\s*\n", t)):
        if not x:
            continue
        if parts and re.fullmatch(r"\**[-+]?[\d.,]+%?\**", x) and not re.fullmatch(r"\**[-+]?[\d.,]+%?\**", parts[-1]):
            parts[-1] += " " + x
        else:
            parts.append(x)
    return " · ".join(parts).replace("|", "\\|")


def _ws(t: str | None) -> str:
    return re.sub(r"\s+", " ", t) if t else ""


def library_files(snapshots_dir: Path) -> list[dict[str, Any]]:
    """What was read (newest first): for the radar chat, which can open them."""
    d = library(snapshots_dir)
    out = []
    for p in d.glob("*.json") if d.is_dir() else []:
        try:
            m = json.loads(p.read_text("utf-8"))
        except (OSError, ValueError):
            continue
        doc = p.with_name(p.name[:-5])
        if doc.is_file():
            out.append({**m, "file": str(doc), "path": PREFIX + doc.name,
                        "read_at": dt.datetime.fromtimestamp(p.stat().st_mtime, dt.timezone.utc).isoformat()})
    return sorted(out, key=lambda x: x["read_at"], reverse=True)
