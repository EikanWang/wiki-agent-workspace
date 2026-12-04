"""HTML answers: the answer format of a turn, the page of an answer and the frame it is served for."""

from __future__ import annotations

from pathlib import Path

from backend.app import html_answers as h
from conftest import Api

PAGE = ("<!doctype html>\n<html><head><title>Two  options</title><style>.x{color:red}</style></head>\n"
        "<body><h1>Pick one</h1><p>A &amp; B</p><pre>```\nnot the end\n```</pre>\n"
        "<script>var s = '</html>'; waw.prompt('go with A')</script></body></html>")
ANSWER = "Option A is cheaper.\n\n```waw-html\n" + PAGE + "\n```"


def _prompt(fake_env: Path) -> str:
    return (fake_env / "opencode_last_prompt").read_text()


def test_pages_of_an_answer():
    assert h.pages(ANSWER) == [PAGE]  # ``` and '</html>' inside the page do not end it
    assert h.pages(ANSWER + "\n\nSources: none") == [PAGE]
    assert h.pages("Summary.\n\n```waw-html\n" + PAGE) == [PAGE]  # the closing fence is missing
    assert h.pages("Summary.\n\n```waw-html\n<html><body>cut") == []
    assert h.pages("```html\n" + PAGE + "\n```") == []
    two = ANSWER + "\n\nand\n\n```waw-html\n<html><body>second</body></html>\n```\n"
    assert h.pages(two) == [PAGE, "<html><body>second</body></html>"]
    assert h.title(PAGE) == "Two options"


def test_page_as_context_for_later_turns():
    out = h.without_pages(ANSWER + "\n\nSources: none")
    assert out.startswith("Option A is cheaper.") and out.endswith("Sources: none")
    assert "Pick one" in out and "A & B" in out
    assert "<h1>" not in out and "color:red" not in out and "waw.prompt" not in out and "```waw-html" not in out
    prior = [{"role": "user", "content": ANSWER}, {"role": "agent", "content": ANSWER}]
    trimmed = h.trim_prior(prior)
    assert trimmed[0]["content"] == ANSWER and "```waw-html" not in trimmed[1]["content"]
    assert len(h.page_text("<html><body>" + "word " * 5000 + "</body></html>")) <= h.PAGE_TEXT_CHARS + 2


def test_instructions_ask_for_the_richest_form():
    i = h.instructions()
    assert i.index("1. Interactive") < i.index("2. Animated") < i.index("3. A static picture") < i.index("4. Text")
    assert 'class="player"' in i and "data-step" in i and "invent no numbers" in i


def test_instructions_come_from_the_skill(tmp_path, monkeypatch):
    skill = (h.SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
    assert skill.startswith("---\nname: html-answers\ndescription: ")  # a skill other agents can load as it is
    i = h.instructions()
    assert i.startswith(h.LEAD) and i.endswith(h.TRAILER)
    assert "```waw-html" in i and "---" not in i.split("\n", 3)[2] and "# HTML answers" not in i
    assert "Outside Wiki Agent Workspace" not in i and "base.css" not in i  # that part is for use outside the app
    # an edit of the skill counts at once; a missing skill leaves a short fallback
    monkeypatch.setattr(h, "SKILL_DIR", tmp_path)
    (tmp_path / "SKILL.md").write_text("---\nname: x\ndescription: y\n---\n\n# T\n\nWrite a page.\n\n## Outside Wiki Agent Workspace\n\nfile\n")
    assert h.instructions() == f"{h.LEAD}\n\nWrite a page.\n\n{h.TRAILER}"
    (tmp_path / "SKILL.md").unlink()
    assert h.FALLBACK in h.instructions()


def test_base_files_of_the_skill():
    css, js = h.skill_file("base.css"), h.skill_file("base.js")
    assert "--accent" in css and ".player-bar" in css
    assert "window.waw=" in js and 'waw:"select"' in js
    # opened as a file (no frame): file links are left to the browser, not swallowed
    assert 'if(!framed){if(web){a.target="_blank";a.rel="noopener noreferrer"}return}' in js


def test_format_of_a_turn():
    assert h.effective(None) == "markdown" and h.effective("markdown") == "markdown" and h.effective("html") == "html"
    assert h.effective("html", structured=True) == "markdown"
    assert h.with_format("P", "markdown") == "P"
    assert h.with_format("P", "html").startswith("P\n\nInstructions:") and "```waw-html" in h.with_format("P", "html")
    # back to Markdown right after a page: the agent is told
    after = h.with_format("P", "markdown", [{"role": "agent", "content": ANSWER}])
    assert after != "P" and "Markdown as usual" in after
    assert h.with_format("P", "markdown", [{"role": "agent", "content": ANSWER}, {"role": "user", "content": "q"}, {"role": "agent", "content": "plain"}]) == "P"


def test_composed_page():
    out = h.compose(PAGE)
    assert out.index("--accent") < out.index(".x{color:red}")  # the base stylesheet first: the page's styles win
    assert out.startswith("<!doctype html>\n<html><head><meta charset") and out.endswith(PAGE[-40:])
    assert "Content-Security-Policy" not in out and "Content-Security-Policy" in h.compose(PAGE, standalone=True)
    assert h.compose("<body>bare</body>").startswith("<head>") and h.compose("<html lang=en><body>x</body></html>").startswith("<html lang=en><head>")
    # an origin of its own, and no request to a URL the page chooses (a window, a download, a navigation of the app)
    assert h.SANDBOX == "allow-scripts allow-forms" and not any(x in h.CSP for x in ("allow-same-origin", "allow-top-navigation", "allow-popups", "allow-downloads"))
    assert "default-src 'none'" in h.CSP and "connect-src" not in h.CSP


async def _ask(api: Api, question: str, **kw) -> dict:
    doc = await api.open_doc()
    r = await api.post(f"/api/v1/documents/{doc['document_id']}/threads",
                       json={"whole_document": True, "version_sha256": doc["sha256"], "question": question, **(kw.pop("json", {}))}, **kw)
    assert r.status_code == 201, r.text
    out = r.json()
    assert (await api.wait_job(out["job_id"]))[-1]["type"] == "completed"
    return out


async def test_markdown_is_the_default(api: Api, fake_env: Path):
    await _ask(api, "Why capture?")
    assert "waw-html" not in _prompt(fake_env)


async def test_html_mode_from_the_header_or_the_body(api: Api, fake_env: Path):
    out = await _ask(api, "Compare the two options", headers={"x-answer-format": "html"})
    p = _prompt(fake_env)
    assert p.endswith(h.instructions()) and "User message:\n\nCompare the two options" in p
    r = await api.get(f"/api/v1/jobs/{out['job_id']}")
    assert r.status_code == 200
    # the body wins over the header (a caller that shows answers as Markdown only)
    await _ask(api, "Again", headers={"x-answer-format": "html"}, json={"answer_format": "markdown"})
    assert "waw-html" not in _prompt(fake_env)
    await _ask(api, "And again", json={"answer_format": "html"})
    assert _prompt(fake_env).endswith(h.instructions())
    r = await api.post("/api/v1/documents/x/threads", json={"version_sha256": "x", "question": "q", "answer_format": "pdf"})
    assert r.status_code == 400


async def test_replies_follow_the_mode(api: Api, fake_env: Path):
    out = await _ask(api, ANSWER, headers={"x-answer-format": "html"})  # (the fake agent echoes the page)
    tid = out["thread_id"]
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "Shorter please"})
    assert r.status_code == 201, r.text
    await api.wait_job(r.json()["job_id"])
    p = _prompt(fake_env)
    assert p.endswith(h.MARKDOWN_NOTE)  # the last answer was a page and the user is back in Markdown
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "As a page again"}, headers={"x-answer-format": "html"})
    await api.wait_job(r.json()["job_id"])
    assert _prompt(fake_env).endswith(h.instructions())
    r = await api.post(f"/api/v1/threads/{tid}/messages", json={"text": "Plain"})
    await api.wait_job(r.json()["job_id"])
    assert "waw-html" not in _prompt(fake_env)  # the last answer was text: nothing to add


async def test_page_is_served_for_a_sandboxed_frame(api: Api):
    out = await _ask(api, ANSWER, headers={"x-answer-format": "html"})
    tid, mid = out["thread_id"], out["agent_message_id"]
    t = next(t for t in (await api.threads((await api.open_doc())["document_id"]))["threads"] if t["id"] == tid)
    assert t["messages"][1]["content"] == "echo: " + ANSWER  # stored as written: the page is part of the answer
    r = await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0")
    assert r.status_code == 200 and r.headers["content-type"] == "text/html; charset=utf-8"
    csp = r.headers["content-security-policy"]
    assert csp.startswith("sandbox allow-scripts") and "allow-same-origin" not in csp
    assert "default-src 'none'" in csp and "frame-ancestors 'self'" in csp
    assert r.headers["x-frame-options"] == "SAMEORIGIN" and r.headers["x-content-type-options"] == "nosniff"
    assert r.headers["content-disposition"] == "inline"
    assert "<h1>Pick one</h1>" in r.text and "window.waw=" in r.text and ".tldr" in r.text
    assert ".player-bar" in r.text and 'waw:"select"' in r.text  # the step player; selections are reported to the app
    # shown in a frame only (as a tab of its own the page could navigate itself anywhere)
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", headers={"sec-fetch-dest": "iframe"})).status_code == 200
    r = await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", headers={"sec-fetch-dest": "document"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "PAGE_NOT_FRAMED"
    # a saved copy carries the network rules itself
    r = await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0", params={"download": "1"}, headers={"sec-fetch-dest": "document"})
    assert r.status_code == 200 and r.headers["content-disposition"] == 'attachment; filename="Two-options.html"'
    assert 'http-equiv="Content-Security-Policy"' in r.text
    # no such page / not an agent's message / another discussion / not logged in
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/1")).status_code == 404
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{out['message_id']}/pages/0")).status_code == 404
    other = await _ask(api, "Plain question")
    assert (await api.get(f"/api/v1/threads/{other['thread_id']}/messages/{mid}/pages/0")).status_code == 404
    assert (await api.get(f"/api/v1/threads/{other['thread_id']}/messages/{other['agent_message_id']}/pages/0")).status_code == 404
    api.c.cookies.clear()
    assert (await api.get(f"/api/v1/threads/{tid}/messages/{mid}/pages/0")).status_code == 401
