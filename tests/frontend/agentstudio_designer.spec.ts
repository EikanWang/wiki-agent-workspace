/** Agent Studio Designer (handoff Designer.md §1): one workspace per workflow — the design bar and the run bar, the
 * definitions on the left, the shared native canvas kept mounted in the centre and the resizable dock below. Every
 * graph is drawn from a blank project through the palette and the inspector; each step is confirmed through the API.
 *
 * Each test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, dat, freeze, input, latest, login, op, place, port, route, selectData, selectNode, skill } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const defOf = async (call: Call, store: string, wf: Locator) => (await call("GET", `/studio/stores/${store}/definitions/${await wf.getAttribute("data-definition")}`)).body;
const diagnostics = (wf: Locator) => wf.getByTestId("ncv-diagnostics");
async function valid(wf: Locator) {
  await expect(diagnostics(wf)).toHaveAttribute("data-state", "ready");
  await expect(diagnostics(wf)).toHaveAttribute("data-count", "0");
}
/** Open the project's workflow from the component list. */
async function openItem(view: Locator, kind: string, name: string) {
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="${kind}"][data-name="${name}"]`).click();
}
async function launch(wf: Locator, values: Record<string, string>, mode: "normal" | "debug" = "normal") {
  await wf.getByTestId(mode === "debug" ? "as-d-debug" : "as-d-run").click();
  const dialog = wf.getByTestId("as-launch-dialog");
  await expect(dialog).toBeVisible();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue(mode);
  for (const [k, v] of Object.entries(values)) await wf.locator(`[data-testid="as-run-input"][data-port="${k}"]`).fill(v);
  await wf.getByTestId("as-launch-go").click();
  await expect(dialog).toHaveCount(0);
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
}

/** Draw `a`, `b` -> Sum (add) -> End (a Value End) on a blank workflow; Sum's right operand is left unbound. */
async function drawIncomplete(page: Page, view: Locator): Promise<Locator> {
  const wf = await create(view, "workflow", "Sum");
  await expect(wf).toHaveAttribute("data-draft", "true");
  await expect(wf.getByTestId("ncv-empty")).toBeVisible();
  await input(wf, "a");
  await input(wf, "b");
  await place(page, wf, "core.add@1", "Sum");
  await expect(dat(wf, "value")).toBeVisible();
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-in-value").selectOption("value");
  await selectNode(wf, "Sum");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await expect(route(wf, "Sum", "done")).toHaveAttribute("data-to", "End");
  return wf;
}

test("Agent Studio Designer: an incomplete draft is saved and reopened, blocked from running, completed by keyboard, frozen and run on the same canvas", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dz-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await drawIncomplete(page, view);
  // the design bar: project, root, draft generation, unsaved state and the actions
  const bar = wf.getByTestId("as-design-bar");
  await expect(page.getByTestId("as-picker-project").locator("option:checked")).toHaveText("Blank");
  await expect(bar.getByTestId("as-title")).toHaveText("Sum");
  for (const id of ["as-d-new", "as-d-open", "as-d-undo", "as-d-redo", "as-d-save", "as-d-validate", "as-d-freeze", "as-d-run", "as-d-debug"]) await expect(bar.getByTestId(id)).toBeVisible();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("unsaved changes");
  await expect(wf).toHaveAttribute("data-unsaved", "true");

  // the missing operand is a diagnostic at its port: Freeze and Run are blocked
  await wf.getByTestId("as-d-validate").click();
  const diag = wf.locator('[data-testid="as-d-diagnostic"][data-node="Sum"][data-port="right"]');
  await expect(diag).toHaveAttribute("data-code", "missing_port");
  await expect(diagnostics(wf)).toHaveAttribute("data-count", "1");
  await expect(port(wf, "Sum", "right", "in")).toHaveAttribute("data-bad", "true");
  await expect(bar.getByTestId("as-d-freeze")).toBeDisabled();
  await expect(bar.getByTestId("as-d-run")).toBeDisabled();
  await expect(bar.getByTestId("as-d-debug")).toBeDisabled();
  await bar.getByTestId("as-d-validate").click();
  await expect(bar.getByTestId("as-msg")).toHaveText("1 diagnostics");
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "diagnostics");
  await expect(wf.locator('[data-testid="as-d-diagnostic"][data-node="Sum"][data-port="right"]')).toBeVisible();

  // Save draft: the incomplete draft is stored with its generation
  await bar.getByTestId("as-d-save").click();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  let def = await defOf(call, store, wf);
  expect(def.revisions).toEqual([]);
  const gen = def.draft.generation as number;
  expect(gen).toBeGreaterThan(0);
  await expect(bar.getByTestId("as-d-generation")).toHaveAttribute("data-generation", String(gen));
  await expect(bar.getByTestId("as-d-generation")).toHaveText(`draft generation ${gen}`);
  expect(def.draft.body.nodes.Sum.in).toEqual({ left: "a" });
  // and no run can start: there is no revision, and the store refuses a draft
  const refused = await call("POST", `/studio/stores/${store}/runs`, { project, revision: def.draft.draft, inputs: {}, requestId: `r-${Date.now()}` });
  expect(refused.status).toBeGreaterThanOrEqual(400);
  await wf.getByTestId("as-tab-runs").click();
  await expect(wf.getByTestId("as-launch-panel")).toContainText("Freeze the workflow first");

  // reload and reopen: the draft and its diagnostic are still there
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await openItem(view, "workflow", "Sum");
  await expect(wf).toHaveAttribute("data-draft", "true");
  // the design bar says it (no second draft banner from the canvas)
  await expect(wf.getByTestId("wf-draft-banner")).toHaveCount(0);
  await expect(wf.getByTestId("as-d-generation")).toHaveAttribute("data-generation", String(gen));
  // the dock's diagnostic selects the node
  await wf.getByTestId("as-tab-diagnostics").click();
  await expect(wf.locator('[data-testid="as-d-diagnostic"][data-node="Sum"][data-port="right"]')).toBeVisible();
  await wf.locator('[data-testid="as-d-diagnostic"][data-node="Sum"]').getByTestId("as-d-diagnostic-go").click();
  const inspector = wf.getByTestId("ncv-node-inspector");
  await expect(inspector).toHaveAttribute("data-node", "Sum");

  // the three views keep the selection and never change the draft
  for (const m of ["data", "control", "combined"]) {
    await wf.getByTestId(`ncv-mode-${m}`).click();
    await expect(wf.getByTestId("dat-graph")).toHaveAttribute("data-mode", m);
    await expect(inspector).toHaveAttribute("data-node", "Sum");
  }
  expect((await defOf(call, store, wf)).draft.body).toEqual(def.draft.body);

  // complete the port with the keyboard only
  const right = wf.getByTestId("ncv-in-right");
  await right.focus();
  for (let i = 0; i < 8 && (await right.inputValue()) !== "b"; i++) await page.keyboard.press("ArrowDown");
  await expect(right).toHaveValue("b");
  await valid(wf);
  await expect(port(wf, "Sum", "right", "in")).toHaveAttribute("data-bound", "b");
  // undo and redo keep the selection (each arrow key was one edit: unbound -> a -> b)
  for (const was of ["a", ""]) {
    await wf.getByTestId("as-d-undo").click();
    await expect(port(wf, "Sum", "right", "in")).toHaveAttribute("data-bound", was);
    await expect(inspector).toHaveAttribute("data-node", "Sum");
  }
  for (const now of ["a", "b"]) {
    await wf.getByTestId("as-d-redo").click();
    await expect(port(wf, "Sum", "right", "in")).toHaveAttribute("data-bound", now);
  }
  await expect(inspector).toHaveAttribute("data-node", "Sum");
  await valid(wf);
  await expect(wf.getByTestId("as-d-diagnostic")).toHaveCount(0);
  await wf.getByTestId("as-tab-diagnostics").click();
  await expect(wf.getByTestId("as-d-diagnostics")).toContainText("none: the graph is valid");

  // Freeze, then Run on the frozen revision: the run is shown on the same canvas
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await expect(wf).toHaveAttribute("data-draft", "false");
  def = await defOf(call, store, wf);
  expect(def.revisions).toHaveLength(1);
  expect(def.body.nodes.Sum.in).toEqual({ left: "a", right: "b" });
  const canvas = await wf.getByTestId("as-d-canvas").elementHandle();
  await launch(wf, { a: "3", b: "4" });
  const run = wf.getByTestId("as-run");
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(run.getByTestId("as-run-outputs")).toContainText('"value": 7');
  const runBar = wf.getByTestId("as-run-bar");
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(runBar).toHaveAttribute("data-run", (await run.getAttribute("data-run"))!);
  await expect(runBar.getByTestId("as-r-revision")).toHaveText("revision 1 (pinned)");
  await expect(runBar.getByTestId("as-r-state")).toHaveText("completed");
  await expect(runBar.getByTestId("as-r-verdict")).toHaveText("no checks");
  for (const id of ["as-r-into", "as-r-over", "as-r-out", "as-r-continue", "as-r-stop"]) await expect(runBar.getByTestId(id)).toBeDisabled();
  await expect(runBar.getByTestId("as-r-follow")).toBeChecked();
  await expect(wf.getByTestId("ncv-replay-banner")).toContainText("read-only");
  // the canvas element is the same one (kept mounted), the left column lists the run's invocations
  expect(await canvas!.evaluate((el) => el.isConnected)).toBe(true);
  await expect(wf.getByTestId("as-d-invocations")).toBeVisible();
  const server = (await call("GET", `/studio/stores/${store}/runs/${await run.getAttribute("data-run")}`)).body;
  expect(server).toMatchObject({ status: "completed", revision: def.revision, outputs: { outputs: { value: 7 } } });
  // back to design: the selection is where it was
  await runBar.getByTestId("as-r-design").click();
  await expect(wf).toHaveAttribute("data-selection", "design");
  await expect(inspector).toHaveAttribute("data-node", "Sum");
  expect(await canvas!.evaluate((el) => el.isConnected)).toBe(true);
  expect(errs).toEqual([]);
});

/** `a` and `b` read by two operations (Sum and Max), both results into a Pair End; Sum -> Max -> End. */
async function drawShared(page: Page, view: Locator): Promise<Locator> {
  const wf = await create(view, "workflow", "Shared");
  await input(wf, "a");
  await input(wf, "b");
  await place(page, wf, "core.add@1", "Sum");
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await place(page, wf, "core.max@1", "Max");
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await place(page, wf, "core.pair-end@1", "End");
  await wf.getByTestId("ncv-in-left").selectOption("value");
  await wf.getByTestId("ncv-in-taken").selectOption("value_2");
  for (const [from, to] of [["Sum", "Max"], ["Max", "End"]]) {
    await selectNode(wf, from);
    await wf.getByTestId("ncv-route-kind-done").selectOption("node");
    await wf.getByTestId("ncv-route-target-done").selectOption(to);
    await expect(route(wf, from, "done")).toHaveAttribute("data-to", to);
  }
  await valid(wf);
  return wf;
}

test("Agent Studio Designer: one shared value feeds two readers in every view; a disconnected reader blocks; layout-only changes keep the revision; the workspace is restored on return", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dv-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const wf = await drawShared(page, view);
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  const r1 = await defOf(call, store, wf);
  expect(r1.body.nodes.Sum.in).toEqual({ left: "a", right: "b" });
  expect(r1.body.nodes.Max.in).toEqual({ left: "a", right: "b" });

  // VIS-01: one data node, two reader connectors; selecting it highlights the readers and nothing else
  await expect(dat(wf, "a")).toHaveCount(1);
  await selectData(wf, "a");
  const inspector = wf.getByTestId("ncv-data-inspector");
  const readers = wf.locator('[data-testid="dat-flow"][data-data="a"][data-dir="in"]');
  await expect(readers).toHaveCount(2);
  await expect(wf.locator('[data-testid="ncv-data-consumer"][data-node="Sum"]')).toHaveCount(1);
  await expect(wf.locator('[data-testid="ncv-data-consumer"][data-node="Max"]')).toHaveCount(1);
  await expect(op(wf, "Sum")).toHaveAttribute("data-hl", "true");
  await expect(op(wf, "Max")).toHaveAttribute("data-hl", "true");
  await expect(op(wf, "End")).toHaveAttribute("data-hl", "false");
  await expect(wf.locator('[data-testid="dat-route"][data-to="a"]')).toHaveCount(0);
  for (const m of ["data", "control", "combined"]) {
    await wf.getByTestId(`ncv-mode-${m}`).click();
    await expect(wf.getByTestId("dat-graph")).toHaveAttribute("data-mode", m);
    if (m !== "control") await expect(readers).toHaveCount(2);
    await expect(inspector).toHaveAttribute("data-data", "a");
  }
  // view changes are layout only: no draft, the same revision
  await expect(wf).toHaveAttribute("data-draft", "false");
  await expect(wf.getByTestId("as-d-unsaved")).toHaveText("saved");
  let now = await defOf(call, store, wf);
  expect(now.draft).toBeNull();
  expect(now.revisions).toHaveLength(1);
  expect(now.body).toEqual(r1.body);

  // a run: `a` has one value version, read by both operations
  await launch(wf, { a: "3", b: "4" });
  const run = wf.getByTestId("as-run");
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(run.getByTestId("as-run-outputs")).toContainText('"left": 7');
  await expect(run.getByTestId("as-run-outputs")).toContainText('"taken": 4');
  const rid = (await run.getAttribute("data-run"))!;
  const data = (await call("GET", `/studio/stores/${store}/runs/${rid}/data`)).body;
  const versions = (data.versions ?? data.data ?? data) as { data: string; consumers: { node: string; port: string }[] }[];
  const a = versions.filter((v) => v.data === "a");
  expect(a).toHaveLength(1);
  expect(a[0].consumers.map((c) => `${c.node}.${c.port}`).sort()).toEqual(["Max.left", "Sum.left"]);
  await wf.getByTestId("as-r-design").click();

  // CAN-08: disconnect one reader of `a`: only that link goes, the identity stays, the required input blocks
  await selectData(wf, "a");
  await wf.locator('[data-testid="ncv-data-consumer"][data-node="Max"][data-port="left"]').getByTestId("ncv-disconnect").click();
  await expect(wf.getByTestId("ncv-notice")).toContainText("only this link was removed");
  await expect(wf.locator('[data-testid="ncv-data-consumer"][data-node="Max"]')).toHaveCount(0);
  await expect(wf.locator('[data-testid="ncv-data-consumer"][data-node="Sum"]')).toHaveCount(1);
  await expect(dat(wf, "a")).toBeVisible();
  await wf.getByTestId("as-d-validate").click();
  const diag = wf.locator('[data-testid="as-d-diagnostic"][data-node="Max"][data-port="left"]');
  await expect(diag).toHaveAttribute("data-code", "missing_port");
  await expect(port(wf, "Max", "left", "in")).toHaveAttribute("data-bad", "true");
  await expect(wf.getByTestId("as-d-freeze")).toBeDisabled();
  await expect(wf.getByTestId("ncv-exec")).toHaveAttribute("data-blocked", "true");
  await diag.getByTestId("as-d-diagnostic-go").click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Max");
  // the reader is added back: the working copy is revision 1 again, so there is nothing to freeze
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await valid(wf);
  await expect(wf.locator('[data-testid="dat-flow"][data-data="a"][data-node="Max"][data-port="left"]')).toHaveCount(1);
  await expect(wf).toHaveAttribute("data-unsaved", "false");
  await expect(wf.getByTestId("as-d-freeze")).toBeDisabled();
  await expect(wf).toHaveAttribute("data-saved", "1");
  now = await defOf(call, store, wf);
  expect(now.revisions).toHaveLength(1);
  expect(now.revision).toBe(r1.revision);
  expect(now.draft).toBeNull();

  // folding and zoom are layout only: kept across a reload, the revision unchanged
  await wf.getByTestId("ncv-mode-control").click();
  await wf.getByTestId("as-more").click();
  await wf.getByTestId("ncv-fold-all").click();
  await expect(op(wf, "Sum").locator('[data-testid="ncv-folded"][data-data="value"]')).toHaveCount(1);
  await expect(dat(wf, "value")).toHaveCount(0);
  // the canvas may have fitted the graph when it opened: zoom in two steps from there
  const zoomed = `${parseInt((await wf.getByTestId("ncv-zoom").textContent())!, 10) + 20}%`;
  await wf.getByTestId("ncv-zoom-in").click();
  await wf.getByTestId("ncv-zoom-in").click();
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await expect(wf).toHaveAttribute("data-draft", "false");

  // the workspace on return: select Max, open the runs dock taller, focus Max, leave for another component, come back
  await selectNode(wf, "Max");
  await wf.getByTestId("as-tab-runs").click();
  const dock = wf.getByTestId("as-dock");
  const h0 = Number(await dock.getAttribute("data-height"));
  await wf.getByTestId("as-dock-resize").focus();
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("ArrowUp");
  await expect(dock).toHaveAttribute("data-height", String(h0 + 80));
  await op(wf, "Max").focus();
  const model = await create(view, "model", "Other");
  await expect(wf).toBeHidden();
  await expect(model).toBeVisible();
  await openItem(view, "workflow", "Shared");
  await expect(wf).toBeVisible();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Max");
  await expect(dock).toHaveAttribute("data-tab", "runs");
  await expect(dock).toHaveAttribute("data-height", String(h0 + 80));
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await expect(wf.getByTestId("dat-graph")).toHaveAttribute("data-mode", "control");
  await expect(op(wf, "Max")).toBeFocused();

  // a reload: the layout-only changes are still there, the revision is the same
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await openItem(view, "workflow", "Shared");
  await expect(wf.getByTestId("dat-graph")).toHaveAttribute("data-mode", "control");
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await expect(op(wf, "Sum").locator('[data-testid="ncv-folded"][data-data="value"]')).toHaveCount(1);
  await expect(wf).toHaveAttribute("data-saved", "1");
  now = await defOf(call, store, wf);
  expect(now.revisions).toHaveLength(1);
  expect(now.body).toEqual(r1.body);
  expect(errs).toEqual([]);
});

test("Agent Studio Designer: a debug run holds at a breakpoint and is continued from the run bar; the step modes the server does not offer stay disabled", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dd-${Date.now().toString(36)}`;
  const { view } = await blankProject(page, store);
  const wf = await drawShared(page, view);
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await wf.getByTestId("as-d-debug").click();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue("debug");
  await wf.getByTestId("as-run-rule-site").selectOption("Max");
  await wf.getByTestId("as-run-rule-add").click();
  await expect(wf.locator('[data-testid="as-run-rule"][data-site="Max"]')).toHaveAttribute("data-kind", "break");
  await wf.locator('[data-testid="as-run-input"][data-port="a"]').fill("2");
  await wf.locator('[data-testid="as-run-input"][data-port="b"]').fill("9");
  await wf.getByTestId("as-launch-go").click();
  const bar = wf.getByTestId("as-run-bar");
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(bar.getByTestId("as-r-state")).toHaveText(/held at Max/, { timeout: 20000 });
  const health = (await call("GET", "/studio/health")).body;
  const offered: string[] = health?.debugger?.stepModes ?? [];
  const held = (await call("GET", `/studio/stores/${store}/runs/${(await bar.getAttribute("data-run"))!}`)).body.gate;
  for (const m of ["into", "over", "out"]) {
    // a mode the server offers is enabled unless this gate refuses it (Out at a root activation)
    if (offered.includes(m) && held.modes?.[m] !== false) await expect(bar.getByTestId(`as-r-${m}`)).toBeEnabled();
    else await expect(bar.getByTestId(`as-r-${m}`)).toBeDisabled();
  }
  await expect(bar.getByTestId("as-r-continue")).toBeEnabled();
  await expect(bar.getByTestId("as-r-stop")).toBeEnabled();
  const rid = (await bar.getAttribute("data-run"))!;
  expect((await call("GET", `/studio/stores/${store}/runs/${rid}`)).body.gate).toMatchObject({ site: "Max" });
  await bar.getByTestId("as-r-continue").click();
  await expect(bar.getByTestId("as-r-state")).toHaveText("completed", { timeout: 20000 });
  await expect(bar.getByTestId("as-r-continue")).toBeDisabled();
  await expect(bar.getByTestId("as-r-stop")).toBeDisabled();
  const server = (await call("GET", `/studio/stores/${store}/runs/${rid}`)).body;
  expect(server).toMatchObject({ status: "completed", outputs: { outputs: { left: 11, taken: 9 } } });
  // Stop on a second held run ends it
  // the dialog starts from the last launch's settings: its inputs and its breakpoint
  await bar.getByTestId("as-r-design").click();
  await wf.getByTestId("as-d-debug").click();
  await expect(wf.locator('[data-testid="as-launch-field"][data-field="a"] [data-testid="as-launch-frozen"]')).toHaveText("2");
  await expect(wf.locator('[data-testid="as-run-rule"][data-site="Max"]')).toHaveCount(1);
  await wf.getByTestId("as-launch-go").click();
  await expect(bar.getByTestId("as-r-state")).toHaveText(/held at Max/, { timeout: 20000 });
  const second = (await bar.getAttribute("data-run"))!;
  expect(second).not.toBe(rid);
  await bar.getByTestId("as-r-stop").click();
  await expect(bar.getByTestId("as-r-state")).not.toHaveText(/held/, { timeout: 20000 });
  const stopped = (await call("GET", `/studio/stores/${store}/runs/${second}`)).body;
  expect(["cancelled", "stopped", "failed"]).toContain(stopped.status);
  expect(errs).toEqual([]);
});

const TAKE_SKILL = `---
name: take-width
description: Take up to width from remaining.
parameters: [remaining, width]
requires:
  nonnegative: "remaining >= 0"
  positive: "width > 0"
outputs:
  taken: "min(remaining, width)"
  left: "remaining - min(remaining, width)"
---
# Take width

Return \`taken = min(remaining, width)\` and \`left = remaining - taken\`.
`;

test("Agent Studio Designer: A1 — a placed leaf Agent shows its exact pins in the inspector; a new Skill, Role and Model are bound through Open bound component and pinned at the site; the run takes 3 and leaves 2 with outcome done", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `da-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  // the leaf: an Agent with named Integer ports remaining, width -> left, taken and the outcome done
  await skill(view, "Take skill", "take-width", TAKE_SKILL);
  let ed = await create(view, "model", "Take model");
  await ed.getByTestId("as-model-provider").selectOption("provider.expr@1");
  await freeze(ed);
  ed = await create(view, "agent", "Take");
  for (const [side, ports] of [["inputs", { remaining: "Integer", width: "Integer" }], ["outputs", { left: "Integer", taken: "Integer" }]] as const) {
    for (const [p, t] of Object.entries(ports)) {
      await ed.getByTestId(`as-agent-${side}-name`).fill(p);
      await ed.getByTestId(`as-agent-${side}-type`).selectOption(t);
      await ed.getByTestId(`as-agent-${side}-add`).click();
    }
  }
  await ed.getByTestId("as-agent-outcome-name").fill("done");
  await ed.getByTestId("as-agent-outcome-add").click();
  await ed.getByTestId("as-agent-instructions").fill("Take.");
  await ed.getByTestId("as-agent-model").selectOption({ label: "Take model · r1" });
  await ed.getByTestId("as-agent-skill").selectOption({ label: "Take skill · r1" });
  await freeze(ed);
  // the new components the site will be bound to
  await skill(view, "Fresh skill", "take-width", TAKE_SKILL);
  ed = await create(view, "model", "Fresh model");
  await ed.getByTestId("as-model-provider").selectOption("provider.expr@1");
  await ed.locator('[data-testid="as-model-setting"][data-name="seed"]').getByTestId("as-model-setting-value").fill("7");
  await freeze(ed);
  ed = await create(view, "role", "Taker");
  await ed.getByTestId("as-role-title").fill("Taker");
  await freeze(ed);
  let items = await catalog(call, store, project);
  const a1 = latest(items, "Take");

  // This Designer was mounted before Library froze the Agent. It can now place that revision.
  await view.getByTestId("as-tab-designer").click();
  const take = view.locator('[data-testid="ncv-def"][data-name="Take"]');
  await expect(take.getByTestId("ncv-def-meta")).toContainText("r1");
  await expect(take.getByRole("button", { name: /place/i })).toBeEnabled();

  // remaining, width -> A (the Agent) -> End (a pure End of left and taken)
  const wf = await create(view, "workflow", "Take once");
  await input(wf, "remaining");
  await input(wf, "width");
  await place(page, wf, `agent.${a1}`, "A");
  await wf.getByTestId("ncv-in-remaining").selectOption("remaining");
  await wf.getByTestId("ncv-in-width").selectOption("width");
  await place(page, wf, "core.pair-end@1", "End");
  await wf.getByTestId("ncv-in-left").selectOption("left");
  await wf.getByTestId("ncv-in-taken").selectOption("taken");
  await selectNode(wf, "A");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");

  // the inspector tells the definition from the site, and shows the exact versions it resolves
  await wf.getByRole("button", { name: "Bindings", exact: true }).click();
  await expect(wf.getByText("Agent bindings", { exact: true })).toBeFocused();
  const bound = wf.getByTestId("as-d-bound");
  const pin = (site: string) => bound.locator(`[data-testid="as-d-bound-pin"][data-site="${site}"]`);
  await expect(bound).toHaveAttribute("data-revision", a1);
  await expect(pin("skill")).toContainText("Take skill · r1");
  await expect(pin("model")).toContainText("Take model · r1");
  await expect(pin("role")).toContainText("—");
  await expect(bound.getByTestId("as-d-bound-inputs")).toHaveText("remaining: Integer, width: Integer");
  await expect(bound.getByTestId("as-d-bound-outputs")).toHaveText("left: Integer, taken: Integer");
  await expect(bound.getByTestId("as-d-bound-outcomes")).toHaveText("done");
  await expect(bound.getByTestId("as-d-bound-repin")).toHaveCount(0);

  // Open bound component: the Agent's form in the dock; bind the new Skill, Role and Model and freeze revision 2
  await bound.getByTestId("as-d-bound-open").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "component");
  const form = wf.getByTestId("as-editor");
  await expect(form).toHaveAttribute("data-kind", "agent");
  await expect(form.getByTestId("as-title")).toHaveText("Take");
  await form.getByTestId("as-agent-skill").selectOption({ label: "Fresh skill · r1" });
  await form.getByTestId("as-agent-model").selectOption({ label: "Fresh model · r1" });
  await form.getByTestId("as-agent-role").selectOption({ label: "Taker · r1" });
  await freeze(form, 2);
  // the site still pins revision 1 until the author pins the new one here
  await expect(bound).toHaveAttribute("data-revision", a1);
  await bound.getByTestId("as-d-bound-repin").click();
  items = await catalog(call, store, project);
  const a2 = latest(items, "Take");
  await expect(bound).toHaveAttribute("data-revision", a2);
  await expect(pin("skill")).toContainText("Fresh skill · r1");
  await expect(pin("model")).toContainText("Fresh model · r1");
  await expect(pin("role")).toContainText("Taker · r1");
  await expect(pin("role")).toHaveAttribute("data-revision", latest(items, "Taker"));
  await valid(wf);
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  const def = await defOf(call, store, wf);
  expect(def.body.nodes.A).toMatchObject({ kind: "agent", handler: `agent.${a2}`, in: { remaining: "remaining", width: "width" }, next: { done: { node: "End" } } });
  expect((await call("GET", `/studio/stores/${store}/revisions/${a2}`)).body.body).toMatchObject(
    { skill: latest(items, "Fresh skill"), model: latest(items, "Fresh model"), role: latest(items, "Taker") });

  // the run: taken = min(5, 3) = 3, left = 2, through the outcome done to the End
  await launch(wf, { remaining: "5", width: "3" });
  const run = wf.getByTestId("as-run");
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  const server = (await call("GET", `/studio/stores/${store}/runs/${await run.getAttribute("data-run")}`)).body;
  expect(server).toMatchObject({ status: "completed", outputs: { status: "completed", outputs: { left: 2, taken: 3 } } });
  // a width of zero breaks the Skill's precondition: the run fails at A, nothing is taken
  await expect(wf).toHaveAttribute("data-selection", "run");
  await wf.getByTestId("as-launch-run").click();  // Runs & history → Run… while a run is shown
  await wf.getByTestId("as-launch-from").selectOption("blank");
  await wf.locator('[data-testid="as-run-input"][data-port="remaining"]').fill("5");
  await wf.locator('[data-testid="as-run-input"][data-port="width"]').fill("0");
  const prev = await run.getAttribute("data-run");
  await wf.getByTestId("as-launch-go").click();
  await expect(run).not.toHaveAttribute("data-run", prev!);
  await expect(run).toHaveAttribute("data-status", "failed", { timeout: 20000 });
  expect(errs).toEqual([]);
});
