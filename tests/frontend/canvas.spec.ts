/** The native canvas editor (requirements V7, Native.md part A): a schema 3 / 4 graph is built and changed on the
 * Design tab with the stencil palette, port wiring, Group into Loop and the properties inspector; drafts, diagnostics,
 * publishing, the three views, folding, pinned rows, iteration replay and the bound-Skill action.
 *
 * Each test asserts through the UI and confirms through the API. The database outlives a test, so every test deletes
 * the workflow it uses first and finds its runs by the id the start returned. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import fs from "fs";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const CANVAS = path.join(__dirname, "..", "..", "backend", "app", "workflows", "native", "canvas");
const supplied = (name: string) => JSON.parse(fs.readFileSync(path.join(CANVAS, name), "utf-8"));
const LATENCY = "latency-canvas";

test.use({ viewport: { width: 1680, height: 1000 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;
interface Ctx { view: Locator; call: Call; errs: string[] }

/** Log in. `errs` collects the page errors and browser dialogs (asserted empty by each test). */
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
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  return { call, errs };
}
const nativeView = (page: Page) => page.locator('[data-testid="wf-view"][data-native="true"]');

/** Install a fresh copy of a shipped template and open it. */
async function install(page: Page, template: string): Promise<Ctx> {
  const { call, errs } = await login(page);
  await call("DELETE", `/workflows/${template}`);
  await openStudio(page, "workflows");
  await page.getByTestId("wf-template").selectOption(template);
  await page.getByTestId("wf-install").click();
  const view = nativeView(page);
  await expect(view).toHaveAttribute("data-saved", "1");
  await expect(view.getByTestId("dat-graph")).toBeVisible();
  return { view, call, errs };
}
/** Open a workflow from Studio's list. */
async function openFromList(page: Page, id: string): Promise<Locator> {
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
  const view = nativeView(page);
  await expect(view.getByTestId("dat-graph")).toBeVisible();
  return view;
}

const op = (view: Locator, node: string) => view.locator(`[data-testid="dat-op"][data-node="${node}"]`);
const dat = (view: Locator, key: string) => view.locator(`[data-testid="dat-node"][data-data="${key}"]`);
const port = (view: Locator, node: string, name: string, dir: "in" | "out" | "outcome") => view.locator(`[data-testid="ncv-port"][data-node="${node}"][data-port="${name}"][data-dir="${dir}"]`);
const stencil = (view: Locator, id: string) => view.locator(`[data-testid="ncv-stencil"][data-stencil="${id}"]`);
const route = (view: Locator, from: string, outcome: string) => view.locator(`[data-testid="dat-route"][data-from="${from}"][data-outcome="${outcome}"]`);
const diagnostics = (view: Locator) => view.getByTestId("ncv-diagnostics");

/** Select a node with the keyboard (focus, Enter): its properties open in the inspector. */
async function selectNode(view: Locator, node: string) {
  await op(view, node).focus();
  await op(view, node).press("Enter");
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", node);
}
async function selectData(view: Locator, key: string) {
  await dat(view, key).focus();
  await dat(view, key).press("Enter");
  await expect(view.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", key);
}
/** Rename through a name field of the inspector (`ncv-name`, `ncv-data-name`, `ncv-exit-name-…`). */
async function rename(view: Locator, field: string, to: string) {
  await view.getByTestId(field).fill(to);
  await view.getByTestId(`${field}-apply`).click();
}
/** Drag with the mouse from the centre of one element to the centre of another (port wiring). */
async function drag(page: Page, from: Locator, to: Locator, at?: { x: number; y: number }) {
  const a = (await from.boundingBox())!, b = (await to.boundingBox())!;
  const x = at ? b.x + at.x : b.x + b.width / 2, y = at ? b.y + at.y : b.y + b.height / 2;
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move((a.x + x) / 2, (a.y + y) / 2, { steps: 4 });
  await page.mouse.move(x, y, { steps: 4 });
  await page.mouse.up();
}
const valid = async (view: Locator) => {
  await expect(diagnostics(view)).toHaveAttribute("data-state", "ready");
  await expect(diagnostics(view)).toHaveAttribute("data-count", "0");
};
const stored = async (call: Call, id: string) => (await call("GET", `/workflows/${id}`)).body;
const runIds = async (call: Call, id: string) => ((await call("GET", `/workflows/runs/list?workflow=${id}`)).body.runs as { id: string }[]).map((r) => r.id);

/** Start a run on the Runs tab and wait for THAT run to be the one shown: its id. */
async function startRun(view: Locator, call: Call, id: string, fixture: string): Promise<string> {
  await view.getByTestId("wf-tab-runs").click();
  const before = await runIds(call, id);
  await view.getByTestId("wf-fixture").selectOption(fixture);
  await view.getByTestId("wf-start").click();
  let rid = "";
  await expect.poll(async () => { rid = (await runIds(call, id)).find((x) => !before.includes(x)) ?? ""; return rid; }, { timeout: 30000 }).not.toBe("");
  await expect(view.getByTestId("dat-run")).toHaveAttribute("data-run", rid);
  return rid;
}
/** Replay a run on the Design tab at one iteration. */
async function replay(view: Locator, rid: string, iteration?: number) {
  await view.getByTestId("wf-tab-design").click();
  await view.getByTestId("ncv-replay").selectOption(rid);
  await expect(view.getByTestId("ncv-replay-banner")).toContainText("read-only");
  if (iteration != null) {
    await view.getByTestId("ncv-iteration").selectOption(String(iteration));
    await expect(view.getByTestId("ncv-rp-round")).toContainText(`Iteration ${iteration} of the Loop`);
  }
}
const value = (view: Locator, key: string) => dat(view, key).getByTestId("ncv-value");

// --------------------------------------------------------------------------- VIS-03
test("VIS-03: a disconnected draft persists with its diagnostic, does not run, is completed by keyboard and published", async ({ page }) => {
  const id = "vis03-draft";
  const { call, errs } = await login(page);
  await call("DELETE", `/workflows/${id}`);
  // the latency graph with literal operands (it needs no run input), stored as a never-published draft
  const def = supplied("latency-canvas.json");
  delete def.revision;
  def.id = id;
  def.data.start = { type: "LatencyUs", literal: 100 };
  def.data.goal = { type: "LatencyUs", literal: 70 };
  expect((await call("PUT", `/workflows/${id}/draft`, { definition: def, layout: {}, baseRevision: 0, token: null })).status).toBe(200);
  let view = await openFromList(page, id);
  await expect(view).toHaveAttribute("data-draft", "true");
  await expect(view.getByTestId("wf-draft-banner")).toContainText("unpublished draft");
  await valid(view);

  // disconnect a required input: only that link goes, the diagnostic names the port
  await selectNode(view, "finish");
  await view.getByTestId("ncv-in-latency").selectOption("");
  await expect(diagnostics(view)).toHaveAttribute("data-count", "1");
  const diag = view.locator('[data-testid="ncv-diagnostic"][data-node="finish"][data-port="latency"]');
  await expect(diag).toHaveAttribute("data-code", "missing_port");
  await expect(port(view, "finish", "latency", "in")).toHaveAttribute("data-bad", "true");
  await expect(op(view, "finish")).toHaveAttribute("data-bad", "true");
  await expect(view.getByTestId("ncv-in-problem-latency")).toBeVisible();
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  await view.getByTestId("wf-save-draft").click();
  await expect(view.getByTestId("ncv-notice")).toContainText("Draft saved (unpublished, 1 diagnostics)");
  let s = await stored(call, id);
  expect(s.definition).toBeNull();
  expect(s.draft.definition.nodes.finish.in).toEqual({ reason: "why" });
  expect(s.draft.valid).toBe(false);

  // reload and reopen: the draft and its diagnostic are still there
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  view = await openFromList(page, id);
  await expect(view.getByTestId("wf-draft-banner")).toContainText("unpublished draft");
  await expect(view.locator('[data-testid="ncv-diagnostic"][data-node="finish"][data-port="latency"]')).toContainText("latency");
  await expect(port(view, "finish", "latency", "in")).toHaveAttribute("data-bound", "");
  await expect(view.getByTestId("ncv-exec")).toHaveAttribute("data-blocked", "true");

  // it does not run: in the UI and on the server
  await view.getByTestId("wf-tab-runs").click();
  await expect(view.getByTestId("wf-start")).toBeDisabled();
  await expect(view.getByTestId("ncv-run-blocked")).toContainText("never published");
  const refused = await call("POST", `/workflows/${id}/runs?wait=true`, { mode: "fixture" });
  expect(refused.status).toBe(409);
  expect(refused.body.error.code).toBe("DRAFT_ONLY");

  // complete the port with the keyboard only: select the node, then choose the data node in the inspector
  await view.getByTestId("wf-tab-design").click();
  await op(view, "finish").focus();
  await page.keyboard.press("Enter");
  const input = view.getByTestId("ncv-in-latency");
  await input.focus();
  for (let i = 0; i < 8 && (await input.inputValue()) !== "last"; i++) await page.keyboard.press("ArrowDown");
  await expect(input).toHaveValue("last");
  await valid(view);
  await expect(view.getByTestId("ncv-diagnostic")).toHaveCount(0);
  await expect(port(view, "finish", "latency", "in")).toHaveAttribute("data-bound", "last");
  await view.getByTestId("wf-save").focus();
  await page.keyboard.press("Enter");
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 1.");
  await expect(view).toHaveAttribute("data-saved", "1");
  await expect(view.getByTestId("wf-draft-banner")).toHaveCount(0);
  s = await stored(call, id);
  expect(s.definition.revision).toBe(1);
  expect(s.definition.nodes.finish.in).toEqual({ latency: "last", reason: "why" });
  expect(s.draft ?? null).toBeNull();

  // the published revision runs
  const rid = await startRun(view, call, id, "");
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  const run = (await call("GET", `/workflows/runs/${rid}`)).body;
  expect(run.status).toBe("completed");
  expect(run.exitReason).toBe("target_met");
  expect(run.output.outputs.final).toBe(69);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- CAN-01
test("CAN-01: the latency graph is built from a blank draft with the palette, wiring, Group into Loop and the inspector", async ({ page }) => {
  const id = "can01-built";
  const { call, errs } = await login(page);
  await call("DELETE", `/workflows/${id}`);
  const blank = { schemaVersion: 3, id, registry: "canvas-fixture@1", entry: "", data: {}, nodes: {} };
  expect((await call("PUT", `/workflows/${id}/draft`, { definition: blank, layout: {}, baseRevision: 0, token: null })).status).toBe(200);
  const view = await openFromList(page, id);
  await expect(view.getByTestId("ncv-empty")).toBeVisible();
  const node = view.getByTestId("ncv-node-inspector"), data = view.getByTestId("ncv-data-inspector");

  // the two run inputs: Data stencils, named and typed in the inspector
  for (const [name, input] of [["start", "startUs"], ["goal", "goalUs"]]) {
    await stencil(view, "data").click();
    await expect(data).toHaveAttribute("data-data", "data");
    await rename(view, "ncv-data-name", name);
    await expect(data).toHaveAttribute("data-data", name);
    await view.getByTestId("ncv-data-type").selectOption("LatencyUs");
    await view.getByTestId("ncv-data-origin").selectOption("input");
    await view.getByTestId("ncv-data-input").fill(input);
  }

  // Measure by keyboard (focus the stencil, Enter): one data node per registered output port
  await stencil(view, "fixture.measure").focus();
  await page.keyboard.press("Enter");
  await expect(node).toHaveAttribute("data-node", "measure");
  await expect(dat(view, "verified")).toBeVisible();
  await expect(dat(view, "saved")).toBeVisible();

  // a Decision dragged from the palette onto the canvas, renamed (an executable change, as the inspector says)
  await stencil(view, "decision").dragTo(view.getByTestId("ncv-box"), { targetPosition: { x: 560, y: 60 } });
  await expect(node).toHaveAttribute("data-node", "decision");
  await expect(node).toContainText("Renaming is an executable change");
  await expect(node).toContainText("Control node: no handler, role or Skill");
  await rename(view, "ncv-name", "compare");
  await expect(node).toHaveAttribute("data-node", "compare");
  await view.getByTestId("ncv-op").selectOption("lte");
  await view.getByTestId("ncv-out-open-value").click();
  await expect(data).toHaveAttribute("data-data", "value");
  await rename(view, "ncv-data-name", "met");
  await expect(data).toHaveAttribute("data-data", "met");

  // a Branch
  await stencil(view, "branch").click();
  await expect(node).toHaveAttribute("data-node", "branch");
  await rename(view, "ncv-name", "route");
  await expect(node).toHaveAttribute("data-node", "route");

  // wiring: a data node dragged to an input port, an input chosen in the inspector, a data node connected to a free port
  await view.getByTestId("ncv-fit").click();
  await drag(page, view.locator('[data-testid="ncv-data-handle"][data-data="verified"]'), port(view, "compare", "left", "in"));
  await expect(port(view, "compare", "left", "in")).toHaveAttribute("data-bound", "verified");
  // a type-incompatible connection is refused with the reason
  await drag(page, view.locator('[data-testid="ncv-data-handle"][data-data="saved"]'), port(view, "measure", "baseline", "in"));
  await expect(view.getByTestId("ncv-notice")).toHaveAttribute("data-error", "true");
  await expect(view.getByTestId("ncv-notice")).toContainText("Refused: measure.baseline is LatencyUs; saved is DeltaUs");
  await expect(port(view, "measure", "baseline", "in")).toHaveAttribute("data-bound", "");
  await selectNode(view, "compare");
  await view.getByTestId("ncv-in-right").selectOption("goal");
  await selectData(view, "met");
  await view.getByTestId("ncv-data-connect").selectOption("route|selector");
  await expect(port(view, "route", "selector", "in")).toHaveAttribute("data-bound", "met");

  // routes: an outcome port dragged to a node, and the same thing chosen in the inspector
  await drag(page, port(view, "measure", "done", "outcome"), op(view, "compare"));
  await expect(route(view, "measure", "done")).toHaveAttribute("data-to", "compare");
  await selectNode(view, "compare");
  await view.getByTestId("ncv-route-kind-done").selectOption("node");
  await view.getByTestId("ncv-route-target-done").selectOption("route");
  await expect(route(view, "compare", "done")).toHaveAttribute("data-to", "route");

  // Group into Loop: marked by Shift+click and by the inspector's checkbox
  await op(view, "measure").locator("rect").first().click({ modifiers: ["Shift"] });
  await op(view, "compare").locator("rect").first().click({ modifiers: ["Shift"] });
  await selectNode(view, "route");
  await view.getByTestId("ncv-mark").check();
  await expect(view.getByTestId("ncv-group")).toHaveText("Group into Loop (3)");
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-group").click();
  await expect(node).toHaveAttribute("data-node", "loop");
  await expect(node).toHaveAttribute("data-kind", "loop");
  await rename(view, "ncv-name", "tune");
  await expect(node).toHaveAttribute("data-node", "tune");
  await expect(op(view, "tune/measure")).toBeVisible();
  // the body data moved into the Loop; the mandatory exit has its publication row
  await expect(dat(view, "tune/verified")).toBeVisible();
  await expect(view.locator('[data-testid="ncv-exit"][data-reason="budget_exhausted"]')).toContainText("mandatory");

  // the Loop in the inspector: budget, slot, result port
  await view.getByTestId("ncv-loop-max").fill("2");
  await view.getByTestId("ncv-slots").getByTestId("ncv-new-type").selectOption("LatencyUs");
  await view.getByTestId("ncv-slot-new").fill("baseline");
  await view.getByTestId("ncv-slot-add").click();
  await view.getByTestId("ncv-slot-initial-baseline").selectOption("start");
  await expect(view.getByTestId("ncv-slot-current-baseline")).toHaveValue("current");
  await view.getByTestId("ncv-results").getByTestId("ncv-new-type").selectOption("LatencyUs");
  await view.getByTestId("ncv-result-new").fill("latency");
  await view.getByTestId("ncv-result-add").click();
  await expect(view.getByTestId("ncv-result-latency")).toHaveValue("latency");
  for (const [key, to] of [["tune/iteration", "round"], ["reason", "why"], ["latency", "last"]]) {
    await selectData(view, key);
    await rename(view, "ncv-data-name", to);
    await expect(data).toHaveAttribute("data-data", key.replace(/[^/]+$/, to));
  }

  // the Branch: false repeats (chosen explicitly in the inspector), true is dragged to the Loop boundary: a new exit
  await selectNode(view, "tune/route");
  await view.getByTestId("ncv-route-kind-false").selectOption("repeat");
  await expect(view.getByTestId("ncv-route-target-false")).toHaveValue("measure");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-kind", "repeat");
  await view.getByTestId("ncv-fit").click();
  await drag(page, port(view, "tune/route", "true", "outcome"), op(view, "tune").locator("rect").first(), { x: 30, y: 10 });
  await expect(route(view, "tune/route", "true")).toHaveAttribute("data-kind", "exit");
  await expect(route(view, "tune/route", "true")).toHaveAttribute("data-reason", "exit");

  // the exits: reason, publication, outer destination; the feedback of the slot
  await selectNode(view, "tune");
  await rename(view, "ncv-exit-name-exit", "target_met");
  await expect(route(view, "tune/route", "true")).toHaveAttribute("data-reason", "target_met");
  await view.getByTestId("ncv-publish-target_met-latency").selectOption("verified");
  await view.getByTestId("ncv-publish-budget_exhausted-latency").selectOption("verified");
  await view.getByTestId("ncv-slot-feedback-baseline-measure").selectOption("verified");
  await expect(view.locator('[data-testid="ncv-feedback"][data-node="tune"][data-slot="baseline"][data-dest="measure"]')).toHaveAttribute("data-data", "verified");
  await expect(view.getByTestId("ncv-loop-iteration")).toHaveValue("round");
  await selectNode(view, "tune/measure");
  await view.getByTestId("ncv-in-baseline").selectOption("current");
  await view.getByTestId("ncv-in-round").selectOption("round");

  // the End (always at the top level), and where each exit continues
  await stencil(view, "fixture.finish").click();
  await expect(node).toHaveAttribute("data-node", "finish");
  await expect(node).toHaveAttribute("data-kind", "end");
  await view.getByTestId("ncv-in-latency").selectOption("last");
  await view.getByTestId("ncv-in-reason").selectOption("why");
  await selectNode(view, "tune");
  await view.getByTestId("ncv-exit-next-target_met").selectOption("finish");
  await view.getByTestId("ncv-exit-next-budget_exhausted").selectOption("finish");
  await expect(route(view, "tune", "target_met")).toHaveAttribute("data-to", "finish");

  // no diagnostics: publish
  await valid(view);
  await expect(view.getByTestId("ncv-diagnostic")).toHaveCount(0);
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 1.");
  await expect(view).toHaveAttribute("data-saved", "1");
  const s = await stored(call, id);
  expect(s.errors).toEqual([]);
  expect(s.draft ?? null).toBeNull();
  expect(s.definition).toEqual({ ...supplied("latency-canvas.json"), id, revision: 1 });

  // both outputs of Measure have their own selectable data node
  for (const out of ["verified", "saved"]) {
    await dat(view, `tune/${out}`).locator("rect").click();
    await expect(data).toHaveAttribute("data-data", `tune/${out}`);
    await expect(view.getByTestId("ncv-data-producer")).toContainText(`tune/measure.${out}`);
    await expect(dat(view, `tune/${out}`)).toHaveAttribute("aria-pressed", "true");
  }

  // it runs
  const run = await call("POST", `/workflows/${id}/runs?wait=true`, { mode: "fixture", inputs: { startUs: 100, goalUs: 70 } });
  expect(run.status).toBe(201);
  expect(run.body.status).toBe("completed");
  expect(run.body.exitReason).toBe("target_met");
  expect((await call("GET", `/workflows/runs/${run.body.id}`)).body.output.outputs.final).toBe(69);

  // export, delete, import again: the same definition
  await view.getByTestId("wf-more").click();
  const [download] = await Promise.all([page.waitForEvent("download"), view.getByTestId("wf-export").click()]);
  expect(download.suggestedFilename()).toBe(`${id}-r1.project.json`);
  const text = fs.readFileSync((await download.path())!, "utf-8");
  const project = JSON.parse(text);
  expect(project["workflow.json"]).toEqual(s.definition);
  await view.getByTestId("wf-more").click();
  await view.getByTestId("wf-delete").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.locator(`[data-testid="wf-item"][data-wf="${id}"]`)).toHaveCount(0);
  expect((await call("GET", `/workflows/${id}`)).status).toBe(404);
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByTestId("wf-import").click()]);
  await chooser.setFiles({ name: `${id}.project.json`, mimeType: "application/json", buffer: Buffer.from(text) });
  await expect(nativeView(page)).toHaveAttribute("data-saved", "1");
  await expect(op(nativeView(page), "tune/measure")).toBeVisible();
  expect((await stored(call, id)).definition).toEqual(project["workflow.json"]);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- iteration replay
test("replay: each iteration shows its own values, routes and pending inputs", async ({ page }) => {
  const { view, call, errs } = await install(page, LATENCY);
  const rid = await startRun(view, call, LATENCY, "latency-default");
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");

  await replay(view, rid, 1);
  await expect(view.getByTestId("ncv-replay-banner")).toHaveAttribute("data-revision", "1");
  await expect(view.getByTestId("ncv")).toHaveAttribute("data-readonly", "true");
  await expect(view.getByTestId("ncv-palette")).toHaveCount(0);
  await expect(view.locator('[data-testid="ncv-iteration"] option')).toHaveText(["1", "2"]);
  await expect(value(view, "tune/current")).toHaveText("= 100");
  await expect(value(view, "tune/verified")).toHaveText("= 76");
  await expect(value(view, "tune/saved")).toHaveText("= 24");
  await expect(value(view, "tune/met")).toHaveText("= false");
  // the false case was taken: it repeats; the exit was not
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-kind", "repeat");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-active", "true");
  await expect(route(view, "tune/route", "true")).toHaveAttribute("data-active", "false");
  await expect(route(view, "tune", "target_met")).toHaveAttribute("data-active", "false");
  // the End runs later: its inputs are pending (text and badge), and the later value is not shown
  await expect(op(view, "finish")).toHaveAttribute("data-state", "later");
  await expect(op(view, "finish").getByTestId("ncv-node-state")).toContainText("later");
  for (const p of ["latency", "reason"]) {
    const badge = view.locator(`[data-testid="ncv-input-state"][data-node="finish"][data-port="${p}"]`);
    await expect(badge).toHaveAttribute("data-state", "pending");
    await expect(badge).toContainText("pending");
  }
  await expect(value(view, "last")).toHaveAttribute("data-state", "pending");
  await expect(value(view, "last")).not.toContainText("69");
  await expect(value(view, "final")).not.toContainText("69");
  // the inspector: Decision operands and result, Branch selected and skipped cases, an executable node's reads and writes
  const rp = view.getByTestId("ncv-replay-inspector");
  await op(view, "tune/compare").focus();
  await page.keyboard.press("Enter");
  await expect(rp).toHaveAttribute("data-node", "tune/compare");
  await expect(view.getByTestId("ncv-rp-decision")).toContainText("76");
  await expect(view.getByTestId("ncv-rp-decision")).toContainText("70");
  await expect(view.getByTestId("ncv-rp-decision")).toContainText("false");
  await expect(view.getByTestId("ncv-rp-pred")).toContainText("tune/measure");
  await op(view, "tune/route").focus();
  await page.keyboard.press("Enter");
  await expect(view.getByTestId("ncv-rp-branch")).toContainText("selected case false");
  await expect(view.getByTestId("ncv-rp-branch")).toContainText("skipped: true");
  await expect(view.getByTestId("ncv-rp-outcome")).toContainText("false");
  await op(view, "tune/measure").focus();
  await page.keyboard.press("Enter");
  await expect(rp.locator('[data-testid="ncv-rp-input"][data-port="baseline"]')).toContainText("100");
  await expect(rp.locator('[data-testid="ncv-rp-output"][data-port="verified"]')).toContainText("76");
  await expect(rp.locator('[data-testid="ncv-rp-output"][data-port="saved"]')).toContainText("24");
  await expect(view.getByTestId("ncv-rp-missing")).toContainText("none");
  await expect(view.getByTestId("ncv-rp-outcome")).toContainText("done");
  await op(view, "finish").focus();
  await page.keyboard.press("Enter");
  await expect(rp).toHaveAttribute("data-state", "later");
  await expect(view.getByTestId("ncv-rp-missing")).toContainText("latency");
  await expect(rp.locator('[data-testid="ncv-rp-input"][data-port="latency"]')).toHaveAttribute("data-state", "pending");
  const r1 = (await call("GET", `/workflows/runs/${rid}/replay?iteration=1`)).body;
  expect(r1.data.verified.value).toBe(76);
  expect(r1.nodes.finish.inputs.latency.state).toBe("pending");

  // iteration 2: the measured value fed back, the target met, the exit taken, the End ran
  await view.getByTestId("ncv-iteration").selectOption("2");
  await expect(view.getByTestId("ncv-rp-round")).toContainText("Iteration 2 of the Loop");
  await expect(value(view, "tune/current")).toHaveText("= 76");
  await expect(value(view, "tune/verified")).toHaveText("= 69");
  await expect(value(view, "tune/saved")).toHaveText("= 7");
  await expect(value(view, "tune/met")).toHaveText("= true");
  await expect(route(view, "tune/route", "true")).toHaveAttribute("data-active", "true");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-active", "false");
  await expect(route(view, "tune", "target_met")).toHaveAttribute("data-active", "true");
  await expect(route(view, "tune", "budget_exhausted")).toHaveAttribute("data-active", "false");
  await expect(op(view, "finish")).toHaveAttribute("data-state", "ran");
  await expect(view.locator('[data-testid="ncv-input-state"][data-node="finish"]')).toHaveCount(0);
  await expect(value(view, "last")).toHaveText("= 69");
  await expect(value(view, "final")).toHaveText("= 69");
  await expect(view.getByTestId("ncv-rp-round")).toContainText("left through the exit target_met");
  // there is no third iteration
  await expect(view.locator('[data-testid="ncv-iteration"] option')).toHaveCount(2);
  expect((await call("GET", `/workflows/runs/${rid}/replay?iteration=3`)).status).toBe(404);

  // leaving the replay gives the editor back
  await view.getByTestId("ncv-replay").selectOption("");
  await expect(view.getByTestId("ncv-replay-banner")).toHaveCount(0);
  await expect(view.getByTestId("ncv-palette")).toBeVisible();
  expect(errs).toEqual([]);
});

test("Main flow in a replay: Expand all and Fold all act on the replayed revision, not on the working draft", async ({ page }) => {
  const { view, call, errs } = await install(page, LATENCY);
  const rid = await startRun(view, call, LATENCY, "latency-default");
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  await view.getByTestId("wf-tab-design").click();
  await view.getByTestId("ncv-mode-focus").click();
  const bar = view.getByTestId("ncv-focus-bar");
  await expect(view.getByTestId("dat-node")).toHaveCount(0);
  // the working draft gets a data node the replayed revision does not have: placing it shows it, − hides it again
  await stencil(view, "data").click();
  const added = (await view.getByTestId("ncv-data-inspector").getAttribute("data-data"))!;
  await expect(dat(view, added)).toBeVisible();
  await view.locator(`[data-testid="ncv-focus-hide"][data-data="${added}"]`).click();
  await expect(dat(view, added)).toHaveCount(0);

  await replay(view, rid);
  await expect(op(view, "tune/measure")).toHaveCount(0);
  await bar.getByTestId("ncv-focus-expand-all").click();
  await expect(op(view, "tune/measure")).toBeVisible();
  await expect(bar).toHaveAttribute("data-data", "0");
  await expect(bar.getByTestId("ncv-focus-expand-all")).toHaveCount(0);
  await expect(value(view, "tune/verified")).toBeVisible();
  await view.getByTestId("ncv-more").click();
  await expect(view.getByTestId("ncv-expand-all")).toBeDisabled();
  await view.getByTestId("ncv-fold-all").click();
  await expect(view.getByTestId("dat-node")).toHaveCount(0);
  await expect(op(view, "tune/measure")).toHaveCount(0);
  await bar.getByTestId("ncv-focus-expand-all").click();

  // back in the editor: the draft's own data node was not in the replay, so Expand all did not show it
  await view.getByTestId("ncv-replay").selectOption("");
  await expect(view.getByTestId("ncv-replay-banner")).toHaveCount(0);
  await expect(op(view, "tune/measure")).toBeVisible();
  await expect(dat(view, added)).toHaveCount(0);
  await expect(bar).toHaveAttribute("data-data", "1");
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- VIS-01
test("VIS-01: the three views are synchronized and never change the definition", async ({ page }) => {
  const id = "vis01-views";
  const { call, errs } = await login(page);
  await call("DELETE", `/workflows/${id}`);
  // Measure has two outputs; `verified` is read by both operands of the Decision
  const def = supplied("latency-canvas.json");
  def.id = id;
  def.nodes.tune.nodes.compare.in = { left: "verified", right: "verified" };
  expect((await call("PUT", `/workflows/${id}`, { definition: def, layout: {}, baseRevision: 0 })).status).toBe(200);
  const before = await stored(call, id);
  const view = await openFromList(page, id);
  const graph = view.getByTestId("dat-graph");
  await expect(graph).toHaveAttribute("data-mode", "combined");
  await expect(view.getByTestId("ncv-mode-combined")).toHaveAttribute("aria-pressed", "true");

  // one data node, two consumer connectors; selecting it highlights its producer and every consumer
  await expect(dat(view, "tune/verified")).toHaveCount(1);
  await expect(dat(view, "tune/saved")).toHaveCount(1);
  await dat(view, "tune/verified").locator("rect").click();
  const inspector = view.getByTestId("ncv-data-inspector");
  await expect(inspector).toHaveAttribute("data-data", "tune/verified");
  const consumers = view.locator('[data-testid="dat-flow"][data-data="verified"][data-dir="in"]');
  await expect(consumers).toHaveCount(2);
  await expect(consumers.first()).toHaveAttribute("data-hl", "true");
  await expect(view.locator('[data-testid="dat-flow"][data-data="verified"][data-dir="out"]')).toHaveCount(1);
  await expect(op(view, "tune/measure")).toHaveAttribute("data-hl", "true");
  await expect(op(view, "tune/compare")).toHaveAttribute("data-hl", "true");
  await expect(op(view, "tune/route")).toHaveAttribute("data-hl", "false");
  await expect(view.locator('[data-testid="ncv-data-consumer"][data-node="tune/compare"]')).toHaveCount(2);
  await expect(view.getByTestId("ncv-data-producer")).toContainText("tune/measure.verified");
  // a data node has no control port
  await expect(view.locator('[data-testid="dat-route"][data-to="tune/verified"]')).toHaveCount(0);

  // Data: the control arrows are dimmed, the selection stays
  await view.getByTestId("ncv-mode-data").click();
  await expect(graph).toHaveAttribute("data-mode", "data");
  await expect(view.getByTestId("ncv-control")).toHaveAttribute("data-dim", "true");
  await expect(dat(view, "tune/verified")).toHaveAttribute("aria-pressed", "true");
  await expect(inspector).toHaveAttribute("data-data", "tune/verified");
  await expect(consumers).toHaveCount(2);
  await expect.poll(async () => (await stored(call, id)).layout?.view?.mode).toBe("data");

  // Control: produced values fold into their producer (listed by name), the selection stays
  await view.getByTestId("ncv-mode-control").click();
  await expect(graph).toHaveAttribute("data-mode", "control");
  await expect(view.getByTestId("ncv-control")).toHaveAttribute("data-dim", "false");
  await expect(op(view, "tune/measure").locator('[data-testid="ncv-folded"][data-data="verified"]')).toContainText("verified");
  await expect(op(view, "tune/measure").locator('[data-testid="ncv-folded"][data-data="saved"]')).toContainText("saved");
  await expect(dat(view, "start")).toHaveAttribute("data-dim", "true");
  await expect(inspector).toHaveAttribute("data-data", "tune/verified");
  await expect(route(view, "tune/measure", "done")).toHaveAttribute("data-to", "tune/compare");
  await expect.poll(async () => (await stored(call, id)).layout?.view?.mode).toBe("control");

  // Combined again: the same graph
  await view.getByTestId("ncv-mode-combined").click();
  await expect(graph).toHaveAttribute("data-mode", "combined");
  await expect(consumers).toHaveCount(2);
  await expect(dat(view, "tune/verified")).toHaveAttribute("aria-pressed", "true");
  await expect.poll(async () => (await stored(call, id)).layout?.view?.mode).toBe("combined");
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  const after = await stored(call, id);
  expect(after.definition).toEqual(before.definition);
  expect(after.definition.revision).toBe(1);
  expect(after.revisions).toHaveLength(1);
  expect(after.draft ?? null).toBeNull();
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- CAN-08
test("CAN-08: consumers of a shared data node are added and removed; folding is layout only; a disconnected input blocks", async ({ page }) => {
  const { view, call, errs } = await install(page, LATENCY);
  const before = await stored(call, LATENCY);

  // fold / expand every value: the compact view lists a produced value inside its producer
  await view.getByTestId("ncv-mode-control").click();
  const folded = op(view, "tune/measure").locator('[data-testid="ncv-folded"]');
  await expect(folded).toHaveCount(2);
  await expect(dat(view, "tune/verified")).toHaveCount(0);
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-expand-all").click();
  await expect(view.getByTestId("ncv-folded")).toHaveCount(0);
  await expect(dat(view, "tune/verified")).toBeVisible();
  await expect(dat(view, "tune/saved")).toBeVisible();
  await expect.poll(async () => (await stored(call, LATENCY)).layout?.data?.verified?.folded).toBe(false);
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-fold-all").click();
  await expect(folded).toHaveCount(2);
  await expect(dat(view, "tune/verified")).toHaveCount(0);
  // one folded output is expanded by itself (keyboard)
  await folded.and(view.locator('[data-data="verified"]')).focus();
  await page.keyboard.press("Enter");
  await expect(dat(view, "tune/verified")).toBeVisible();
  await expect(folded).toHaveCount(1);
  await expect.poll(async () => { const l = (await stored(call, LATENCY)).layout?.data ?? {}; return [l.verified?.folded, l.saved?.folded]; }).toEqual([false, true]);
  await view.getByTestId("ncv-mode-combined").click();
  await expect.poll(async () => (await stored(call, LATENCY)).layout?.view?.mode).toBe("combined");
  let s = await stored(call, LATENCY);
  expect(s.definition).toEqual(before.definition);
  expect(s.revisions).toHaveLength(1);
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);

  // disconnect one consumer of `verified`: only that link goes; the required input shows a diagnostic and blocks
  await selectData(view, "tune/verified");
  await view.locator('[data-testid="ncv-data-consumer"][data-node="tune/compare"][data-port="left"]').getByTestId("ncv-disconnect").click();
  await expect(view.getByTestId("ncv-notice")).toContainText("only this link was removed");
  await expect(view.locator('[data-testid="ncv-data-consumer"][data-node="tune/compare"]')).toHaveCount(0);
  await expect(view.locator('[data-testid="ncv-data-consumer"][data-node="tune"]')).toHaveCount(3);
  await expect(dat(view, "tune/verified")).toBeVisible();
  const diag = view.locator('[data-testid="ncv-diagnostic"][data-node="tune/compare"][data-port="left"]');
  await expect(diag).toHaveAttribute("data-code", "missing_port");
  await expect(port(view, "tune/compare", "left", "in")).toHaveAttribute("data-bad", "true");
  await expect(view.getByTestId("ncv-exec")).toHaveAttribute("data-blocked", "true");
  await expect(view.getByTestId("ncv-exec")).toContainText("Runs start the saved revision 1, not this graph");
  await expect(view.getByTestId("ncv-unsaved")).toBeVisible();
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  await view.getByTestId("wf-tab-runs").click();
  await expect(view.getByTestId("ncv-run-note")).toContainText("Blocked: 1 diagnostics");
  await view.getByTestId("wf-tab-design").click();
  // the diagnostic selects the offending node
  await diag.click();
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "tune/compare");

  // another consumer of `verified` is added (the right operand), and the left one reads the slot's current value
  await view.getByTestId("ncv-in-right").selectOption("verified");
  await view.getByTestId("ncv-in-left").selectOption("current");
  await valid(view);
  await expect(view.locator('[data-testid="dat-flow"][data-data="verified"][data-node="tune/compare"][data-port="right"]')).toHaveCount(1);
  await expect(view.locator('[data-testid="dat-flow"][data-data="verified"][data-node="tune/compare"][data-port="left"]')).toHaveCount(0);
  await expect(view.getByTestId("ncv-exec")).toHaveAttribute("data-blocked", "false");
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 2.");
  await expect(view).toHaveAttribute("data-saved", "2");
  s = await stored(call, LATENCY);
  expect(s.definition.revision).toBe(2);
  expect(s.definition.nodes.tune.nodes.compare.in).toEqual({ left: "current", right: "verified" });
  // the shared data id survived with its producer, its feedback and its publications
  expect(s.definition.nodes.tune.data.verified).toEqual({ type: "LatencyUs" });
  expect(s.definition.nodes.tune.nodes.measure.out.verified).toBe("verified");
  expect(s.definition.nodes.tune.slots.baseline.feedback).toEqual({ measure: "verified" });
  expect(s.definition.nodes.tune.publish.target_met).toEqual({ latency: "verified" });

  // a layout-only change keeps the revision
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-expand-all").click();
  await expect.poll(async () => (await stored(call, LATENCY)).layout?.data?.saved?.folded).toBe(false);
  s = await stored(call, LATENCY);
  expect(s.definition.revision).toBe(2);
  expect(s.revisions).toHaveLength(2);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- CAN-13
test("CAN-13: another run input leaves in round 1 on the same revision; a changed route is a new revision and old runs replay", async ({ page }) => {
  const { view, call, errs } = await install(page, LATENCY);
  const first = await startRun(view, call, LATENCY, "latency-default");
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  const second = await startRun(view, call, LATENCY, "latency-goal-76");
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  const runs = await Promise.all([first, second].map(async (r) => (await call("GET", `/workflows/runs/${r}`)).body));
  expect(runs.map((r) => [r.revision, r.status, r.exitReason])).toEqual([[1, "completed", "target_met"], [1, "completed", "target_met"]]);
  expect(runs[1].output.outputs.final).toBe(76);
  expect((await stored(call, LATENCY)).revisions).toHaveLength(1);

  // the goal 76 is met by the first measurement: one iteration, left through the exit
  await replay(view, second);
  await expect(view.locator('[data-testid="ncv-iteration"] option')).toHaveText(["1"]);
  await expect(view.getByTestId("ncv-rp-round")).toContainText("Iteration 1 of the Loop");
  await expect(view.getByTestId("ncv-rp-round")).toContainText("left through the exit target_met");
  await expect(value(view, "tune/verified")).toHaveText("= 76");
  await expect(value(view, "tune/met")).toHaveText("= true");
  await expect(route(view, "tune/route", "true")).toHaveAttribute("data-active", "true");
  await expect(op(view, "finish")).toHaveAttribute("data-state", "ran");
  await view.getByTestId("ncv-replay").selectOption("");

  // change the false route (it leaves instead of repeating) and publish: a new revision
  await selectNode(view, "tune/route");
  await view.getByTestId("ncv-route-kind-false").selectOption("exit");
  await expect(view.getByTestId("ncv-route-target-false")).toHaveValue("target_met");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-kind", "exit");
  await valid(view);
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 2.");
  await expect(view).toHaveAttribute("data-saved", "2");
  const s = await stored(call, LATENCY);
  expect(s.definition.revision).toBe(2);
  expect(s.definition.nodes.tune.nodes.route.next.false).toEqual({ exit: "target_met" });
  expect(s.revisions).toHaveLength(2);

  // the first run still replays on the revision it ran: its repeat is drawn, the graph is read-only
  await replay(view, first, 1);
  await expect(view.getByTestId("ncv-replay-banner")).toHaveAttribute("data-revision", "1");
  await expect(view.getByTestId("ncv-replay-banner")).toContainText("the run's own revision is shown");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-kind", "repeat");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-active", "true");
  await expect(value(view, "tune/verified")).toHaveText("= 76");
  await view.getByTestId("ncv-iteration").selectOption("2");
  await expect(value(view, "tune/verified")).toHaveText("= 69");
  expect((await call("GET", `/workflows/runs/${first}`)).body.definition.nodes.tune.nodes.route.next.false).toEqual({ repeat: "measure" });
  // out of the replay: revision 2 again
  await view.getByTestId("ncv-replay").selectOption("");
  await expect(route(view, "tune/route", "false")).toHaveAttribute("data-kind", "exit");
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- DAT-07
test("DAT-07: a collection stays one data node; a row is pinned in the layout and exposed through a projection task", async ({ page }) => {
  const WF = "counter-fold";
  const { view, call, errs } = await install(page, WF);
  await expect(view.getByTestId("dat-node")).toHaveCount(4);
  await expect(dat(view, "counters")).toHaveCount(1);
  const ports = await view.getByTestId("ncv-port").count();

  // the rows are listed in the data node's panel, not on the canvas
  await dat(view, "counters").locator("rect").click();
  const rows = view.getByTestId("ncv-rows");
  await expect(rows).toHaveAttribute("data-data", "counters");
  await expect(view.getByTestId("ncv-rows-count")).toContainText("100 rows keyed by id");
  await view.getByTestId("ncv-rows-filter").fill("c042");
  await expect(view.getByTestId("ncv-row")).toHaveCount(1);
  await view.locator('[data-testid="ncv-row"][data-row="c042"]').getByTestId("ncv-row-pin").click();
  await expect(view.getByTestId("ncv-pinned")).toContainText("c042");
  await expect(dat(view, "counters").getByTestId("dat-pinned")).toHaveText("📌 c042");
  await expect.poll(async () => (await stored(call, WF)).layout?.data?.counters?.pinned).toEqual(["c042"]);
  // pinning is layout only: no revision, no node, no port
  let s = await stored(call, WF);
  expect(s.definition.revision).toBe(1);
  expect(s.revisions).toHaveLength(1);
  expect(s.definition).toEqual(supplied("counter-fold.json"));
  await expect(view.getByTestId("dat-node")).toHaveCount(4);
  await expect(view.getByTestId("ncv-port")).toHaveCount(ports);
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);

  // a restricted field is refused by the server, and the refusal is shown
  await expect(view.getByTestId("ncv-expose-consumer")).toHaveValue("report.pinned");
  await view.getByTestId("ncv-rows-field").selectOption("audit");
  await view.getByTestId("ncv-expose-preview").click();
  await expect(view.getByTestId("ncv-expose-error")).toContainText("ACCESS_DENIED");
  await expect(view.getByTestId("ncv-expose-error")).toContainText("counters.audit is restricted");
  await expect(view.getByTestId("ncv-expose-commit")).toBeDisabled();
  const denied = await call("POST", `/workflows/${WF}/expose`, { source: "counters", field: "audit", row: "c042", consumer: "report.pinned", revision: 1, dryRun: true });
  expect(denied.status).toBe(403);
  expect(denied.body.error.code).toBe("ACCESS_DENIED");

  // expose the pinned row to the free port: a preview, then a commit saves revision 2 with a visible projection task
  await view.getByTestId("ncv-rows-field").selectOption("counters");
  await expect(view.getByTestId("ncv-expose-row")).toHaveValue("c042");
  await expect(view.getByTestId("ncv-expose-commit")).toBeDisabled();
  await view.getByTestId("ncv-expose-preview").click();
  await expect(view.getByTestId("ncv-expose-result")).toContainText("pick_c042");
  await expect(view.getByTestId("ncv-expose-result")).toContainText("report.pinned");
  expect((await stored(call, WF)).revisions).toHaveLength(1);
  await view.getByTestId("ncv-expose-commit").click();
  await expect(view.getByTestId("wf-msg")).toContainText("Revision 2: the row c042 of counters.counters is exposed to report.pinned");
  await expect(view).toHaveAttribute("data-saved", "2");
  await expect(op(view, "pick_c042")).toBeVisible();
  await expect(op(view, "pick_c042")).toHaveAttribute("data-kind", "task");
  await expect(port(view, "report", "pinned", "in")).toHaveAttribute("data-bound", "c042_counter");
  // still one data node for the collection, with its pin
  await expect(dat(view, "counters")).toHaveCount(1);
  await expect(dat(view, "counters").getByTestId("dat-pinned")).toHaveText("📌 c042");
  s = await stored(call, WF);
  expect(s.definition.revision).toBe(2);
  expect(s.definition.nodes.pick_c042.handler).toBe("lab.pick_counter");
  expect(s.definition.nodes.report.in.pinned).toBe("c042_counter");
  expect(Object.keys(s.definition.data).filter((k) => s.definition.data[k].type === "CounterSet")).toEqual(["counters"]);

  // the run reports the pinned counter
  const rid = await startRun(view, call, WF, "counters-100");
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  const run = (await call("GET", `/workflows/runs/${rid}`)).body;
  expect(run.revision).toBe(2);
  expect(run.output.outputs.counter.id).toBe("c042");
  await expect(view.getByTestId("dat-run-output")).toContainText("c042");
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- Open bound Skill
/** Select every node of the graph in turn; the paths of those whose inspector offers `Open bound Skill`. */
async function skillNodes(view: Locator): Promise<{ all: string[]; offered: string[] }> {
  const all = await view.getByTestId("dat-op").evaluateAll((els) => els.map((e) => e.getAttribute("data-node") ?? ""));
  const offered: string[] = [];
  for (const n of all) {
    await selectNode(view, n);
    if (await view.getByTestId("ncv-open-skill").count()) offered.push(n);
  }
  return { all, offered };
}
test("Open bound Skill is offered on the saved Agent node only, and never for an unsaved graph", async ({ page }) => {
  const { view, call, errs } = await install(page, "skill-editor-probe");
  let got = await skillNodes(view);
  expect(got.all.length).toBeGreaterThan(3);
  expect(got.offered).toEqual(["tune/measure"]);
  await selectNode(view, "tune/measure");
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "agent");
  await expect(view.getByTestId("ncv-open-skill")).toBeEnabled();
  await expect(view.getByTestId("ncv-skill-unresolved")).toHaveCount(0);

  // an unsaved edit: the binding of the graph on screen is not resolved
  await selectNode(view, "tune");
  await view.getByTestId("ncv-loop-max").fill("3");
  await expect(view.getByTestId("ncv-unsaved")).toBeVisible();
  await selectNode(view, "tune/measure");
  await expect(view.getByTestId("ncv-skill-unresolved")).toHaveText("unsaved graph: no resolved binding — save a revision to open the bound Skill");
  await expect(view.getByTestId("ncv-open-skill")).toHaveCount(0);
  got = await skillNodes(view);
  expect(got.offered).toEqual([]);
  // undone: the saved revision again
  await view.getByTestId("ncv-undo").click();
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  await selectNode(view, "tune/measure");
  await expect(view.getByTestId("ncv-open-skill")).toBeVisible();
  expect((await stored(call, "skill-editor-probe")).definition.revision).toBe(1);

  // a graph without an Agent node offers it nowhere
  await call("DELETE", `/workflows/${LATENCY}`);
  await page.getByTestId("wf-template").selectOption(LATENCY);
  await page.getByTestId("wf-install").click();
  await expect(view.getByTestId("wf-title")).toHaveText(LATENCY);
  await expect(view).toHaveAttribute("data-saved", "1");
  got = await skillNodes(view);
  expect(got.all).toEqual(["tune", "tune/measure", "tune/compare", "tune/route", "finish"]);
  expect(got.offered).toEqual([]);
  await expect(view.getByTestId("ncv-skill-unresolved")).toHaveCount(0);
  expect(errs).toEqual([]);
});
test("Open bound Skill on the Workflows canvas opens the workflow host's bound Skill of the saved node", async ({ page }) => {
  const { view, errs } = await install(page, "skill-editor-probe");
  const asked: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/skill-packages/bound")) asked.push(new URL(r.url()).pathname); });
  await selectNode(view, "tune/measure");
  await view.getByTestId("ncv-open-skill").click();
  const bound = page.locator('[data-testid="skp-view"][data-mode="bound"]');
  await expect(bound.getByTestId("skp-title")).toHaveText("fixture.measure_agent@1");
  const cell = (k: string) => bound.getByTestId(`skp-binding-${k}`).locator("td");
  await expect(cell("host")).toHaveText("local");
  await expect(cell("workflow")).toHaveText("skill-editor-probe");
  await expect(cell("revision")).toHaveText("1");
  await expect(cell("node")).toHaveText("tune / measure");
  expect(asked).toContain("/api/v1/skill-packages/bound");
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- undo, delete, zoom
test("undo and redo, the delete confirmation with what it takes along, zoom to selection and fit", async ({ page }) => {
  const { view, call, errs } = await install(page, LATENCY);
  const before = await stored(call, LATENCY);

  // deleting a producer first lists its consumers, the feedback and the result bindings
  await op(view, "tune/measure").locator("rect").first().click();
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "tune/measure");
  await page.keyboard.press("Delete");
  const panel = view.getByTestId("ncv-delete-panel");
  await expect(panel).toHaveAttribute("data-target", "tune/measure");
  await expect(panel).toContainText("verified");
  await expect(panel).toContainText("saved");
  await expect(panel.locator('[data-testid="ncv-impact-consumer"][data-node="tune/compare"][data-port="left"]')).toContainText("verified");
  await expect(panel.locator('[data-testid="ncv-impact-feedback"][data-node="tune"]')).toContainText("baseline");
  await expect(panel.getByTestId("ncv-impact-result")).toHaveCount(2);
  await expect(panel.getByTestId("ncv-impact-result").first()).toContainText("publish.target_met.latency");
  await expect(panel.getByTestId("ncv-impact-route").filter({ hasText: "tune/route.false" })).toHaveCount(1);
  await expect(panel.getByTestId("ncv-impact-route").filter({ hasText: "tune entry" })).toHaveCount(1);
  // cancelled: nothing changed
  await panel.getByTestId("ncv-delete-cancel").click();
  await expect(panel).toHaveCount(0);
  await expect(op(view, "tune/measure")).toBeVisible();
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  await expect(view.getByTestId("ncv-undo")).toBeDisabled();

  // confirmed: the node, its output data and those bindings go
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-delete").click();
  await view.getByTestId("ncv-delete-confirm").click();
  await expect(op(view, "tune/measure")).toHaveCount(0);
  await expect(dat(view, "tune/verified")).toHaveCount(0);
  await expect(dat(view, "tune/saved")).toHaveCount(0);
  await expect(view.locator('[data-testid="ncv-feedback"]')).toHaveCount(0);
  await expect(port(view, "tune/compare", "left", "in")).toHaveAttribute("data-bound", "");
  await expect(view.getByTestId("ncv-unsaved")).toBeVisible();
  await expect(diagnostics(view)).toHaveAttribute("data-state", "ready");
  expect(Number(await diagnostics(view).getAttribute("data-count"))).toBeGreaterThan(0);

  // undo / redo with the buttons
  await view.getByTestId("ncv-undo").click();
  await expect(op(view, "tune/measure")).toBeVisible();
  await expect(dat(view, "tune/verified")).toBeVisible();
  await expect(view.locator('[data-testid="ncv-feedback"]')).toHaveCount(1);
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  await view.getByTestId("ncv-redo").click();
  await expect(op(view, "tune/measure")).toHaveCount(0);
  // and with the keyboard, the canvas focused
  await op(view, "tune/compare").focus();
  await page.keyboard.press("Control+z");
  await expect(op(view, "tune/measure")).toBeVisible();
  await op(view, "tune/compare").focus();
  await page.keyboard.press("Control+Shift+z");
  await expect(op(view, "tune/measure")).toHaveCount(0);
  await op(view, "tune/compare").focus();
  await page.keyboard.press("Control+z");
  await expect(op(view, "tune/measure")).toBeVisible();
  await op(view, "tune/compare").focus();
  await page.keyboard.press("Control+y");
  await expect(op(view, "tune/measure")).toHaveCount(0);
  await view.getByTestId("ncv-undo").click();
  await expect(op(view, "tune/measure")).toBeVisible();
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  await view.getByTestId("wf-tab-json").click();
  expect(JSON.parse(await view.getByTestId("wf-json").inputValue())).toEqual(before.definition);
  await view.getByTestId("wf-tab-design").click();

  // deleting a data node lists its producer binding and its consumers too
  await selectData(view, "tune/verified");
  await view.getByTestId("ncv-data-delete").click();
  await expect(panel).toHaveAttribute("data-target", "data:tune/verified");
  await expect(panel.locator('[data-testid="ncv-impact-consumer"][data-node="tune/compare"]')).toHaveCount(1);
  await expect(panel.getByTestId("ncv-impact-feedback")).toHaveCount(1);
  await panel.getByTestId("ncv-delete-cancel").click();
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);

  // zoom to the selection, then fit the whole graph: the view is stored with the layout, never in the definition
  await selectNode(view, "finish");
  await expect(view.getByTestId("ncv-zoom")).toHaveText("100%");
  await view.getByTestId("ncv-zoom-sel").click();
  await expect(view.getByTestId("ncv-zoom")).not.toHaveText("100%");
  const box = view.getByTestId("ncv-box");
  const inView = async (l: Locator) => {
    const a = (await box.boundingBox())!, b = (await l.boundingBox())!;
    return b.x >= a.x - 1 && b.y >= a.y - 1 && b.x + b.width <= a.x + a.width + 1 && b.y + b.height <= a.y + a.height + 1;
  };
  await expect.poll(() => inView(op(view, "finish").locator("rect").first())).toBe(true);
  const zoomed = Number((await view.getByTestId("ncv-zoom").innerText()).replace("%", "")) / 100;
  await expect.poll(async () => (await stored(call, LATENCY)).layout?.view?.zoom).toBe(zoomed);
  await view.getByTestId("ncv-fit").click();
  await expect.poll(() => box.evaluate((b) => b.scrollWidth <= b.clientWidth + 1 && b.scrollHeight <= b.clientHeight + 1)).toBe(true);
  for (const n of ["tune", "finish"]) expect(await inView(op(view, n).locator("rect").first())).toBe(true);
  const fitted = Number((await view.getByTestId("ncv-zoom").innerText()).replace("%", "")) / 100;
  await expect.poll(async () => (await stored(call, LATENCY)).layout?.view?.zoom).toBe(fitted);
  await view.getByTestId("ncv-zoom-in").click();
  await expect(view.getByTestId("ncv-zoom")).toHaveText(`${Math.round((fitted + 0.1) * 100)}%`);
  const after = await stored(call, LATENCY);
  expect(after.definition).toEqual(before.definition);
  expect(after.revisions).toHaveLength(1);
  await expect(view.getByTestId("ncv-unsaved")).toHaveCount(0);
  expect(errs).toEqual([]);
});
