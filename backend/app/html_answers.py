"""HTML answers: a second answer format next to Markdown.

In HTML mode the agent is asked to give an answer that has a shape (options to compare, a flow, data, a report on
its work) as one self-contained page in a closing ```waw-html block. The app shows the page in the conversation in a
sandboxed frame: the page is served from here with a Content-Security-Policy that gives it an origin of its own (no
cookies, no API), no network and only inline scripts. Short answers stay Markdown in either mode."""

from __future__ import annotations

import re
from html import unescape
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import Response

from .deps import AppContext, require_auth
from .errors import forbidden, not_found
from .models import Message

router = APIRouter()

FORMATS = ("markdown", "html")

# ```waw-html … </html> ``` — the page ends at its </html>, so ``` inside the page (a code sample) does not end it;
# a missing closing fence at the very end of the answer is accepted
_BLOCK_RE = re.compile(r"^```waw-html[ \t]*\r?\n([\s\S]*?</html>)\s*(?:```[ \t]*(?=\r?\n|\Z)|\Z)", re.M | re.I)
_OPEN_RE = re.compile(r"^```waw-html[ \t]*$", re.M | re.I)
_TITLE_RE = re.compile(r"<title[^>]*>([\s\S]*?)</title>", re.I)
_DROP_RE = re.compile(r"<(script|style|title|svg)\b[\s\S]*?</\1\s*>|<!--[\s\S]*?-->|<!doctype[^>]*>", re.I)
PAGE_TEXT_CHARS = 4000  # of a page's text kept as context for later turns

INSTRUCTIONS = """Instructions: the form of this answer is an HTML page. The user chose HTML answers: the app shows a page you write inside the conversation, and they read that instead of a long text.

1. If the answer is short and has no structure (a fact, yes / no, a few sentences, a note about a small change you made), answer in plain Markdown as usual, with no page.
2. Otherwise write first a summary of at most four sentences in plain text (the conclusion itself, not an announcement of the page and not a retelling of it), then exactly one block:

```waw-html
<!doctype html>
<html> … a complete page … </html>
```

The page:
- A <title> of a few words: the app shows it as the name of the page.
- One self-contained file. Inline <style> and <script> only. Nothing is loaded from the network (scripts, styles, fonts, images and requests are blocked, and so are window.open and downloads): draw diagrams and charts as inline SVG, and embed a picture only as a data: URL.
- Show, do not tell. For each thing you explain, use the richest form it really supports, in this order:
  1. Interactive: the user acts and sees the effect. Controls that drive a diagram or a chart (a slider for a parameter, a toggle between designs, a click on a part to show its detail), a small simulation, a step-through they control.
  2. Animated: anything that happens over time or in an order (a request going through the system, data through a pipeline, a state machine changing state, an algorithm's steps, before → after). Prefer the step player below (the user can pause and step) to a loop; CSS animations, SVG <animate> / <animateMotion>, requestAnimationFrame and <canvas> work too.
  3. A static picture: an SVG diagram for structure or architecture, an SVG chart for numbers, a timeline, an annotated diff.
  4. Text, only for what has no visual form, and as labels and captions of the pictures. Cards side by side to compare options, a table for exact values, tabs or <details> for layers of detail.
  Each picture, motion or control must carry information: it shows what the text would otherwise have to say. Motion for decoration, and an animation of something that has no order, are noise. A picture must be true to what you know: invent no numbers, steps or parts to fill it; what is assumed is marked as such.
- The main point first, in a box the reader gets in ten seconds; the detail below it. A report on work you did goes in this order: what changed, why, what is risky or not verified, what the user must check.
- Mark what is uncertain or not verified where it is said.
- The app adds a base stylesheet before yours (system font, readable width, tables, code, light and dark colours), so write only the styles you need and use its colours: var(--bg) var(--fg) var(--muted) var(--line) var(--card) var(--accent) var(--ok) var(--warn) var(--bad). It has the classes .tldr .grid .card .badge (with .ok .warn .bad) .kpi .muted, and tabs: <nav class="tabs"><button data-tab="a">A</button>…</nav> with <section data-panel="a">…</section>.
- The step player: <div class="player"> … </div> around a diagram whose elements (SVG or HTML) have data-step="1", "2", …: the app adds play / pause / back / forward controls and a step slider; an element is dimmed before its step and shown from it on (with data-show="now": only at its step, e.g. a token that moves along, or a caption <p class="caption" data-step="2">, which is shown at its step only). The current step is .now (it gets an accent outline), and the player sends a "step" event (event.detail.step, .steps) for your own script to move things. Options: data-interval="1500" (ms per step), data-loop, data-manual (no autoplay; it plays by itself once it is on screen otherwise, unless the user prefers reduced motion). The page is shown in light or dark: never set a background without its text colour.
- Links are <a href>. A link to a file, a section, a page or lines has the same target as in Markdown answers (the absolute path plus the fragment) and opens that place in the app; a web link is shown to the user by the app, to open in a new tab.
- When the user has something to decide or tune (pick an option, order items, set values), add the controls and a button that calls waw.prompt(text): the app puts that text into the user's reply box, so their choice comes back to you as their next message. Write the text as the user's complete instruction to you.
- The page is shown in the conversation, in a column that can be as narrow as 400 px, and the user can expand it to the whole window: the layout must work at both widths (.grid wraps by itself; a wide table goes in a box with overflow-x:auto, and so does a diagram, with a min-width that keeps its text readable).
- As small as the content needs: no frameworks, no decoration, no filler.
- The page goes in your answer itself, in that block. Do not save it as a file.

All other instructions above still apply (when to change files, how to refer to files). After the block write only a closing section that those instructions require."""

MARKDOWN_NOTE = "Instructions: the form of this answer is Markdown as usual, with no ```waw-html page (the user switched back from HTML answers)."


def effective(requested: str | None, *, structured: bool = False) -> str:
    """The format of a turn's answer. A turn whose answer the app reads itself (a review's comments, a handoff, a
    chat turned into wiki pages) stays Markdown."""
    return "html" if requested == "html" and not structured else "markdown"


def with_format(prompt: str, fmt: str, prior: list[dict[str, str]] | None = None) -> str:
    """The prompt with the answer format at its end. Markdown is the default and adds nothing, except right after
    an HTML answer in the same discussion (the agent would go on writing pages)."""
    if fmt == "html":
        return prompt + "\n\n" + INSTRUCTIONS
    last = next((m["content"] for m in reversed(prior or []) if m.get("role") == "agent"), "")
    if _OPEN_RE.search(last or ""):
        return prompt + "\n\n" + MARKDOWN_NOTE
    return prompt


def pages(text: str) -> list[str]:
    """The complete pages of an answer, in order."""
    return [m.group(1) for m in _BLOCK_RE.finditer(text or "")]


def title(html: str) -> str:
    m = _TITLE_RE.search(html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", "", m.group(1))).strip()[:120] if m else ""


def page_text(html: str, limit: int = PAGE_TEXT_CHARS) -> str:
    """What a page says, without its markup, styles and scripts."""
    body = _DROP_RE.sub(" ", html)
    body = re.sub(r"<(?:br|/p|/div|/li|/tr|/h[1-6]|/section|/summary|/details)\b[^>]*>", "\n", body, flags=re.I)
    body = unescape(re.sub(r"<[^>]*>", " ", body))
    lines = [re.sub(r"[ \t\r\f\v]+", " ", x).strip() for x in body.split("\n")]
    out = "\n".join(x for x in lines if x)
    return out if len(out) <= limit else out[:limit].rstrip() + " …"


def without_pages(text: str) -> str:
    """An answer as context for a later turn: each page replaced by what it says (the summary before it stays)."""
    def note(m: re.Match[str]) -> str:
        said = page_text(m.group(1))
        return "[an HTML page was shown to the user here; its text:]\n" + said + "\n[end of the page]" if said else "[an HTML page was shown to the user here]"

    return _BLOCK_RE.sub(note, text or "")


def trim_prior(prior: list[dict[str, str]] | None) -> list[dict[str, str]] | None:
    if not prior:
        return prior
    return [{**m, "content": without_pages(m["content"])} if m.get("role") == "agent" else m for m in prior]


# What a page may do: run its own inline scripts and styles and show data: / blob: pictures. `sandbox` without
# allow-same-origin gives it an origin of its own (no cookies, no storage, no API of the app); nothing is loaded or
# sent over the network, forms are not submitted (allow-forms only lets their submit handlers run). No allow-popups,
# allow-downloads or allow-top-navigation: each is a request to a URL the page chooses, so a way to send out what the
# page holds (a page is written by an agent that may have read hostile text); a web link goes to the app, which shows
# its URL for the user to open. The frame showing the page has the same sandbox (frontend HtmlAnswer.tsx).
SANDBOX = "allow-scripts allow-forms"
CONTENT_CSP = ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; "
               "media-src data: blob:; font-src data:; form-action 'none'; base-uri 'none'")
CSP = f"sandbox {SANDBOX}; {CONTENT_CSP}; frame-ancestors 'self'"

BASE_CSS = """
:root{color-scheme:light dark;--bg:#fff;--fg:#1a1c1f;--muted:#6b7077;--line:#dfe2e6;--card:#f6f7f9;--accent:#1f7fe0;--ok:#00873a;--warn:#c24a06;--bad:#d42a26;
--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,"Liberation Mono",monospace}
@media(prefers-color-scheme:dark){:root{--bg:#181818;--fg:#f2f2f2;--muted:#a3a3a3;--line:#3a3b3e;--card:#222326;--accent:#83c3ff;--ok:#40c977;--warn:#ff8549;--bad:#ff6764}}
*{box-sizing:border-box}
html{background:var(--bg);color:var(--fg);font:15px/1.55 system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,"Noto Sans",sans-serif}
body{margin:0 auto;padding:16px 20px 24px;max-width:1100px}
h1{font-size:1.5em;margin:0 0 .5em}h2{font-size:1.2em;margin:1.4em 0 .5em}h3{font-size:1.05em;margin:1.2em 0 .4em}
p,ul,ol{margin:.5em 0}a{color:var(--accent)}hr{border:0;border-top:1px solid var(--line);margin:1.2em 0}
code,pre{font-family:var(--mono);font-size:.9em}code{background:var(--card);padding:1px 4px;border-radius:4px}
pre{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 12px;overflow:auto}pre code{background:none;padding:0}
table{border-collapse:collapse;width:100%;margin:.6em 0}th,td{border-bottom:1px solid var(--line);padding:6px 10px;text-align:left;vertical-align:top}
th{font-size:.85em;color:var(--muted);font-weight:600}
details{border:1px solid var(--line);border-radius:8px;padding:6px 12px;margin:.5em 0}summary{cursor:pointer;font-weight:600}
button,input,select,textarea{font:inherit;color:inherit}
button{border:1px solid var(--line);background:var(--bg);border-radius:8px;padding:5px 12px;cursor:pointer}button:hover{border-color:var(--accent)}
svg{max-width:100%;height:auto}svg text{fill:currentColor}
.muted{color:var(--muted)}
.tldr{border:1px solid var(--line);border-left:4px solid var(--accent);background:var(--card);border-radius:8px;padding:10px 14px;margin:0 0 1em}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:12px;margin:.8em 0}
.card{border:1px solid var(--line);background:var(--card);border-radius:10px;padding:12px 14px}.card>:first-child{margin-top:0}.card>:last-child{margin-bottom:0}
.badge{display:inline-block;padding:1px 8px;border-radius:999px;border:1px solid var(--line);font-size:.8em;white-space:nowrap}
.badge.ok,.ok{color:var(--ok)}.badge.warn,.warn{color:var(--warn)}.badge.bad,.bad{color:var(--bad)}
.badge.ok,.badge.warn,.badge.bad{border-color:currentColor}
.kpi{font-size:1.7em;font-weight:650;line-height:1.2}
.tabs{display:flex;gap:4px;flex-wrap:wrap;border-bottom:1px solid var(--line);margin:1em 0 .8em}
.tabs button{border:0;border-bottom:2px solid transparent;border-radius:0;background:none;padding:6px 12px;color:var(--muted)}
.tabs button.active{color:var(--fg);border-bottom-color:var(--accent)}
.player [data-step]{transition:opacity .35s ease,outline-color .35s ease}
.player [data-step]:not(.on){opacity:.13}.player [data-step][data-show=now]:not(.now){opacity:0}
.player .caption[data-step]:not(.now){display:none}.player .caption{margin:.5em 0;min-height:1.6em}
.player :not(svg *).now:not(.caption){outline:2px solid var(--accent);outline-offset:2px;border-radius:6px}
.player svg .now:not([data-show=now]){filter:drop-shadow(0 0 3px var(--accent))}
.player-bar{display:flex;align-items:center;gap:6px;margin:.6em 0 0}.player-bar button{padding:2px 10px;min-width:2.4em}
.player-bar input{flex:1;accent-color:var(--accent)}.player-at{color:var(--muted);font-size:.85em;font-variant-numeric:tabular-nums;white-space:nowrap}
@media(prefers-reduced-motion:reduce){*,*::before,*::after{animation-duration:.01ms!important;animation-iteration-count:1!important;transition-duration:.01ms!important}}
"""

# waw.prompt(text): hand a text to the app (it goes into the user's reply box; a page saved as a file copies it);
# links are handed to the app (a file is opened there, a web link is shown for the user to open); the page's height, so the app can size the frame;
# tabs ([data-tab] buttons in a .tabs bar show the [data-panel] of the same name); the step player (.player with
# [data-step] parts: controls, autoplay once on screen); what the user selects (the app offers "Ask about this")
BASE_JS = """
(function(){
var framed=parent!==window;
function post(m){try{if(framed)parent.postMessage(m,"*")}catch(e){}}
function copy(t){try{navigator.clipboard.writeText(t).then(function(){alert("Copied: paste it as your reply to the agent.")},function(){prompt("Copy this as your reply to the agent:",t)})}catch(e){prompt("Copy this as your reply to the agent:",t)}}
window.waw={prompt:function(t){t=String(t==null?"":t).slice(0,20000);if(framed)post({waw:"prompt",text:t});else copy(t)}};
document.addEventListener("click",function(e){var a=e.target&&e.target.closest?e.target.closest("a[href]"):null;if(!a)return;
var h=a.getAttribute("href")||"";if(!h||h.charAt(0)==="#"||/^(data|blob|javascript):/i.test(h))return;
var web=/^(https?|mailto):/i.test(h);
if(!framed){if(web){a.target="_blank";a.rel="noopener noreferrer"}else e.preventDefault();return}
e.preventDefault();post({waw:web?"link":"open",href:h})});
function size(){post({waw:"height",height:Math.ceil(Math.max(document.documentElement.offsetHeight,document.body?document.body.scrollHeight:0))})}
function tab(b){var bar=b.closest(".tabs")||b.parentNode,all=[].slice.call(bar.querySelectorAll("[data-tab]")),
names=all.map(function(x){return x.getAttribute("data-tab")}),on=b.getAttribute("data-tab");
all.forEach(function(x){x.classList.toggle("active",x===b)});
[].forEach.call(document.querySelectorAll("[data-panel]"),function(p){var n=p.getAttribute("data-panel");if(names.indexOf(n)>=0)p.hidden=n!==on})}
document.addEventListener("click",function(e){var b=e.target&&e.target.closest?e.target.closest("[data-tab]"):null;if(b)tab(b)});
var said="";
function sel(){var s=getSelection(),t=s&&!s.isCollapsed&&s.rangeCount?String(s).trim():"";
if(!t){if(said){said="";post({waw:"select",text:""})}return}
var r=s.getRangeAt(0).getBoundingClientRect();said=t;post({waw:"select",text:t.slice(0,20000),left:r.left,right:r.right,top:r.top,bottom:r.bottom})}
["mouseup","keyup","touchend"].forEach(function(n){document.addEventListener(n,function(){setTimeout(sel,10)})});
function player(p){
var parts=[].slice.call(p.querySelectorAll("[data-step]")),n=0;
parts.forEach(function(x){n=Math.max(n,parseInt(x.getAttribute("data-step"),10)||0)});if(!n||p.querySelector(".player-bar"))return;
var at=1,timer=null,ms=Math.max(200,parseInt(p.getAttribute("data-interval"),10)||1500),loop=p.hasAttribute("data-loop");
var bar=document.createElement("div");bar.className="player-bar";
bar.innerHTML='<button type="button" data-a="first" title="First step" aria-label="First step">\u23EE</button><button type="button" data-a="prev" title="Step back" aria-label="Step back">\u25C0</button>'
+'<button type="button" data-a="play" title="Play" aria-label="Play">\u25B6</button><button type="button" data-a="next" title="Step forward" aria-label="Step forward">\u25B6\u2759</button>'
+'<input type="range" min="1" max="'+n+'" value="1" aria-label="Step"><span class="player-at"></span>';
p.appendChild(bar);
var range=bar.querySelector("input"),play=bar.querySelector('[data-a="play"]'),lab=bar.querySelector(".player-at");
function go(k){at=Math.max(1,Math.min(n,k));p.setAttribute("data-at",at);
parts.forEach(function(x){var s=parseInt(x.getAttribute("data-step"),10)||0;x.classList.toggle("on",s<=at);x.classList.toggle("now",s===at)});
range.value=at;lab.textContent=at+" / "+n;try{p.dispatchEvent(new CustomEvent("step",{detail:{step:at,steps:n}}))}catch(e){}}
function stop(){if(timer){clearInterval(timer);timer=null}play.textContent="\u25B6";play.title="Play";play.setAttribute("aria-label","Play")}
function start(){stop();if(at>=n)go(1);play.textContent="\u23F8";play.title="Pause";play.setAttribute("aria-label","Pause");
timer=setInterval(function(){if(at<n)go(at+1);else if(loop)go(1);else stop()},ms)}
bar.addEventListener("click",function(e){var b=e.target.closest("button");if(!b)return;var a=b.getAttribute("data-a");
if(a==="play"){if(timer)stop();else start()}else{stop();go(a==="first"?1:a==="prev"?at-1:at+1)}});
range.addEventListener("input",function(){stop();go(+range.value)});
p.waw={go:go,play:start,pause:stop};go(1);
var calm=window.matchMedia&&matchMedia("(prefers-reduced-motion: reduce)").matches;
if(calm||p.hasAttribute("data-manual"))return;
if(window.IntersectionObserver){var io=new IntersectionObserver(function(es){if(es[0].isIntersecting){io.disconnect();start()}});io.observe(p)}else start()}
document.addEventListener("DOMContentLoaded",function(){
[].forEach.call(document.querySelectorAll(".tabs"),function(bar){var b=bar.querySelector("[data-tab].active")||bar.querySelector("[data-tab]");if(b)tab(b)});
[].forEach.call(document.querySelectorAll(".player"),player);
size();if(window.ResizeObserver)new ResizeObserver(size).observe(document.documentElement)});
addEventListener("load",size);
})();
"""

_HEAD_RE = re.compile(r"<head[^>]*>", re.I)
_HTML_RE = re.compile(r"<html[^>]*>", re.I)
_DOCTYPE_RE = re.compile(r"\s*<!doctype[^>]*>", re.I)


def compose(html: str, *, standalone: bool = False) -> str:
    """The page as served: the app's base stylesheet and helpers go first in its <head>, so the page's own styles win.
    A downloaded page (`standalone`) carries the network rules itself."""
    head = ('<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            + (f'<meta http-equiv="Content-Security-Policy" content="{CONTENT_CSP}">' if standalone else "")
            + f"<style>{BASE_CSS}</style><script>{BASE_JS}</script>")
    m = _HEAD_RE.search(html)
    if m:
        return html[:m.end()] + head + html[m.end():]
    m = _HTML_RE.search(html) or _DOCTYPE_RE.match(html)
    at = m.end() if m else 0
    return html[:at] + f"<head>{head}</head>" + html[at:]


def _filename(html: str) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", title(html)).strip("-.")[:80]
    return (name or "page") + ".html"


@router.get("/threads/{thread_id}/messages/{message_id}/pages/{index}")
def get_page(thread_id: str, message_id: str, index: int, request: Request, download: bool = False, ctx: AppContext = Depends(require_auth)) -> Any:
    """A page of an agent's answer (its `index`-th ```waw-html block), for the sandboxed frame that shows it."""
    # shown in a frame of the app only: as a tab of its own the page could navigate itself anywhere (the app's
    # frame-src stops that in the frame). Browsers say what a request is for; a download is a file, not shown.
    dest = request.headers.get("sec-fetch-dest")
    if not download and dest and dest != "iframe":
        raise forbidden("a page of an answer is shown in the conversation only", "PAGE_NOT_FRAMED")
    with ctx.db.read() as s:
        m = s.get(Message, message_id)
        content = m.content if m is not None and m.thread_id == thread_id and m.role == "agent" else None
    found = pages(content or "")
    if content is None or not 0 <= index < len(found):
        raise not_found("page not found", "PAGE_NOT_FOUND")
    html = found[index]
    headers = {"Content-Security-Policy": CSP, "X-Frame-Options": "SAMEORIGIN", "X-Content-Type-Options": "nosniff",
               "Cache-Control": "private, no-cache", "Referrer-Policy": "no-referrer",
               "Content-Disposition": f'attachment; filename="{_filename(html)}"' if download else "inline"}
    return Response(content=compose(html, standalone=download), media_type="text/html; charset=utf-8", headers=headers)
