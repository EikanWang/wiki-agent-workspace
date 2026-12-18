/** Mixed inputs in the Agents monitor's composers (AgentMonitor.tsx with studio/MixedInputs.tsx, backend monitor.py
 * and monitor_items.py): a message continuing a watched session carries an ordered list of UTF-8 documents and
 * pictures — chosen, pasted into the message box, written inline, reordered, the same one more than once — or is
 * inputs only. The request sends `items` in that order and the session's CLI gets them in that order. The inputs
 * are part of the draft: kept when the conversation is closed and reopened, kept by a refused send, kept by a
 * control command, and handed from the card's Quick Reply to the conversation with its text. Each test watches a
 * session of its own (made by the fake OpenCode in a folder of its own). */
import { expect, test, type Locator, type Page, type Request } from "@playwright/test";
import * as cp from "child_process";
import * as fs from "fs";
import * as path from "path";
import { login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1600, height: 1100 } });

const E2E_PORT = new URL(process.env.WAW_E2E_URL || "http://127.0.0.1:8799").port || "80";
const tmpRoot = () => path.dirname(fs.readFileSync(`/tmp/waw-e2e-workspace-${E2E_PORT}`, "utf-8").trim());
const agentState = () => path.join(tmpRoot(), "fake-agent-state");
const FAKE_OPENCODE = path.resolve(__dirname, "../fakes/fake-opencode");

/** A new OpenCode session (the fake's) in a folder of this test, watched by the monitor; its card and the
 * conversation's locators. */
async function session(page: Page, prefix: string) {
  const { call, errs } = await login(page);
  const dir = path.join(tmpRoot(), `${prefix}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`);
  fs.mkdirSync(dir, { recursive: true });
  const out = cp.execFileSync(FAKE_OPENCODE, ["run", "--format", "json", "--", "hello"], {
    cwd: dir, env: { ...process.env, PWD: dir, FAKE_AGENT_STATE: agentState() }, encoding: "utf-8",
  });
  const sid = out.split("\n").filter(Boolean).map((l) => JSON.parse(l)).find((e) => e.sessionID)?.sessionID as string;
  expect(sid).toBeTruthy();
  const watched = await call("POST", "/monitor/watched", { provider: "opencode", id: sid, label: prefix });
  expect(watched.status).toBe(201);
  await page.getByTestId("activity-agents").click();
  await expect(page.getByTestId("agent-monitor")).toBeVisible({ timeout: 15000 });
  const card = page.locator(`[data-testid="mon-card-wrap"][data-key="opencode:${sid}"]`);
  await expect(card).toBeVisible({ timeout: 30000 });
  const stage = page.getByTestId("mon-stage");
  const open = async () => {
    await card.getByTestId("mon-card").click();
    await expect(stage).toBeVisible();
    await expect(stage.getByTestId("mon-msg").first()).toBeVisible({ timeout: 15000 });
  };
  /** The prompts this session's turns got (fake OpenCode's log), in order. */
  const prompts = () => fs.readFileSync(path.join(agentState(), "opencode_turns.jsonl"), "utf-8").split("\n").filter(Boolean)
    .map((l) => JSON.parse(l)).filter((t) => t.session === sid).map((t) => t.prompt as string);
  return { errs, sid, card, stage, open, prompts };
}

async function picture(page: Page, type: string, color = "#c33"): Promise<Buffer> {
  const url = await page.evaluate(([t, c]) => {
    const cv = document.createElement("canvas");
    cv.width = 2; cv.height = 2;
    const g = cv.getContext("2d")!;
    g.fillStyle = c; g.fillRect(0, 0, 2, 2);
    return cv.toDataURL(t);
  }, [type, color] as const);
  expect(url.startsWith(`data:${type};base64,`)).toBe(true);
  return Buffer.from(url.split(",")[1], "base64");
}
type F = { name: string; mimeType: string; buffer: Buffer };
const file = (name: string, mimeType: string, buffer: Buffer | string): F => ({ name, mimeType, buffer: typeof buffer === "string" ? Buffer.from(buffer, "utf-8") : buffer });
const choose = (box: Locator, ...files: F[]) => box.getByTestId("mixed-choose-input").setInputFiles(files);
const paste = (el: Locator, files: F[]) => el.evaluate((node, fs) => {
  const dt = new DataTransfer();
  for (const f of fs as { name: string; mimeType: string; b64: string }[]) dt.items.add(new File([Uint8Array.from(atob(f.b64), (c) => c.charCodeAt(0))], f.name, { type: f.mimeType }));
  node.dispatchEvent(new ClipboardEvent("paste", { clipboardData: dt, bubbles: true, cancelable: true }));
}, files.map((f) => ({ name: f.name, mimeType: f.mimeType, b64: f.buffer.toString("base64") })));
async function expectOrder(box: Locator, want: string[]) {
  await expect(box.getByTestId("mixed-item")).toHaveCount(want.length);
  expect(await box.getByTestId("mixed-item").evaluateAll((els) => els.map((e) => e.getAttribute("data-name")))).toEqual(want);
}
async function write(box: Locator, format: string, name: string, text: string) {
  await box.getByTestId("mixed-write").click();
  const entry = box.getByTestId("mixed-entry");
  await entry.getByTestId("mixed-entry-format").selectOption({ label: format });
  await entry.getByTestId("mixed-entry-name").fill(name);
  await entry.getByTestId("mixed-entry-text").fill(text);
  await entry.getByTestId("mixed-entry-save").click();
  await expect(entry).toHaveCount(0);
}
const isSend = (sid: string) => (r: Request) => r.method() === "POST" && new URL(r.url()).pathname.endsWith(`/monitor/session/opencode/${sid}/send`);

test("the conversation's composer sends documents and pictures in their order, repeated, and inputs alone", async ({ page }) => {
  const { errs, sid, stage, open, prompts } = await session(page, "monmix1");
  await open();
  const red = await picture(page, "image/png"), blue = await picture(page, "image/jpeg", "#33c");
  const input = stage.getByTestId("mon-input");
  await expect(stage.getByTestId("mon-send")).toBeDisabled();
  // chosen (the same picture twice, a Markdown file the browser leaves untyped), pasted into the box, written inline
  await choose(stage, file("shot.png", "image/png", red), file("notes.md", "", "# Notes\nnaïve ✓"), file("shot.png", "image/png", red));
  await paste(input, [file("photo.jpg", "image/jpeg", blue)]);
  await write(stage, "JSON", "params.json", '{"limit": 3}');
  await expectOrder(stage, ["shot.png", "notes.md", "shot.png", "photo.jpg", "params.json"]);
  await expect(stage.getByTestId("mon-send")).toBeEnabled(); // inputs alone can be sent
  // reordered: the JSON goes first
  for (let n = 0; n < 4; n++) await stage.locator('[data-testid="mixed-item"][data-name="params.json"]').getByTestId("mixed-item-up").click();
  await expectOrder(stage, ["params.json", "shot.png", "notes.md", "shot.png", "photo.jpg"]);
  await input.fill("compare these");
  const req = page.waitForRequest(isSend(sid));
  await stage.getByTestId("mon-send").click();
  const body = (await req).postDataJSON() as { text: string; items: { name: string; mediaType: string; text?: string; data_url?: string }[]; images?: unknown };
  expect(body.text).toBe("compare these");
  expect(body.images).toBeUndefined();
  expect(body.items.map((i) => [i.name, i.mediaType])).toEqual([["params.json", "application/json"], ["shot.png", "image/png"],
    ["notes.md", "text/markdown"], ["shot.png", "image/png"], ["photo.jpg", "image/jpeg"]]);
  await expect(stage.getByTestId("mon-transcript")).toContainText("echo: compare these", { timeout: 20000 });
  await expect(stage.getByTestId("mixed-item")).toHaveCount(0);
  await expect(input).toHaveValue("");
  const p = prompts().at(-1)!;
  expect(p.startsWith("compare these\n\nThis message comes with 5 inputs, in this order")).toBe(true);
  const files = [...p.matchAll(/as the file (\S+)\./g)].map((m) => m[1]);
  expect(files.map((f) => path.basename(f))).toEqual(["02-shot.png", "04-shot.png", "05-photo.jpg"]);
  expect(fs.readFileSync(files[0]).equals(red) && fs.readFileSync(files[1]).equals(red) && fs.readFileSync(files[2]).equals(blue)).toBe(true);
  expect(p.indexOf('{"limit": 3}')).toBeLessThan(p.indexOf(files[0]));
  expect(p.indexOf(files[0])).toBeLessThan(p.indexOf("naïve ✓"));
  expect(p.indexOf("naïve ✓")).toBeLessThan(p.indexOf(files[1]));

  // inputs alone: one XML document, no text
  await write(stage, "XML", "feed.xml", "<feed><item>one</item></feed>");
  const req2 = page.waitForRequest(isSend(sid));
  await stage.getByTestId("mon-send").click();
  expect((await req2).postDataJSON().text).toBe("");
  await expect(stage.getByTestId("mon-transcript")).toContainText("(no text: see the inputs below)", { timeout: 20000 });
  expect(prompts().at(-1)!).toContain("<feed><item>one</item></feed>");
  expect(errs).toEqual([]);
});

test("the inputs are part of the draft: kept on close, on a refused send and by a command; handed off from Quick Reply", async ({ page }) => {
  const { errs, sid, card, stage, open } = await session(page, "monmix2");
  await open();
  const png = await picture(page, "image/png");
  await choose(stage, file("a.png", "image/png", png));
  await write(stage, "Text", "b.txt", "bee");
  await stage.getByTestId("mon-input").fill("draft text");
  // closed and opened again: text and inputs are still there; the card says there is a draft
  await stage.getByTestId("mon-stage-close").click();
  await expect(card.getByTestId("mon-draft")).toBeVisible();
  await open();
  await expectOrder(stage, ["a.png", "b.txt"]);
  await expect(stage.getByTestId("mon-input")).toHaveValue("draft text");
  // a control command does not take the inputs
  await stage.getByTestId("mon-input").fill("/agent plan");
  await stage.getByTestId("mon-input").press("Enter");
  await expect(stage.getByTestId("mon-ctl-agent")).toContainText("plan");
  await expectOrder(stage, ["a.png", "b.txt"]);
  await stage.getByTestId("mon-ctl-reset").click();
  // a refused send keeps text and inputs
  await page.route(`**/monitor/session/opencode/${sid}/send`, (r) => r.fulfill({ status: 400, contentType: "application/json",
    body: JSON.stringify({ error: { code: "invalid_document", message: "refused for the test", details: {} } }) }));
  await stage.getByTestId("mon-input").fill("try");
  await stage.getByTestId("mon-send").click();
  await expect(stage.getByText("refused for the test")).toBeVisible();
  await expectOrder(stage, ["a.png", "b.txt"]);
  await expect(stage.getByTestId("mon-input")).toHaveValue("try");
  await page.unroute(`**/monitor/session/opencode/${sid}/send`);
  // emptied: no draft left
  for (let n = 0; n < 2; n++) await stage.getByTestId("mixed-item-remove").first().click();
  await stage.getByTestId("mon-input").fill("");
  await stage.getByTestId("mon-stage-close").click();
  await expect(card.getByTestId("mon-draft")).toHaveCount(0);

  // Quick Reply: inputs pasted into its box, kept when it is closed, sent alone
  await card.hover();
  await card.getByTestId("mon-reply").click();
  const box = card.getByTestId("mon-reply-box");
  await paste(box.getByTestId("mon-reply-input"), [file("q.png", "image/png", png)]);
  await write(box, "Markdown", "q.md", "*quick*");
  await expectOrder(box, ["q.png", "q.md"]);
  await card.getByTestId("mon-reply").click(); // closed
  await expect(card.getByTestId("mon-draft")).toBeVisible();
  await card.getByTestId("mon-reply").click();
  await expectOrder(box, ["q.png", "q.md"]);
  // a command typed there goes to the conversation with the inputs
  await box.getByTestId("mon-reply-input").fill("/model");
  await box.getByTestId("mon-reply-to-conversation").click();
  await expect(stage).toBeVisible();
  await expect(stage.getByTestId("mon-input")).toHaveValue("/model");
  await expectOrder(stage, ["q.png", "q.md"]);
  await stage.getByTestId("mon-input").fill("");
  await stage.getByTestId("mon-stage-close").click();
  // sent alone from Quick Reply
  await card.hover();
  await card.getByTestId("mon-reply").click();
  await write(box, "Text", "only.txt", "just this");
  const req = page.waitForRequest(isSend(sid));
  await box.getByTestId("mon-reply-send").click();
  const body = (await req).postDataJSON();
  expect(body.text).toBe("");
  expect(body.items.map((i: { name: string }) => i.name)).toEqual(["only.txt"]);
  await expect(box).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Quick Reply hands a command to the conversation only once the input being written is added or cancelled", async ({ page }) => {
  const { errs, card, stage } = await session(page, "monmix3");
  await card.hover();
  await card.getByTestId("mon-reply").click();
  const box = card.getByTestId("mon-reply-box");
  await write(box, "Text", "done.txt", "finished");
  // a document being written (not added yet) and a command
  await box.getByTestId("mixed-write").click();
  const entry = box.getByTestId("mixed-entry");
  await entry.getByTestId("mixed-entry-name").fill("half.txt");
  await entry.getByTestId("mixed-entry-text").fill("still writing");
  await box.getByTestId("mon-reply-input").fill("/model");
  const hand = box.getByTestId("mon-reply-to-conversation");
  await expect(hand).toBeDisabled();
  await expect(box.getByTestId("mon-reply-to-conversation-wait")).toBeVisible();
  await hand.click({ force: true }); // (nothing happens: the conversation does not open, nothing is lost)
  await expect(stage).toHaveCount(0);
  await expect(entry.getByTestId("mixed-entry-text")).toHaveValue("still writing");
  // added: the command goes with both inputs
  await entry.getByTestId("mixed-entry-save").click();
  await expect(hand).toBeEnabled();
  await hand.click();
  await expect(stage).toBeVisible();
  await expect(stage.getByTestId("mon-input")).toHaveValue("/model");
  await expectOrder(stage, ["done.txt", "half.txt"]);
  await expect(stage.locator('[data-testid="mixed-item"][data-name="half.txt"]').getByTestId("mixed-item-text")).toContainText("still writing");
  expect(errs).toEqual([]);
});

test("a picture pasted (Ctrl+V) into the conversation's box goes with the text; one removed before sending stays behind", async ({ page }) => {
  const { errs, stage, open, prompts } = await session(page, "monpic");
  await open();
  const tag = `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;
  const text = `what is in this picture? ${tag}`;
  const png = Buffer.from("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==", "base64");
  const input = stage.getByTestId("mon-input");
  await input.fill(text);
  await paste(input, [file(`one-${tag}.png`, "image/png", png)]);
  await paste(input, [file(`two-${tag}.png`, "image/png", png)]);
  await expect(stage.getByTestId("mixed-item")).toHaveCount(2);
  await expect(input).toHaveValue(text);
  await stage.getByTestId("mixed-item-remove").last().click();
  await expectOrder(stage, [`one-${tag}.png`]);
  const filesLog = path.join(agentState(), "opencode_last_files");
  const logged = () => fs.existsSync(filesLog) ? fs.readFileSync(filesLog, "utf-8").split("\n").filter(Boolean) : [];
  const mark = logged().length; // (the fake's file log is shared with other tests: only read, never reset)
  await stage.getByTestId("mon-send").click();
  await expect(stage.getByTestId("mon-transcript")).toContainText(`echo: ${text}`, { timeout: 20000 });
  await expect(stage.getByTestId("mixed-item")).toHaveCount(0);
  // this session's turn names exactly one picture, the one kept; exactly that file went with the turn
  const turn = prompts().filter((p) => p.startsWith(text));
  expect(turn).toHaveLength(1);
  expect(turn[0]).not.toContain(`two-${tag}`);
  const sentFiles = [...turn[0].matchAll(/as the file (\S+)\./g)].map((m) => m[1]);
  expect(sentFiles).toHaveLength(1);
  expect(path.basename(sentFiles[0])).toBe(`01-one-${tag}.png`);
  const fresh = logged().slice(mark);
  expect(fresh.filter((f) => path.dirname(f) === path.dirname(sentFiles[0]))).toEqual(sentFiles);
  expect(fs.readFileSync(sentFiles[0]).subarray(0, 4).toString("latin1")).toBe("\x89PNG");
  expect(fs.readFileSync(sentFiles[0]).equals(png)).toBe(true);
  expect(errs).toEqual([]);
});
