/** Agent Studio composition in the Designer (StudioComposition.tsx mounted by StudioDesigner.tsx): an Agent leaf of
 * the canvas is converted into a child workflow, the child opens in a child tab of the Designer, Undo and Redo walk the
 * conversion on the canvas, and the call site adopts a newer child revision and is rolled back. Every step is
 * confirmed through the API.
 *
 * Each test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, dat, freeze, input, latest, login, op, place, rename, route, selectData, selectNode, skill, stencil, designerCanvas } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const SKILL = `---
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

Take at most width from remaining.
`;

/** The outer Designer of the view: the canvas, the design bar and the dock (a child opened in a child tab is a second
    Designer inside it, so every locator is scoped to the outer one's own parts). */
function designer(view: Locator) {
  const wf = view.getByTestId("as-workflow").first();
  return { wf, bar: wf.getByTestId("as-design-bar").first(), cv: designerCanvas(wf), dock: wf.getByTestId("as-dock").first() };
}
const draftOf = async (call: Call, store: string, def: string) => (await call("GET", `/studio/stores/${store}/definitions/${def}`)).body;
async function valid(wf: Locator) {
  await expect(wf.getByTestId("ncv-diagnostics").first()).toHaveAttribute("data-state", "ready");
  await expect(wf.getByTestId("ncv-diagnostics").first()).toHaveAttribute("data-count", "0");
}
/** A literal Integer data node `name` = `value` that nothing reads. */
async function literal(cv: Locator, name: string, value: string) {
  await stencil(cv, "data").click();
  await rename(cv, "ncv-data-name", name);
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", name);
  await cv.getByTestId("ncv-data-type").selectOption("Integer");
  await cv.getByTestId("ncv-data-origin").selectOption("literal");
  await cv.getByTestId("ncv-data-literal").fill(value);
  await cv.getByTestId("ncv-data-literal").press("Enter");
}
/** Launch revision `n` of the outer Designer's workflow and wait for the run to complete. */
async function runOnce(call: Call, store: string, d: ReturnType<typeof designer>, n: number) {
  await d.wf.getByTestId("as-tab-runs").first().click();
  const runs = d.dock.getByTestId("as-runs").filter({ visible: true });
  const run = runs.getByTestId("as-run");
  const before = (await run.count()) ? await run.getAttribute("data-run") : null;
  await d.bar.getByTestId("as-d-run").click();
  const launch = d.bar.page().getByTestId("as-launch-dialog");
  await launch.getByTestId("as-launch-from").selectOption("blank");  // not the last launch's versions
  await launch.getByTestId("as-run-revision").selectOption(String(n));
  await launch.locator('[data-testid="as-run-input"][data-port="remaining"]').fill("5");
  await launch.locator('[data-testid="as-run-input"][data-port="width"]').fill("3");
  await launch.getByTestId("as-launch-go").click();
  await expect(launch).toHaveCount(0);
  await expect(d.dock).toHaveAttribute("data-tab", "runs");
  if (before) await expect(run).not.toHaveAttribute("data-run", before);
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  const r = (await call("GET", `/studio/stores/${store}/runs/${await run.getAttribute("data-run")}`)).body;
  // the selected run is shown on the canvas: back to the design
  await d.wf.getByTestId("as-run-bar").first().getByTestId("as-r-design").click();
  await expect(d.bar).toBeVisible();
  return r;
}

/** A run's public outcome and values (its data ids are the run's own). */
const result = (r: { status: string; outputs: { status: string; outputs: unknown } }) => ({ status: r.status, outcome: r.outputs.status, outputs: r.outputs.outputs });

async function takeAgent(view: Locator, call: Call, store: string, project: string) {
  await skill(view, "Take skill", "take-width", SKILL);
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
  return latest(await catalog(call, store, project), "Take");
}

test("Agent Studio composition: an Agent leaf is converted on the canvas, its child opens in the same workspace with the Agent as entry, Undo and Redo restore the node, selection, viewport and wires, and the call site adopts the next child revision and is rolled back by a new caller revision", async ({ page }) => {
  test.setTimeout(240000);
  const { call, errs } = await login(page);
  const store = `cv-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const agent = await takeAgent(view, call, store, project);

  // remaining, width -> A (the Agent leaf) -> End (a pair End of left and taken), frozen as revision 1 and run
  await create(view, "workflow", "Take once");
  const d = designer(view);
  const { cv, bar, dock } = d;
  const caller = (await d.wf.getAttribute("data-definition"))!;
  await input(cv, "remaining");
  await input(cv, "width");
  await place(page, cv, `agent.${agent}`, "A");
  await cv.getByTestId("ncv-in-remaining").selectOption("remaining");
  await cv.getByTestId("ncv-in-width").selectOption("width");
  await place(page, cv, "core.pair-end@1", "End");
  await cv.getByTestId("ncv-in-left").selectOption("left");
  await cv.getByTestId("ncv-in-taken").selectOption("taken");
  await selectNode(cv, "A");
  await cv.getByTestId("ncv-route-kind-done").selectOption("node");
  await cv.getByTestId("ncv-route-target-done").selectOption("End");
  await valid(d.wf);
  await bar.getByTestId("as-d-freeze").click();
  await expect(d.wf).toHaveAttribute("data-saved", "1");
  const leafRun = await runOnce(call, store, d, 1);
  expect(leafRun).toMatchObject({ status: "completed", outputs: { status: "completed", outputs: { left: 2, taken: 3 } } });

  // the viewport and a saved draft with an unrelated edit (a literal nothing reads)
  // the canvas may have fitted the graph when it opened: zoom in three steps from there, so the graph is not wholly in
  // view (a graph wholly in view that grows out of it is fitted again, which is not what this test is about)
  const zoomed = `${parseInt((await cv.getByTestId("ncv-zoom").textContent())!, 10) + 30}%`;
  for (let i = 0; i < 3; i++) await cv.getByTestId("ncv-zoom-in").click();
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await literal(cv, "spare", "1");
  await bar.getByTestId("as-d-save").click();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  let v = await draftOf(call, store, caller);
  const gen = v.draft.generation;
  expect(v.draft.body.nodes.A).toMatchObject({ kind: "agent", handler: `agent.${agent}` });

  // a failed conversion (the child's name is taken) leaves no partial change: no definition, the same draft
  await selectNode(cv, "A");
  const panel = cv.getByTestId("cmp-convert");
  await expect(panel).toHaveAttribute("data-site", "A");
  await panel.getByTestId("cmp-convert-name").fill("Take once");
  await panel.getByTestId("cmp-convert-go").click();
  await expect(panel.getByTestId("cmp-convert-msg")).toHaveAttribute("data-error", "true");
  await expect(panel.getByTestId("cmp-convert-msg")).toContainText("name_taken");
  expect((await catalog(call, store, project)).filter((i) => i.kind === "workflow").map((i) => i.name).sort()).toEqual(["Blank", "Take once"]);
  v = await draftOf(call, store, caller);
  expect(v.draft.generation).toBe(gen);
  expect(v.draft.body.nodes.A).toMatchObject({ kind: "agent", handler: `agent.${agent}` });

  // an unsaved valid edit, then the conversion: saved together, one step of the canvas history
  await selectData(cv, "spare");
  await cv.getByTestId("ncv-data-literal").fill("2");
  await cv.getByTestId("ncv-data-literal").press("Enter");
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("unsaved changes");
  await selectNode(cv, "A");
  const prior = structuredClone((await draftOf(call, store, caller)).draft.body.nodes.A);
  await expect(route(cv, "A", "done")).toHaveAttribute("data-to", "End");
  await panel.getByTestId("cmp-convert-name").fill("Take child");
  const reply = page.waitForResponse((r) => r.url().endsWith("/convert") && r.request().method() === "POST");
  await panel.getByTestId("cmp-convert-go").click();
  const res = await (await reply).json();
  expect(res.before).toEqual(prior);
  expect(res).toMatchObject({ site: "A", firstNode: "A", outcomes: { done: "completed" }, ports: { left: "left", taken: "taken" },
    presence: { remaining: "bound", width: "bound" }, child: { name: "Take child", number: 1 } });
  await expect(bar.getByTestId("as-msg")).toContainText("Take child r1 created");
  // the call keeps the id, the data ids and the route; the node stays selected and the viewport stays
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "workflowAgent");
  await expect(route(cv, "A", "completed")).toHaveAttribute("data-to", "End");
  await expect(route(cv, "A", "done")).toHaveCount(0);
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  v = await draftOf(call, store, caller);
  const callNode = v.draft.body.nodes.A;
  expect(callNode).toMatchObject({ kind: "workflowAgent", workflow: { id: res.child.definition, revision: 1 },
    in: { remaining: "remaining", width: "width" }, out: { left: "left", taken: "taken" }, next: { completed: { node: "End" } } });
  expect(v.draft.body.data.spare).toMatchObject({ type: "Integer", literal: 2 });

  // the child opens at once in a child tab (Edit child of the call): its canvas can place nodes and its entry, the
  // same Agent, is selected; the caller stays in its tab, and no workflow opens in the side panel
  const childTab = d.wf.locator(`[data-testid="as-wtab"][data-definition="${res.child.definition}"][data-mode="edit"]`);
  await expect(childTab).toHaveAttribute("data-active", "true");
  await expect(dock.getByTestId("as-tab-component")).toHaveCount(0);
  const child = d.wf.locator(`[data-testid="as-child-slot"][data-definition="${res.child.definition}"][data-mode="edit"] > [data-testid="as-workflow"]`);
  await expect(child).toHaveAttribute("data-definition", res.child.definition);
  await expect(child.getByTestId("as-title")).toHaveText("Take child");
  await expect(child.getByTestId("ncv-palette")).toBeVisible();
  await expect(child.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(child.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "agent");
  await expect(child.getByTestId("as-child-bar")).toHaveAttribute("data-site", "A");
  await expect(child.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  const cbody = (await call("GET", `/studio/stores/${store}/revisions/${res.child.revision}`)).body.body;
  expect(cbody).toMatchObject({ entry: "A", nodes: { A: { kind: "agent", handler: `agent.${agent}`, in: { remaining: "remaining", width: "width" } } } });

  // Open child: the pinned child revision, read-only, in a tab of its own; Back returns to the caller's tab
  await child.getByTestId("as-child-back").click();
  await expect(d.wf.locator('[data-testid="as-wtab"][data-tab="root"]')).toHaveAttribute("data-active", "true");
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await cv.getByTestId("cmp-open-child").click();
  const preview = d.wf.locator(`[data-testid="as-child-slot"][data-mode="view"][data-definition="${res.child.definition}"] > [data-testid="as-workflow"]`);
  await expect(preview.getByTestId("as-title").first()).toHaveText("Take child");
  const pcv = designerCanvas(preview);
  await expect(pcv.getByTestId("ncv")).toHaveAttribute("data-readonly", "true");
  await selectNode(pcv, "A");
  await expect(pcv.getByTestId("ncv-node-inspector")).toContainText("done", { useInnerText: true });
  expect(await preview.innerText()).not.toMatch(/wo_[a-f0-9]+|(?:agent|skill)\.rv_/);
  await preview.getByTestId("as-child-back").click();
  await expect(preview).toBeHidden();
  await d.wf.locator('[data-testid="as-wtab"][data-mode="view"]').getByTestId("as-wtab-close").click();
  await expect(d.wf.locator('[data-testid="as-wtab"][data-mode="view"]')).toHaveCount(0);
  await expect(d.wf.getByTestId("as-wtab")).toHaveCount(2);

  // Undo: the exact prior node, its wires, the selection and the viewport; the unsaved edit is still there
  await bar.getByTestId("as-d-undo").click();
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "agent");
  await expect(route(cv, "A", "done")).toHaveAttribute("data-to", "End");
  await expect(route(cv, "A", "completed")).toHaveCount(0);
  await expect(cv.getByTestId("ncv-in-remaining")).toHaveValue("remaining");
  await expect(cv.getByTestId("ncv-in-width")).toHaveValue("width");
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("unsaved changes");
  await bar.getByTestId("as-d-save").click();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  v = await draftOf(call, store, caller);
  expect(v.draft.body.nodes.A).toEqual(res.before);
  expect(v.draft.body.data.spare).toMatchObject({ literal: 2 });
  // Redo: the call again, the same node the conversion saved
  await bar.getByTestId("as-d-redo").click();
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "workflowAgent");
  await expect(route(cv, "A", "completed")).toHaveAttribute("data-to", "End");
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await bar.getByTestId("as-d-save").click();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  expect((await draftOf(call, store, caller)).draft.body.nodes.A).toEqual(callNode);

  // the caller frozen with the call (revision 2) gives the leaf's results
  await valid(d.wf);
  await bar.getByTestId("as-d-freeze").click();
  await expect(d.wf).toHaveAttribute("data-saved", "2");
  const callRun = await runOnce(call, store, d, 2);
  expect(result(callRun)).toEqual(result(leafRun));

  // a second child revision, edited in its tab (a node placed in the child, frozen as revision 2)
  await childTab.getByTestId("as-wtab-go").click();
  await expect(child).toBeVisible();
  await literal(designerCanvas(child), "extra", "7");
  await valid(child);
  await child.getByTestId("as-d-freeze").first().click();
  await expect(child).toHaveAttribute("data-saved", "2");
  await child.getByTestId("as-child-back").click();
  await expect(d.wf.locator('[data-testid="as-wtab"][data-tab="root"]')).toHaveAttribute("data-active", "true");
  let items = await catalog(call, store, project);
  const c1 = items.find((i) => i.name === "Take child")!.revisions[0].revision, c2 = latest(items, "Take child");

  const pinOf = async (n: number) => {
    const head = (await call("GET", `/studio/stores/${store}/definitions/${caller}?revision=${n}`)).body;
    return { workflow: head.body.nodes.A.workflow, spare: head.body.data.spare.literal };
  };
  // a failed adoption (the caller itself: a call cycle) changes no pin and adds no caller revision
  await dock.getByTestId("as-tab-inspector").first().click();
  await selectNode(cv, "A");
  const site = cv.getByTestId("cmp-binding");
  await expect(site).toHaveAttribute("data-site", "nodes.A.workflow");
  await site.getByTestId("cmp-library").selectOption({ label: "Take once r1 — not compatible (call_cycle)" });
  await expect(site.locator('[data-testid="cmp-preview"], [data-testid="cmp-binding-msg"]').first()).toBeVisible();
  if (await site.getByTestId("cmp-preview").count()) await expect(site.getByTestId("cmp-adopt")).toBeDisabled();
  await expect(d.wf).toHaveAttribute("data-saved", "2");
  expect((await draftOf(call, store, caller)).revisions.length).toBe(2);
  expect(await pinOf(2)).toEqual({ workflow: { id: res.child.definition, revision: 1 }, spare: 2 });

  // adopt it at the call site: a new caller revision (3) pins child r2
  await site.getByTestId("cmp-library").selectOption({ label: "Take child r2" });
  await expect(site.getByTestId("cmp-preview")).toHaveAttribute("data-runnable", "true");
  await expect(site.getByTestId("cmp-preview-kept")).toContainText("inputs remaining, width");
  await site.getByTestId("cmp-adopt").click();
  await expect(bar.getByTestId("as-msg")).toHaveText("Take child adopted at nodes.A.workflow: revision 3");
  await expect(d.wf).toHaveAttribute("data-saved", "3");
  expect(await pinOf(3)).toEqual({ workflow: { id: res.child.definition, revision: 2 }, spare: 2 });

  // an unrelated edit frozen as revision 4, then the site rolled back: revision 5 pins child r1 and keeps the edit
  await selectData(cv, "spare");
  await cv.getByTestId("ncv-data-literal").fill("5");
  await cv.getByTestId("ncv-data-literal").press("Enter");
  await valid(d.wf);
  await bar.getByTestId("as-d-freeze").click();
  await expect(d.wf).toHaveAttribute("data-saved", "4");
  await selectNode(cv, "A");
  await expect(site.getByTestId("cmp-binding-history")).toContainText("r4: Take child r2");
  await site.getByTestId("cmp-rollback").click();
  await expect(bar.getByTestId("as-msg")).toHaveText("nodes.A.workflow rolled back to Take child r1: revision 5");
  await expect(d.wf).toHaveAttribute("data-saved", "5");
  expect(await pinOf(5)).toEqual({ workflow: { id: res.child.definition, revision: 1 }, spare: 5 });
  expect(await pinOf(4)).toEqual({ workflow: { id: res.child.definition, revision: 2 }, spare: 5 });
  items = await catalog(call, store, project);
  expect([c1, c2].every((r) => items.some((i) => i.revisions.some((x) => x.revision === r)))).toBe(true);
  const rolled = await runOnce(call, store, d, 5);
  expect(result(rolled)).toEqual(result(leafRun));
  await expect(op(cv, "A")).toBeVisible();
  await expect(dat(cv, "spare")).toBeVisible();
  expect(errs).toEqual([]);
});

test("Agent Studio composition: a conversion whose catalog arrives after the author went to another tab opens the child's tab beside it without taking the author away", async ({ page }) => {
  test.setTimeout(180000);
  const { call, errs } = await login(page);
  const store = `cvq-${Date.now().toString(36)}`;
  const api = `/studio/stores/${store}`;
  const { view, project } = await blankProject(page, store);
  const agent = await takeAgent(view, call, store, project);
  // Other: a frozen workflow called at C; the caller's draft: A (the Agent leaf) -> C -> End
  const add = async (name: string, body: unknown, freezeIt: boolean) => {
    const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name, body, layout: {}, requestId: `d-${name}-${store}` });
    expect(d.status, JSON.stringify(d.body)).toBe(201);
    if (freezeIt) {
      const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
      const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${name}-${store}` });
      expect(f.status, JSON.stringify(f.body)).toBe(201);
    }
    return d.body.definition as string;
  };
  const other = await add("Other", { schemaVersion: 4, registry: "studio@1", entry: "Add", returns: ["completed"],
    data: { x: { type: "Integer", input: "x" }, y: { type: "Integer" }, r: { type: "Integer" } },
    nodes: { Add: { kind: "task", handler: "core.add@1", in: { left: "x", right: "x" }, out: { value: "y" }, next: { done: { node: "End" } } },
      End: { kind: "end", handler: "core.value-end@1", in: { value: "y" }, out: { value: "r" } } } }, true);
  await add("Caller", { schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
    data: { remaining: { type: "Integer", input: "remaining" }, width: { type: "Integer", input: "width" }, left: { type: "Integer" }, taken: { type: "Integer" }, b: { type: "Integer" }, r: { type: "Integer" } },
    nodes: { A: { kind: "agent", handler: `agent.${agent}`, in: { remaining: "remaining", width: "width" }, out: { left: "left", taken: "taken" }, next: { done: { node: "C" } } },
      C: { kind: "workflowAgent", workflow: { id: other, revision: 1 }, in: { x: "taken" }, out: { value: "b" }, next: { completed: { node: "End" } } },
      End: { kind: "end", handler: "core.value-end@1", in: { value: "b" }, out: { value: "r" } } } }, false);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Caller"]').click();
  const d = designer(view);
  const { cv } = d;
  await expect(d.wf.getByTestId("as-title").first()).toHaveText("Caller");
  // Other in a child tab, then back to the caller
  await selectNode(cv, "C");
  await cv.getByTestId("as-d-call-edit").click();
  const otherTab = d.wf.locator(`[data-testid="as-wtab"][data-definition="${other}"][data-mode="edit"]`);
  await expect(otherTab).toHaveAttribute("data-active", "true");
  const root = d.wf.locator('[data-testid="as-wtab"][data-tab="root"]');
  await root.getByTestId("as-wtab-go").click();
  // the conversion is stored; the catalog that lists the child is held until the author is in Other's tab
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  let asked = 0;
  await page.route(`**/api/v1/studio/stores/${store}/projects/*/catalog`, async (r) => { asked++; await held; await r.continue(); });
  await selectNode(cv, "A");
  const panel = cv.getByTestId("cmp-convert");
  await panel.getByTestId("cmp-convert-name").fill("Late child");
  const reply = page.waitForResponse((r) => r.url().endsWith("/convert") && r.request().method() === "POST");
  await panel.getByTestId("cmp-convert-go").click();
  const res = await (await reply).json();
  await expect.poll(() => asked).toBeGreaterThan(0);
  await otherTab.getByTestId("as-wtab-go").click();
  await expect(otherTab).toHaveAttribute("data-active", "true");
  release();
  // the child's tab opens beside the others; the author stays in Other
  const childTab = d.wf.locator(`[data-testid="as-wtab"][data-definition="${res.child.definition}"][data-mode="edit"]`);
  await expect(childTab).toHaveCount(1);
  await page.waitForTimeout(500);
  await expect(otherTab).toHaveAttribute("data-active", "true");
  await expect(childTab).toHaveAttribute("data-active", "false");
  await page.unroute(`**/api/v1/studio/stores/${store}/projects/*/catalog`);
  // shown from the strip: the child at its entry Agent, called from A
  await childTab.getByTestId("as-wtab-go").click();
  const child = d.wf.locator(`[data-testid="as-child-slot"][data-definition="${res.child.definition}"][data-mode="edit"] > [data-testid="as-workflow"]`);
  await expect(child.getByTestId("as-title")).toHaveText("Late child");
  await expect(child.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(child.getByTestId("as-child-bar")).toHaveAttribute("data-site", "A");
  await expect(child.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  expect(errs).toEqual([]);
});

test("Agent Studio composition: nodes marked on the canvas are extracted into a child workflow the caller calls, and the project is exported and imported as a new project", async ({ page }) => {
  test.setTimeout(180000);
  const { call, errs } = await login(page);
  const store = `cx-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const agent = await takeAgent(view, call, store, project);
  await create(view, "workflow", "Take twice");
  const d = designer(view);
  const { cv, bar } = d;
  const caller = (await d.wf.getAttribute("data-definition"))!;
  await input(cv, "remaining");
  await input(cv, "width");
  await place(page, cv, `agent.${agent}`, "A");
  await cv.getByTestId("ncv-in-remaining").selectOption("remaining");
  await cv.getByTestId("ncv-in-width").selectOption("width");
  await place(page, cv, "core.pair-end@1", "End");
  await cv.getByTestId("ncv-in-left").selectOption("left");
  await cv.getByTestId("ncv-in-taken").selectOption("taken");
  await selectNode(cv, "A");
  await cv.getByTestId("ncv-route-kind-done").selectOption("node");
  await cv.getByTestId("ncv-route-target-done").selectOption("End");
  await valid(d.wf);
  await bar.getByTestId("as-d-freeze").click();
  await expect(d.wf).toHaveAttribute("data-saved", "1");
  const flat = await runOnce(call, store, d, 1);

  // A marked with Shift+click: the frozen canvas is saved as a draft first, then the extraction is previewed with its boundary
  await selectNode(cv, "End");
  await op(cv, "A").click({ modifiers: ["Shift"] });
  await expect(op(cv, "A")).toHaveAttribute("data-marked", "true");
  await expect(cv.getByTestId("cmp-extract")).toHaveCount(0);
  await cv.getByTestId("cmp-extract-save").click();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  const ex = cv.getByTestId("cmp-extract");
  await expect(ex).toHaveAttribute("data-nodes", "A");
  await expect(ex.getByTestId("cmp-extract-boundary")).toContainText("inputs remaining: Integer, width: Integer");
  await expect(ex.getByTestId("cmp-extract-boundary")).toContainText("outputs left: Integer, taken: Integer");
  const reply = page.waitForResponse((r) => r.url().endsWith("/extract") && r.request().method() === "POST" && !(r.request().postDataJSON() ?? {}).preview);
  await ex.getByTestId("cmp-extract-go").click();
  const res = await (await reply).json();
  await expect(bar.getByTestId("as-msg")).toHaveText(`extracted as ${res.callNode}`);
  const v = await draftOf(call, store, caller);
  expect(v.draft.body.nodes[res.callNode]).toMatchObject({ kind: "workflowAgent", workflow: { id: res.child.definition, revision: 1 },
    in: { remaining: "remaining", width: "width" }, next: { completed: { node: "End" } } });
  expect(v.draft.body.nodes.A).toBeUndefined();
  await expect(op(cv, res.callNode)).toBeVisible();
  await expect(op(cv, "A")).toHaveCount(0);
  await valid(d.wf);
  await bar.getByTestId("as-d-freeze").click();
  await expect(d.wf).toHaveAttribute("data-saved", "2");
  expect(result(await runOnce(call, store, d, 2))).toEqual(result(flat));

  // the project as one document, imported as a new project with the same components
  const names = (await catalog(call, store, project)).map((i) => `${i.kind}:${i.name}:${i.revisions.length}`).sort();
  await components(view);
  const tp = view.getByTestId("cmp-project");
  await tp.locator("summary").click();
  await tp.getByTestId("cmp-export").click();
  await expect(tp.getByTestId("cmp-document")).toHaveValue(/agent-studio-project@1/);
  await tp.getByTestId("cmp-import-name").fill("Copy");
  const imp = page.waitForResponse((r) => r.url().endsWith("/imports") && r.request().method() === "POST");
  await tp.getByTestId("cmp-import").click();
  const copy = (await (await imp).json()).project;
  expect(copy).not.toBe(project);
  // the view moves to the imported project
  await expect(view).toHaveAttribute("data-project", copy);
  expect((await catalog(call, store, copy)).map((i) => `${i.kind}:${i.name}:${i.revisions.length}`).sort()).toEqual(names);
  expect(errs).toEqual([]);
});
