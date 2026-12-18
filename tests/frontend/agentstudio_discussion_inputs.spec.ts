/** Mixed inputs in the Designer's discussion (StudioDiscussion.tsx with MixedInputs.tsx, backend
 * studio/discussion.py): a message carries an ordered list of inputs — UTF-8 text, JSON and XML documents and PNG,
 * JPEG or WebP pictures — chosen (Add files…), dropped, pasted or written inline, previewed, edited, reordered and
 * taken out, the same one more than once if wanted, or is inputs only. The request sends `items` in that order; the
 * sent message names them. Inputs of another type, too large, not UTF-8, malformed, or too many are refused with a
 * reason; a refused send keeps them; an agent that cannot receive pictures is warned about. The inputs of the next
 * message belong to their discussion. While an input is written or edited nothing moves and nothing is sent;
 * additions made at once are queued and checked in order; files still read when a discussion is left are dropped
 * with a notice; a refused first message reuses its thread; sizes are decoded bytes. Each test makes its own
 * workspace; the CLIs are the fakes. */
import { expect, test, type Locator, type Page, type Request } from "@playwright/test";
import { login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1600, height: 1100 } });

const LOADED = 30000; // what one server answering many tests at once may take to open a workspace or a project
const block = (x: unknown) => "```json\n" + JSON.stringify(x) + "\n```";
type Item = { name: string; mediaType: string; text?: string; data_url?: string };
type Sent = { text: string; items?: Item[] };

/** A new workspace (`prefix`, made unique: each run of a test has its own) with a project discussed;
 * `reply(...answers)` queues the fake agent's next answers for this test's turns only (the project's name holds the
 * marker its prompts carry: no queue shared with other tests). */
async function discussion(page: Page, prefix: string, title: string) {
  const store = `${prefix}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`;
  const name = `${title} fakereplies.${store}.`;
  const { errs, call } = await login(page);
  // the workspace is made by one request (as the Settings would), before Studio opens, then chosen in the picker:
  // many tests at once only wait for their own requests (hence the generous waits: one server answers them all)
  const made = await call("POST", `/studio/stores/${store}/init`, { create: true });
  expect(made.status).toBe(200);
  expect(made.body.ready).toBe(true);
  // the page loaded before the workspace existed (Studio may already be open, from the account's saved layout, with
  // the list it read then): loaded again, it reads the list holding it
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: LOADED });
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
  await page.getByTestId("activity-agentstudio").click(); // (it opens Studio, never closes it)
  await expect(panel).toBeVisible({ timeout: LOADED });
  const pick = panel.getByTestId("as-store");
  await expect(pick.locator(`option[value="${store}"]`)).toHaveCount(1, { timeout: LOADED });
  await pick.selectOption(store);
  await expect(view).toHaveAttribute("data-store", store, { timeout: LOADED });
  await expect(panel.getByTestId("as-project-new")).toBeEnabled({ timeout: LOADED });
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill(name);
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title")).toHaveText(name, { timeout: LOADED });
  await wf.getByTestId("as-d-discuss").click();
  const dc = wf.getByTestId("as-dc");
  await expect(dc).toHaveAttribute("data-state", "ready", { timeout: LOADED });
  const reply = async (...answers: unknown[]) => {
    const r = await page.request.post(`/e2e/agent-replies?key=${store}`, { data: answers });
    expect(r.ok()).toBe(true);
  };
  return { errs, dc, reply };
}

/** A real 2×2 picture of `type`, drawn by the browser. */
async function picture(page: Page, type: string): Promise<Buffer> {
  const url = await page.evaluate((t) => {
    const c = document.createElement("canvas");
    c.width = 2; c.height = 2;
    const g = c.getContext("2d")!;
    g.fillStyle = "#c33"; g.fillRect(0, 0, 2, 2);
    return c.toDataURL(t);
  }, type);
  expect(url.startsWith(`data:${type};base64,`)).toBe(true);
  return Buffer.from(url.split(",")[1], "base64");
}
type F = { name: string; mimeType: string; buffer: Buffer };
const file = (name: string, mimeType: string, buffer: Buffer | string): F => ({ name, mimeType, buffer: typeof buffer === "string" ? Buffer.from(buffer, "utf-8") : buffer });
const choose = (dc: Locator, ...files: F[]) => dc.getByTestId("mixed-choose-input").setInputFiles(files);
/** Paste (Ctrl+V) or drop files on `el` as the browser does. */
const transfer = (el: Locator, how: "paste" | "drop", files: F[]) => el.evaluate((node, [h, fs]) => {
  const dt = new DataTransfer();
  for (const f of fs as { name: string; mimeType: string; b64: string }[]) dt.items.add(new File([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], f.name, { type: f.mimeType }));
  node.dispatchEvent(h === "paste" ? new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true })
    : new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
}, [how, files.map((f) => ({ name: f.name, mimeType: f.mimeType, b64: f.buffer.toString("base64") }))] as const);
const isMessagePost = (r: Request) => r.method() === "POST" && /\/discussions\/threads\/[^/]+\/messages$/.test(new URL(r.url()).pathname);
const last = (dc: Locator) => dc.locator('[data-testid="as-dc-msg"][data-role="agent"]').last();
/** The last answer, once it is `reply` (each answer of a test is worded apart, so an earlier one, shown while the
 * new message is still on its way, does not count) and done. */
async function answered(dc: Locator, reply: string) {
  await expect(last(dc).getByTestId("message-agent")).toContainText(reply, { timeout: 30000 });
  await expect(last(dc)).not.toHaveAttribute("data-status", "pending");
  await expect(dc).toHaveAttribute("data-state", "ready");
  return last(dc);
}
const names = (dc: Locator) => dc.getByTestId("mixed-item");
async function expectOrder(dc: Locator, want: string[]) {
  await expect(names(dc)).toHaveCount(want.length);
  expect(await names(dc).evaluateAll((els) => els.map((e) => e.getAttribute("data-name")))).toEqual(want);
}
async function write(dc: Locator, format: string, name: string, text: string) {
  await dc.getByTestId("mixed-write").click();
  const entry = dc.getByTestId("mixed-entry");
  await entry.getByTestId("mixed-entry-format").selectOption({ label: format });
  await entry.getByTestId("mixed-entry-name").fill(name);
  await entry.getByTestId("mixed-entry-text").fill(text);
  await entry.getByTestId("mixed-entry-save").click();
}

test("documents and pictures are chosen, pasted, dropped and written, reordered, edited, repeated, and sent alone in order", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix1", "Mixed");
  const png = await picture(page, "image/png"), jpeg = await picture(page, "image/jpeg"), webp = await picture(page, "image/webp");
  await expect(dc.getByTestId("mixed-choose-input")).toHaveAttribute("accept", /image\/png,image\/jpeg,image\/webp,text\/\*,application\/json,application\/xml/);
  await expect(dc.getByTestId("chat-send")).toBeDisabled();

  // chosen together (a Markdown file the browser leaves untyped; the same picture twice), pasted into the message
  // box, dropped on the inputs and on the box
  await choose(dc, file("sketch.png", "image/png", png), file("notes.md", "", "# Notes\nkeep it short"), file("sketch.png", "image/png", png));
  await transfer(dc.getByTestId("chat-input"), "paste", [file("photo.jpg", "image/jpeg", jpeg)]);
  await transfer(dc.getByTestId("mixed-inputs"), "drop", [file("feed.xml", "application/xml", "<feed><item>one</item></feed>")]);
  await transfer(dc.getByTestId("chat-input"), "drop", [file("screen.webp", "image/webp", webp), file("ld.json", "application/ld+json", '{"@type":"Thing"}')]);
  await expectOrder(dc, ["sketch.png", "notes.md", "sketch.png", "photo.jpg", "feed.xml", "screen.webp", "ld.json"]);
  const md = dc.locator('[data-testid="mixed-item"][data-name="notes.md"]');
  await expect(md).toHaveAttribute("data-media-type", "text/markdown");
  await expect(md.getByTestId("mixed-item-text")).toContainText("# Notes");
  await expect(names(dc).first().getByTestId("mixed-item-image")).toHaveAttribute("src", /^data:image\/png;base64,/);
  await expect(dc.getByTestId("mixed-summary")).toContainText("7 inputs");
  await expect(dc.getByTestId("chat-send")).toBeEnabled(); // inputs alone can be sent

  // written inline: malformed JSON is refused with the reason, then fixed; XML too
  await dc.getByTestId("mixed-write").click();
  const entry = dc.getByTestId("mixed-entry");
  await entry.getByTestId("mixed-entry-format").selectOption({ label: "JSON" });
  await expect(entry.getByTestId("mixed-entry-name")).toHaveValue(/\.json$/);
  await entry.getByTestId("mixed-entry-name").fill("params.json");
  await entry.getByTestId("mixed-entry-text").fill('{"limit": 3,');
  await entry.getByTestId("mixed-entry-save").click();
  await expect(entry.getByTestId("mixed-entry-error")).toContainText("params.json is not valid JSON");
  await entry.getByTestId("mixed-entry-text").fill('{"limit": 3}');
  await entry.getByTestId("mixed-entry-save").click();
  await expect(entry).toHaveCount(0);
  await write(dc, "XML", "bad.xml", "<a><b></a>");
  await expect(entry.getByTestId("mixed-entry-error")).toContainText("bad.xml is not well-formed XML.");
  await entry.getByTestId("mixed-entry-cancel").click();
  await write(dc, "Text", "ask.txt", "Compare these.");

  // reordered, edited, one of the repeated pictures taken out
  await dc.getByRole("button", { name: "Move ask.txt up" }).click();
  await dc.getByRole("button", { name: "Remove sketch.png" }).nth(1).click();
  await dc.getByRole("button", { name: "Move photo.jpg up" }).click();
  await dc.getByRole("button", { name: "Edit notes.md" }).click();
  await expect(entry.getByTestId("mixed-entry-text")).toHaveValue("# Notes\nkeep it short");
  await entry.getByTestId("mixed-entry-text").fill("# Notes\nkeep it very short");
  await entry.getByTestId("mixed-entry-save").click();
  const order = ["sketch.png", "photo.jpg", "notes.md", "feed.xml", "screen.webp", "ld.json", "ask.txt", "params.json"];
  await expectOrder(dc, order);
  await dc.getByRole("button", { name: "Move params.json up" }).click();
  [order[6], order[7]] = [order[7], order[6]];
  await expectOrder(dc, order);
  await choose(dc, file("sketch.png", "image/png", png)); // repeated again, at the end
  order.push("sketch.png");
  await expectOrder(dc, order);

  // sent without words: the items in order, each as text or as a data: URL with its type; the message names them
  await reply(block({ reply: "I read them all.", questions: [] }));
  const [sent] = await Promise.all([page.waitForRequest(isMessagePost), dc.getByTestId("chat-send").click()]);
  const body = sent.postDataJSON() as Sent;
  expect(body.text).toBe("");
  expect(body).not.toHaveProperty("images");
  expect(body.items?.map((i) => [i.name, i.mediaType])).toEqual([
    ["sketch.png", "image/png"], ["photo.jpg", "image/jpeg"], ["notes.md", "text/markdown"], ["feed.xml", "application/xml"],
    ["screen.webp", "image/webp"], ["ld.json", "application/ld+json"], ["params.json", "application/json"], ["ask.txt", "text/plain"], ["sketch.png", "image/png"]]);
  for (const i of body.items!) expect(Object.keys(i).sort()).toEqual(i.mediaType.startsWith("image/") ? ["data_url", "mediaType", "name"] : ["mediaType", "name", "text"]);
  expect(body.items![0].data_url).toMatch(/^data:image\/png;base64,/);
  expect(body.items![1].data_url).toMatch(/^data:image\/jpeg;base64,/);
  expect(body.items![2].text).toBe("# Notes\nkeep it very short");
  expect(body.items![6].text).toBe('{"limit": 3}');
  await answered(dc, "I read them all.");
  const mine = dc.locator('[data-testid="as-dc-msg"][data-role="author"]').last();
  await expect(mine.getByTestId("as-dc-items")).toHaveAttribute("data-count", "9");
  await expect(mine.getByTestId("as-dc-item-name")).toHaveText(order);
  await expect(mine.getByTestId("as-dc-item-name").nth(2)).toHaveAttribute("data-media-type", "text/markdown");
  await expect(mine.getByTestId("message-user")).not.toContainText("Generate the design");
  await expect(dc.getByTestId("mixed-item")).toHaveCount(0);

  // with words; the names stay when the discussion is read again from the server
  await write(dc, "Text", "q.txt", "context");
  await dc.getByTestId("chat-input").fill("And this?");
  await reply(block({ reply: "Yes.", questions: [] }));
  const [again] = await Promise.all([page.waitForRequest(isMessagePost), dc.getByTestId("chat-send").click()]);
  expect(again.postDataJSON()).toMatchObject({ text: "And this?", items: [{ name: "q.txt", mediaType: "text/plain", text: "context" }] });
  await answered(dc, "Yes.");
  const id = await dc.getAttribute("data-thread");
  await dc.getByTestId("as-dc-new").click();
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(0);
  await dc.getByTestId("as-dc-threads").selectOption(id!);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(dc.getByTestId("as-dc-items")).toHaveCount(2);
  await expect(dc.getByTestId("as-dc-items").first().getByTestId("as-dc-item-name")).toHaveText(order);
  await expect(dc.getByTestId("as-dc-items").last().getByTestId("as-dc-item-name")).toHaveText(["q.txt"]);
  expect(errs).toEqual([]);
});

test("inputs of another type, too large, not UTF-8, malformed or too many are refused with a reason", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix2", "Refusals");
  const refused = dc.getByTestId("mixed-errors");
  const png = await picture(page, "image/png");
  await choose(dc, file("anim.gif", "image/gif", "GIF89a"), file("bin.txt", "text/plain", Buffer.from([0x66, 0xff, 0xfe, 0x00])),
    file("broken.json", "application/json", '{"a":'), file("tool.exe", "application/octet-stream", "MZ"), file("ok.txt", "text/plain", "fine"));
  await expect(refused).toContainText("anim.gif (image/gif) is not a PNG, JPEG or WebP picture nor a UTF-8 text, JSON or XML document.");
  await expect(refused).toContainText("bin.txt is not UTF-8 text.");
  await expect(refused).toContainText("broken.json is not valid JSON");
  await expect(refused).toContainText("tool.exe (application/octet-stream) is not");
  await expectOrder(dc, ["ok.txt"]);
  // per item: 5 MiB a picture, 128 KiB a document (also when written)
  await choose(dc, file("huge.png", "image/png", Buffer.concat([png, Buffer.alloc(5 * 1024 * 1024)])), file("long.txt", "text/plain", "x".repeat(128 * 1024 + 1)));
  await expect(refused).toContainText("huge.png is larger than 5 MiB.");
  await expect(refused).toContainText("long.txt is larger than 128 KiB.");
  await dc.getByTestId("mixed-write").click();
  await dc.getByTestId("mixed-entry-text").fill("y".repeat(128 * 1024 + 1));
  await dc.getByTestId("mixed-entry-save").click();
  await expect(dc.getByTestId("mixed-entry-error")).toContainText("is larger than 128 KiB.");
  await dc.getByTestId("mixed-entry-cancel").click();
  // 16 MiB in all: the fourth large picture does not fit
  const big = (n: number) => file(`big${n}.png`, "image/png", Buffer.concat([png, Buffer.alloc(5 * 1024 * 1024 - png.length - 1024)]));
  await choose(dc, big(1), big(2), big(3), big(4));
  await expect(refused).toContainText("big4.png would make the inputs larger than 16 MiB in all.");
  await expectOrder(dc, ["ok.txt", "big1.png", "big2.png", "big3.png"]);
  for (const n of [1, 2, 3]) await dc.getByRole("button", { name: `Remove big${n}.png` }).click();
  await expect(refused).toHaveCount(0);
  // 32 items: the 33rd is refused, the button and the inline entry are disabled when full
  await choose(dc, ...Array.from({ length: 32 }, (_, k) => file(`n${k + 2}.txt`, "text/plain", `note ${k + 2}`)));
  await expect(refused).toContainText("At most 32 items: n33.txt was not added.");
  await expect(names(dc)).toHaveCount(32);
  await expect(dc.getByTestId("mixed-choose")).toBeDisabled();
  await expect(dc.getByTestId("mixed-write")).toBeDisabled();
  await expect(dc.getByRole("button", { name: "Remove n33.txt" })).toHaveCount(0);
  await dc.getByRole("button", { name: "Remove n2.txt" }).click();
  await expect(dc.getByTestId("mixed-choose")).toBeEnabled();
  expect(errs).toEqual([]);
});

test("a send the server refuses keeps the inputs; an agent that cannot receive pictures is warned about", async ({ page }) => {
  let images = true;
  await page.route("**/studio/stores/discussmix3-*/discussions", async (route) => {
    const r = await route.fetch(); const b = await r.json();
    for (const p of b.providers) p.images = images;
    await route.fulfill({ response: r, json: b });
  });
  const { errs, dc, reply } = await discussion(page, "discussmix3", "Refused");
  await choose(dc, file("plan.png", "image/png", await picture(page, "image/png")), file("plan.txt", "text/plain", "the plan"));
  await dc.getByTestId("chat-input").fill("Look at this plan");
  await expect(dc.getByTestId("as-dc-images-unsupported")).toHaveCount(0);
  let refuse = true;
  await page.route("**/studio/stores/discussmix3-*/discussions/threads/*/messages", async (route) => {
    if (!refuse || route.request().method() !== "POST") return route.continue();
    await route.fulfill({ status: 400, json: { error: { code: "invalid_item", message: "plan.png is not a picture the agent can read", details: {} } } });
  });
  await dc.getByTestId("chat-send").click();
  await expect(dc.getByTestId("as-dc-error")).toContainText("invalid_item: plan.png is not a picture the agent can read");
  await expectOrder(dc, ["plan.png", "plan.txt"]);
  await expect(dc.getByTestId("chat-input")).toHaveValue("Look at this plan");
  refuse = false;
  await reply(block({ reply: "A plan.", questions: [] }));
  const [sent] = await Promise.all([page.waitForRequest(isMessagePost), dc.getByTestId("chat-send").click()]);
  expect((sent.postDataJSON() as Sent).items?.map((i) => i.name)).toEqual(["plan.png", "plan.txt"]);
  await answered(dc, "A plan.");
  await expect(dc.getByTestId("as-dc-error")).toHaveCount(0);
  await expect(names(dc)).toHaveCount(0);
  await expect(dc.getByTestId("as-dc-item-name")).toHaveText(["plan.png", "plan.txt"]);

  // the agent can no longer receive pictures (seen when the window is focused again): a picture is warned about,
  // a document is not
  images = false;
  await page.evaluate(() => window.dispatchEvent(new Event("focus")));
  await choose(dc, file("doc.txt", "text/plain", "words"));
  await expect(dc.getByTestId("as-dc-images-unsupported")).toHaveCount(0);
  await choose(dc, file("pic.png", "image/png", await picture(page, "image/png")));
  await expect(dc.getByTestId("as-dc-images-unsupported")).toContainText("opencode cannot receive pictures");
  await dc.getByRole("button", { name: "Remove pic.png" }).click();
  await expect(dc.getByTestId("as-dc-images-unsupported")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("the next message's inputs stay with their discussion: another one neither shows nor sends them", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix4", "Apart");
  const threads = dc.getByTestId("as-dc-threads");
  await reply(block({ reply: "One.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Discussion one");
  await dc.getByTestId("chat-send").click();
  await answered(dc, "One.");
  const one = await dc.getAttribute("data-thread");
  expect(one).toBeTruthy();
  // inputs wait in discussion one, with a refusal and a half-written entry
  await choose(dc, file("one.txt", "text/plain", "1"), file("one.gif", "image/gif", "GIF89a"), file("one.png", "image/png", await picture(page, "image/png")));
  await expectOrder(dc, ["one.txt", "one.png"]);
  await expect(dc.getByTestId("mixed-errors")).toContainText("one.gif");
  await dc.getByTestId("mixed-write").click();
  await dc.getByTestId("mixed-entry-text").fill("half written");

  // a new discussion: no inputs, no refusal, no entry; its message goes without inputs
  await dc.getByTestId("as-dc-new").click();
  await expect(dc).toHaveAttribute("data-thread", "");
  await expect(names(dc)).toHaveCount(0);
  await expect(dc.getByTestId("mixed-errors")).toHaveCount(0);
  await expect(dc.getByTestId("mixed-entry")).toHaveCount(0);
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  await dc.getByTestId("chat-input").fill("Discussion two");
  await reply(block({ reply: "Two.", questions: [] }));
  const [sent] = await Promise.all([page.waitForRequest(isMessagePost), dc.getByTestId("chat-send").click()]);
  expect(sent.postDataJSON()).not.toHaveProperty("items");
  await answered(dc, "Two.");
  const two = await dc.getAttribute("data-thread");
  expect(two).toBeTruthy();
  expect(two).not.toBe(one);
  await expect(dc.getByTestId("as-dc-items")).toHaveCount(0);
  // an input of discussion two, then back to one: one's are there in their order, two's is not
  await write(dc, "Text", "two.txt", "2");
  await threads.selectOption(one!);
  await expect(dc).toHaveAttribute("data-thread", one!);
  await expectOrder(dc, ["one.txt", "one.png"]);
  await reply(block({ reply: "One again.", questions: [] }));
  const [sent1] = await Promise.all([page.waitForRequest(isMessagePost), dc.getByTestId("chat-send").click()]);
  expect((sent1.postDataJSON() as Sent).items?.map((i) => i.name)).toEqual(["one.txt", "one.png"]);
  await answered(dc, "One again.");
  await expect(names(dc)).toHaveCount(0);
  // discussion two still has its own, unsent
  await threads.selectOption(two!);
  await expect(dc).toHaveAttribute("data-thread", two!);
  await expectOrder(dc, ["two.txt"]);
  await expect(dc.getByTestId("as-dc-items")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("while an input is being written or edited nothing can be moved, removed or added, and nothing can be sent", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix5", "Editing");
  let posted = 0;
  page.on("request", (r) => { if (isMessagePost(r)) posted += 1; });
  await choose(dc, file("a.txt", "text/plain", "A"), file("b.txt", "text/plain", "B"), file("c.txt", "text/plain", "C"));
  await dc.getByTestId("chat-input").fill("with these");
  await expect(dc.getByTestId("chat-send")).toBeEnabled();
  // editing b.txt: its place cannot change under it, and the message waits for it
  await dc.getByRole("button", { name: "Edit b.txt" }).click();
  await expect(dc.locator('[data-testid="mixed-item"][data-name="b.txt"]')).toHaveAttribute("data-editing", "true");
  for (const n of ["a.txt", "b.txt", "c.txt"]) {
    for (const what of ["Move", "Remove", "Edit"]) {
      const b = dc.getByRole("button", { name: what === "Move" ? `Move ${n} up` : `${what} ${n}` });
      await expect(b).toBeDisabled();
    }
    await expect(dc.getByRole("button", { name: `Move ${n} down` })).toBeDisabled();
  }
  await expect(dc.getByTestId("mixed-choose")).toBeDisabled();
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-busy", "true");
  await expect(dc.getByTestId("mixed-entry-open")).toBeVisible();
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  await dc.getByTestId("chat-input").press("Control+Enter");
  await transfer(dc.getByTestId("chat-input"), "drop", [file("late.txt", "text/plain", "late")]);
  await expect(dc.getByTestId("mixed-errors")).toContainText("Finish or cancel the input you are writing first: late.txt was not added.");
  await dc.getByTestId("mixed-entry-text").fill("B, edited");
  await dc.getByTestId("mixed-entry-save").click();
  await expectOrder(dc, ["a.txt", "b.txt", "c.txt"]);
  await expect(dc.locator('[data-testid="mixed-item"][data-name="b.txt"] [data-testid="mixed-item-text"]')).toHaveText("B, edited");
  await expect(dc.locator('[data-testid="mixed-item"][data-name="a.txt"] [data-testid="mixed-item-text"]')).toHaveText("A");
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-busy", "false");
  await expect(dc.getByTestId("chat-send")).toBeEnabled();
  // a new input being written also holds the message back, until it is added or cancelled
  await dc.getByTestId("mixed-write").click();
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  await expect(dc.getByRole("button", { name: "Remove a.txt" })).toBeDisabled();
  await dc.getByTestId("mixed-entry-cancel").click();
  await expect(dc.getByTestId("chat-send")).toBeEnabled();
  await expectOrder(dc, ["a.txt", "b.txt", "c.txt"]);
  expect(posted).toBe(0);
  expect(errs).toEqual([]);
});

test("additions made at once are queued: each is checked against the list as it then is, in the order they were made", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix6", "Queue");
  const png = await picture(page, "image/png");
  // a slow first drop (a large picture and 30 notes) and a quick second one (two notes), at once: the second waits
  // for the first, and of its two only the first fits in 32
  const slow = [file("large.png", "image/png", Buffer.concat([png, Buffer.alloc(4 * 1024 * 1024)])),
    ...Array.from({ length: 30 }, (_, k) => file(`n${k + 1}.txt`, "text/plain", `note ${k + 1}`))];
  const quick = [file("q1.txt", "text/plain", "q1"), file("q2.txt", "text/plain", "q2")];
  await dc.getByTestId("mixed-inputs").evaluate((node, batches) => {
    for (const fs of batches) {
      const dt = new DataTransfer();
      for (const f of fs) dt.items.add(new File([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], f.name, { type: f.mimeType }));
      node.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
    }
  }, [slow, quick].map((fs) => fs.map((f) => ({ name: f.name, mimeType: f.mimeType, b64: f.buffer.toString("base64") }))));
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-pending", "0");
  await expectOrder(dc, ["large.png", ...Array.from({ length: 30 }, (_, k) => `n${k + 1}.txt`), "q1.txt"]);
  await expect(dc.getByTestId("mixed-errors")).toHaveText("At most 32 items: q2.txt was not added.");
  for (let k = 1; k <= 30; k += 1) await dc.getByRole("button", { name: `Remove n${k}.txt` }).click();
  await dc.getByRole("button", { name: "Remove q1.txt" }).click();
  // the total, likewise: three large pictures dropped at once with a fourth, which no longer fits
  const big = (n: number) => file(`big${n}.png`, "image/png", Buffer.concat([png, Buffer.alloc(5 * 1024 * 1024 - png.length - 1024)]));
  await dc.getByTestId("mixed-inputs").evaluate((node, batches) => {
    for (const fs of batches) {
      const dt = new DataTransfer();
      for (const f of fs) dt.items.add(new File([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], f.name, { type: f.mimeType }));
      node.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
    }
  }, [[big(1), big(2)], [big(3)]].map((fs) => fs.map((f) => ({ name: f.name, mimeType: f.mimeType, b64: f.buffer.toString("base64") }))));
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-pending", "0");
  await expectOrder(dc, ["large.png", "big1.png", "big2.png"]);
  await expect(dc.getByTestId("mixed-errors")).toHaveText("big3.png would make the inputs larger than 16 MiB in all.");
  expect(errs).toEqual([]);
});

test("files still being read when the discussion is left are not added to it later, and the author is told", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix7", "Left");
  const png = await picture(page, "image/png");
  await reply(block({ reply: "One.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Discussion one");
  await dc.getByTestId("chat-send").click();
  await answered(dc, "One.");
  const one = await dc.getAttribute("data-thread");
  await choose(dc, file("keep.txt", "text/plain", "kept"));
  await expectOrder(dc, ["keep.txt"]);
  // a large picture is dropped and the author leaves for a new discussion before it is read
  const big = file("slow.png", "image/png", Buffer.concat([png, Buffer.alloc(4 * 1024 * 1024)]));
  await dc.evaluate((node, f) => {
    const dt = new DataTransfer();
    dt.items.add(new File([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], f.name, { type: f.mimeType }));
    node.querySelector('[data-testid="mixed-inputs"]')!.dispatchEvent(new DragEvent("drop", { dataTransfer: dt, bubbles: true, cancelable: true }));
    (node.querySelector('[data-testid="as-dc-new"]') as HTMLButtonElement).click();
  }, { name: big.name, mimeType: big.mimeType, b64: big.buffer.toString("base64") });
  await expect(dc).toHaveAttribute("data-thread", "");
  await expect(dc.getByTestId("as-dc-cancelled")).toContainText("slow.png");
  await expect(names(dc)).toHaveCount(0);
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  // back in the first discussion: what was there is there, the picture is not; removing it leaves nothing that the
  // cancelled read could bring back
  await dc.getByTestId("as-dc-threads").selectOption(one!);
  await expect(dc).toHaveAttribute("data-thread", one!);
  await expectOrder(dc, ["keep.txt"]);
  await dc.getByRole("button", { name: "Remove keep.txt" }).click();
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-pending", "0");
  await expect(names(dc)).toHaveCount(0);
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  // an input half written is not lost silently either
  await dc.getByTestId("mixed-write").click();
  await dc.getByTestId("mixed-entry-name").fill("draft.txt");
  await dc.getByTestId("mixed-entry-text").fill("half");
  await dc.getByTestId("as-dc-cancelled-dismiss").click();
  await dc.getByTestId("as-dc-new").click();
  await expect(dc.getByTestId("as-dc-cancelled")).toContainText("draft.txt (being written)");
  await expect(dc.getByTestId("mixed-entry")).toHaveCount(0);
  await expect(dc.getByTestId("chat-send")).toBeDisabled();
  expect(errs).toEqual([]);
});

test("a refused first message is sent again into the thread made for it, not into a new one each time", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix8", "Once");
  const made: string[] = [], into: string[] = [];
  page.on("request", (r) => {
    const p = new URL(r.url()).pathname;
    if (r.method() === "POST" && p.endsWith("/discussions/threads")) made.push(p);
    if (isMessagePost(r)) into.push(p.split("/").at(-2)!);
  });
  let refusals = 2;
  await page.route("**/studio/stores/discussmix8-*/discussions/threads/*/messages", async (route) => {
    if (route.request().method() !== "POST" || refusals <= 0) return route.continue();
    refusals -= 1;
    await route.fulfill({ status: 409, json: { error: { code: "images_unsupported", message: "opencode cannot receive images", details: {} } } });
  });
  await choose(dc, file("p.txt", "text/plain", "p"));
  await dc.getByTestId("chat-input").fill("First words");
  for (let k = 0; k < 2; k += 1) {
    await dc.getByTestId("chat-send").click();
    await expect(dc.getByTestId("as-dc-error")).toContainText("images_unsupported");
    await expect(dc).toHaveAttribute("data-thread", "");
    await expectOrder(dc, ["p.txt"]);
  }
  await reply(block({ reply: "At last.", questions: [] }));
  await dc.getByTestId("chat-send").click();
  await answered(dc, "At last.");
  expect(made).toHaveLength(1);
  expect(into).toHaveLength(3);
  expect(new Set(into).size).toBe(1);
  expect(await dc.getAttribute("data-thread")).toBe(into[0]);
  await expect(dc.getByTestId("as-dc-threads").locator("option")).toHaveCount(2); // New discussion + this one
  // a later new discussion gets a thread of its own
  await dc.getByTestId("as-dc-new").click();
  await reply(block({ reply: "Second.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Another");
  await dc.getByTestId("chat-send").click();
  await answered(dc, "Second.");
  expect(made).toHaveLength(2);
  expect(into.at(-1)).not.toBe(into[0]);
  expect(errs).toEqual([]);
});

test("sizes are counted as decoded bytes, and text/json documents are checked as JSON", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix9", "Sizes");
  // pictures whose base64 is padded with one and with two "=" (and none): their exact byte length is counted
  const png = await picture(page, "image/png");
  const sizes = [0, 1, 2].map((k) => Buffer.concat([png, Buffer.alloc(k)]));
  expect(new Set(sizes.map((b) => b.toString("base64").match(/=*$/)![0].length)).size).toBe(3);
  let total = 0;
  for (const [k, b] of sizes.entries()) {
    await choose(dc, file(`p${k}.png`, "image/png", b));
    total += b.length;
    await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-bytes", String(total));
  }
  await choose(dc, file("t.txt", "text/plain", "héllo")); // 6 bytes as UTF-8
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-bytes", String(total + 6));
  await choose(dc, file("bad.json", "text/json", "{oops"), file("good.json", "text/json", '{"ok": true}'));
  await expect(dc.getByTestId("mixed-errors")).toContainText("bad.json is not valid JSON");
  await expect(dc.locator('[data-testid="mixed-item"][data-name="good.json"]')).toHaveAttribute("data-media-type", "text/json");
  await expect(dc.locator('[data-testid="mixed-item"][data-name="bad.json"]')).toHaveCount(0);
  expect(errs).toEqual([]);
});

/** Count the files the page reads (every read goes through FileReader). */
async function countReads(page: Page) {
  await page.evaluate(() => {
    const w = window as unknown as { __reads: string[] };
    w.__reads = [];
    for (const how of ["readAsDataURL", "readAsArrayBuffer", "readAsText"] as const) {
      const was = FileReader.prototype[how] as (this: FileReader, b: Blob) => void;
      (FileReader.prototype as unknown as Record<string, unknown>)[how] = function (this: FileReader, b: Blob) {
        w.__reads.push((b as File).name ?? "");
        return was.call(this, b);
      };
    }
  });
  return async () => page.evaluate(() => (window as unknown as { __reads: string[] }).__reads.splice(0));
}

test("files beyond the count or total limit are refused before they are read", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix10", "Unread");
  const png = await picture(page, "image/png");
  const reads = await countReads(page);
  // 40 notes at once: only the 32 that fit are read
  await choose(dc, ...Array.from({ length: 40 }, (_, k) => file(`n${k + 1}.txt`, "text/plain", `note ${k + 1}`)));
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-pending", "0");
  await expect(names(dc)).toHaveCount(32);
  expect((await reads()).sort()).toEqual(Array.from({ length: 32 }, (_, k) => `n${k + 1}.txt`).sort());
  for (const k of [33, 40]) await expect(dc.getByTestId("mixed-errors")).toContainText(`At most 32 items: n${k}.txt was not added.`);
  for (let k = 1; k <= 32; k += 1) await dc.getByRole("button", { name: `Remove n${k}.txt` }).click();
  await expect(names(dc)).toHaveCount(0);
  // pictures adding up to more than 16 MiB: the ones past the total are not read (by their size, before reading)
  const big = (n: number) => file(`big${n}.png`, "image/png", Buffer.concat([png, Buffer.alloc(5 * 1024 * 1024 - png.length - 1024)]));
  await choose(dc, big(1), big(2), big(3), big(4), big(5), file("small.txt", "text/plain", "fits"));
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-pending", "0");
  await expectOrder(dc, ["big1.png", "big2.png", "big3.png", "small.txt"]);
  expect((await reads()).sort()).toEqual(["big1.png", "big2.png", "big3.png", "small.txt"]);
  for (const n of [4, 5]) await expect(dc.getByTestId("mixed-errors")).toContainText(`big${n}.png would make the inputs larger than 16 MiB in all.`);
  // what is already in the list counts too: with 31 items, of three more only the first is read
  await dc.getByRole("button", { name: "Remove big1.png" }).click();
  await choose(dc, ...Array.from({ length: 27 }, (_, k) => file(`m${k + 1}.txt`, "text/plain", "m")));
  await expect(names(dc)).toHaveCount(30);
  await reads();
  await choose(dc, file("x1.txt", "text/plain", "x"), file("x2.txt", "text/plain", "x"), file("x3.txt", "text/plain", "x"));
  await expect(dc.getByTestId("mixed-inputs")).toHaveAttribute("data-pending", "0");
  await expect(names(dc)).toHaveCount(32);
  expect(await reads()).toEqual(["x1.txt", "x2.txt"]);
  await expect(dc.getByTestId("mixed-errors")).toContainText("At most 32 items: x3.txt was not added.");
  expect(errs).toEqual([]);
});

test("a message whose reply was lost is sent again with the same request id and stored once", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix11", "Lost");
  const threadIds: string[] = [], messageIds: string[] = [];
  let loseThread = 1, loseMessage = 2;
  // the server does the request, the reply does not reach the page
  await page.route("**/studio/stores/discussmix11-*/discussions/threads", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    threadIds.push((route.request().postDataJSON() as { requestId: string }).requestId);
    if (loseThread-- <= 0) return route.continue();
    await route.fetch();
    await route.abort("connectionreset");
  });
  await page.route("**/studio/stores/discussmix11-*/discussions/threads/*/messages", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    messageIds.push((route.request().postDataJSON() as { requestId: string }).requestId);
    if (loseMessage-- <= 0) return route.continue();
    await route.fetch();
    await route.abort("connectionreset");
  });
  await reply(block({ reply: "Only once.", questions: [] }));
  await choose(dc, file("ctx.txt", "text/plain", "context"));
  await dc.getByTestId("chat-input").fill("Remember this");
  // the thread's reply is lost, then the message's twice: each try goes with the ids of the first
  for (let k = 0; k < 3; k += 1) {
    await Promise.all([page.waitForEvent("requestfailed", (r) => r.method() === "POST" && /\/discussions\/threads/.test(r.url())),
      dc.getByTestId("chat-send").click()]);
    await expect(dc.getByTestId("as-dc-error")).toContainText("NETWORK");
    await expect(dc.getByTestId("chat-send")).toBeEnabled();
    await expect(dc.getByTestId("chat-input")).toHaveValue("Remember this");
    await expectOrder(dc, ["ctx.txt"]);
  }
  await dc.getByTestId("chat-send").click();
  await expect(dc).not.toHaveAttribute("data-thread", "");
  await answered(dc, "Only once.");
  expect(threadIds.length).toBe(2);
  expect(new Set(threadIds).size).toBe(1);
  expect(messageIds.length).toBe(3);
  expect(new Set(messageIds).size).toBe(1);
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="author"]')).toHaveCount(1);
  await expect(dc.getByTestId("as-dc-threads").locator("option")).toHaveCount(2);
  // read again from the server: one message, one answer
  const id = await dc.getAttribute("data-thread");
  await dc.getByTestId("as-dc-new").click();
  await dc.getByTestId("as-dc-threads").selectOption(id!);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(dc.getByTestId("as-dc-msg")).toHaveCount(2);
  // a changed message after a lost reply is a new request, and is stored as one more message
  loseMessage = 1;
  await reply(block({ reply: "First answer.", questions: [] }));
  await dc.getByTestId("chat-input").fill("First version");
  await Promise.all([page.waitForEvent("requestfailed", (r) => isMessagePost(r)), dc.getByTestId("chat-send").click()]);
  await expect(dc.getByTestId("as-dc-error")).toContainText("NETWORK");
  // (the lost one was stored: read again, its answer is awaited)
  await dc.getByTestId("as-dc-new").click();
  await dc.getByTestId("as-dc-threads").selectOption(id!);
  await expect(dc).toHaveAttribute("data-thread", id!);
  await answered(dc, "First answer.");
  await reply(block({ reply: "Second.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Second version");
  await dc.getByTestId("chat-send").click();
  await answered(dc, "Second.");
  expect(messageIds).toHaveLength(5);
  expect(messageIds[4]).not.toBe(messageIds[3]);
  await dc.getByTestId("as-dc-new").click();
  await dc.getByTestId("as-dc-threads").selectOption(id!);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="author"]').getByTestId("message-user"))
    .toHaveText([/Remember this$/, /First version$/, /Second version$/]);
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="agent"]').getByTestId("message-agent"))
    .toHaveText([/Only once\./, /First answer\./, /Second\./]);
  expect(errs).toEqual([]);
});

test("an XML document's own <parsererror> element is content, not a parse error", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix12", "Xml");
  await choose(dc, file("report.xml", "application/xml", "<report><parsererror code=\"7\">disk full</parsererror></report>"),
    file("ns.xml", "application/xml", '<r xmlns:p="urn:x"><p:parsererror/></r>'),
    file("broken.xml", "application/xml", "<report><parsererror></report>"));
  await expectOrder(dc, ["report.xml", "ns.xml"]);
  await expect(dc.getByTestId("mixed-errors")).toHaveText("broken.xml is not well-formed XML.");
  await write(dc, "XML", "own.xml", "<parsererror>mine</parsererror>");
  await expect(dc.getByTestId("mixed-entry")).toHaveCount(0);
  await write(dc, "XML", "bad.xml", "<parsererror>mine");
  await expect(dc.getByTestId("mixed-entry-error")).toContainText("bad.xml is not well-formed XML.");
  await dc.getByTestId("mixed-entry-cancel").click();
  await expectOrder(dc, ["report.xml", "ns.xml", "own.xml"]);
  expect(errs).toEqual([]);
});

test("a lost reply's request id stays with its own discussion: sending from another one does not drop it", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix13", "Apart ids");
  const threads = dc.getByTestId("as-dc-threads");
  const into: { thread: string; id: string; text: string }[] = [];
  let lose = false;
  await page.route("**/studio/stores/discussmix13-*/discussions/threads/*/messages", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const b = route.request().postDataJSON() as { requestId: string; text: string };
    into.push({ thread: new URL(route.request().url()).pathname.split("/").at(-2)!, id: b.requestId, text: b.text });
    if (!lose) return route.continue();
    lose = false;
    await route.fetch();
    await route.abort("connectionreset");
  });
  const start = async (words: string) => {
    await reply(block({ reply: `Re: ${words}`, questions: [] }));
    await dc.getByTestId("chat-input").fill(words);
    await dc.getByTestId("chat-send").click();
    await answered(dc, `Re: ${words}`);
    return (await dc.getAttribute("data-thread"))!;
  };
  const a = await start("Thread A");
  await dc.getByTestId("as-dc-new").click();
  await expect(dc).toHaveAttribute("data-thread", "");
  const b = await start("Thread B");
  // in A, a message with an input whose reply is lost (the server stores it)
  await threads.selectOption(a);
  await expect(dc).toHaveAttribute("data-thread", a);
  await choose(dc, file("a.txt", "text/plain", "for A"));
  await reply(block({ reply: "A answered.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Lost in A");
  lose = true;
  await Promise.all([page.waitForEvent("requestfailed", (r) => isMessagePost(r)), dc.getByTestId("chat-send").click()]);
  await expect(dc.getByTestId("as-dc-error")).toContainText("NETWORK");
  // (it was stored: read A again and wait for its answer, which takes the reply queued for it)
  await threads.selectOption(b);
  await expect(dc).toHaveAttribute("data-thread", b);
  await threads.selectOption(a);
  await expect(dc).toHaveAttribute("data-thread", a);
  await answered(dc, "A answered.");
  await expect(dc.getByTestId("chat-input")).toHaveValue("Lost in A");
  // B sends meanwhile, successfully
  await threads.selectOption(b);
  await expect(dc).toHaveAttribute("data-thread", b);
  await reply(block({ reply: "B answered.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Sent in B");
  await dc.getByTestId("chat-send").click();
  await answered(dc, "B answered.");
  // A's message tried again unchanged: the same id as its lost try, so it is not stored twice
  await threads.selectOption(a);
  await expect(dc).toHaveAttribute("data-thread", a);
  await expect(dc.getByTestId("chat-input")).toHaveValue("Lost in A");
  await expectOrder(dc, ["a.txt"]);
  const [again] = await Promise.all([page.waitForResponse((r) => isMessagePost(r.request())), dc.getByTestId("chat-send").click()]);
  expect(((await again.json()) as { replayed?: boolean }).replayed).toBe(true);
  await answered(dc, "A answered.");
  const inA = into.filter((x) => x.text === "Lost in A");
  expect(inA).toHaveLength(2);
  expect(inA.every((x) => x.thread === a)).toBe(true);
  expect(inA[1].id).toBe(inA[0].id);
  expect(into.find((x) => x.text === "Sent in B")!.id).not.toBe(inA[0].id);
  await dc.getByTestId("as-dc-new").click();
  await threads.selectOption(a);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="author"]').getByTestId("message-user")).toHaveText([/Thread A$/, /Lost in A$/]);
  await threads.selectOption(b);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="author"]').getByTestId("message-user")).toHaveText([/Thread B$/, /Sent in B$/]);
  expect(errs).toEqual([]);
});

test("a first message changed after its reply was lost goes into a new thread, not the one the lost one is in", async ({ page }) => {
  const { errs, dc, reply } = await discussion(page, "discussmix14", "Changed");
  const made: string[] = [], into: { thread: string; id: string; text: string }[] = [];
  let lose = true;
  page.on("request", (r) => { if (r.method() === "POST" && new URL(r.url()).pathname.endsWith("/discussions/threads")) made.push(r.url()); });
  await page.route("**/studio/stores/discussmix14-*/discussions/threads/*/messages", async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const b = route.request().postDataJSON() as { requestId: string; text: string };
    into.push({ thread: new URL(route.request().url()).pathname.split("/").at(-2)!, id: b.requestId, text: b.text });
    if (!lose) return route.continue();
    lose = false;
    await route.fetch();
    await route.abort("connectionreset");
  });
  await reply(block({ reply: "Original answered.", questions: [] }));
  await choose(dc, file("o.txt", "text/plain", "o"));
  await dc.getByTestId("chat-input").fill("Original");
  await Promise.all([page.waitForEvent("requestfailed", (r) => isMessagePost(r)), dc.getByTestId("chat-send").click()]);
  await expect(dc.getByTestId("as-dc-error")).toContainText("NETWORK");
  await expect(dc).toHaveAttribute("data-thread", "");
  const first = into[0].thread;
  // the lost message was stored: wait for its answer before queueing the next reply
  await dc.getByTestId("as-dc-threads").selectOption(first);
  await expect(dc).toHaveAttribute("data-thread", first);
  await answered(dc, "Original answered.");
  await dc.getByTestId("as-dc-new").click();
  await expect(dc).toHaveAttribute("data-thread", "");
  await expect(dc.getByTestId("chat-input")).toHaveValue("Original");
  await expectOrder(dc, ["o.txt"]);
  // changed (the words), then sent: a thread of its own and a new request id
  await reply(block({ reply: "Changed answered.", questions: [] }));
  await dc.getByTestId("chat-input").fill("Changed");
  await dc.getByTestId("chat-send").click();
  await expect(dc).not.toHaveAttribute("data-thread", "");
  await answered(dc, "Changed answered.");
  expect(made).toHaveLength(2);
  expect(into).toHaveLength(2);
  expect(into[1].thread).not.toBe(first);
  expect(into[1].id).not.toBe(into[0].id);
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="author"]').getByTestId("message-user")).toHaveText([/Changed$/]);
  await dc.getByTestId("as-dc-threads").selectOption(first);
  await expect(dc).toHaveAttribute("data-state", "ready");
  await expect(dc.locator('[data-testid="as-dc-msg"][data-role="author"]').getByTestId("message-user")).toHaveText([/Original$/]);
  expect(errs).toEqual([]);
});
