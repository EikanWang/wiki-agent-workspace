/** Mixed inputs of a workflow run (StudioInteractionPanel.tsx, StudioLaunch.tsx, the shared MixedInputs): a message
 * sent from the Interact composer, or a MixedMessage input of the Launch dialog, carries text files and pictures with
 * its text, or only them; an (older, text-only) UserMessage input is offered no such control. The request keeps its (empty) references and sends each item as {name, mediaType, text} or
 * {name, mediaType, data_url}. Each test makes its own store and project through the API. */
import { expect, test, type Locator, type Page, type Request } from "@playwright/test";
import { type Call, components, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const S = (store: string) => `/studio/stores/${store}`;
let n = 0;
const key = (p: string) => `${p}-${Date.now().toString(36)}-${++n}`;

async function ok(call: Call, method: string, url: string, body?: unknown) {
  const r = await call(method, url, body);
  expect(r.status, `${method} ${url}: ${JSON.stringify(r.body)}`).toBeLessThan(300);
  return r.body;
}
async function component(call: Call, store: string, project: string, kind: string, name: string, body: unknown) {
  const d = await ok(call, "POST", `${S(store)}/drafts`, { project, kind, name, body, layout: {}, requestId: key("d") });
  const v = await ok(call, "POST", `${S(store)}/drafts/${d.draft}/validate`, {});
  expect(v.diagnostics.filter((x: any) => x.severity !== "warning"), `${name}: ${JSON.stringify(v.diagnostics)}`).toEqual([]);
  return ok(call, "POST", `${S(store)}/drafts/${d.draft}/freeze`, { generation: d.generation, requestId: key("f") });
}

const SKILL = `---
name: echo-text
description: Answers with the text it was sent.
parameters: [request]
outputs:
  text: 'concat("Received: ", request.text)'
---
# Echo
`;
const graph = (rev: string, data: Record<string, unknown> = {}, type = "MixedMessage") => ({
  schemaVersion: 4, registry: "studio@1", entry: "Reply", returns: ["completed"],
  data: { request: { type, input: "request" }, said: { type: "Text" }, text: { type: "Text" }, ...data },
  nodes: {
    Reply: { kind: "agent", handler: `agent.${rev}`, in: { request: "request" }, out: { text: "said" }, next: { done: { node: "Out" } } },
    Out: { kind: "end", handler: "core.text-end@1", in: { text: "said" }, out: { text: "text" } },
  },
});

/** A store with one project and its frozen "Echo" workflow (a MixedMessage input), opened in the Designer; `also` adds
    another workflow (of a MixedMessage input, or of the given type). */
async function echoFlow(page: Page, call: Call, prefix: string,
                        opts: { data?: Record<string, unknown>; prepare?: (store: string, project: string, echo: string, also: string | null) => Promise<void>;
                                also?: string | { name: string; type: string } } = {}) {
  const store = key(prefix).replace(/-/g, "");
  await ok(call, "POST", `${S(store)}/init`);
  await ok(call, "POST", `${S(store)}/packs`, { packs: ["intake"] });
  const name = `Mixed ${prefix}`;
  const project = (await ok(call, "POST", `${S(store)}/projects`, { name, requestId: key("p") })).project as string;
  const sk = await component(call, store, project, "skill", "Echo skill", { root: "echo-text", files: { "SKILL.md": { text: SKILL } } });
  const mo = await component(call, store, project, "model", "Echo model", { provider: "provider.expr@1", settings: {} });
  const reply = (name: string, type: string) => component(call, store, project, "agent", name, {
    interface: { inputs: { request: type }, outputs: { text: "Text" }, outcomes: { done: ["text"] } },
    instructions: "You are Reply.", model: mo.revision, skill: sk.revision, tools: [], policy: null,
  });
  const ag = await reply("Reply", "MixedMessage");
  const echo = (await component(call, store, project, "workflow", "Echo", graph(ag.revision, opts.data))).revision as string;
  let also: string | null = null;
  if (typeof opts.also === "string") also = (await component(call, store, project, "workflow", opts.also, graph(ag.revision))).revision;
  else if (opts.also) {
    const other = await reply(`Reply ${opts.also.type}`, opts.also.type);
    also = (await component(call, store, project, "workflow", opts.also.name, graph(other.revision, {}, opts.also.type))).revision;
  }
  await opts.prepare?.(store, project, echo, also);
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel");
  await panel.getByTestId("as-store").selectOption(store);
  await expect(panel.getByTestId("as-picker-project")).toBeEnabled();
  await page.getByTestId("as-picker-project").selectOption({ label: name });
  const wf = await openWorkflow(page, "Echo");
  return { store, project, wf };
}
/** A new frozen revision of a workflow, from one of its revisions. */
async function revise(call: Call, store: string, project: string, rev: string, change: (g: any) => void) {
  const d = await ok(call, "POST", `${S(store)}/drafts`, { project, fromRevision: rev, requestId: key("d") });
  change(d.body);
  const u = await ok(call, "PUT", `${S(store)}/drafts/${d.draft}`, { generation: d.generation, body: d.body, layout: d.layout });
  return (await ok(call, "POST", `${S(store)}/drafts/${d.draft}/freeze`, { generation: u.generation, requestId: key("f") })).revision as string;
}
/** Open a workflow of the project in the Designer (another workflow's Designer is unmounted). */
async function openWorkflow(page: Page, name: string) {
  const view = page.getByTestId("as-view");
  await components(view);
  await view.locator(`[data-testid="as-item"][data-name="${name}"]`).click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf.getByTestId("as-title")).toHaveText(name);
  return wf;
}
/** File reads (FileReader) wait until released, so a read is certainly under way when the test acts. */
async function holdReads(page: Page) {
  await page.addInitScript(() => {
    const w = window as unknown as { __held: (() => void)[]; __hold: boolean; __release: () => void };
    w.__held = []; w.__hold = true;
    w.__release = () => { w.__hold = false; for (const f of w.__held.splice(0)) f(); };
    for (const m of ["readAsDataURL", "readAsArrayBuffer", "readAsText"] as const) {
      const real = FileReader.prototype[m] as (this: FileReader, b: Blob) => void;
      (FileReader.prototype as any)[m] = function (this: FileReader, b: Blob) {
        if (w.__hold) w.__held.push(() => real.call(this, b)); else real.call(this, b);
      };
    }
  });
  return {
    waiting: () => page.evaluate(() => (window as unknown as { __held: unknown[] }).__held.length),
    hold: () => page.evaluate(() => { (window as unknown as { __hold: boolean }).__hold = true; }),
    release: () => page.evaluate(() => (window as unknown as { __release: () => void }).__release()),
  };
}

/** A real 2×2 PNG drawn by the browser: its file and its data URL. */
async function png(page: Page) {
  const url = await page.evaluate(() => {
    const c = document.createElement("canvas");
    c.width = 2; c.height = 2;
    const g = c.getContext("2d")!;
    g.fillStyle = "#36c"; g.fillRect(0, 0, 2, 2);
    return c.toDataURL("image/png");
  });
  return { url, file: { name: "dot.png", mimeType: "image/png", buffer: Buffer.from(url.split(",")[1], "base64") } };
}
const NOTES = "# Notes\nRegion: EMEA — “quoted” 🙂\n";
const notes = { name: "notes.md", mimeType: "text/markdown", buffer: Buffer.from(NOTES, "utf-8") };
const addFiles = (box: Locator, ...files: { name: string; mimeType: string; buffer: Buffer }[]) => box.getByTestId("mixed-choose-input").setInputFiles(files);
const isPost = (path: RegExp) => (r: Request) => r.method() === "POST" && path.test(new URL(r.url()).pathname);

test("Interact: a run starts from text files and pictures alone or with text, the references are kept and the composer's inputs stay with it", async ({ page }) => {
  const { call, errs } = await login(page);
  const { store, wf } = await echoFlow(page, call, "mixip");
  await wf.getByRole("tab", { name: "Interact" }).click();
  const ip = wf.getByTestId("as-interaction");
  const mixed = ip.getByTestId("as-ip-mixed"), sendBtn = ip.getByTestId("as-ip-send");
  await expect(sendBtn).toBeDisabled();
  const pic = await png(page);

  // inputs only: no text, a document and a picture, in their order
  await addFiles(mixed, notes, pic.file);
  await expect(mixed.getByTestId("mixed-item")).toHaveCount(2);
  await expect(mixed).toHaveAttribute("data-count", "2");
  await expect(sendBtn).toBeEnabled();
  // they stay with this composer when another dock tab is shown and back
  await wf.getByTestId("as-tab-runs").click();
  await expect(ip).toBeHidden();
  await wf.getByRole("tab", { name: "Interact" }).click();
  await expect(mixed.getByTestId("mixed-item")).toHaveCount(2);

  const first = page.waitForRequest(isPost(new RegExp(`${S(store)}/messages$`)));
  await sendBtn.click();
  const body = (await first).postDataJSON();
  expect(body.target).toBe("runtime");
  expect(body.message).toEqual({ text: "", attachmentRefs: [], contextRefs: [], items: [
    { name: "notes.md", mediaType: "text/markdown", text: NOTES },
    { name: "dot.png", mediaType: "image/png", data_url: pic.url },
  ] });
  await expect(mixed.getByTestId("mixed-item")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-t-message")).toHaveCount(1);
  await expect(ip.getByTestId("as-ip-t-item")).toHaveText(["notes.md", "dot.png"]);
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  await expect(ip.getByTestId("as-ip-error")).toHaveCount(0);

  // text with an input, sent with Ctrl+Enter: the text is exact, the picture follows it
  await addFiles(mixed, pic.file);
  await ip.getByTestId("as-ip-text").fill("Summarize the picture.");
  const second = page.waitForRequest(isPost(new RegExp(`${S(store)}/messages$`)));
  await ip.getByTestId("as-ip-text").press("Control+Enter");
  expect((await second).postDataJSON().message).toEqual({ text: "Summarize the picture.", attachmentRefs: [], contextRefs: [],
    items: [{ name: "dot.png", mediaType: "image/png", data_url: pic.url }] });
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("");
  await expect(mixed.getByTestId("mixed-item")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  expect(JSON.parse((await ip.getByTestId("as-ip-result").locator("pre").textContent())!)).toEqual({ text: "Received: Summarize the picture." });

  // text alone still sends no items
  const third = page.waitForRequest(isPost(new RegExp(`${S(store)}/messages$`)));
  await ip.getByTestId("as-ip-text").fill("Just text.");
  await sendBtn.click();
  expect((await third).postDataJSON().message).toEqual({ text: "Just text.", attachmentRefs: [], contextRefs: [] });
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  await expect(ip.getByTestId("as-ip-t-items")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Launch: a MixedMessage input is written as a message with text files and pictures and launches with them", async ({ page }) => {
  const { call, errs } = await login(page);
  const { store, wf } = await echoFlow(page, call, "mixlaunch");
  await wf.getByTestId("as-d-run").click();
  const dlg = page.getByTestId("as-launch-dialog");
  await expect(dlg).toHaveAttribute("data-ready", "true");
  const field = dlg.locator('[data-testid="as-launch-field"][data-field="request"]');
  await expect(field).toHaveAttribute("data-kind", "message");
  const msg = field.getByTestId("as-run-message");

  // nothing given: refused inline
  await dlg.getByTestId("as-launch-go").click();
  await expect(field.getByTestId("as-launch-error")).toHaveText("Write a message, or add a text file or a picture.");

  const pic = await png(page);
  await field.getByTestId("as-run-input").fill("Read these.");
  await addFiles(msg, pic.file, notes);
  await expect(msg.getByTestId("mixed-item")).toHaveCount(2);
  await expect(field).toHaveAttribute("data-invalid", "false");
  const input = page.waitForRequest(isPost(new RegExp(`${S(store)}/inputs$`)));
  const run = page.waitForRequest(isPost(new RegExp(`${S(store)}/runs$`)));
  await dlg.getByTestId("as-launch-go").click();
  const sent = (await input).postDataJSON();
  expect([sent.port, sent.type]).toEqual(["request", "MixedMessage"]);
  expect(sent.value).toEqual({ text: "Read these.", attachmentRefs: [], contextRefs: [], items: [
    { name: "dot.png", mediaType: "image/png", data_url: pic.url },
    { name: "notes.md", mediaType: "text/markdown", text: NOTES },
  ] });
  expect(Object.keys((await run).postDataJSON().inputs)).toEqual(["request"]);
  await expect(dlg).toHaveCount(0);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});

const field = (dlg: Locator, port: string) => dlg.locator(`[data-testid="as-launch-field"][data-field="${port}"]`);

test("Launch: a new value from a frozen message keeps its text, documents and other parts, and names its pictures to add again", async ({ page }) => {
  const { call, errs } = await login(page);
  const pic = await png(page);
  let version = "";
  const { store, wf } = await echoFlow(page, call, "mixcopy", {
    // a message of another record type keeps its typed editor
    data: { answer: { type: "Answer", input: "answer", required: false } },
    prepare: async (store, project) => {
      version = (await ok(call, "POST", `${S(store)}/inputs`, { project, port: "request", type: "MixedMessage", requestId: key("iv"), value: {
        text: "Hallo", attachmentRefs: [], contextRefs: [], locale: "de-CH",
        items: [{ name: "dot.png", mediaType: "image/png", data_url: pic.url }, { name: "notes.md", mediaType: "text/markdown", text: NOTES }] } })).inputVersion;
    },
  });
  await wf.getByTestId("as-d-run").click();
  const dlg = page.getByTestId("as-launch-dialog");
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await expect(field(dlg, "answer")).toHaveAttribute("data-kind", "structured");
  const req = field(dlg, "request"), msg = req.getByTestId("as-run-message");
  await expect(req).toHaveAttribute("data-kind", "message");
  const pick = req.getByTestId("as-run-version");

  // the frozen version (its picture kept by the server by its digest), then a new value from it
  await pick.selectOption(version);
  await expect(req.getByTestId("as-launch-frozen")).toContainText("sha256");
  await pick.selectOption("");
  await expect(req.getByTestId("as-run-input")).toHaveValue("Hallo");
  await expect(msg.getByTestId("mixed-item")).toHaveCount(1);
  await expect(msg.getByTestId("mixed-item")).toHaveAttribute("data-name", "notes.md");
  await expect(msg.getByTestId("as-run-message-dropped-name")).toHaveText(["dot.png"]);

  // adding it again sends it; the locale and references are kept
  await addFiles(msg, pic.file);
  await expect(msg.getByTestId("mixed-item")).toHaveCount(2);
  const input = page.waitForRequest(isPost(new RegExp(`${S(store)}/inputs$`)));
  await dlg.getByTestId("as-launch-go").click();
  expect((await input).postDataJSON().value).toEqual({ text: "Hallo", attachmentRefs: [], contextRefs: [], locale: "de-CH", items: [
    { name: "notes.md", mediaType: "text/markdown", text: NOTES },
    { name: "dot.png", mediaType: "image/png", data_url: pic.url },
  ] });
  await expect(dlg).toHaveCount(0);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});

test("Launch: a file still being read when the form starts over or a version is chosen is not added to the new value, and is named", async ({ page }) => {
  const reads = await holdReads(page);
  const { call, errs } = await login(page);
  const pic = await png(page);
  let version = "";
  const { wf } = await echoFlow(page, call, "mixstale", {
    prepare: async (store, project) => {
      version = (await ok(call, "POST", `${S(store)}/inputs`, { project, port: "request", type: "MixedMessage", requestId: key("iv"),
        value: { text: "Frozen", attachmentRefs: [], contextRefs: [], items: [] } })).inputVersion;
    },
  });
  await wf.getByTestId("as-d-run").click();
  const dlg = page.getByTestId("as-launch-dialog");
  await expect(dlg).toHaveAttribute("data-ready", "true");
  const req = field(dlg, "request"), msg = () => req.getByTestId("as-run-message"), go = dlg.getByTestId("as-launch-go");
  const cancelled = req.getByTestId("as-run-message-cancelled");

  // a new start (Empty form) while a picture is being read: the launch waits for it, then the new form has none of it
  await req.getByTestId("as-run-input").fill("Typed");
  await addFiles(msg(), pic.file);
  await expect.poll(reads.waiting).toBe(1);
  await expect(go).toBeDisabled();
  await dlg.getByTestId("as-launch-from").selectOption("blank");
  await expect(req.getByTestId("as-run-input")).toHaveValue("");
  await expect(cancelled).toContainText("dot.png");
  await reads.release();
  await expect.poll(reads.waiting).toBe(0);
  await addFiles(msg(), notes);
  await expect(msg().getByTestId("mixed-item")).toHaveCount(1);
  await expect(msg().getByTestId("mixed-item")).toHaveAttribute("data-name", "notes.md");
  await expect(go).toBeEnabled();
  await cancelled.getByTestId("as-run-message-cancelled-dismiss").click();
  await expect(cancelled).toHaveCount(0);

  // a version chosen while a picture is being read, then a new value from it: only the version's content
  await reads.hold();
  await addFiles(msg(), pic.file);
  await expect.poll(reads.waiting).toBe(1);
  await req.getByTestId("as-run-version").selectOption(version);
  await expect(cancelled).toContainText("dot.png");
  await reads.release();
  await req.getByTestId("as-run-version").selectOption("");
  await expect(req.getByTestId("as-run-input")).toHaveValue("Frozen");
  await expect(msg().getByTestId("mixed-item")).toHaveCount(0);
  await addFiles(msg(), notes);
  await expect(msg().getByTestId("mixed-item")).toHaveCount(1);
  await expect(msg().getByTestId("mixed-item")).toHaveAttribute("data-name", "notes.md");
  await expect(go).toBeEnabled();
  expect(errs).toEqual([]);
});

test("Interact: a composer closed and opened again while its message is sent shows it as sending, sends it once, and its answer clears only that draft", async ({ page }) => {
  const reads = await holdReads(page);
  const { call, errs } = await login(page);
  const pic = await png(page);
  const { store, wf } = await echoFlow(page, call, "mixreopen", { also: "Other" });
  let posts = 0, release!: () => void;
  const gate = new Promise<void>((r) => { release = r; });
  await page.route(`**/studio/stores/${store}/messages`, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    posts++;
    await gate;
    return route.continue();
  });
  await wf.getByRole("tab", { name: "Interact" }).click();
  let ip = wf.getByTestId("as-interaction");
  await ip.getByTestId("as-ip-text").fill("First");
  await ip.getByTestId("as-ip-send").click();
  await expect(ip.getByTestId("as-ip-pending")).toContainText("First");
  await expect.poll(() => posts).toBe(1);
  const handle = await ip.elementHandle();

  // closed for real: another workflow's Designer replaces it; its own composer gets a draft of its own, and a picture
  // still being read there when it closes is not added (it is named when that composer opens again)
  let other = await openWorkflow(page, "Other");
  expect(await handle!.evaluate((e) => e.isConnected)).toBe(false);
  await other.getByRole("tab", { name: "Interact" }).click();
  const oip = other.getByTestId("as-interaction");
  await expect(oip.getByTestId("as-ip-pending")).toHaveCount(0);
  await oip.getByTestId("as-ip-text").fill("Other draft");
  await addFiles(oip.getByTestId("as-ip-mixed"), pic.file);
  await expect.poll(reads.waiting).toBe(1);

  // opened again: still sending, nothing can be sent twice
  let echo = await openWorkflow(page, "Echo");
  await echo.getByRole("tab", { name: "Interact" }).click();
  ip = echo.getByTestId("as-interaction");
  await expect(ip.getByTestId("as-ip-pending")).toContainText("First");
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("First");
  await expect(ip.getByTestId("as-ip-text")).toBeDisabled();
  await expect(ip.getByTestId("as-ip-send")).toBeDisabled();
  expect(posts).toBe(1);

  // its answer arrives while the other workflow is shown: that draft stays, the stopped picture is named
  other = await openWorkflow(page, "Other");
  await other.getByRole("tab", { name: "Interact" }).click();
  const oip2 = other.getByTestId("as-interaction");
  await expect(oip2.getByTestId("as-ip-text")).toHaveValue("Other draft");
  await expect(oip2.getByTestId("as-ip-cancelled")).toContainText("dot.png");
  await expect(oip2.getByTestId("as-ip-mixed").getByTestId("mixed-item")).toHaveCount(0);
  await reads.release();
  const answered = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith(`/studio/stores/${store}/messages`));
  release();
  expect((await answered).status()).toBeLessThan(300);
  // opened again only after the answer came while it was closed
  echo = await openWorkflow(page, "Echo");
  await echo.getByRole("tab", { name: "Interact" }).click();
  ip = echo.getByTestId("as-interaction");
  await expect(ip.getByTestId("as-ip-pending")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("");
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  expect(JSON.parse((await ip.getByTestId("as-ip-result").locator("pre").textContent())!)).toEqual({ text: "Received: First" });
  expect(posts).toBe(1);
  other = await openWorkflow(page, "Other");
  await other.getByRole("tab", { name: "Interact" }).click();
  await expect(other.getByTestId("as-interaction").getByTestId("as-ip-text")).toHaveValue("Other draft");
  expect(errs).toEqual([]);
});

test("Interact: a message whose answer was lost while the composer was closed is retried to the revision it was sent to", async ({ page }) => {
  const { call, errs } = await login(page);
  let older = "", newer = "";
  const { store } = await echoFlow(page, call, "mixretry", {
    also: "Other",
    prepare: async (store, project, echo) => {
      older = echo;
      newer = await revise(call, store, project, echo, (g) => { g.data.note = { type: "Text", literal: "v2" }; });
    },
  });
  const bodies: any[] = [];
  let lost: any = null, release!: () => void;
  const gate = new Promise<void>((r) => { release = r; });
  await page.route(`**/studio/stores/${store}/messages`, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    bodies.push(route.request().postDataJSON());
    if (bodies.length > 1) return route.continue();
    // the first reaches the server; its answer is lost
    const res = await route.fetch();
    lost = await res.json();
    await gate;
    return route.abort("connectionreset");
  });
  let echo = await openWorkflow(page, "Echo");
  await echo.getByRole("tab", { name: "Interact" }).click();
  let ip = echo.getByTestId("as-interaction");
  await expect(ip.getByTestId("as-ip-revision")).toHaveValue(newer);
  await ip.getByTestId("as-ip-revision").selectOption(older);
  await ip.getByTestId("as-ip-text").fill("Older please");
  await ip.getByTestId("as-ip-send").click();
  await expect.poll(() => lost).not.toBeNull();

  // closed while it is sent; the failure comes while it is closed
  await openWorkflow(page, "Other");
  const failed = page.waitForEvent("requestfailed", (r) => r.method() === "POST" && r.url().endsWith(`/studio/stores/${store}/messages`));
  release();
  await failed;

  // opened again: the revision it was sent to, not the newest; the retry is the same request to it, the same run
  echo = await openWorkflow(page, "Echo");
  await echo.getByRole("tab", { name: "Interact" }).click();
  ip = echo.getByTestId("as-interaction");
  await expect(ip.getByTestId("as-ip-revision")).toHaveValue(older);
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("Older please");
  await expect(ip.getByTestId("as-ip-error")).toHaveCount(1);
  const retried = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith(`/studio/stores/${store}/messages`));
  await ip.getByTestId("as-ip-send").click();
  const res = await retried;
  expect(res.status()).toBeLessThan(300);
  expect(bodies).toHaveLength(2);
  expect(bodies[1].requestId).toBe(bodies[0].requestId);
  expect([bodies[0].revision, bodies[1].revision]).toEqual([older, older]);
  expect((await res.json()).run).toBe(lost.run);
  await expect(ip.getByTestId("as-ip-text")).toHaveValue("");
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  await expect(ip.getByTestId("as-ip-error")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("A text-only UserMessage input is offered no text files or pictures in Interact or Launch, and its text runs as before", async ({ page }) => {
  const { call, errs } = await login(page);
  const { store } = await echoFlow(page, call, "mixplain", { also: { name: "Plain", type: "UserMessage" } });
  const wf = await openWorkflow(page, "Plain");
  await wf.getByRole("tab", { name: "Interact" }).click();
  const ip = wf.getByTestId("as-interaction");
  const only = ip.getByTestId("as-ip-text-only");
  await expect(only).toHaveAttribute("data-type", "UserMessage");
  await expect(ip.getByTestId("as-ip-mixed")).toHaveCount(0);
  await expect(ip.getByTestId("mixed-inputs")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-send")).toBeDisabled();
  await ip.getByTestId("as-ip-text").fill("Plain text.");
  const post = page.waitForRequest(isPost(new RegExp(`${S(store)}/messages$`)));
  await ip.getByTestId("as-ip-send").click();
  expect((await post).postDataJSON().message).toEqual({ text: "Plain text.", attachmentRefs: [], contextRefs: [] });
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  expect(JSON.parse((await ip.getByTestId("as-ip-result").locator("pre").textContent())!)).toEqual({ text: "Received: Plain text." });
  await expect(ip.getByTestId("as-ip-error")).toHaveCount(0);

  // the Launch dialog keeps its typed editor for it, without the message control
  await wf.getByTestId("as-d-run").click();
  const dlg = page.getByTestId("as-launch-dialog");
  await expect(dlg).toHaveAttribute("data-ready", "true");
  const req = field(dlg, "request");
  await expect(req).not.toHaveAttribute("data-kind", "message");
  await expect(req.getByTestId("as-run-message")).toHaveCount(0);
  await expect(req.getByTestId("mixed-inputs")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Interact offers text files and pictures only once the revision's input is read as a MixedMessage; text is sent meanwhile, a failed read is retried", async ({ page }) => {
  const { call, errs } = await login(page);
  // the panel's reads of these workflow revisions wait until the test answers each (ok, or a server error)
  const held: Record<string, ((fail: boolean) => void)[]> = {};
  const answer = async (rev: string, fail = false) => {
    await expect.poll(() => held[rev]?.length ?? 0).toBeGreaterThan(0);
    held[rev].shift()!(fail);
  };
  let mixedRev = "", plainRev = "";
  const { store, wf } = await echoFlow(page, call, "mixlookup", {
    also: { name: "Plain", type: "UserMessage" },
    prepare: async (store, _project, echo, also) => {
      mixedRev = echo; plainRev = also!;
      for (const rev of [mixedRev, plainRev]) {
        held[rev] = [];
        await page.route((u) => u.pathname.endsWith(`${S(store)}/revisions/${rev}`), async (route) => {
          if (route.request().method() !== "GET") return route.continue();
          const fail = await new Promise<boolean>((r) => held[rev].push(r));
          if (fail) return route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "INTERNAL_ERROR", message: "Unexpected server error", details: {} } }) });
          return route.continue();
        });
      }
    },
  });
  const placeholder = { text: "Write a request for the selected workflow", mixed: "Write a request for the selected workflow, or add text files and pictures" };

  // a MixedMessage input: nothing to add until its type is read, then the inputs are offered
  await wf.getByRole("tab", { name: "Interact" }).click();
  let ip = wf.getByTestId("as-interaction");
  await expect(ip.getByTestId("as-ip-text-only")).toHaveAttribute("data-state", "loading");
  await expect(ip.getByTestId("as-ip-type-loading")).toBeVisible();
  await expect(ip.getByTestId("as-ip-mixed")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-text")).toHaveAttribute("placeholder", placeholder.text);
  await answer(mixedRev);
  await expect(ip.getByTestId("as-ip-mixed")).toBeVisible();
  await expect(ip.getByTestId("as-ip-text-only")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-text")).toHaveAttribute("placeholder", placeholder.mixed);

  // a legacy UserMessage input whose type is still being read: text only, and it can be sent
  const plain = await openWorkflow(page, "Plain");
  await plain.getByRole("tab", { name: "Interact" }).click();
  ip = plain.getByTestId("as-interaction");
  await expect(ip.getByTestId("as-ip-text-only")).toHaveAttribute("data-state", "loading");
  await expect(ip.getByTestId("as-ip-mixed")).toHaveCount(0);
  await expect(ip.getByTestId("mixed-inputs")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-text")).toHaveAttribute("placeholder", placeholder.text);
  await ip.getByTestId("as-ip-text").fill("While it is read.");
  const post = page.waitForRequest(isPost(new RegExp(`${S(store)}/messages$`)));
  await ip.getByTestId("as-ip-send").click();
  expect((await post).postDataJSON().message).toEqual({ text: "While it is read.", attachmentRefs: [], contextRefs: [] });
  await expect(ip.getByTestId("as-ip-result")).toContainText("completed", { timeout: 20000 });
  expect(JSON.parse((await ip.getByTestId("as-ip-result").locator("pre").textContent())!)).toEqual({ text: "Received: While it is read." });

  // the read fails: still text only, with a retry; the retry reads it as text only for good
  await answer(plainRev, true);
  await expect(ip.getByTestId("as-ip-text-only")).toHaveAttribute("data-state", "failed");
  await expect(ip.getByTestId("as-ip-type-error")).toContainText("INTERNAL_ERROR");
  await expect(ip.getByTestId("as-ip-mixed")).toHaveCount(0);
  await ip.getByTestId("as-ip-type-retry").click();
  await expect(ip.getByTestId("as-ip-text-only")).toHaveAttribute("data-state", "loading");
  await answer(plainRev);
  await expect(ip.getByTestId("as-ip-text-only")).toHaveAttribute("data-state", "known");
  await expect(ip.getByTestId("as-ip-text-only")).toHaveAttribute("data-type", "UserMessage");
  await expect(ip.getByTestId("as-ip-type-error")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-mixed")).toHaveCount(0);
  await expect(ip.getByTestId("as-ip-text")).toHaveAttribute("placeholder", placeholder.text);
  await expect(ip.getByTestId("as-ip-error")).toHaveCount(0);
  expect(errs).toEqual([]);
});
