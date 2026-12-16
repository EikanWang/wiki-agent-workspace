/** Acceptance evidence for the requirements review (cases E02, ENG-02 and VIS-01), driven through the editors against
 * the real backend:
 *  - E02: the Skill package editor saves a broken YAML frontmatter and a broken local link, shows each again after a
 *    reopen with a diagnostic that navigates to its file and line, and repairs them; every byte the author did not
 *    touch stays as imported.
 *  - ENG-02: the schema-2 workflow editor refuses four invalid edits (a renamed outcome, a removed loop exit, an
 *    unknown node, a forward-edge cycle) before any run, naming the offending field or edge.
 *  - VIS-01: a native graph whose multi-output node has one output read twice runs with one shared value version, and
 *    switching the three canvas views changes neither the definition nor the execution.
 *
 * The API is used to clean up before a test (the database outlives a test) and to confirm what the editors stored. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import crypto from "crypto";
import fs from "fs";
import os from "os";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";

test.use({ viewport: { width: 1680, height: 1000 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

type Call = <T = any>(method: string, url: string, body?: unknown) => Promise<{ status: number; body: T }>;

/** Log in; `errs` collects page errors and browser dialogs (each test asserts it empty). */
async function login(page: Page): Promise<{ call: Call; errs: string[] }> {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => { errs.push(`a browser dialog opened: ${d.message()}`); void d.dismiss(); });
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const call: Call = (method, url, body) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method: method as string, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const) as never;
  return { call, errs };
}

// =========================================================================== E02
const SKP = "/skill-packages";
const SKILL_LINES = ["---", "name: e02-skill", "description: Repair sequence package – démo", "---", "", "# E02 skill", "",
  "First line.", "See [the guide](references/guide.md).", "Last line.", ""];
const SKILL_MD = SKILL_LINES.join("\r\n");
const E02_FILES: Record<string, Buffer> = {
  "SKILL.md": Buffer.from(SKILL_MD, "utf8"),
  "references/guide.md": Buffer.from("# Guide\n\nPlain LF text.\n", "utf8"),
  "notes.txt": Buffer.from("one\r\ntwo\nthree\r\nlast without newline", "utf8"),
  "assets/logo.bin": Buffer.from(Array.from({ length: 200 }, (_, i) => (i * 7) % 256)), // NUL bytes, invalid UTF-8
};
const sha = (b: Buffer) => crypto.createHash("sha256").update(b).digest("hex");
const LF = (s: string) => s.replace(/\r\n/g, "\n");

test("E02: broken YAML and a broken local reference are saved, reopened with navigable diagnostics and repaired in sequence; unrelated bytes are preserved", async ({ page }) => {
  const base = fs.mkdtempSync(path.join(os.tmpdir(), "skp-e02-"));
  const dir = path.join(base, "e02-skill");
  for (const [rel, data] of Object.entries(E02_FILES)) {
    fs.mkdirSync(path.dirname(path.join(dir, rel)), { recursive: true });
    fs.writeFileSync(path.join(dir, rel), data);
  }
  try {
    const { call, errs } = await login(page);
    for (const d of (await call("GET", `${SKP}/drafts`)).body.drafts) await call("DELETE", `${SKP}/drafts/${d.id}`);
    await openStudio(page, "packages");
    await expect(page.getByTestId("skp-list")).toBeVisible();
    await page.getByTestId("skp-import").click();
    await page.getByTestId("skp-import-path").fill(dir);
    await page.getByTestId("skp-import-go").click();
    let view = page.getByTestId("skp-view");
    await expect(view.getByTestId("skp-title")).toHaveText("e02-skill");
    await expect(view.getByTestId("skp-file")).toHaveCount(4);
    const id = (await view.getAttribute("data-id"))!;
    const fileItem = (p: string) => page.locator(`[data-testid="skp-file"][data-path="${p}"]`);
    const src = () => page.getByTestId("skp-source");
    const dirty = (n: number) => expect(page.getByTestId("skp-dirty")).toHaveAttribute("data-count", String(n));
    const draft = async () => (await call("GET", `${SKP}/drafts/${id}`)).body;
    const errorsOf = (d: any) => d.diagnostics.filter((x: any) => x.severity === "error").map((x: any) => [x.code, x.file, x.line]);
    await page.getByTestId("skp-tab-diagnostics").click();
    await expect(view.getByTestId("skp-diagnostics-empty")).toBeVisible();

    /** Save through the editor: only SKILL.md is ever edited, and only by byte ranges. */
    const save = async () => {
      const req = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith(`/drafts/${id}/save`));
      await page.getByTestId("skp-save").click();
      const ops = (await req).postDataJSON().ops as { op: string; path: string }[];
      expect(ops.map((o) => [o.op, o.path])).toEqual([["edit", "SKILL.md"]]);
      await dirty(0);
      await expect(page.getByTestId("skp-msg")).toContainText("Saved as snapshot");
    };
    /** Close the draft and open it again from the list: what is shown comes from the server. */
    const reopen = async () => {
      await page.getByTestId("skp-close").click();
      await expect(page.getByTestId("skp-view")).toHaveCount(0);
      await page.locator(`[data-testid="skp-item"][data-id="${id}"]`).click();
      view = page.getByTestId("skp-view");
      await expect(view).toHaveAttribute("data-id", id);
      await expect(src()).toHaveAttribute("data-path", "SKILL.md");
    };
    /** From another file, the diagnostic's link opens SKILL.md with the cursor on (the whole of) its line. */
    const navigate = async (code: string, line: number, lineText: string) => {
      await fileItem("notes.txt").click();
      await expect(src()).toHaveAttribute("data-path", "notes.txt");
      await page.getByTestId("skp-tab-diagnostics").click();
      const diag = view.locator(`[data-testid="skp-diagnostic"][data-code="${code}"]`);
      await expect(diag).toHaveCount(1);
      await expect(diag).toHaveAttribute("data-severity", "error");
      const open = diag.getByTestId("skp-diagnostic-open");
      await expect(open).toHaveText(new RegExp(`^SKILL\\.md:${line}(:\\d+)?$`));
      await open.click();
      await expect(src()).toHaveAttribute("data-path", "SKILL.md");
      await expect(view.getByTestId("skp-file-path")).toHaveText("SKILL.md");
      await expect(fileItem("SKILL.md")).toHaveAttribute("aria-current", "true");
      await expect(fileItem("notes.txt")).toHaveAttribute("aria-current", "false");
      await expect(src()).toBeFocused();
      await expect.poll(() => src().evaluate((el: HTMLTextAreaElement) => {
        const before = el.value.slice(0, el.selectionStart);
        return [before.split("\n").length, el.value.slice(el.selectionStart, el.selectionEnd)];
      })).toEqual([line, lineText]);
    };

    // ---- 1. break the YAML (a second `: ` in a plain value) and save
    const brokenYaml = "description: Repair: sequence package – démo";
    await src().fill(LF(SKILL_MD).replace(SKILL_LINES[2], brokenYaml));
    await dirty(1);
    await save();
    let d = await draft();
    expect(errorsOf(d)).toEqual([["yaml_invalid", "SKILL.md", 3]]);

    // ---- 2. reopen: the diagnostic is listed and leads to SKILL.md line 3
    await reopen();
    await navigate("yaml_invalid", 3, brokenYaml);
    await expect(view.locator('[data-testid="skp-diagnostic"][data-code="yaml_invalid"]')).toContainText("not valid YAML");

    // ---- 3. repair the YAML and save: no diagnostic left
    await src().fill(LF(SKILL_MD));
    await dirty(1);
    await save();
    await expect(view.getByTestId("skp-diagnostics-empty")).toBeVisible();
    d = await draft();
    expect(errorsOf(d)).toEqual([]);
    expect((await call("GET", `${SKP}/drafts/${id}/file?path=SKILL.md`)).body.text).toBe(SKILL_MD);

    // ---- 4. break a local reference (a new line linking a file the package does not have) and save
    const brokenLink = "Also see [the details](references/details.md).";
    const withLink = (line: string) => [...SKILL_LINES.slice(0, 9), line, ...SKILL_LINES.slice(9)];
    await src().fill(withLink(brokenLink).join("\n"));
    await dirty(1);
    await save();
    d = await draft();
    expect(errorsOf(d)).toEqual([["broken_link", "SKILL.md", 10]]);

    // ---- 5. reopen: the diagnostic is listed and leads to SKILL.md line 10
    await reopen();
    await navigate("broken_link", 10, brokenLink);
    await expect(view.locator('[data-testid="skp-diagnostic"][data-code="broken_link"]')).toContainText("references/details.md");

    // ---- 6. repair the link (to the file the package has) and save: no diagnostic, the check passes
    const fixedLink = "Also see [the details](references/guide.md).";
    await src().fill(withLink(fixedLink).join("\n"));
    await dirty(1);
    await save();
    await expect(view.getByTestId("skp-diagnostics-empty")).toBeVisible();
    d = await draft();
    expect(errorsOf(d)).toEqual([]);
    await page.getByTestId("skp-check").click();
    await expect(page.getByTestId("skp-check-state")).toHaveAttribute("data-state", "passed");

    // ---- the bytes: SKILL.md is the original with one added CRLF line; every other file is as imported
    const final = (await call("GET", `${SKP}/drafts/${id}/file?path=SKILL.md`)).body;
    const expected = withLink(fixedLink).join("\r\n");
    expect(final.text).toBe(expected);
    expect(final.sha256).toBe(sha(Buffer.from(expected, "utf8")));
    const finalLines = (final.text as string).split("\r\n");
    expect([...finalLines.slice(0, 9), ...finalLines.slice(10)]).toEqual(SKILL_LINES); // the unrelated lines, CRLF kept
    expect(final.text.replace(/\r\n/g, "")).not.toContain("\n"); // no bare LF came in
    d = await draft();
    const entries = Object.fromEntries(d.tree.entries.map((e: any) => [e.path, e]));
    expect(Object.keys(entries).sort()).toEqual(Object.keys(E02_FILES).sort());
    for (const rel of ["references/guide.md", "notes.txt", "assets/logo.bin"]) {
      const f = (await call("GET", `${SKP}/drafts/${id}/file?path=${encodeURIComponent(rel)}`)).body;
      expect([f.sha256, f.bytes], `${rel} is byte-identical`).toEqual([sha(E02_FILES[rel]), E02_FILES[rel].length]);
      if (f.binary) expect(Buffer.from(f.hex, "hex").equals(E02_FILES[rel]), `${rel}: every byte`).toBe(true);
      else expect(Buffer.from(f.text, "utf8").equals(E02_FILES[rel]), `${rel}: every byte`).toBe(true);
      expect(entries[rel].sha256).toBe(d.originTree.entries.find((e: any) => e.path === rel).sha256);
    }
    expect(d.diff.files.map((f: any) => [f.path, f.status])).toEqual([["SKILL.md", "modified"]]);
    // the imported folder was never written
    for (const [rel, data] of Object.entries(E02_FILES)) expect(fs.readFileSync(path.join(dir, rel)).equals(data)).toBe(true);
    expect(errs).toEqual([]);
  } finally {
    fs.rmSync(base, { recursive: true, force: true });
  }
});

// =========================================================================== ENG-02
const WER = "wiki-evidence-review";
const box = (view: Locator, key: string) => view.locator(`[data-testid="wf-canvas"] [data-testid="wf-node"][data-node="${key}"]`);
/** Select a node on the design canvas (a loop by its header: its body is covered by its nodes). */
const pick = (view: Locator, key: string) => box(view, key).locator("> rect").click({ position: { x: 60, y: 8 }, force: true });

test("ENG-02: a renamed outcome, a removed exit, an unknown node and a forward-edge cycle are refused before a run, naming the field or edge", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  await call("DELETE", `/workflows/${WER}`);
  await call("DELETE", `/workflows/${WER}/draft`);
  await openStudio(page, "workflows");
  await page.getByTestId("wf-template").selectOption(WER);
  await page.getByTestId("wf-install").click();
  const view = page.getByTestId("wf-view");
  await expect(view.getByTestId("wf-revision")).toHaveValue("4");
  await expect(view.getByTestId("wf-problems")).toHaveCount(0);
  const shipped = (await call("GET", `/workflows/${WER}`)).body.definition;
  const runsOf = async () => ((await call("GET", `/workflows/runs/list?workflow=${WER}`)).body.runs as { id: string }[]).map((r) => r.id);
  const runsBefore = await runsOf();

  // the saved revision can be run: the fixture buttons are offered (and nothing is started here)
  await view.getByTestId("wf-tab-runs").click();
  await expect(view.getByTestId("wf-start-fixture").first()).toBeEnabled();
  await expect(view.getByTestId("wf-run-blocked")).toHaveCount(0);
  await view.getByTestId("wf-tab-design").click();

  const problem = (p: string) => view.getByTestId("wf-problem").filter({ has: page.getByText(p, { exact: true }) });
  /** Change the definition in the editor's JSON box (the editor has no control for this edit). */
  const jsonEdit = async (f: (d: any) => void) => {
    await view.getByTestId("wf-tab-json").click();
    const d = JSON.parse(await view.getByTestId("wf-json").inputValue());
    f(d);
    await view.getByTestId("wf-json").fill(JSON.stringify(d, null, 2));
    await view.getByTestId("wf-json-apply").click();
    await expect(view.getByTestId("wf-msg")).toHaveText("applied (not saved yet)");
    await view.getByTestId("wf-tab-design").click();
  };
  /** The edit leaves an invalid graph: no Save, no run in the editor, and the server refuses it as a revision. */
  const refused = async (sent: any, path: string) => {
    await expect(view.getByTestId("wf-save")).toBeDisabled();
    await view.getByTestId("wf-tab-runs").click();
    await expect(view.getByTestId("wf-run-blocked")).toContainText("unsaved changes");
    for (const b of await view.getByTestId("wf-start-fixture").all()) await expect(b).toBeDisabled();
    await expect(view.getByTestId("wf-live-toggle")).toBeDisabled();
    await view.getByTestId("wf-tab-design").click();
    const put = await call("PUT", `/workflows/${WER}`, { definition: sent, layout: {}, baseRevision: 4 });
    expect([put.status, put.body.error.code]).toEqual([400, "INVALID_DEFINITION"]);
    expect(put.body.error.details.problems.map((p: any) => p.path)).toContain(path);
    const now = (await call("GET", `/workflows/${WER}`)).body;
    expect(now.revisions.map((r: any) => r.revision)).toEqual([4]);
    expect(now.definition).toEqual(shipped);
    expect(now.draft).toBeNull();
    expect(await runsOf()).toEqual(runsBefore);
    // Discard gives the saved revision back, valid
    await view.getByTestId("wf-discard").click();
    await expect(view.getByTestId("wf-problems")).toHaveCount(0);
    await expect(view.getByTestId("wf-save")).toBeDisabled();
    await expect(view.getByTestId("wf-discard")).toHaveCount(0);
  };
  /** The definition the editor holds and validates (as sent to /workflows/validate). */
  const validated = (pred: (d: any) => boolean) => page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith("/workflows/validate") && pred(r.postDataJSON().definition))
    .then((r) => r.postDataJSON().definition);

  // ---- 1. rename an outcome: source_gate's `usable` route becomes `usable_now`
  let sent = validated((d) => !!d.nodes.review_loop.nodes.source_gate.next.usable_now);
  await jsonEdit((d) => { const n = d.nodes.review_loop.nodes.source_gate.next; n.usable_now = n.usable; delete n.usable; });
  let def = await sent;
  await expect(problem("nodes.review_loop.nodes.source_gate.next.usable_now")).toContainText("'usable_now' is not an outcome of wiki.source_gate");
  await expect(problem("nodes.review_loop.nodes.source_gate.next.usable_now")).toContainText("(edge review_loop.source_gate · usable_now)");
  await expect(problem("nodes.review_loop.nodes.source_gate.next.usable")).toContainText("outcome 'usable' of wiki.source_gate has no route");
  await expect(problem("nodes.review_loop.nodes.source_gate.next.usable")).toContainText("(edge review_loop.source_gate · usable)");
  await expect(view.locator('[data-testid="wf-edge"][data-edge="review_loop.source_gate:usable_now"]')).toHaveClass(/\bbad\b/);
  await expect(box(view, "review_loop.source_gate")).toHaveClass(/\bbad\b/);
  await problem("nodes.review_loop.nodes.source_gate.next.usable_now").click(); // the problem selects the node, the route is marked
  await expect(page.getByTestId("wf-node-form")).toContainText("review_loop.source_gate");
  await expect(page.locator('[data-testid="wf-route"][data-outcome="usable_now"]')).toHaveClass(/\bbad\b/);
  await expect(page.locator('[data-testid="wf-route"][data-outcome="usable"]').getByLabel("Route kind for usable")).toHaveValue("");
  await refused(def, "nodes.review_loop.nodes.source_gate.next.usable_now");

  // ---- 2. remove a loop exit on the canvas inspector: the routes that leave through it are named
  sent = validated((d) => !("unresolved_evidence" in d.nodes.review_loop.next));
  await pick(view, "review_loop");
  await expect(page.getByTestId("wf-loop-form")).toBeVisible();
  await page.locator('[data-testid="wf-loop-exit"][data-reason="unresolved_evidence"]').getByTitle("Remove this exit").click();
  await expect(page.locator('[data-testid="wf-loop-exit"][data-reason="unresolved_evidence"]')).toHaveCount(0);
  def = await sent;
  for (const gate of ["source_gate", "review_gate"]) {
    const p = problem(`nodes.review_loop.nodes.${gate}.next.unresolved`);
    await expect(p).toContainText("exit 'unresolved_evidence' has no destination in loop review_loop's next");
    await expect(p).toContainText(`(edge review_loop.${gate} · unresolved ⇥ unresolved_evidence)`);
    await expect(view.locator(`[data-testid="wf-exit"][data-edge="review_loop.${gate}:unresolved"]`)).toHaveClass(/\bbad\b/);
  }
  await problem("nodes.review_loop.nodes.source_gate.next.unresolved").click();
  await expect(page.getByTestId("wf-node-form")).toContainText("review_loop.source_gate");
  await expect(page.getByTestId("wf-node-form").locator(".wf-problems.inline")).toContainText("next.unresolved");
  await expect(page.getByLabel("Exit reason for unresolved")).toHaveValue("unresolved_evidence");
  await refused(def, "nodes.review_loop.nodes.source_gate.next.unresolved");

  // ---- 3. an unknown node: write's `done` goes to `proofread`, which does not exist
  sent = validated((d) => d.nodes.review_loop.nodes.write.next.done?.node === "proofread");
  await jsonEdit((d) => { d.nodes.review_loop.nodes.write.next.done = { node: "proofread" }; });
  def = await sent;
  await expect(problem("nodes.review_loop.nodes.write.next.done")).toContainText("unknown node 'proofread' in loop review_loop");
  await expect(problem("nodes.review_loop.nodes.write.next.done")).toContainText("(edge review_loop.write · done → proofread)");
  await expect(box(view, "review_loop.write")).toHaveClass(/\bbad\b/);
  await problem("nodes.review_loop.nodes.write.next.done").click();
  await expect(page.getByTestId("wf-node-form")).toContainText("review_loop.write");
  await expect(page.locator('[data-testid="wf-route"][data-outcome="done"]').getByTestId("wf-route-target")).toHaveValue("proofread");
  await expect(page.getByTestId("wf-node-form").locator(".wf-problems.inline")).toContainText("next.done");
  await refused(def, "nodes.review_loop.nodes.write.next.done");

  // ---- 4. a forward-edge cycle drawn on the canvas: final_review's `done` goes back to write
  sent = validated((d) => d.nodes.review_loop.nodes.final_review.next.done?.node === "write");
  await pick(view, "review_loop.final_review");
  await expect(page.getByTestId("wf-node-form")).toContainText("review_loop.final_review");
  await page.locator('[data-testid="wf-route"][data-outcome="done"]').getByTestId("wf-route-target").selectOption("write");
  def = await sent;
  await expect(problem("nodes.review_loop.nodes.write")).toContainText("forward edges form a cycle: write → final_review → write (use a repeat edge)");
  await expect(problem("nodes.review_loop.nodes.write")).toContainText("(edge review_loop.write → final_review)");
  await expect(box(view, "review_loop.write")).toHaveClass(/\bbad\b/);
  await expect(view.locator('[data-testid="wf-edge"][data-edge="review_loop.final_review:done"]')).toBeVisible();
  await problem("nodes.review_loop.nodes.write").click();
  await expect(page.getByTestId("wf-node-form")).toContainText("review_loop.write");
  await refused(def, "nodes.review_loop.nodes.write");

  // nothing of it was stored, and no run was started
  const after = (await call("GET", `/workflows/${WER}`)).body;
  expect(JSON.stringify(after.definition)).toBe(JSON.stringify(shipped));
  expect(await runsOf()).toEqual(runsBefore);
  expect(errs).toEqual([]);
});

// =========================================================================== VIS-01
const CANVAS = path.join(__dirname, "..", "..", "backend", "app", "workflows", "native", "canvas");
const nativeView = (page: Page) => page.locator('[data-testid="wf-view"][data-native="true"]');
const op = (view: Locator, node: string) => view.locator(`[data-testid="dat-op"][data-node="${node}"]`);
const dat = (view: Locator, key: string) => view.locator(`[data-testid="dat-node"][data-data="${key}"]`);

test("VIS-01: one output read twice shares one value version; switching the three views changes neither the definition nor the execution", async ({ page }) => {
  test.setTimeout(180_000);
  const id = "vis01-review4";
  const { call, errs } = await login(page);
  await call("DELETE", `/workflows/${id}`);
  // the latency graph (Measure has two outputs, `verified` and `saved`) with literal operands: it needs no run input
  const def = JSON.parse(fs.readFileSync(path.join(CANVAS, "latency-canvas.json"), "utf-8"));
  def.id = id;
  def.data.start = { type: "LatencyUs", literal: 100 };
  def.data.goal = { type: "LatencyUs", literal: 70 };
  expect((await call("PUT", `/workflows/${id}`, { definition: def, layout: {}, baseRevision: 0 })).status).toBe(200);
  const stored = async () => (await call("GET", `/workflows/${id}`)).body;
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
  const view = nativeView(page);
  await expect(view.getByTestId("dat-graph")).toBeVisible();
  await expect(view).toHaveAttribute("data-saved", "1");
  const diagnostics = view.getByTestId("ncv-diagnostics");

  // ---- wire: the Decision reads `verified` on its right operand too (its left one already does)
  await op(view, "tune/compare").focus();
  await op(view, "tune/compare").press("Enter");
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "tune/compare");
  await expect(view.getByTestId("ncv-in-left")).toHaveValue("verified");
  await view.getByTestId("ncv-in-right").selectOption("verified");
  await expect(diagnostics).toHaveAttribute("data-state", "ready");
  await expect(diagnostics).toHaveAttribute("data-count", "0");
  const consumers = view.locator('[data-testid="dat-flow"][data-data="verified"][data-dir="in"][data-node="tune/compare"]');
  await expect(consumers).toHaveCount(2);
  await expect(view.locator('[data-testid="dat-flow"][data-data="verified"][data-dir="out"]')).toHaveCount(1);
  await expect(dat(view, "tune/verified")).toHaveCount(1);
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 2.");
  await expect(view).toHaveAttribute("data-saved", "2");
  const published = await stored();
  expect(published.definition.nodes.tune.nodes.compare.in).toEqual({ left: "verified", right: "verified" });
  expect(published.definition.nodes.tune.nodes.measure.out).toEqual({ verified: "verified", saved: "saved" });
  expect(published.revisions).toHaveLength(2);

  /** Start a run of the saved revision on the Runs tab (no fixture: the operands are literals) and wait for its end. */
  const run = async (): Promise<string> => {
    await view.getByTestId("wf-tab-runs").click();
    const ids = async () => ((await call("GET", `/workflows/runs/list?workflow=${id}`)).body.runs as { id: string }[]).map((r) => r.id);
    const before = await ids();
    await view.getByTestId("wf-fixture").selectOption("");
    await view.getByTestId("wf-start").click();
    let rid = "";
    await expect.poll(async () => { rid = (await ids()).find((x) => !before.includes(x)) ?? ""; return rid; }, { timeout: 30000 }).not.toBe("");
    await expect(view.getByTestId("dat-run")).toHaveAttribute("data-run", rid);
    await expect(view.getByTestId("dat-run-status")).toHaveText("completed", { timeout: 30000 });
    await view.getByTestId("wf-tab-design").click();
    return rid;
  };
  /** What a run did, without its ids and times: the transitions and the results. */
  const execution = async (rid: string) => {
    const r = (await call("GET", `/workflows/runs/${rid}`)).body;
    return {
      revision: r.revision, status: r.status, exitReason: r.exitReason,
      // the results; `output.data` names each result's value version, an id of this run (compared through lineage())
      output: { ...r.output, data: Object.keys(r.output?.data ?? {}).sort() },
      transitions: r.transitions.map((t: any) => [t.kind, t.loop, t.iteration, t.node, t.outcome]),
    };
  };
  /** The versions of the run's data with producer and readers (ids replaced by their position, to compare runs). */
  const lineage = async (rid: string) => {
    const versions = (await call("GET", `/workflows/runs/${rid}/data`)).body.versions as any[];
    const at = new Map(versions.map((v, i) => [v.id, i]));
    return versions.map((v) => ({ data: v.data, scope: v.scope, iteration: v.iteration, sha256: v.sha256, value: v.value,
      producer: v.producer && { node: v.producer.node, port: v.producer.port, from: v.producer.from && at.get(v.producer.from.version ?? v.producer.from) },
      consumers: v.consumers.map((c: any) => [c.node, c.port, c.iteration]) }));
  };
  /** Both operands of the Decision read one version of `verified`, the one Measure wrote, as did the Loop's result. */
  const shared = async (rid: string) => {
    const data = (await call("GET", `/workflows/runs/${rid}/data`)).body;
    const verified = (data.versions as any[]).filter((v) => v.data === "verified");
    expect(verified).toHaveLength(1); // the target is met in iteration 1: one value of `verified`
    const [v] = verified;
    expect([v.producer.node, v.producer.port]).toEqual(["tune/measure", "verified"]);
    const readers = (v.consumers as any[]).map((c) => [c.node, c.port]);
    expect(readers).toEqual(expect.arrayContaining([["tune/compare", "left"], ["tune/compare", "right"]]));
    expect(new Set(readers.map((r) => r[0])).size).toBeGreaterThanOrEqual(2); // read by more than one node
    // the Decision's own record of what it read: the same version id on both ports
    const r = (await call("GET", `/workflows/runs/${rid}`)).body;
    const compare = r.transitions.find((t: any) => t.kind === "node" && t.node === "compare");
    expect(compare.decision.inputs.left.version).toBe(v.id);
    expect(compare.decision.inputs.right.version).toBe(v.id);
    // no other version of any data node was read by the Decision
    expect((data.versions as any[]).filter((x) => x.id !== v.id && x.consumers.some((c: any) => c.node === "tune/compare" && ["left", "right"].includes(c.port)))).toEqual([]);
    return v.id as string;
  };

  // ---- run 1 in the Combined view
  await expect(view.getByTestId("dat-graph")).toHaveAttribute("data-mode", "combined");
  const run1 = await run();
  const v1 = await shared(run1);
  const exec1 = await execution(run1);
  expect([exec1.revision, exec1.status, exec1.exitReason]).toEqual([2, "completed", "target_met"]);

  // ---- switch all three views: one data node, its two readers, in each; nothing of the definition changes
  const graph = view.getByTestId("dat-graph");
  await view.getByTestId("ncv-mode-data").click();
  await expect(graph).toHaveAttribute("data-mode", "data");
  await expect(dat(view, "tune/verified")).toHaveCount(1);
  await expect(consumers).toHaveCount(2);
  await expect(view.getByTestId("ncv-mode-data")).toHaveAttribute("aria-pressed", "true");
  await view.getByTestId("ncv-mode-control").click();
  await expect(graph).toHaveAttribute("data-mode", "control");
  await expect(op(view, "tune/measure").locator('[data-testid="ncv-folded"][data-data="verified"]')).toHaveCount(1);
  await expect(view.getByTestId("ncv-mode-control")).toHaveAttribute("aria-pressed", "true");
  await view.getByTestId("ncv-mode-combined").click();
  await expect(graph).toHaveAttribute("data-mode", "combined");
  await expect(dat(view, "tune/verified")).toHaveCount(1);
  await expect(consumers).toHaveCount(2);
  await expect(view.getByTestId("ncv-mode-combined")).toHaveAttribute("aria-pressed", "true");
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  let now = await stored();
  expect(now.definition).toEqual(published.definition);
  expect(now.revisions).toHaveLength(2);
  expect(now.draft ?? null).toBeNull();

  // ---- run 2 after the view changes (and one more from the Control view): the same execution
  const run2 = await run();
  const v2 = await shared(run2);
  expect(v2).not.toBe(v1); // a value version of its own run
  expect(await execution(run2)).toEqual(exec1);
  expect(await lineage(run2)).toEqual(await lineage(run1));
  await view.getByTestId("ncv-mode-control").click();
  await expect(graph).toHaveAttribute("data-mode", "control");
  const run3 = await run();
  await shared(run3);
  expect(await execution(run3)).toEqual(exec1);
  expect(await lineage(run3)).toEqual(await lineage(run1));
  await view.getByTestId("ncv-mode-combined").click();
  await expect(view.getByTestId("ncv-mode-combined")).toHaveAttribute("aria-pressed", "true");
  now = await stored();
  expect(now.definition).toEqual(published.definition);
  expect(now.definition.revision).toBe(2);
  expect(now.revisions).toHaveLength(2);
  expect(errs).toEqual([]);
});
