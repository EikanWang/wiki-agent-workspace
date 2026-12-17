/** HTML answers: the MD | HTML switch of the composers (the form of each conversation), the account's default, a page of
 * an answer shown in its sandboxed frame, and the per-answer toggle that shows an answer in the other form. */
import { expect, test, Page } from "@playwright/test";

const TOKEN = "test-access-token-0123456789abcdef";
// the server keeps the layout for the account (uiState.ts) and every test signs in as the same accounts: start from the default
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

// (the fake agent echoes the question, so the question is the answer: a summary and a page)
const PAGE = `<!doctype html>
<html><head><title>Two options</title></head>
<body>
<div class="tldr" id="tldr">Option A is cheaper.</div>
<nav class="tabs"><button data-tab="a">A</button><button data-tab="b">B</button></nav>
<section data-panel="a" id="pa">Panel A</section><section data-panel="b" id="pb">Panel B</section>
<p><a id="file" href="/nowhere/guide.md#Lowering">the guide</a> <a id="web" href="https://example.com/docs?x=1">the docs</a></p>
<button id="pick" onclick="waw.prompt('Go with option A')">Use A</button>
<div class="player" id="player" data-manual>
  <svg viewBox="0 0 300 40"><rect id="s1" data-step="1" x="5" y="5" width="80" height="30"/><rect id="s2" data-step="2" x="110" y="5" width="80" height="30"/>
  <circle id="tok" data-step="3" data-show="now" cx="250" cy="20" r="8"/></svg>
  <p class="caption" data-step="1" id="c1">The request arrives.</p><p class="caption" data-step="2" id="c2">The cache answers.</p><p class="caption" data-step="3" id="c3">Done.</p>
</div>
<pre id="probe">…</pre>
<script>
  var out = { cookie: "?", storage: "?", fetch: "?", parent: "?", popup: "?" };
  try { out.cookie = document.cookie === "" ? "none" : "readable"; } catch (e) { out.cookie = "blocked"; }
  try { localStorage.getItem("x"); out.storage = "readable"; } catch (e) { out.storage = "blocked"; }
  try { void parent.document.title; out.parent = "readable"; } catch (e) { out.parent = "blocked"; }
  try { out.popup = window.open("https://example.com/?leak=1") ? "opened" : "blocked"; } catch (e) { out.popup = "blocked"; }
  function show() { document.getElementById("probe").textContent = JSON.stringify(out); }
  fetch("/api/v1/health").then(function () { out.fetch = "allowed"; show(); }, function () { out.fetch = "blocked"; show(); });
  show();
</script>
</body></html>`;
const QUESTION = "Option A is the cheaper one.\n\n```waw-html\n" + PAGE + "\n```";

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

async function openGuide(page: Page) {
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/guide.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
}

test("HTML mode: the switch is sent with a new conversation; the page of an answer runs in a frame that is not the app", async ({ page }) => {
  await login(page);
  await openGuide(page);
  // the box to ask about the document (Individual mode, no discussion open)
  if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
  await showAskBox(page);
  const sw = page.getByTestId("ask-document").getByTestId("answer-format");
  await expect(sw).toHaveAttribute("data-format", "markdown");

  // Markdown (the account's default): the new conversation's form goes with its first message
  let sent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await page.getByTestId("ask-document-input").fill("A plain question");
  await page.getByTestId("ask-document-send").click();
  expect((await sent).postDataJSON().answer_format).toBe("markdown");
  expect((await sent).headers()["x-answer-format"]).toBeUndefined();
  await expect(page.getByTestId("message-agent").last()).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  await expect(page.getByTestId("html-answer")).toHaveCount(0);
  // (the sent question's conversation may still get selected just after the click: then click again)
  await expect(async () => {
    await page.getByTestId("new-doc-question").click();
    await expect(page.getByTestId("ask-document")).toBeVisible({ timeout: 2000 });
  }).toPass({ timeout: 15000 });

  // HTML mode
  await page.getByTestId("ask-document").getByTestId("answer-format-html").click();
  await expect(sw).toHaveAttribute("data-format", "html");
  sent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await page.getByTestId("ask-document-input").fill(QUESTION);
  await page.getByTestId("ask-document-send").click();
  expect((await sent).postDataJSON().answer_format).toBe("html");
  const last = page.getByTestId("message-agent").last();
  await expect(last).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  // (this answer, also once more answers follow it)
  const answer = page.locator(`[data-message-id="${await last.getAttribute("data-message-id")}"]`);

  // the summary is text, the page is a card with its title; the block itself is not shown as code
  await expect(answer.locator(".markdown-body").first()).toContainText("Option A is the cheaper one.");
  const card = answer.getByTestId("html-answer");
  await expect(card.locator(".html-answer-title")).toHaveText("Two options");
  await expect(answer.locator("pre code")).toHaveCount(0);
  const frameEl = card.getByTestId("html-answer-frame");
  expect(await frameEl.getAttribute("sandbox")).not.toContain("allow-same-origin");
  const frame = card.frameLocator('[data-testid="html-answer-frame"]');
  await expect(frame.locator("#tldr")).toHaveText("Option A is cheaper.");

  // the page's scripts ran, in an origin of its own: no cookie, no storage, no API, no access to the app
  await expect(frame.locator("#probe")).toHaveText(JSON.stringify({ cookie: "blocked", storage: "blocked", fetch: "blocked", parent: "blocked", popup: "blocked" }));
  // the app's base stylesheet and helpers: tabs work, the frame is as tall as the page
  await expect(frame.locator("#pa")).toBeVisible();
  await expect(frame.locator("#pb")).toBeHidden();
  await frame.locator('[data-tab="b"]').click();
  await expect(frame.locator("#pb")).toBeVisible();
  await expect(frame.locator("#pa")).toBeHidden();
  const inner = await frame.locator("html").evaluate((el) => (el as HTMLElement).offsetHeight);
  await expect.poll(async () => Math.abs(((await frameEl.boundingBox())?.height ?? 0) - inner)).toBeLessThan(3);
  // a page taller than the window: the frame takes all of it, so the conversation's scroll bar is the only one
  await frame.locator("body").evaluate((b) => { const d = document.createElement("div"); d.id = "tall"; d.style.height = "2500px"; b.append(d); });
  const tall = await frame.locator("html").evaluate((el) => (el as HTMLElement).offsetHeight);
  expect(tall).toBeGreaterThan(page.viewportSize()!.height);
  await expect.poll(async () => Math.abs(((await frameEl.boundingBox())?.height ?? 0) - tall)).toBeLessThan(3);
  expect(await frame.locator("html").evaluate((el) => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(1);
  // and the frame shows no scroll bar of its own (one appearing would narrow the page, change its height, and so on)
  await expect.poll(() => frame.locator("html").evaluate((el) => getComputedStyle(el).overflowY)).toBe("hidden");
  await frame.locator("#tall").evaluate((d) => d.remove());
  await expect.poll(async () => Math.abs(((await frameEl.boundingBox())?.height ?? 0) - inner)).toBeLessThan(3);

  // waw.prompt: the page's choice goes into the reply box, for the user to send
  await frame.locator("#pick").click();
  await expect(page.getByTestId("reply-input")).toHaveValue("Go with option A");
  await expect(card.getByTestId("html-answer-note")).toContainText("reply box");

  // a link to a file is opened by the app (the same lookup as a link of a Markdown answer); the frame stays where it is
  const resolve = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/refs/resolve"));
  await frame.locator("#file").click();
  expect((await resolve).postDataJSON().targets).toEqual(["/nowhere/guide.md#Lowering"]);
  await expect(frame.locator("#tldr")).toBeVisible();

  // the step player: controls added, parts shown from their step, captions at theirs, a "step" event
  const player = frame.locator("#player");
  await expect(player.locator(".player-bar button")).toHaveCount(4);
  await expect(player).toHaveAttribute("data-at", "1");
  await expect(frame.locator("#c1")).toBeVisible();
  await expect(frame.locator("#c2")).toBeHidden();
  expect(await frame.locator("#s2").evaluate((el) => getComputedStyle(el).opacity)).toBe("0.13");
  await player.getByRole("button", { name: "Step forward" }).click();
  await expect(player).toHaveAttribute("data-at", "2");
  await expect(frame.locator("#c2")).toBeVisible();
  await expect(frame.locator("#c1")).toBeHidden();
  await expect.poll(() => frame.locator("#s2").evaluate((el) => getComputedStyle(el).opacity)).toBe("1");
  await expect(frame.locator("#s1")).toHaveClass(/\bon\b/);
  await expect(frame.locator("#s2")).toHaveClass(/\bnow\b/);
  await player.locator("input[type=range]").fill("3");
  await expect(player.locator(".player-at")).toHaveText("3 / 3");
  await expect.poll(() => frame.locator("#tok").evaluate((el) => getComputedStyle(el).opacity)).toBe("1");
  await player.getByRole("button", { name: "First step" }).click();
  await expect.poll(() => frame.locator("#tok").evaluate((el) => getComputedStyle(el).opacity)).toBe("0");

  // select a part of the page → "Ask about this", as for a part of a text answer: a question with the part quoted
  await frame.locator("#c1").evaluate((el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(r);
    el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  const ask = page.getByTestId("thread-sel-ask");
  await expect(ask).toBeVisible();
  const fb = (await frameEl.boundingBox())!;
  const ab = (await ask.boundingBox())!;
  expect(ab.y).toBeGreaterThan(fb.y);
  expect(ab.y).toBeLessThan(fb.y + fb.height + 10);
  await page.getByTestId("thread-sel-ask-open").click();
  await expect(page.getByTestId("thread-sel-ask-quote")).toHaveText("The request arrives.");
  await page.getByTestId("thread-sel-ask-input").fill("Why does it arrive first?");
  await page.getByTestId("thread-sel-ask-send").click();
  const asked = page.getByTestId("message-user").last();
  await expect(asked).toContainText("The request arrives.");
  await expect(asked).toContainText("Why does it arrive first?");
  await expect(page.getByTestId("message-agent").last()).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  // the selection is gone: the box goes too
  await frame.locator("#c1").evaluate((el) => { getSelection()!.removeAllRanges(); el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true })); });
  await expect(ask).toHaveCount(0);

  // a web link: the page cannot open it; the app shows where it goes, and the user opens it
  await frame.locator("#web").click();
  const link = card.getByTestId("html-answer-link").locator("a");
  await expect(link).toHaveAttribute("href", "https://example.com/docs?x=1");
  await expect(link).toHaveAttribute("target", "_blank");
  expect(page.context().pages()).toHaveLength(1);
  await card.getByTestId("html-answer-link").getByRole("button").click();
  await expect(card.getByTestId("html-answer-link")).toHaveCount(0);
  // the page's address in a tab of its own is refused (there it could navigate itself anywhere)
  const direct = await page.context().newPage();
  expect((await direct.goto((await frameEl.getAttribute("src"))!))!.status()).toBe(403);
  await direct.close();

  // source, download, expand
  await card.getByTestId("html-answer-source-toggle").click();
  await expect(card.getByTestId("html-answer-source")).toContainText('<div class="tldr" id="tldr">');
  await card.getByTestId("html-answer-source-toggle").click();
  const [download] = await Promise.all([page.waitForEvent("download"), card.getByTestId("html-answer-download").click()]);
  expect(download.suggestedFilename()).toBe("Two-options.html");
  await card.getByTestId("html-answer-expand").click();
  const full = page.getByTestId("html-answer-full");
  await expect(full.frameLocator("iframe").locator("#tldr")).toBeVisible();
  const box = await full.locator(".html-answer-full").boundingBox();
  expect(box!.width).toBeGreaterThan(900);
  // a selection in the expanded page: the box is over the page, not under it
  await full.frameLocator("iframe").locator("#tldr").evaluate((el) => {
    const r = document.createRange();
    r.selectNodeContents(el);
    getSelection()!.removeAllRanges();
    getSelection()!.addRange(r);
    el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  const overAsk = page.getByTestId("thread-sel-ask-open");
  await expect(overAsk).toBeVisible();
  const ob = (await overAsk.boundingBox())!;
  expect(await page.evaluate(([x, y]) => !!document.elementFromPoint(x, y)?.closest(".sel-ask"), [ob.x + ob.width / 2, ob.y + ob.height / 2])).toBe(true);
  await full.frameLocator("iframe").locator("#tldr").evaluate((el) => { getSelection()!.removeAllRanges(); el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true })); });
  await expect(overAsk).toHaveCount(0);
  await full.getByTestId("html-answer-full-close").click();
  await expect(full).toHaveCount(0);

  // the conversation keeps its form: its reply composer shows it
  await expect(page.getByTestId("reply-send").locator("xpath=..").getByTestId("answer-format")).toHaveAttribute("data-format", "html");
});

/** The composer of the discussion that is open (the reply box). */
const replySwitch = (page: Page) => page.getByTestId("reply-send").locator("xpath=..").getByTestId("answer-format");

/** The box to ask about the document (no discussion open; the one open before is reopened once the panel loads). */
async function showAskBox(page: Page) {
  const back = page.getByTestId("thread-back");
  await expect(async () => {
    if (await back.isVisible()) await back.click();
    await expect(page.getByTestId("ask-document-input")).toBeVisible({ timeout: 1000 });
    await page.waitForTimeout(300);
    await expect(back).toHaveCount(0);
  }).toPass({ timeout: 15000 });
}

async function askDocument(page: Page, question: string) {
  await showAskBox(page);
  await page.getByTestId("ask-document-input").fill(question);
  await page.getByTestId("ask-document-send").click();
  await expect(page.getByTestId("message-agent").last()).toHaveAttribute("data-status", "completed", { timeout: 30000 });
}

async function openDiscussion(page: Page, question: string) {
  if ((await page.getByTestId("thread-back").count()) > 0) await page.getByTestId("thread-back").click();
  await page.getByTestId("thread-item").filter({ hasText: question }).first().click();
  await expect(page.getByTestId("reply-send")).toBeVisible();
}

test("HTML mode: each conversation keeps its form; new conversations start with the account's default", async ({ page }) => {
  await login(page);
  await openGuide(page);
  if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
  await showAskBox(page);
  const ask = page.getByTestId("ask-document").getByTestId("answer-format");
  await expect(ask).toHaveAttribute("data-format", "markdown");

  // conversation A in HTML, conversation B in Markdown (a new conversation starts with the default, not the last choice)
  await page.getByTestId("ask-document").getByTestId("answer-format-html").click();
  await askDocument(page, "Conversation A");
  await expect(replySwitch(page)).toHaveAttribute("data-format", "html");
  await page.getByTestId("thread-back").click();
  await expect(ask).toHaveAttribute("data-format", "markdown");
  await askDocument(page, "Conversation B");
  await expect(replySwitch(page)).toHaveAttribute("data-format", "markdown");
  // B switched to HTML and back by its composer: said to the server at once, A is untouched
  let put = page.waitForRequest((r) => r.method() === "PUT" && /\/threads\/[^/]+\/answer-format$/.test(r.url()));
  await replySwitch(page).getByTestId("answer-format-html").click();
  expect((await put).postDataJSON()).toEqual({ format: "html" });
  await expect(replySwitch(page)).toHaveAttribute("data-format", "html");
  put = page.waitForRequest((r) => r.method() === "PUT" && /\/threads\/[^/]+\/answer-format$/.test(r.url()));
  await replySwitch(page).getByTestId("answer-format-markdown").click();
  await put;
  // a reply follows the conversation's form (no form in the request: the server knows it)
  const reply = page.waitForRequest((r) => r.method() === "POST" && /\/threads\/[^/]+\/messages$/.test(r.url()));
  await page.getByTestId("reply-input").fill("More on B");
  await page.getByTestId("reply-send").click();
  expect((await reply).postDataJSON().answer_format).toBeUndefined();
  await expect(page.getByTestId("message-agent").last()).toHaveAttribute("data-status", "completed", { timeout: 30000 });

  // both remembered across a reload
  await page.reload();
  await expect(page.getByTestId("thread-back")).toBeVisible({ timeout: 15000 }); // (the discussion open before)
  await openDiscussion(page, "Conversation A");
  await expect(replySwitch(page)).toHaveAttribute("data-format", "html");
  await openDiscussion(page, "Conversation B");
  await expect(replySwitch(page)).toHaveAttribute("data-format", "markdown");

  // the account's default (account menu): new conversations start with it; those that exist keep theirs
  await page.getByTestId("account-menu").click();
  await expect(page.getByTestId("account-answer-format")).toHaveAttribute("data-format", "markdown");
  await page.getByTestId("account-answer-format-html").click();
  await expect(page.getByTestId("account-answer-format")).toHaveAttribute("data-format", "html");
  await page.getByTestId("account-menu").click();
  await expect(replySwitch(page)).toHaveAttribute("data-format", "markdown");
  await page.getByTestId("thread-back").click();
  await expect(ask).toHaveAttribute("data-format", "html");
  const sent = page.waitForRequest((r) => r.method() === "POST" && /\/documents\/[^/]+\/threads$/.test(r.url()));
  await askDocument(page, "Conversation C");
  expect((await sent).postDataJSON().answer_format).toBe("html");
  await expect(replySwitch(page)).toHaveAttribute("data-format", "html");
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  await page.getByTestId("account-menu").click();
  await expect(page.getByTestId("account-answer-format")).toHaveAttribute("data-format", "html");
  // (back to the default default for the other tests)
  await page.getByTestId("account-answer-format-markdown").click();
  await expect(page.getByTestId("account-answer-format")).toHaveAttribute("data-format", "markdown");
  await page.getByTestId("account-menu").click();
});

test("HTML answers: an answer shown in the other form is rewritten once, kept, and does not change the conversation", async ({ page }) => {
  await login(page);
  await openGuide(page);
  if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
  // (the fake agent rewrites an answer with [[sleep:N]] in N seconds)
  await askDocument(page, "Explain the guide [[sleep:2]]");
  const last = page.getByTestId("message-agent").last();
  const answer = page.locator(`[data-message-id="${await last.getAttribute("data-message-id")}"]`);
  const toggle = answer.getByTestId("answer-form");
  await expect(toggle).toHaveAttribute("data-shown", "markdown");
  await expect(toggle).toHaveAttribute("data-form", "markdown");
  await expect(answer.getByTestId("html-answer")).toHaveCount(0);
  const original = (await answer.locator(".msg-body").first().innerText()).trim();
  expect(original).toContain("echo: Explain the guide");

  // as HTML: the agent rewrites it (progress shown), then the page is shown in its frame
  await toggle.getByTestId("answer-form-html").click();
  await expect(toggle).toHaveAttribute("data-shown", "html");
  await expect(answer.getByTestId("answer-rewriting")).toBeVisible();
  await expect(answer.getByTestId("answer-rewriting")).toContainText("Rewriting the answer as HTML");
  const card = answer.getByTestId("html-answer");
  await expect(card).toBeVisible({ timeout: 30000 });
  await expect(answer.getByTestId("answer-rewriting")).toHaveCount(0);
  await expect(card.locator(".html-answer-title")).toHaveText("Rewritten answer");
  expect(await card.getByTestId("html-answer-frame").getAttribute("src")).toMatch(/\/pages\/0\?format=html$/);
  await expect(card.frameLocator('[data-testid="html-answer-frame"]').locator("#answer")).toContainText("echo: Explain the guide");
  // nothing added to the discussion, and its form is still Markdown
  await expect(page.getByTestId("message-agent")).toHaveCount(1);
  await expect(replySwitch(page)).toHaveAttribute("data-format", "markdown");

  // back and forth: no new request to the agent
  const asks: string[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/form")) asks.push(r.url()); });
  await toggle.getByTestId("answer-form-markdown").click();
  await expect(toggle).toHaveAttribute("data-shown", "markdown");
  await expect(answer.getByTestId("html-answer")).toHaveCount(0);
  await expect(answer.locator(".msg-body").first()).toHaveText(original);
  await toggle.getByTestId("answer-form-html").click();
  await expect(card).toBeVisible();
  await expect(answer.getByTestId("answer-rewriting")).toHaveCount(0);
  expect(asks).toHaveLength(2);
  const forms = await (await page.request.get(asks[0].replace(/^.*\/api\/v1/, "/api/v1"))).json();
  expect(forms.renderings).toHaveLength(1);

  // kept: a reload shows the page again
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const again = page.locator(`[data-message-id="${await last.getAttribute("data-message-id")}"]`);
  await expect(again.getByTestId("answer-form")).toHaveAttribute("data-shown", "html");
  await expect(again.getByTestId("html-answer")).toBeVisible();
  await again.getByTestId("answer-form-markdown").click();
  await expect(again.getByTestId("answer-form")).toHaveAttribute("data-shown", "markdown");
});
