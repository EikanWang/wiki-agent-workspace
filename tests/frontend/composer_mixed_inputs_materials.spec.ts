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
    await ask.getByTestId("ask-document-send").click();
    await expect.poll(() => sent.length).toBe(1);
    expect(sent[0].discussion).toBe(`todo:${one.id}`);
    expect(sent[0].question ?? "").toBe("");
    expect(shape(sent[0].items)).toEqual([[`one-${tag}.txt`, "text/plain", "text"], ["one.png", "image/png", "image"]]);
    const disc = page.getByTestId("insights-disc");
    const asked = disc.locator('[data-testid="message-user"]').first();
    await expect(asked.getByTestId("msg-input-name")).toHaveText([`one-${tag}.txt`, "one.png"], { timeout: 20000 });
    await expect(asked).not.toContainText("Please look");
    await expect(asked.getByTestId("msg-image")).toHaveCount(1);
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
