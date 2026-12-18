/** Mixed inputs where a discussion is about some material (ComposerInputs.tsx): a to-do's discussions panel and a
 * Repo Insights selection send their inputs in order with the question (none made up when there is no text); the ask
 * box of a material keeps its own unsent inputs, the same before and after its first discussion; a Diff question
 * box drops its inputs on Cancel and on Escape. Each test uses data of its own (own to-dos, own documents, its own
 * question text). */
import { Locator, Page } from "@playwright/test";
import { randomUUID } from "crypto";
import { expect, test } from "./own_docs";

const TOKEN = "test-access-token-0123456789abcdef";
type F = { name: string; mimeType: string; buffer: Buffer };
const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");
const file = (name: string, mimeType: string, buffer: Buffer | string): F => ({ name, mimeType, buffer: typeof buffer === "string" ? Buffer.from(buffer, "utf-8") : buffer });
const choose = (scope: Locator, ...files: F[]) => scope.getByTestId("mixed-choose-input").setInputFiles(files);
const shape = (items: { name: string; mediaType: string; text?: string; data_url?: string }[]) =>
  items.map((i) => [i.name, i.mediaType, i.text !== undefined ? "text" : i.data_url?.startsWith(`data:${i.mediaType};base64,`) ? "image" : "?"]);

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  // (the activity shown is kept for the server: another test may have left another one open)
  if ((await page.getByTestId("activity-files").getAttribute("aria-pressed")) !== "true") await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("tree-refresh")).toBeVisible();
}

async function call(page: Page, method: string, path: string, body?: unknown): Promise<{ status: number; body: any }> {
  return page.evaluate(async ({ method, path, body }) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${path}`, {
      method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
    });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { method, path, body });
}

/** Selects `text` inside the first element matching `root` (as a mouse would), for the selection boxes. */
const selectIn = (page: Page, root: string, text: string) => page.evaluate(({ root, text }) => {
  const el = document.querySelector(root)!;
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let n = walker.nextNode() as Text | null;
  while (n && n.data.indexOf(text) < 0) n = walker.nextNode() as Text | null;
  const i = n!.data.indexOf(text);
  const range = document.createRange();
  range.setStart(n!, i);
  range.setEnd(n!, i + text.length);
  window.getSelection()!.removeAllRanges();
  window.getSelection()!.addRange(range);
  el.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
}, { root, text });

function sentTo(page: Page, re: RegExp) {
  const sent: any[] = [];
  page.on("request", (q) => { if (re.test(new URL(q.url()).pathname) && q.method() === "POST") sent.push(q.postDataJSON()); });
  return sent;
}

test("a to-do's ask box keeps its own inputs, sends them alone without made-up text, and shows them", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const tag = randomUUID().slice(0, 8);
  const made = await call(page, "POST", "/todos", { items: [{ title: `Inputs one ${tag}` }, { title: `Inputs two ${tag}` }] });
  expect(made.status).toBe(201);
  const [one, two] = made.body.added as { id: string }[];
  try {
    const sent = sentTo(page, /\/api\/v1\/todos\/discuss$/);
    await page.getByTestId("activity-todos").click();
    const open = async (id: string, title: string) => {
      await page.locator('[data-testid="todo-item"]', { hasText: title }).click();
      await expect(page.getByTestId("todo-detail")).toHaveAttribute("data-id", id);
      if (await page.getByTestId("insights-disc-expand").isVisible()) await page.getByTestId("insights-disc-expand").click();
      const ask = page.getByTestId("insights-disc").getByTestId("ask-document");
      await expect(ask).toBeVisible();
      return ask;
    };
    let ask = await open(one.id, `Inputs one ${tag}`);
    await choose(ask, file(`one-${tag}.txt`, "text/plain", `about one ${tag}`), file("one.png", "image/png", PNG));
    await expect(ask.getByTestId("mixed-item")).toHaveCount(2);
    // another to-do (no discussion yet either): an ask box of its own
    ask = await open(two.id, `Inputs two ${tag}`);
    await expect(ask.getByTestId("mixed-item")).toHaveCount(0);
    ask = await open(one.id, `Inputs one ${tag}`);
    await expect(ask.getByTestId("mixed-item")).toHaveCount(2);
    await expect(ask.getByTestId("ask-document-send")).toBeEnabled(); // (inputs alone can go)
    const started = page.waitForResponse((r) => new URL(r.url()).pathname === "/api/v1/todos/discuss" && r.request().method() === "POST");
    await ask.getByTestId("ask-document-send").click();
    const disc0 = await (await started).json();
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0].discussion).toBe(`todo:${one.id}`);
    expect(sent[0].question ?? "").toBe("");
    expect(shape(sent[0].items)).toEqual([[`one-${tag}.txt`, "text/plain", "text"], ["one.png", "image/png", "image"]]);
    const disc = page.getByTestId("insights-disc");
    const asked = disc.locator('[data-testid="message-user"]').first();
    await expect(asked.getByTestId("msg-input-name")).toHaveText([`one-${tag}.txt`, "one.png"], { timeout: 20000 });
    await expect(asked.getByTestId("msg-image")).toHaveCount(1);
    // no made-up text either here or from the server (none of its default questions): the message is its inputs
    for (const text of ["Please look", "Help me follow up", "Explain it"]) await expect(asked).not.toContainText(text);
    const stored = await page.evaluate(async ({ doc, ws }) =>
      (await (await fetch(`/api/v1/documents/${doc}/threads`, { headers: { "X-Workspace": ws } })).json()), { doc: disc0.document_id, ws: disc0.workspace_id });
    const thread = stored.threads.find((t: any) => t.id === disc0.thread_id);
    expect(thread.messages[0].role).toBe("user");
    expect(thread.messages[0].content).toBe("");
    expect(thread.messages[0].items.map((i: any) => i.name)).toEqual([`one-${tag}.txt`, "one.png"]);
    // the discussion made, its ask box (now in the to-do's document) still the to-do's own: empty after the send
    await disc.getByTestId("thread-back").click();
    await expect(disc.getByTestId("ask-document").getByTestId("mixed-item")).toHaveCount(0);
    ask = await open(two.id, `Inputs two ${tag}`);
    await expect(ask.getByTestId("mixed-item")).toHaveCount(0);
  } finally {
    for (const t of [one, two]) await call(page, "DELETE", `/todos/${t.id}`).catch(() => undefined);
  }
  expect(errs).toEqual([]);
});

test("a selection of a Repo Insights day is discussed with inputs in order", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const sent = sentTo(page, /\/api\/v1\/insights\/file\/chat$/);
  await page.getByTestId("activity-insights").click();
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("insights-tab-daily").click();
  await page.locator('[data-testid="insights-day"][data-day="2026-11-10"]').click();
  const view = page.getByTestId("insights-file-view");
  await expect(view).toContainText("Old day");
  await page.evaluate(() => {
    const root = document.querySelector('[data-testid="insights-file-view"] .insights-report-text')!;
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    let n = walker.nextNode() as Text | null;
    while (n && n.data.indexOf("Old day") < 0) n = walker.nextNode() as Text | null;
    const i = n!.data.indexOf("Old day");
    const range = document.createRange();
    range.setStart(n!, i);
    range.setEnd(n!, i + "Old day".length);
    window.getSelection()!.removeAllRanges();
    window.getSelection()!.addRange(range);
    root.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
  });
  await page.getByTestId("insights-sel-open").click();
  const box = page.getByTestId("insights-sel");
  const tag = randomUUID().slice(0, 8);
  await choose(box, file("shot.png", "image/png", PNG));
  await choose(box, file(`log-${tag}.txt`, "text/plain", `log ${tag}`));
  await expect(box.getByTestId("mixed-item")).toHaveCount(2);
  await page.getByTestId("insights-sel-input").fill(`Inputs about this day ${tag}?`);
  await page.getByTestId("insights-sel-send").click();
  await expect.poll(() => sent.length).toBe(1);
  expect(sent[0].quote).toBe("Old day");
  expect(sent[0].question).toBe(`Inputs about this day ${tag}?`);
  expect(shape(sent[0].items)).toEqual([["shot.png", "image/png", "image"], [`log-${tag}.txt`, "text/plain", "text"]]);
  const mine = page.getByTestId("insights-disc").locator('[data-testid="message-user"]', { hasText: `Inputs about this day ${tag}?` });
  await expect(mine.getByTestId("msg-input-name")).toHaveText(["shot.png", `log-${tag}.txt`], { timeout: 20000 });
  expect(errs).toEqual([]);
});

test("a Diff question box drops its inputs on Cancel and on Escape", async ({ page, ownDocs }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const doc = await ownDocs.create("Diff inputs"); // (a new file: in the folder's diff)
  await page.getByTestId("tree-refresh").click();
  await page.getByTestId("tree-diff-root").click();
  const mine = page.locator(`[data-testid="diff-file"][data-path="${doc.rel}"]`);
  await expect(mine).toBeVisible({ timeout: 15000 });
  const fileBox = mine.getByTestId("diff-ask-file-box");
  // the whole file's question: Cancel, then Escape
  for (const close of ["cancel", "escape"] as const) {
    await mine.getByTestId("diff-ask-file").click();
    await expect(fileBox.getByTestId("mixed-item")).toHaveCount(0);
    await choose(fileBox, file("a.txt", "text/plain", "a"));
    await expect(fileBox.getByTestId("mixed-item")).toHaveCount(1);
    if (close === "cancel") await fileBox.getByTestId("ask-cancel").click();
    else await fileBox.getByTestId("diff-ask-file-text").press("Escape");
    await expect(fileBox).toHaveCount(0);
  }
  await mine.getByTestId("diff-ask-file").click();
  await expect(fileBox.getByTestId("mixed-item")).toHaveCount(0);
  await fileBox.getByTestId("ask-cancel").click();
  // a line's question: Escape, then Cancel
  const line = mine.locator("tr.diff-line.add").first();
  for (const close of ["escape", "cancel"] as const) {
    await line.click();
    const composer = page.getByTestId("diff-composer");
    await expect(composer.getByTestId("mixed-item")).toHaveCount(0);
    await choose(composer, file("b.png", "image/png", PNG));
    await expect(composer.getByTestId("mixed-item")).toHaveCount(1);
    if (close === "escape") await page.getByTestId("diff-comment-input").press("Escape");
    else await composer.getByRole("button", { name: "Cancel", exact: true }).click();
    await expect(page.getByTestId("diff-comment-input")).toHaveCount(0);
  }
  await line.click();
  await expect(page.getByTestId("diff-composer").getByTestId("mixed-item")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("an open selection box of the highlights does not follow to another day", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const sent = sentTo(page, /\/highlights\/chat$/);
  await page.getByTestId("activity-insights").click();
  await page.locator('[data-testid="insights-repo"][data-repo="pytorch/pytorch"]').click();
  await page.getByTestId("insights-tab-highlights").click();
  await page.getByTestId("insights-hl-view-day").click();
  await page.getByTestId("insights-hl-since").fill("2026-11-08");
  const days = page.locator(".insights-list").getByTestId("insights-hl-day");
  await days.locator('xpath=self::*[@data-day="2026-11-10"]').click();
  await expect(page.getByTestId("insights-hl-day-list")).toHaveAttribute("data-day", "2026-11-10");
  await selectIn(page, '[data-testid="insights-highlights"] .insights-report-text', "XCCL all-gather");
  await page.getByTestId("insights-sel-open").click();
  const box = page.getByTestId("insights-sel");
  await expect(page.getByTestId("insights-sel-quote")).toHaveText("XCCL all-gather");
  await choose(box, file("day-one.txt", "text/plain", "for the 10th"));
  await expect(box.getByTestId("mixed-item")).toHaveCount(1);
  await page.getByTestId("insights-sel-input").fill("About the 10th?");
  // another day: the box (its quote, question and inputs) is gone, a new one starts empty
  await days.locator('xpath=self::*[@data-day="2026-11-09"]').click();
  await expect(page.getByTestId("insights-hl-day-list")).toHaveAttribute("data-day", "2026-11-09");
  await expect(page.getByTestId("insights-sel-quote")).toHaveCount(0);
  await expect(page.getByTestId("insights-sel-input")).toHaveCount(0);
  const word = (await page.locator('[data-testid="insights-highlights"] [data-testid="insights-hl"]').first().innerText()).trim().split(/\s+/).find((w) => w.length > 3)!;
  await selectIn(page, '[data-testid="insights-highlights"] .insights-report-text', word);
  await page.getByTestId("insights-sel-open").click();
  await expect(page.getByTestId("insights-sel-quote")).toHaveText(word);
  await expect(page.getByTestId("insights-sel-input")).toHaveValue("");
  await expect(box.getByTestId("mixed-item")).toHaveCount(0);
  expect(sent).toEqual([]);
  expect(errs).toEqual([]);
});

test("an open selection box of a discussion does not follow to another discussion", async ({ page, ownDocs }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const doc = await ownDocs.create("Sel switch"); // (its text: "Agent preferences are asked about here.")
  await ownDocs.open(doc);
  const open = await (await page.request.get(`/api/v1/documents/open?path=${encodeURIComponent(doc.rel)}`)).json();
  const text = "Agent preferences are asked about here.";
  const at = (open.text ?? open.content ?? "").indexOf(text);
  const ids: string[] = [];
  for (const quote of ["Agent preferences", "asked about here"]) {
    const start = Math.max(0, at) + text.indexOf(quote);
    const r = await call(page, "POST", `/documents/${doc.id}/threads`, { version_sha256: open.sha256, quote, start, end: start + quote.length, question: `What is “${quote}”?` });
    expect(r.status, JSON.stringify(r.body)).toBe(201);
    ids.push(r.body.thread_id);
  }
  await page.reload();
  await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText(doc.heading, { timeout: 15000 });
  const mark = (id: string) => page.getByTestId("markdown-body").locator(`mark[data-thread-id="${id}"]`).first();
  const panel = page.getByTestId("discussion-panel");
  await mark(ids[0]).click();
  await expect(panel.locator('[data-testid="message-user"]').first()).toContainText("Agent preferences");
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]').first()).toBeVisible({ timeout: 20000 });
  const word = (await panel.locator(".msg.agent").first().innerText()).trim().split(/\s+/).find((w) => w.length > 3)!;
  await selectIn(page, '[data-testid="discussion-panel"] .msg.agent', word);
  await page.getByTestId("thread-sel-ask-open").click();
  const box = page.getByTestId("thread-sel-ask");
  await expect(page.getByTestId("thread-sel-ask-quote")).toHaveText(word);
  await choose(box, file("for-the-first.txt", "text/plain", "about the first"));
  await expect(box.getByTestId("mixed-item")).toHaveCount(1);
  // the other discussion opened from the document: the first one's box (quote, inputs) does not come along
  await mark(ids[1]).click();
  await expect(panel.locator('[data-testid="message-user"]').first()).toContainText("asked about here");
  await expect(page.getByTestId("thread-sel-ask-quote")).toHaveCount(0);
  await expect(page.getByTestId("thread-sel-ask").getByTestId("mixed-item")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("the flat stream's reply inputs cannot be used before there is a discussion", async ({ page, ownDocs }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const doc = await ownDocs.create("Flat inputs");
  await ownDocs.open(doc);
  await page.getByTestId("mode-flat").click();
  try {
    const panel = page.getByTestId("discussion-panel");
    await expect(panel.getByTestId("flat-reply-input")).toBeDisabled();
    const inputs = panel.getByTestId("mixed-inputs").last();
    await expect(inputs.getByTestId("mixed-choose")).toBeDisabled();
    await expect(inputs.getByTestId("mixed-write")).toBeDisabled();
    await expect(panel.getByTestId("flat-reply-send")).toBeDisabled();
  } finally {
    await page.getByTestId("mode-individual").click(); // (the mode is kept: back to the usual one)
  }
  expect(errs).toEqual([]);
});
