/** Mixed inputs in the shared chat composers (ComposerInputs.tsx, reusing Studio's MixedInputs): a wiki question or
 * reply carries an ordered list of documents and pictures, any mix, the same one more than once, or inputs only. The
 * request sends `items` in that order (no legacy `images`); the sent message lists them in order and shows its
 * pictures. The unsent inputs of a composer belong to its draft (one document's ask box, one discussion's reply box).
 * Each test asks about documents of its own (own_docs.ts). */
import { Locator, Page } from "@playwright/test";
import { expect, OwnDoc, OwnDocs, test } from "./own_docs";

const TOKEN = "test-access-token-0123456789abcdef";
type Item = { name: string; mediaType: string; text?: string; data_url?: string };
type F = { name: string; mimeType: string; buffer: Buffer };

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  // (the activity shown is kept for the server: another test may have left another one open)
  if ((await page.getByTestId("activity-files").getAttribute("aria-pressed")) !== "true") await page.getByTestId("activity-files").click();
  await expect(page.getByTestId("tree-refresh")).toBeVisible();
}

async function openOwn(page: Page, ownDocs: OwnDocs, doc: OwnDoc) {
  await ownDocs.open(doc);
  await expect(page.getByTestId("thread-back")).toHaveCount(0);
  await expect(page.getByTestId("ask-document")).toBeVisible();
}

const PNG = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");
const file = (name: string, mimeType: string, buffer: Buffer | string): F => ({ name, mimeType, buffer: typeof buffer === "string" ? Buffer.from(buffer, "utf-8") : buffer });
const choose = (scope: Locator, ...files: F[]) => scope.getByTestId("mixed-choose-input").setInputFiles(files);
/** Paste files into a text box as the browser does. */
const paste = (el: Locator, files: F[]) => el.evaluate((node, fs) => {
  const dt = new DataTransfer();
  for (const f of fs) dt.items.add(new File([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], f.name, { type: f.mimeType }));
  node.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
}, files.map((f) => ({ name: f.name, mimeType: f.mimeType, b64: f.buffer.toString("base64") })));
const names = (scope: Locator) => scope.getByTestId("mixed-item").evaluateAll((els) => els.map((e) => e.getAttribute("data-name") ?? e.textContent ?? ""));

function sentTo(page: Page, re: RegExp) {
  const sent: any[] = [];
  page.on("request", (q) => { if (re.test(new URL(q.url()).pathname) && q.method() === "POST") sent.push(q.postDataJSON()); });
  return sent;
}
const shape = (items: Item[]) => items.map((i) => [i.name, i.mediaType, i.text !== undefined ? "text" : i.data_url?.startsWith(`data:${i.mediaType};base64,`) ? "image" : "?"]);

test("a question and a reply carry documents and pictures in order, repeated or alone, and show them", async ({ page, ownDocs }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  const asks = sentTo(page, /\/documents\/[^/]+\/threads$/);
  const replies = sentTo(page, /\/threads\/[^/]+\/messages$/);
  await login(page);
  const doc = await ownDocs.create("Mixed");
  await openOwn(page, ownDocs, doc);
  const ask = page.getByTestId("ask-document");
  const notes = file("notes.txt", "text/plain", `Notes of ${doc.name}\n`);
  const data = file("data.json", "application/json", `{"doc": "${doc.name}"}`);
  // a document, a picture, the same document again, a JSON document: in that order
  await choose(ask, notes);
  await expect(ask.getByTestId("mixed-item")).toHaveCount(1);
  await choose(ask, file("one.png", "image/png", PNG));
  await expect(ask.getByTestId("mixed-item")).toHaveCount(2);
  await paste(ask.getByTestId("ask-document-input"), [notes, data]);
  await expect(ask.getByTestId("mixed-item")).toHaveCount(4);
  await ask.getByTestId("ask-document-input").fill(`What do these say? (${doc.name})`);
  await ask.getByTestId("ask-document-send").click();
  await expect.poll(() => asks.length).toBe(1);
  expect(asks[0].question).toBe(`What do these say? (${doc.name})`);
  expect(asks[0].images).toBeUndefined();
  expect(shape(asks[0].items)).toEqual([["notes.txt", "text/plain", "text"], ["one.png", "image/png", "image"], ["notes.txt", "text/plain", "text"], ["data.json", "application/json", "text"]]);
  expect(asks[0].items[0].text).toBe(`Notes of ${doc.name}\n`);
  const panel = page.getByTestId("discussion-panel");
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]').last()).toBeVisible({ timeout: 20000 });
  const asked = panel.locator('[data-testid="message-user"]').first();
  await expect(asked.getByTestId("msg-inputs")).toHaveAttribute("data-count", "4");
  await expect(asked.getByTestId("msg-input-name")).toHaveText(["notes.txt", "one.png", "notes.txt", "data.json"]);
  await expect(asked.getByTestId("msg-image")).toHaveCount(1);
  await expect.poll(() => asked.getByTestId("msg-image").first().evaluate((i: HTMLImageElement) => i.naturalWidth)).toBe(1);

  // a reply of inputs only: a picture, then a document, no text typed
  const reply = panel.getByTestId("reply-input");
  await expect(reply).toBeVisible();
  await expect(panel.getByTestId("reply-send")).toBeDisabled();
  await paste(reply, [file("two.png", "image/png", PNG)]);
  await choose(panel, file("more.md", "text/markdown", `# More ${doc.name}\n`));
  await expect(panel.getByTestId("mixed-item")).toHaveCount(2);
  expect(await names(panel)).toEqual([expect.stringContaining("two.png"), expect.stringContaining("more.md")]);
  const before = await panel.locator('[data-testid="message-agent"][data-status="completed"]').count();
  await panel.getByTestId("reply-send").click();
  await expect.poll(() => replies.length).toBe(1);
  expect(replies[0].text).toBe(""); // (inputs alone: no made-up text)
  expect(shape(replies[0].items)).toEqual([["two.png", "image/png", "image"], ["more.md", "text/markdown", "text"]]);
  await expect(panel.getByTestId("mixed-item")).toHaveCount(0);
  await expect(panel.locator('[data-testid="message-agent"][data-status="completed"]')).toHaveCount(before + 1, { timeout: 20000 });
  const last = panel.locator('[data-testid="message-user"]').last();
  await expect(last.getByTestId("msg-input-name")).toHaveText(["two.png", "more.md"]);
  await expect(last.getByTestId("msg-image")).toHaveCount(1);
  expect(errs).toEqual([]);
});

test("unsent inputs stay with their own document's ask box", async ({ page, ownDocs }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  await login(page);
  const first = await ownDocs.create("Draft A");
  const other = await ownDocs.create("Draft B");
  await openOwn(page, ownDocs, first);
  const ask = page.getByTestId("ask-document");
  await choose(ask, file(`a-${first.name}.txt`, "text/plain", "for A"), file("pic.png", "image/png", PNG));
  await expect(ask.getByTestId("mixed-item")).toHaveCount(2);
  await openOwn(page, ownDocs, other);
  await expect(page.getByTestId("ask-document").getByTestId("mixed-item")).toHaveCount(0);
  await choose(page.getByTestId("ask-document"), file(`b-${other.name}.txt`, "text/plain", "for B"));
  await expect(page.getByTestId("ask-document").getByTestId("mixed-item")).toHaveCount(1);
  await openOwn(page, ownDocs, first);
  await expect(page.getByTestId("ask-document").getByTestId("mixed-item")).toHaveCount(2);
  expect(await names(page.getByTestId("ask-document"))).toEqual([expect.stringContaining(`a-${first.name}.txt`), expect.stringContaining("pic.png")]);
  // an input taken out stays out; the box can send them alone
  await page.getByTestId("ask-document").getByTestId("mixed-item-remove").last().click();
  await expect(page.getByTestId("ask-document").getByTestId("mixed-item")).toHaveCount(1);
  await expect(page.getByTestId("ask-document-send")).toBeEnabled();
  await openOwn(page, ownDocs, other);
  expect(await names(page.getByTestId("ask-document"))).toEqual([expect.stringContaining(`b-${other.name}.txt`)]);
  expect(errs).toEqual([]);
});
