/** Agent Studio Edit child (StudioDesigner.tsx): a frozen caller calls two sibling child workflows. Each call's
 * inspector opens the child itself in its own Designer in place of the caller; the child's graph and layout are
 * edited, saved and reopened there, Back returns to the caller with its unsaved edits, selection and viewport, the
 * call keeps the revision it pins until the newer one is pinned explicitly, and a run of the caller stays read-only.
 * The graphs are authored through the store API in a new store's blank project; nothing calls a provider. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, login, op, rename, selectNode, stencil } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const CHILD = {
  schemaVersion: 4, registry: "studio@1", entry: "Add", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer" }, r: { type: "Integer" } },
  nodes: {
    Add: { kind: "task", handler: "core.add@1", in: { left: "x", right: "x" }, out: { value: "y" }, next: { done: { node: "End" } } },
    End: { kind: "end", handler: "core.value-end@1", in: { value: "y" }, out: { value: "r" } },
  },
};
const call = (id: string, x: string, value: string, next: string) =>
  ({ kind: "workflowAgent", workflow: { id, revision: 1 }, in: { x }, out: { value }, next: { completed: { node: next } } });
const parent = (a: string, b: string) => ({
  schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, b: { type: "Integer" }, r: { type: "Integer" } },
  nodes: { A: call(a, "x", "a", "B"), B: call(b, "a", "b", "End"), End: { kind: "end", handler: "core.value-end@1", in: { value: "b" }, out: { value: "r" } } },
});

async function frozen(call: Call, store: string, project: string, name: string, body: unknown): Promise<string> {
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name, body, layout: {}, requestId: `d-${name.replace(/\W/g, "")}-${store}` });
  expect(d.status, JSON.stringify(d.body)).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${name.replace(/\W/g, "")}-${store}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
  return d.body.definition;
}

async function openFlow(page: Page, view: Locator, store: string, name: string): Promise<Locator> {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="workflow"][data-name="${name}"]`).click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title").first()).toHaveText(name);
  return wf;
}

/** The Designer of a child opened with Edit child: its own canvas, bar and caller bar. */
const childOf = (wf: Locator, definition: string) => wf.locator(`[data-testid="as-child-slot"][data-definition="${definition}"] > [data-testid="as-workflow"]`);
const at = (v: Locator, node: string) => op(v, node).getAttribute("transform");
async function drag(page: Page, v: Locator, node: string, dx: number, dy: number) {
  const before = await at(v, node);
  const box = (await op(v, node).boundingBox())!;
  const x = box.x + 30, y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x + dx, y + dy, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => at(v, node)).not.toBe(before);
  return (await at(v, node))!;
}

test("Agent Studio Edit child: each sibling call opens its child in its own Designer, whose graph and layout are saved and reopened; Back keeps the caller's edits, selection and viewport; the pin moves only when asked; a run stays read-only", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chd-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const childA = await frozen(call, store, project, "Child A", CHILD);
  const childB = await frozen(call, store, project, "Child B", CHILD);
  const main = await frozen(call, store, project, "Main", parent(childA, childB));
  let wf = await openFlow(page, view, store, "Main");
  await expect(wf).toHaveAttribute("data-saved", "1");
  const cv = wf.getByTestId("as-d-canvas").first();

  // The pinned, read-only preview is a separate surface from Edit child.
  await selectNode(cv, "A");
  await cv.getByTestId("cmp-open-child").click();
  const preview = wf.getByTestId("cmp-child-view");
  await expect(preview).toHaveAttribute("data-workflow", childA);
  await expect(preview.getByTestId("cmp-breadcrumb")).toContainText(/Main.*Child A/);
  await expect(preview.getByTestId("cmp-graph")).toHaveAttribute("data-readonly", "true");
  await op(preview, "Add").click();
  await expect(preview.getByTestId("cmp-child-node")).toHaveAttribute("data-node", "Add");
  expect(await preview.innerText()).not.toMatch(/wo_[a-f0-9]+/);
  const technical = preview.getByTestId("cmp-child-tech");
  await technical.locator("summary").click();
  await expect(technical).toContainText(`${childA}@1`, { useInnerText: true });
  await expect(technical).toContainText(main, { useInnerText: true });
  await preview.getByTestId("cmp-crumb-root").click();
  await expect(preview).toBeHidden();

  // the caller's state to keep: an unsaved edit (a new data node), a zoomed viewport and the selected call A
  await stencil(cv, "data").click();
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", "data");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await cv.getByTestId("ncv-zoom-in").click();
  await cv.getByTestId("ncv-zoom-in").click();
  const zoom = await cv.getByTestId("ncv-zoom").textContent();
  await selectNode(cv, "A");
  const panel = cv.getByTestId("as-d-call");
  await expect(panel).toHaveAttribute("data-pinned", "1");
  await expect(panel).toHaveAttribute("data-newest", "1");
  await expect(panel).toContainText("Child A", { useInnerText: true });
  await expect(op(cv, "A")).not.toHaveAccessibleName(/wo_[a-f0-9]+/);
  await expect(op(cv, "A")).not.toContainText(/wo_[a-f0-9]+/);
  await expect(cv.getByTestId("ncv-node-inspector")).not.toContainText(childA, { useInnerText: true });
  await expect(panel.getByTestId("as-d-call-pin")).toHaveAttribute("data-newer", "false");

  // Edit child A: its own editable Designer takes the caller's place
  await panel.getByTestId("as-d-call-edit").click();
  await expect(wf).toHaveAttribute("data-child", childA);
  await expect(cv).toBeHidden();
  const a = childOf(wf, childA);
  await expect(a.getByTestId("as-title").first()).toHaveText("Child A");
  const barA = a.getByTestId("as-child-bar");
  await expect(barA.getByTestId("as-child-back")).toHaveText("← Back to Main");
  await expect(barA.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  await expect(barA.getByTestId("as-child-caller-unsaved")).toBeVisible();
  const acv = a.getByTestId("as-d-canvas").first();
  // its graph: rename Add to Sum; its layout: move Sum and End; save, then freeze r2
  await selectNode(acv, "Add");
  await rename(acv, "ncv-name", "Sum");
  await expect(acv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Sum");
  const sumAt = await drag(page, acv, "Sum", 140, 90);
  const endAt = await drag(page, acv, "End", 60, 160);
  await a.getByTestId("as-d-save").first().click();
  await expect(a.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  const draftA = (await call("GET", `${api}/definitions/${childA}`)).body.draft;
  expect(Object.keys(draftA.body.nodes).sort()).toEqual(["End", "Sum"]);
  expect(draftA.layout.nodes.Sum).toBeTruthy();
  await expect(a.getByTestId("ncv-diagnostics").first()).toHaveAttribute("data-count", "0");
  await a.getByTestId("as-d-freeze").first().click();
  await expect(a).toHaveAttribute("data-saved", "2");
  // the newer revision is shown, and the call still pins r1
  await expect(barA.getByTestId("as-child-pin")).toHaveText("A pins r1 · r2 is newer");
  await expect(barA.getByTestId("as-child-adopt")).toHaveText("Pin r2 at A");
  expect((await call("GET", `${api}/definitions/${main}`)).body.body.nodes.A.workflow).toEqual({ id: childA, revision: 1 });

  // Back: the caller as it was left
  await barA.getByTestId("as-child-back").click();
  await expect(wf).toHaveAttribute("data-child", "");
  await expect(cv).toBeVisible();
  await expect(a).toBeHidden();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(op(cv, "A")).toBeFocused();
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoom!);
  await expect(cv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  await expect(panel).toHaveAttribute("data-pinned", "1");
  await expect(panel).toHaveAttribute("data-newest", "2");
  await expect(panel.getByTestId("as-d-call-pin")).toHaveAttribute("data-newer", "true");

  // the sibling call B: its own child Designer and layout (a layout-only change of its frozen revision)
  await selectNode(cv, "B");
  await expect(panel).toHaveAttribute("data-node", "B");
  await panel.getByTestId("as-d-call-edit").click();
  const b = childOf(wf, childB);
  await expect(b.getByTestId("as-title").first()).toHaveText("Child B");
  await expect(b.getByTestId("as-child-bar").getByTestId("as-child-pin")).toHaveText("B pins r1 (the newest)");
  const bcv = b.getByTestId("as-d-canvas").first();
  // child A's layout is its own: B still has Add where it was frozen
  await expect(op(bcv, "Add")).toBeVisible();
  const addB = await drag(page, bcv, "Add", 200, 40);
  await expect(b).toHaveAttribute("data-unsaved", "false");
  // stored with B's own draft (its graph unchanged), not with A's or the caller's
  await expect.poll(async () => (await call("GET", `${api}/definitions/${childB}`)).body.draft?.layout?.nodes?.Add ?? null).not.toBeNull();
  expect((await call("GET", `${api}/definitions/${childB}`)).body.draft.body.nodes).toEqual(CHILD.nodes);
  // the trail returns too
  await b.getByTestId("as-child-crumb").first().click();
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "B");
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoom!);

  // the pin moves only when asked: Pin r2 at A is one undoable change of the caller's draft
  await selectNode(cv, "A");
  await panel.getByTestId("as-d-call-adopt").click();
  await expect(panel).toHaveAttribute("data-pinned", "2");
  await expect(panel.getByTestId("as-d-call-pin")).toHaveAttribute("data-newer", "false");
  await wf.getByTestId("as-d-save").first().click();
  await expect(wf.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  const mainView = (await call("GET", `${api}/definitions/${main}`)).body;
  expect(mainView.draft.body.nodes.A.workflow).toEqual({ id: childA, revision: 2 });
  expect(mainView.draft.body.nodes.B.workflow).toEqual({ id: childB, revision: 1 });
  expect(mainView.body.nodes.A.workflow).toEqual({ id: childA, revision: 1 });

  // reopen: each child has its own saved graph and layout
  wf = await openFlow(page, view, store, "Main");
  const cv2 = wf.getByTestId("as-d-canvas").first();
  // the caller's selection is restored too (Enter on a selected call would open its read-only view)
  await expect(cv2.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await cv2.getByTestId("as-d-call-edit").click();
  const a2 = childOf(wf, childA);
  await expect(a2).toHaveAttribute("data-saved", "2");
  await expect.poll(() => at(a2.getByTestId("as-d-canvas").first(), "Sum")).toBe(sumAt);
  await expect.poll(() => at(a2.getByTestId("as-d-canvas").first(), "End")).toBe(endAt);
  await expect(a2.getByTestId("as-child-pin")).toHaveText("A pins r2 (the newest)");
  await a2.getByTestId("as-child-back").click();
  await selectNode(cv2, "B");
  await cv2.getByTestId("as-d-call-edit").click();
  const b2 = childOf(wf, childB);
  await expect.poll(() => at(b2.getByTestId("as-d-canvas").first(), "Add")).toBe(addB);
  await b2.getByTestId("as-child-back").click();

  // a run of the frozen caller r1 is history: read-only, without Edit child
  await wf.getByTestId("as-d-run").first().click();
  const launch = page.getByTestId("as-launch-dialog");
  await launch.getByTestId("as-run-revision").selectOption("1");
  await launch.locator('[data-testid="as-run-input"][data-port="x"]').fill("2");
  await launch.getByTestId("as-launch-go").click();
  await expect(launch).toHaveCount(0);
  const runs = wf.getByTestId("as-dock").first().getByTestId("as-runs").filter({ visible: true });
  await expect(runs.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(wf.getByTestId("as-r-revision")).toHaveText("revision 1 (pinned)");
  await op(cv2, "A").click();
  await expect(cv2.getByTestId("ncv")).toHaveAttribute("data-readonly", "true");
  await expect(cv2.getByTestId("as-d-call")).toHaveCount(0);
  const r = (await call("GET", `${api}/runs/${await runs.getByTestId("as-run").getAttribute("data-run")}`)).body;
  expect(r.outputs.outputs).toEqual({ value: 8 });
  expect(errs).toEqual([]);
});

test("Agent Studio Edit child: a child that cannot be loaded keeps Back and Retry over the caller's unsaved edits; Open… of an ancestor in a child returns to it through the trail", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chf-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const childA = await frozen(call, store, project, "Child A", CHILD);
  const childB = await frozen(call, store, project, "Child B", CHILD);
  await frozen(call, store, project, "Main", parent(childA, childB));
  const wf = await openFlow(page, view, store, "Main");
  const cv = wf.getByTestId("as-d-canvas").first();
  await stencil(cv, "data").click();
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", "data");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await selectNode(cv, "A");

  // the child's own definition read fails (the caller already read the revision its call pins)
  let fail = true;
  const own = `/api/v1/studio/stores/${store}/definitions/${childA}`;
  await page.route((u) => u.pathname === own && !u.search, (r) => fail ? r.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "unavailable", message: "store busy" } }) }) : r.fallback());
  await cv.getByTestId("as-d-call-edit").click();
  const slot = wf.locator(`[data-testid="as-child-slot"][data-definition="${childA}"] > [data-testid="as-workflow"]`);
  await expect(slot).toHaveAttribute("data-state", "failed");
  await expect(slot.getByTestId("as-loading")).toContainText("could not be loaded");
  await expect(slot.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  // Back is there: the caller as it was
  await slot.getByTestId("as-child-back").click();
  await expect(wf).toHaveAttribute("data-child", "");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(cv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  // reopened, it tries again (still failing), then Retry loads it once the store answers
  await cv.getByTestId("as-d-call-edit").click();
  await expect(slot).toHaveAttribute("data-state", "failed");
  fail = false;
  await slot.getByTestId("as-load-retry").click();
  await expect(slot.getByTestId("as-title").first()).toHaveText("Child A");
  await expect(slot).toHaveAttribute("data-saved", "1");

  // Open… of the caller from the child goes back through the trail: the root Designer is not replaced
  await slot.getByTestId("as-d-open").first().selectOption({ label: "Main" });
  await expect(wf).toHaveAttribute("data-child", "");
  await expect(cv).toBeVisible();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(cv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  expect(errs).toEqual([]);
});

const LOOPED = {
  schemaVersion: 4, registry: "studio@1", entry: "Stage", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer" }, r: { type: "Integer" } },
  nodes: {
    Stage: {
      kind: "loop", entry: "Add", maxIterations: 1, iteration: "round", slots: {}, data: { round: { type: "Iteration" }, s: { type: "Integer" } },
      nodes: { Add: { kind: "task", handler: "core.add@1", in: { left: "x", right: "x" }, out: { value: "s" }, next: { done: { exit: "done" } } } },
      publish: { done: { value: "s" } }, out: { value: "y" }, next: { done: "End" },
    },
    End: { kind: "end", handler: "core.value-end@1", in: { value: "y" }, out: { value: "r" } },
  },
};

test("Agent Studio Edit child: a node moved in a loop of a frozen child without a draft is stored when Back is pressed, so a reload right after keeps it", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chl-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const child = await frozen(call, store, project, "Research", LOOPED);
  // as an imported child: its frozen revision and no draft
  const d = (await call("GET", `${api}/definitions/${child}`)).body.draft;
  if (d) expect((await call("DELETE", `${api}/drafts/${d.draft}`)).status).toBeLessThan(300);
  expect((await call("GET", `${api}/definitions/${child}`)).body.draft).toBeFalsy();
  const main = { ...parent(child, child), nodes: { ...parent(child, child).nodes, B: { ...parent(child, child).nodes.B, workflow: { id: child, revision: 1 } } } };
  await frozen(call, store, project, "Main", main);
  let wf = await openFlow(page, view, store, "Main");
  let cv = wf.getByTestId("as-d-canvas").first();
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  let c = childOf(wf, child);
  await expect(c.getByTestId("as-title").first()).toHaveText("Research");
  let ccv = c.getByTestId("as-d-canvas").first();
  await selectNode(ccv, "Stage/Add");
  const moved = await drag(page, ccv, "Stage/Add", 45, 25);
  // Back at once, and reload at once
  await c.getByTestId("as-child-back").click();
  await expect(cv).toBeVisible();
  wf = await openFlow(page, view, store, "Main");
  cv = wf.getByTestId("as-d-canvas").first();
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await cv.getByTestId("as-d-call-edit").click();
  c = childOf(wf, child);
  ccv = c.getByTestId("as-d-canvas").first();
  await expect(op(ccv, "Stage/Add")).toHaveAttribute("transform", moved);
  expect((await call("GET", `${api}/definitions/${child}`)).body.draft).toBeFalsy();

  // the same through a caller in the trail, and through Open… of the caller
  await selectNode(ccv, "End");
  const end = await drag(page, ccv, "End", 30, 60);
  await c.getByTestId("as-child-crumb").first().click();
  await expect(cv).toBeVisible();
  wf = await openFlow(page, view, store, "Main");
  cv = wf.getByTestId("as-d-canvas").first();
  await cv.getByTestId("as-d-call-edit").click();
  c = childOf(wf, child);
  ccv = c.getByTestId("as-d-canvas").first();
  await expect(op(ccv, "End")).toHaveAttribute("transform", end);
  const add2 = await drag(page, ccv, "Stage/Add", -30, 40);
  await c.getByTestId("as-d-open").first().selectOption({ label: "Main" });
  await expect(cv).toBeVisible();
  wf = await openFlow(page, view, store, "Main");
  cv = wf.getByTestId("as-d-canvas").first();
  await cv.getByTestId("as-d-call-edit").click();
  await expect(op(childOf(wf, child).getByTestId("as-d-canvas").first(), "Stage/Add")).toHaveAttribute("transform", add2);
  expect(errs).toEqual([]);
});
