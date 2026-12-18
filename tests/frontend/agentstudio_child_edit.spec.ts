/** Agent Studio Edit child and Open child (StudioDesigner.tsx): child workflow tabs of the root Designer, as in a
 * file editor. A frozen caller calls two sibling child workflows. Each call's inspector opens the child itself (or
 * its pinned revision, read-only) in a tab of its own while the caller stays open in its tab; the child's graph and layout are
 * edited, saved and reopened there, Back returns to the caller with its unsaved edits, selection and viewport, the
 * call keeps the revision it pins until the newer one is pinned explicitly, and a run of the caller stays read-only.
 * The graphs are authored through the store API in a new store's blank project; nothing calls a provider. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, login, op, rename, selectNode, stencil, designerCanvas } from "./agentstudio_helpers";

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

/** The Designer of a child opened with Edit child: its own canvas, bar and caller bar, in a tab of the root. */
const childOf = (wf: Locator, definition: string) => wf.locator(`[data-testid="as-child-slot"][data-definition="${definition}"][data-mode="edit"] > [data-testid="as-workflow"]`);
/** The tab of a pinned child revision opened with Open child (read-only). */
const viewOf = (wf: Locator, definition: string, revision: number) => wf.locator(`[data-testid="as-child-slot"][data-definition="${definition}"][data-mode="view"][data-revision="${revision}"] > [data-testid="as-workflow"]`);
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
  const cv = designerCanvas(wf);

  // Open child: the pinned revision, read-only, in a tab of its own (a separate tab from Edit child's)
  await selectNode(cv, "A");
  await cv.getByTestId("cmp-open-child").click();
  const preview = viewOf(wf, childA, 1);
  await expect(preview.getByTestId("as-title").first()).toHaveText("Child A");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(2);
  await expect(wf.locator('[data-testid="as-wtab"][data-active="true"]')).toHaveAttribute("data-mode", "view");
  await expect(preview.getByTestId("as-child-trail")).toContainText(/Main.*A.*Child A/);
  await expect(preview.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  const pcv = designerCanvas(preview);
  await expect(pcv.getByTestId("ncv")).toHaveAttribute("data-readonly", "true");
  await expect(preview.getByTestId("ncv-readonly")).toContainText("read-only");
  await expect(preview.getByTestId("as-d-save").first()).toBeDisabled();
  await selectNode(pcv, "Add");
  expect(await preview.innerText()).not.toMatch(/wo_[a-f0-9]+/);
  await preview.getByTestId("as-child-back").click();
  await expect(preview).toBeHidden();
  await expect(op(cv, "A")).toBeFocused();
  await wf.locator('[data-testid="as-wtab"][data-mode="view"]').getByTestId("as-wtab-close").click();
  await expect(wf.getByTestId("as-tabs")).toHaveCount(0);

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
  await expect(cv.first()).toBeHidden();
  const a = childOf(wf, childA);
  await expect(a.getByTestId("as-title").first()).toHaveText("Child A");
  const barA = a.getByTestId("as-child-bar");
  await expect(barA.getByTestId("as-child-back")).toHaveText("← Back to Main");
  await expect(barA.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  await expect(barA.getByTestId("as-child-caller-unsaved")).toBeVisible();
  const acv = designerCanvas(a);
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
  await expect(cv.first()).toBeVisible();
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
  const bcv = designerCanvas(b);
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
  const cv2 = designerCanvas(wf);
  // the caller's selection is restored too (Enter on a selected call would open its read-only view)
  await expect(cv2.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await cv2.getByTestId("as-d-call-edit").click();
  const a2 = childOf(wf, childA);
  await expect(a2).toHaveAttribute("data-saved", "2");
  await expect.poll(() => at(designerCanvas(a2), "Sum")).toBe(sumAt);
  await expect.poll(() => at(designerCanvas(a2), "End")).toBe(endAt);
  await expect(a2.getByTestId("as-child-pin")).toHaveText("A pins r2 (the newest)");
  await a2.getByTestId("as-child-back").click();
  await selectNode(cv2, "B");
  await cv2.getByTestId("as-d-call-edit").click();
  const b2 = childOf(wf, childB);
  await expect.poll(() => at(designerCanvas(b2), "Add")).toBe(addB);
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
  const launched = await runs.getByTestId("as-run").getAttribute("data-run");
  await op(cv2, "A").click(); // the side panel shows the node's inspector now
  await expect(cv2.getByTestId("ncv")).toHaveAttribute("data-readonly", "true");
  await expect(cv2.getByTestId("as-d-call")).toHaveCount(0);
  const r = (await call("GET", `${api}/runs/${launched}`)).body;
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
  const cv = designerCanvas(wf);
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
  await expect(cv.first()).toBeVisible();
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
  let cv = designerCanvas(wf);
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  let c = childOf(wf, child);
  await expect(c.getByTestId("as-title").first()).toHaveText("Research");
  let ccv = designerCanvas(c);
  await selectNode(ccv, "Stage/Add");
  const moved = await drag(page, ccv, "Stage/Add", 45, 25);
  // Back at once, and reload at once
  await c.getByTestId("as-child-back").click();
  await expect(cv.first()).toBeVisible();
  wf = await openFlow(page, view, store, "Main");
  cv = designerCanvas(wf);
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await cv.getByTestId("as-d-call-edit").click();
  c = childOf(wf, child);
  ccv = designerCanvas(c);
  await expect(op(ccv, "Stage/Add")).toHaveAttribute("transform", moved);
  expect((await call("GET", `${api}/definitions/${child}`)).body.draft).toBeFalsy();

  // the same through a caller in the trail, and through Open… of the caller
  await selectNode(ccv, "End");
  const end = await drag(page, ccv, "End", 30, 60);
  await c.getByTestId("as-child-crumb").first().click();
  await expect(cv.first()).toBeVisible();
  wf = await openFlow(page, view, store, "Main");
  cv = designerCanvas(wf);
  await cv.getByTestId("as-d-call-edit").click();
  c = childOf(wf, child);
  ccv = designerCanvas(c);
  await expect(op(ccv, "End")).toHaveAttribute("transform", end);
  const add2 = await drag(page, ccv, "Stage/Add", -30, 40);
  await c.getByTestId("as-d-open").first().selectOption({ label: "Main" });
  await expect(cv.first()).toBeVisible();
  wf = await openFlow(page, view, store, "Main");
  cv = designerCanvas(wf);
  await cv.getByTestId("as-d-call-edit").click();
  await expect(op(designerCanvas(childOf(wf, child)), "Stage/Add")).toHaveAttribute("transform", add2);
  expect(errs).toEqual([]);
});

const ONE_CALL = (id: string) => ({
  schemaVersion: 4, registry: "studio@1", entry: "Call", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, r: { type: "Integer" } },
  nodes: { Call: call(id, "x", "a", "End"), End: { kind: "end", handler: "core.value-end@1", in: { value: "a" }, out: { value: "r" } } },
});
const tabOf = (wf: Locator, definition: string, mode: "edit" | "view") => wf.locator(`[data-testid="as-wtab"][data-definition="${definition}"][data-mode="${mode}"]`);
const rootTab = (wf: Locator) => wf.locator('[data-testid="as-wtab"][data-tab="root"]');

test("Agent Studio child tabs: nested Edit child and Open child tabs keep each tab's zoom, selection and unsaved edits, an open tab is refocused, and a tab with unsaved changes is closed only when confirmed", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `cht-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const leaf = await frozen(call, store, project, "Leaf", CHILD);
  const mid = await frozen(call, store, project, "Middle", ONE_CALL(leaf));
  const other = await frozen(call, store, project, "Other", CHILD);
  await frozen(call, store, project, "Main", parent(mid, other));
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);

  // the root's state: an unsaved data node, a zoom, the call A selected
  await stencil(cv, "data").click();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await cv.getByTestId("ncv-zoom-in").click();
  const zoom = await cv.getByTestId("ncv-zoom").textContent();
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  const m = childOf(wf, mid);
  await expect(m.getByTestId("as-title").first()).toHaveText("Middle");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(2);
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  // the root stays open in its tab, marked unsaved
  await expect(rootTab(wf)).toHaveAttribute("data-unsaved", "true");
  await expect(rootTab(wf).getByTestId("as-wtab-go")).toHaveText(/^Main/);

  // the middle tab's own state: two zoom steps, an unsaved data node, its call selected
  const mcv = designerCanvas(m);
  await mcv.getByTestId("ncv-zoom-in").click();
  await mcv.getByTestId("ncv-zoom-in").click();
  const mzoom = await mcv.getByTestId("ncv-zoom").textContent();
  expect(mzoom).not.toBe(zoom);
  await stencil(mcv, "data").click();
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-unsaved", "true");
  await selectNode(mcv, "Call");

  // nested: Edit child of Middle's call opens Leaf in a third tab; its caller bar leads back through both callers
  await mcv.getByTestId("as-d-call-edit").click();
  const l = childOf(wf, leaf);
  await expect(l.getByTestId("as-title").first()).toHaveText("Leaf");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(3);
  await expect(l.getByTestId("as-child-trail")).toContainText(/Main.*Middle.*Call.*Leaf/);
  await expect(l.getByTestId("as-child-pin")).toHaveText("Call pins r1 (the newest)");
  await expect(l.getByTestId("as-child-caller-unsaved")).toBeVisible();
  await expect(l.getByTestId("as-child-back")).toHaveText("← Back to Middle");
  // its own unsaved edit
  await stencil(designerCanvas(l), "data").click();
  await expect(tabOf(wf, leaf, "edit")).toHaveAttribute("data-unsaved", "true");

  // Back: Middle as it was left, with the focus on its call
  await l.getByTestId("as-child-back").click();
  await expect(m).toBeVisible();
  await expect(l).toBeHidden();
  await expect(op(mcv, "Call")).toBeFocused();
  await expect(mcv.getByTestId("ncv-zoom")).toHaveText(mzoom!);
  await expect(mcv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Call");
  await expect(mcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);

  // Open child of the same call: the pinned Leaf r1, read-only, in a tab of its own beside the edited Leaf
  await mcv.getByTestId("cmp-open-child").click();
  const lv = viewOf(wf, leaf, 1);
  await expect(lv.getByTestId("as-title").first()).toHaveText("Leaf");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(4);
  await expect(tabOf(wf, leaf, "view")).toHaveAttribute("data-active", "true");
  await expect(tabOf(wf, leaf, "view").getByTestId("as-wtab-go")).toHaveText(/Leaf r1/);
  await expect(designerCanvas(lv).getByTestId("ncv")).toHaveAttribute("data-readonly", "true");
  // the pinned revision is the frozen one: the edited Leaf's unsaved data node is not in it
  await expect(designerCanvas(lv).locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(0);

  // the tab strip shows the root as it was left
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await expect(wf).toHaveAttribute("data-child", "");
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoom!);
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await expect(cv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  // Edit child of A again refocuses the open Middle tab (nothing is read again: its unsaved edit is there)
  await cv.getByTestId("as-d-call-edit").click();
  await expect(wf.getByTestId("as-wtab")).toHaveCount(4);
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await expect(mcv.getByTestId("ncv-zoom")).toHaveText(mzoom!);
  // and Open child of Middle's call refocuses the pinned Leaf tab
  await mcv.getByTestId("cmp-open-child").click();
  await expect(wf.getByTestId("as-wtab")).toHaveCount(4);
  await expect(tabOf(wf, leaf, "view")).toHaveAttribute("data-active", "true");
  // Open… of a workflow open in a tab shows that tab
  await lv.getByTestId("as-d-open").first().selectOption({ label: "Middle" });
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(4);
  // the strip shows the edited Leaf with its unsaved edit
  await tabOf(wf, leaf, "edit").getByTestId("as-wtab-go").click();
  await expect(tabOf(wf, leaf, "edit")).toHaveAttribute("data-active", "true");
  await expect(l.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);

  // closing the unsaved Leaf asks first: Cancel keeps it open, with its edit
  await tabOf(wf, leaf, "edit").getByTestId("as-wtab-close").click();
  const dialog = page.getByTestId("confirm-dialog");
  await expect(dialog).toContainText("Leaf has unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(tabOf(wf, leaf, "edit")).toHaveAttribute("data-active", "true");
  await expect(l.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  // confirmed, it closes and its caller's tab is shown with the focus on the call
  await tabOf(wf, leaf, "edit").getByTestId("as-wtab-close").click();
  await dialog.getByTestId("confirm-ok").click();
  await expect(tabOf(wf, leaf, "edit")).toHaveCount(0);
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  await expect(op(mcv, "Call")).toBeFocused();
  // the stored Leaf has none of the discarded edit
  expect((await call("GET", `${api}/definitions/${leaf}`)).body.draft?.body?.data?.data).toBeUndefined();

  // closing Middle closes the pinned Leaf tab opened from it too, after the confirmation
  await tabOf(wf, mid, "edit").getByTestId("as-wtab-close").click();
  await expect(dialog).toContainText("Middle has unsaved changes");
  await dialog.getByTestId("confirm-ok").click();
  await expect(wf.getByTestId("as-tabs")).toHaveCount(0);
  await expect(wf.getByTestId("as-child-slot")).toHaveCount(0);
  await expect(wf).toHaveAttribute("data-child", "");
  await expect(op(cv, "A")).toBeFocused();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(zoom!);

  // a clean tab closes without a question; reopened, Middle is read again without the discarded edit
  await cv.getByTestId("as-d-call-edit").click();
  await expect(m.getByTestId("as-title").first()).toHaveText("Middle");
  await expect(m).toHaveAttribute("data-unsaved", "false");
  await expect(mcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(0);
  await tabOf(wf, mid, "edit").getByTestId("as-wtab-close").click();
  await expect(dialog).toHaveCount(0);
  await expect(wf.getByTestId("as-tabs")).toHaveCount(0);

  // a path of the call hierarchy opens a pinned, read-only tab per level, the deepest one shown
  await cv.getByTestId("cmp-hierarchy").locator(`[data-testid="cmp-hier-node"][data-workflow="${leaf}"]`).getByTestId("cmp-hier-open").first().click();
  const mv = viewOf(wf, mid, 1);
  await expect(tabOf(wf, leaf, "view")).toHaveAttribute("data-active", "true");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(3);
  await expect(lv.getByTestId("as-child-trail")).toHaveText("Main › Middle r1 › Call › Leaf");
  await lv.getByTestId("as-child-back").click();
  await expect(tabOf(wf, mid, "view")).toHaveAttribute("data-active", "true");
  await expect(op(designerCanvas(mv), "Call")).toBeFocused();
  // Open child of the same call refocuses the open Leaf r1 tab
  await selectNode(designerCanvas(mv), "Call");
  await designerCanvas(mv).getByTestId("cmp-open-child").click();
  await expect(tabOf(wf, leaf, "view")).toHaveAttribute("data-active", "true");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(3);
  // closing the clean Middle r1 closes Leaf r1 too, without a question
  await tabOf(wf, mid, "view").getByTestId("as-wtab-close").click();
  await expect(dialog).toHaveCount(0);
  await expect(wf.getByTestId("as-tabs")).toHaveCount(0);
  expect(errs).toEqual([]);
});

/** The next frozen revision of an existing workflow. */
async function revise(call: Call, store: string, project: string, definition: string, body: unknown) {
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, definition, body, layout: {}, requestId: `r-${definition}-${Date.now()}` });
  expect(d.status, JSON.stringify(d.body)).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `rf-${definition}-${Date.now()}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
}

test("Agent Studio child tabs: Open… and the project catalog show an open tab or ask before unsaved work is discarded; a rename keeps a tab's edits; a rebound call pins nothing; the tab strip keeps the keyboard focus and scrolls to the active tab", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chg-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const leaf = await frozen(call, store, project, "Leaf", CHILD);
  const mid = await frozen(call, store, project, "Middle", ONE_CALL(leaf));
  const other = await frozen(call, store, project, "Other", CHILD);
  await revise(call, store, project, other, CHILD);
  const main = await frozen(call, store, project, "Main", parent(mid, other));
  // Main r2: A calls Other r1 (Other r2 is newer), no longer Middle
  await revise(call, store, project, main, parent(other, other));
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);
  const dialog = page.getByTestId("confirm-dialog");

  // Edit child of A in Main r1 (where A calls Middle)
  await wf.getByTestId("as-revision").first().selectOption("1");
  await selectNode(cv, "A");
  await expect(cv.getByTestId("as-d-call")).toHaveAttribute("data-workflow", mid);
  await cv.getByTestId("as-d-call-edit").click();
  const m = childOf(wf, mid);
  await expect(m.getByTestId("as-title").first()).toHaveText("Middle");
  await expect(m.getByTestId("as-child-pin")).toHaveText("A pins r1 (the newest)");
  // back on Main r2, A calls Other r1 with r2 newer: Middle's caller bar offers no pin of Other at A
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await wf.getByTestId("as-revision").first().selectOption("2");
  await selectNode(cv, "A");
  await expect(cv.getByTestId("as-d-call")).toHaveAttribute("data-workflow", other);
  await tabOf(wf, mid, "edit").getByTestId("as-wtab-go").click();
  await expect(m.getByTestId("as-child-pin")).toHaveText("A no longer calls Middle");
  await expect(m.getByTestId("as-child-pin")).toHaveAttribute("data-calls", "false");
  await expect(m.getByTestId("as-child-adopt")).toHaveCount(0);

  // the keyboard: the arrow keys move between tabs and the focus stays on the tab strip (each tab has a node
  // selected, which gets the focus again when its tab is shown otherwise)
  await selectNode(designerCanvas(m), "Call");
  const go = (t: Locator) => t.getByTestId("as-wtab-go");
  await go(tabOf(wf, mid, "edit")).focus();
  await go(tabOf(wf, mid, "edit")).press("ArrowLeft");
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await expect(go(rootTab(wf))).toBeFocused();
  await go(rootTab(wf)).press("ArrowRight");
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  await expect(go(tabOf(wf, mid, "edit"))).toBeFocused();

  // a rename of Middle (the catalog read again after a save) relabels its tab and keeps its unsaved edit
  const mcv = designerCanvas(m);
  await stencil(mcv, "data").click();
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await page.route(`**/api/v1/studio/stores/${store}/projects/*/catalog`, async (r) => {
    const res = await r.fetch();
    const body = await res.json();
    for (const d of body.definitions) if (d.definition === mid) d.name = "Middle renamed";
    await r.fulfill({ response: res, json: body });
  });
  await go(rootTab(wf)).click();
  await stencil(cv, "data").click();
  await wf.getByTestId("as-d-save").first().click();
  await expect(wf).toHaveAttribute("data-unsaved", "false");
  await expect(go(tabOf(wf, mid, "edit"))).toHaveText("Middle renamed ●");
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await expect(mcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);

  // the strip scrolls the active tab into view when it overflows (here a tab shown by Open…, not focused); each tab
  // draws the strip in its own canvas, so every strip is narrowed
  const strip = wf.getByTestId("as-tabs");
  const narrow = await page.addStyleTag({ content: '[data-testid="as-tabs"] { max-width: 90px; }' });
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBe(0);
  await wf.getByTestId("as-d-open").first().selectOption({ label: "Middle renamed" });
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBeGreaterThan(0);
  await go(tabOf(wf, mid, "edit")).focus();
  await go(tabOf(wf, mid, "edit")).press("Home");
  await expect.poll(() => strip.evaluate((el) => el.scrollLeft)).toBe(0);
  await narrow.evaluate((el) => el.remove());

  // Open… of another workflow with Main and Middle unsaved asks first; Cancel keeps both as they are
  await stencil(cv, "data").click();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await wf.getByTestId("as-d-open").first().selectOption({ label: "Leaf" });
  await expect(dialog).toContainText("Main, Middle renamed have unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(wf.getByTestId("as-title").first()).toHaveText("Main");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(2);

  // the project catalog: a workflow open in a tab is shown there (nothing is asked or lost)
  const lib = async (definition: string) => {
    await view.getByTestId("as-tab-library").click();
    await view.getByTestId("as-library-catalog").click();
    const l = view.getByTestId("as-library");
    await l.locator(`[data-testid="lib-item"][data-kind="workflow"][data-id="${definition}"]`).click();
    await l.getByTestId("lib-open-workflow").click();
  };
  await lib(mid);
  await expect(view.getByTestId("as-designer-slot")).toBeVisible();
  await expect(tabOf(wf, mid, "edit")).toHaveAttribute("data-active", "true");
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await lib(main);
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  // another workflow asks before Main and its tabs are replaced: Cancel keeps them, confirmed it opens
  await lib(leaf);
  await expect(dialog).toContainText("Main, Middle renamed have unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(view.getByTestId("as-workflow").first()).toHaveAttribute("data-definition", main);
  await lib(leaf);
  await dialog.getByTestId("confirm-ok").click();
  const lw = view.getByTestId("as-workflow").first();
  await expect(lw).toHaveAttribute("data-definition", leaf);
  await expect(view.getByTestId("as-designer-slot")).toBeVisible();
  await expect(lw.getByTestId("as-tabs")).toHaveCount(0);
  expect(errs).toEqual([]);
});

const TWICE = (id: string) => ({ ...ONE_CALL(id), data: { ...ONE_CALL(id).data, b: { type: "Integer" } },
  nodes: { Call: call(id, "x", "a", "Again"), Again: call(id, "a", "b", "End"), End: { kind: "end", handler: "core.value-end@1", in: { value: "b" }, out: { value: "r" } } } });

test("Agent Studio child tabs: another revision asks before unsaved edits are discarded; a pan is kept when the tab is left at once; an explicit return drops a hierarchy path still loading; a workflow leaving the catalog keeps the tabs below it", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chk-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const leaf = await frozen(call, store, project, "Leaf", CHILD);
  const mid = await frozen(call, store, project, "Middle", ONE_CALL(leaf));
  // Middle r2 calls Leaf twice (an identical body would freeze as r1 again)
  await revise(call, store, project, mid, TWICE(leaf));
  const other = await frozen(call, store, project, "Other", CHILD);
  await frozen(call, store, project, "Main", parent(mid, other));
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);
  const dialog = page.getByTestId("confirm-dialog");

  // Middle r2 in a child tab, with an unsaved edit: r1 is opened only once the loss is confirmed
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  const m = childOf(wf, mid), mcv = designerCanvas(m), rev = m.getByTestId("as-revision").first();
  await expect(m).toHaveAttribute("data-saved", "2");
  await stencil(mcv, "data").click();
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await rev.selectOption("1");
  await expect(dialog).toContainText("Middle has unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(m).toHaveAttribute("data-saved", "2");
  await expect(rev).toHaveValue("2");
  await expect(m).toHaveAttribute("data-unsaved", "true");
  await expect(mcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  await expect(m.getByTestId("as-d-undo").first()).toBeEnabled();
  await rev.selectOption("1");
  await dialog.getByTestId("confirm-ok").click();
  await expect(m).toHaveAttribute("data-saved", "1");
  await expect(m).toHaveAttribute("data-unsaved", "false");
  await expect(mcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(0);
  // nothing unsaved: another revision opens without a question
  await rev.selectOption("2");
  await expect(m).toHaveAttribute("data-saved", "2");
  await expect(dialog).toHaveCount(0);

  // a pan, then another tab at once (before the pan is stored): back in Middle, the pan is where it was left
  for (let i = 0; i < 4; i++) await mcv.getByTestId("ncv-zoom-in").click();
  const box = mcv.getByTestId("ncv-box");
  await expect.poll(() => box.evaluate((b) => b.scrollWidth - b.clientWidth)).toBeGreaterThan(100);
  const panned = await box.evaluate(async (b) => {
    b.scrollLeft = 120;
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
    const x = b.scrollLeft;
    (document.querySelector('[data-testid="as-wtab"][data-tab="root"] [data-testid="as-wtab-go"]') as HTMLElement).click();
    return x;
  });
  expect(panned).toBeGreaterThan(0);
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await page.waitForTimeout(600);
  await tabOf(wf, mid, "edit").getByTestId("as-wtab-go").click();
  await expect(m).toBeVisible();
  await expect.poll(() => box.evaluate((b) => b.scrollLeft)).toBe(panned);

  // a hierarchy path whose first level is still loading when the author returns to Main: it never opens the
  // levels below it, nor takes Main's tab away
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await selectNode(cv, "A");
  const hier = cv.getByTestId("cmp-hierarchy").locator(`[data-testid="cmp-hier-node"][data-workflow="${leaf}"]`).getByTestId("cmp-hier-open").first();
  await expect(hier).toBeVisible();
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  let asked = 0;
  const pinned = (u: URL) => u.pathname.endsWith(`/definitions/${mid}`) && u.searchParams.get("revision") === "1";
  await page.route(pinned, async (r) => { asked++; await held; await r.continue(); });
  await hier.click();
  await expect(tabOf(wf, mid, "view")).toHaveAttribute("data-active", "true");
  await expect.poll(() => asked).toBe(1);
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  release();
  await expect(viewOf(wf, mid, 1).getByTestId("as-title").first()).toHaveText("Middle");
  await page.waitForTimeout(500);
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await expect(tabOf(wf, leaf, "view")).toHaveCount(0);
  await page.unroute(pinned);

  // Leaf edited below Middle; Middle leaves the catalog (hidden from the project): Middle and its pinned revision
  // close, the edited Leaf stays open under Main with its unsaved edit, and its caller bar pins nothing
  await tabOf(wf, mid, "edit").getByTestId("as-wtab-go").click();
  await selectNode(mcv, "Call");
  await mcv.getByTestId("as-d-call-edit").click();
  const l = childOf(wf, leaf), lcv = designerCanvas(l);
  await expect(l.getByTestId("as-title").first()).toHaveText("Leaf");
  await stencil(lcv, "data").click();
  await expect(l).toHaveAttribute("data-unsaved", "true");
  await page.route(`**/api/v1/studio/stores/${store}/projects/*/catalog`, async (r) => {
    const res = await r.fetch();
    const body = await res.json();
    body.definitions = body.definitions.filter((d: { definition: string }) => d.definition !== mid);
    await r.fulfill({ response: res, json: body });
  });
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await stencil(cv, "data").click();
  await wf.getByTestId("as-d-save").first().click();
  await expect(tabOf(wf, mid, "edit")).toHaveCount(0);
  await expect(tabOf(wf, mid, "view")).toHaveCount(0);
  await expect(wf.getByTestId("as-wtab")).toHaveCount(2);
  await expect(tabOf(wf, leaf, "edit")).toHaveAttribute("data-unsaved", "true");
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await tabOf(wf, leaf, "edit").getByTestId("as-wtab-go").click();
  await expect(l).toBeVisible();
  await expect(lcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  await expect(l.getByTestId("as-child-trail")).toHaveText("Main › Middle › Leaf");
  await expect(l.getByTestId("as-child-bar")).toHaveAttribute("data-detached", "true");
  await expect(l.getByTestId("as-child-pin")).toHaveAttribute("data-calls", "false");
  await expect(l.getByTestId("as-child-adopt")).toHaveCount(0);
  // it is protected as before: closing it asks
  await tabOf(wf, leaf, "edit").getByTestId("as-wtab-close").click();
  await expect(dialog).toContainText("Leaf has unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(tabOf(wf, leaf, "edit")).toHaveCount(1);
  expect(errs).toEqual([]);
});

test("Agent Studio child tabs: a linked run shows in the tab that edits its workflow; a run of another workflow or project asks before unsaved tabs are discarded and opens where it belongs", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chr-${Date.now().toString(36)}`;
  const api = `/studio/stores/${store}`;
  const { view, project } = await blankProject(page, store);
  const leaf = await frozen(call, store, project, "Leaf", CHILD);
  const mid = await frozen(call, store, project, "Middle", ONE_CALL(leaf));
  const other = await frozen(call, store, project, "Other", CHILD);
  const main = await frozen(call, store, project, "Main", parent(mid, other));
  const p2 = await call("POST", `${api}/projects`, { name: "Far", withRoot: false, requestId: `p-far-${store}` });
  expect(p2.status, JSON.stringify(p2.body)).toBe(201);
  const far = await frozen(call, store, p2.body.project, "Far flow", CHILD);
  const launch = async (proj: string, def: string) => {
    const revision = (await call("GET", `${api}/definitions/${def}`)).body.revisions[0].revision;
    const x = await call("POST", `${api}/inputs`, { project: proj, port: "x", type: "Integer", value: 2, requestId: `x-${def}` });
    expect(x.status, JSON.stringify(x.body)).toBe(201);
    const r = await call("POST", `${api}/runs?wait=true`, { project: proj, revision, inputs: { x: x.body.inputVersion }, requestId: `run-${def}` });
    expect(r.status, JSON.stringify(r.body)).toBe(201);
    return r.body.run as string;
  };
  const leafRun = await launch(project, leaf), otherRun = await launch(project, other), farRun = await launch(p2.body.project, far);
  const link = (item: string, run: string) => page.evaluate(([s, i, r]) => {
    window.dispatchEvent(new CustomEvent("waw:open-agent-run", { detail: { system_id: `studio:${s}:${i}`, run_id: r } }));
  }, [store, item, run]);
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);
  const dialog = page.getByTestId("confirm-dialog");

  // Main and Leaf (in a tab below Middle) have unsaved edits
  await stencil(cv, "data").click();
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  const m = childOf(wf, mid);
  await selectNode(designerCanvas(m), "Call");
  await designerCanvas(m).getByTestId("as-d-call-edit").click();
  const l = childOf(wf, leaf);
  await stencil(designerCanvas(l), "data").click();
  await expect(l).toHaveAttribute("data-unsaved", "true");
  await rootTab(wf).getByTestId("as-wtab-go").click();

  // a run of Leaf: its tab is shown at the run, nothing is asked or closed
  await link(leaf, leafRun);
  await expect(tabOf(wf, leaf, "edit")).toHaveAttribute("data-active", "true");
  await expect(l.getByTestId("as-run-bar")).toHaveAttribute("data-run", leafRun);
  await expect(dialog).toHaveCount(0);
  await expect(wf.getByTestId("as-wtab")).toHaveCount(3);
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(rootTab(wf).getByTestId("as-wtab-go")).toHaveText(/^Main/);

  // a run of Other (no tab of its own) asks first: Cancel keeps everything
  await link(other, otherRun);
  await expect(dialog).toContainText("Opening Other at the run closes Main and its child tabs");
  await expect(dialog).toContainText("Main, Leaf have unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(view.getByTestId("as-workflow").first()).toHaveAttribute("data-definition", main);
  await expect(wf.getByTestId("as-wtab")).toHaveCount(3);
  await expect(l).toHaveAttribute("data-unsaved", "true");

  // a run in another project asks too: Cancel stays in this project with every tab
  await link(far, farRun);
  await expect(dialog).toContainText("Opening the linked run closes Main and its child tabs");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(view).toHaveAttribute("data-project", project);
  await expect(wf.getByTestId("as-wtab")).toHaveCount(3);
  await expect(wf).toHaveAttribute("data-unsaved", "true");

  // confirmed, the run of Other opens in Other's Designer
  await link(other, otherRun);
  await dialog.getByTestId("confirm-ok").click();
  const ow = view.getByTestId("as-workflow").first();
  await expect(ow).toHaveAttribute("data-definition", other);
  await expect(ow.getByTestId("as-run-bar").first()).toHaveAttribute("data-run", otherRun);
  await expect(ow.getByTestId("as-tabs")).toHaveCount(0);
  // nothing unsaved any more: the run in the other project opens at once
  await link(far, farRun);
  await expect(view).toHaveAttribute("data-project", p2.body.project);
  const fw = view.getByTestId("as-workflow").first();
  await expect(fw).toHaveAttribute("data-definition", far);
  await expect(fw.getByTestId("as-run-bar").first()).toHaveAttribute("data-run", farRun);
  await expect(dialog).toHaveCount(0);
  expect(errs).toEqual([]);
});

const SAME_SITE = (mid: string, leaf: string) => ({ ...parent(mid, leaf), nodes: { A: call(mid, "x", "a", "Call"), Call: call(leaf, "a", "b", "End"), End: parent(mid, leaf).nodes.End } });

test("Agent Studio child tabs: a tab whose caller left the catalog is detached: a call of the same name calling the same child above it is not focused or pinned for it until the tab is opened from that call", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chd-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const leaf = await frozen(call, store, project, "Leaf", CHILD);
  await revise(call, store, project, leaf, { ...CHILD, nodes: { ...CHILD.nodes, Add: { ...CHILD.nodes.Add, in: { left: "x", right: "one" } } }, data: { ...CHILD.data, one: { type: "Integer", literal: 1 } } });
  const mid = await frozen(call, store, project, "Middle", ONE_CALL(leaf));
  // Main: A calls Middle, Call calls Leaf r1; Middle's own call is named Call too and calls Leaf r1
  await frozen(call, store, project, "Main", SAME_SITE(mid, leaf));
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  const m = childOf(wf, mid), mcv = designerCanvas(m);
  await selectNode(mcv, "Call");
  await mcv.getByTestId("as-d-call-edit").click();
  const l = childOf(wf, leaf), lcv = designerCanvas(l);
  await expect(l.getByTestId("as-child-pin")).toHaveText(/^Call pins r1 · r\d+ is newer$/);
  await stencil(lcv, "data").click();
  await expect(l).toHaveAttribute("data-unsaved", "true");
  // Middle leaves the catalog: Leaf stays below Main, detached: Main's Call (the same name, the same child) is not
  // the call Leaf was opened from, so nothing is pinned there for it
  await page.route(`**/api/v1/studio/stores/${store}/projects/*/catalog`, async (r) => {
    const res = await r.fetch();
    const body = await res.json();
    body.definitions = body.definitions.filter((d: { definition: string }) => d.definition !== mid);
    await r.fulfill({ response: res, json: body });
  });
  await l.getByTestId("as-child-crumb").first().click();
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await stencil(cv, "data").click();
  await wf.getByTestId("as-d-save").first().click();
  await expect(tabOf(wf, mid, "edit")).toHaveCount(0);
  await tabOf(wf, leaf, "edit").getByTestId("as-wtab-go").click();
  await expect(l.getByTestId("as-child-pin")).toHaveAttribute("data-calls", "false");
  await expect(l.getByTestId("as-child-adopt")).toHaveCount(0);
  await expect(l.getByTestId("as-child-bar")).toHaveAttribute("data-detached", "true");
  await expect(l.getByTestId("as-child-bar")).toHaveAttribute("data-site", "");
  await expect(l.getByTestId("as-child-pin")).toContainText("in Middle, which is no longer in the catalog");
  await expect(l.getByTestId("as-child-trail")).toHaveText("Main › Middle › Leaf");
  // Back shows Main without putting the focus on its own Call
  await l.getByTestId("as-child-back").click();
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await page.waitForTimeout(300);
  expect(await page.evaluate(() => document.activeElement?.getAttribute("data-node") ?? "")).not.toBe("Call");
  // Edit child at Main's Call: the same tab, attached to that call now, with its pin and its edit
  await selectNode(cv, "Call");
  await cv.getByTestId("as-d-call-edit").click();
  await expect(tabOf(wf, leaf, "edit")).toHaveAttribute("data-active", "true");
  await expect(wf.getByTestId("as-wtab")).toHaveCount(2);
  await expect(l.getByTestId("as-child-bar")).toHaveAttribute("data-detached", "false");
  await expect(l.getByTestId("as-child-bar")).toHaveAttribute("data-site", "Call");
  await expect(l.getByTestId("as-child-pin")).toHaveText(/^Call pins r1 · r\d+ is newer$/);
  await expect(l.getByTestId("as-child-adopt")).toBeVisible();
  await expect(l).toHaveAttribute("data-unsaved", "true");
  await expect(lcv.locator('[data-testid="dat-node"][data-data="data"]')).toHaveCount(1);
  expect(errs).toEqual([]);
});

test("Agent Studio child tabs: another project, another workspace or a new project asks before unsaved tabs are discarded; Cancel keeps them and creates nothing", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chp-${Date.now().toString(36)}`;
  const api = `/studio/stores/${store}`;
  const { view, project } = await blankProject(page, store);
  const leaf = await frozen(call, store, project, "Leaf", CHILD);
  const mid = await frozen(call, store, project, "Middle", ONE_CALL(leaf));
  const other = await frozen(call, store, project, "Other", CHILD);
  await frozen(call, store, project, "Main", parent(mid, other));
  const far = await call("POST", `${api}/projects`, { name: "Far", withRoot: false, requestId: `p-far-${store}` });
  expect(far.status, JSON.stringify(far.body)).toBe(201);
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);
  const dialog = page.getByTestId("confirm-dialog");
  const projectCount = async () => (await call("GET", `${api}/projects`)).body.projects.length as number;
  const before = await projectCount();
  // Middle, edited in a child tab; nothing else unsaved
  await selectNode(cv, "A");
  await cv.getByTestId("as-d-call-edit").click();
  const m = childOf(wf, mid);
  await stencil(designerCanvas(m), "data").click();
  await expect(m).toHaveAttribute("data-unsaved", "true");

  // the project picker asks; Cancel stays here with every tab
  await page.getByTestId("as-picker-project").selectOption({ label: "Far" });
  await expect(dialog).toContainText("Middle has unsaved changes. Opening another project closes Main and its child tabs");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(view).toHaveAttribute("data-project", project);
  await expect(page.getByTestId("as-picker-project")).toHaveValue(project);
  await expect(wf.getByTestId("as-wtab")).toHaveCount(2);
  await expect(m).toHaveAttribute("data-unsaved", "true");

  // so does a new project: Cancel creates none
  await page.getByTestId("as-project-new").click();
  await page.getByTestId("as-new-project").fill("Fresh");
  await page.getByTestId("as-new-project-go").click();
  await expect(dialog).toContainText("Creating a project closes Main and its child tabs");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await page.waitForTimeout(300);
  expect(await projectCount()).toBe(before);
  await expect(view).toHaveAttribute("data-project", project);
  await expect(m).toHaveAttribute("data-unsaved", "true");

  // and another workspace
  const picker = page.getByTestId("as-store");
  const elsewhere = (await picker.locator("option").evaluateAll((o) => o.map((x) => (x as HTMLOptionElement).value))).find((v) => v !== store)!;
  await picker.selectOption(elsewhere);
  await expect(dialog).toContainText("Opening another project closes Main and its child tabs");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(view).toHaveAttribute("data-store", store);
  await expect(picker).toHaveValue(store);
  await expect(m).toHaveAttribute("data-unsaved", "true");

  // confirmed, Far opens
  await page.getByTestId("as-picker-project").selectOption({ label: "Far" });
  await dialog.getByTestId("confirm-ok").click();
  await expect(view).toHaveAttribute("data-project", far.body.project);
  expect(errs).toEqual([]);
});

/** The frame the shown tab draws (the visible palette, design bar, canvas column, side panel and tab strip), rounded. */
async function frame(page: Page) {
  return page.evaluate(() => {
    const one = (sel: string) => {
      const all = [...document.querySelectorAll(`[data-testid="as-view"] [data-testid="as-workflow"] ${sel}`)].filter((e) => e.getClientRects().length > 0);
      if (all.length > 1) throw new Error(`${all.length} visible ${sel}`);
      if (!all[0]) return null;
      const r = all[0].getBoundingClientRect();
      return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) };
    };
    return { palette: one(".ncv-palette"), bar: one(".as-d-bar"), column: one(".ncv > .agentsys-canvas"), dock: one(".as-dock"), strip: one('[data-testid="as-tabs"]') };
  });
}
type Box = { x: number; y: number; w: number; h: number };
/** The tab strip is in the canvas column: under the design bar, between the palette and the side panel. */
function inColumn(f: Awaited<ReturnType<typeof frame>>) {
  const s = f.strip!, c = f.column!, p = f.palette!, d = f.dock!, b = f.bar!;
  expect(s.x).toBeGreaterThanOrEqual(c.x);
  expect(s.x + s.w).toBeLessThanOrEqual(c.x + c.w);
  expect(s.y).toBe(c.y);
  expect(s.y).toBeGreaterThanOrEqual(b.y + b.h);
  expect(s.x).toBeGreaterThanOrEqual(p.x + p.w);
  expect(s.x + s.w).toBeLessThanOrEqual(d.x);
}
const still = (f: Awaited<ReturnType<typeof frame>>, g: Awaited<ReturnType<typeof frame>>) => {
  expect(f.palette as Box).toEqual(g.palette);
  expect(f.dock as Box).toEqual(g.dock);
  expect(f.bar as Box).toEqual(g.bar);
  expect({ x: f.column!.x, y: f.column!.y, w: f.column!.w }).toEqual({ x: g.column!.x, y: g.column!.y, w: g.column!.w });
};

test("Agent Studio child tabs: the tab strip is in the canvas column, and switching tabs (a loaded child, a loading or a failed one) keeps the palette, the bar and the side panel in place", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `chg-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const childA = await frozen(call, store, project, "Child A", CHILD);
  const childB = await frozen(call, store, project, "Child B", CHILD);
  await frozen(call, store, project, "Main", parent(childA, childB));
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf);
  await selectNode(cv, "A");
  const alone = await frame(page);
  expect(alone.strip).toBeNull();

  // Edit child A: the strip opens at the top of the canvas column; the frame around it stays where it was
  await cv.getByTestId("as-d-call-edit").click();
  const a = childOf(wf, childA);
  await expect(a).toHaveAttribute("data-saved", "1");
  const inA = await frame(page);
  inColumn(inA);
  still(inA, alone);
  await expect(a.getByTestId("as-child-bar")).toBeVisible();
  const barBox = (await a.getByTestId("as-child-bar").boundingBox())!;
  expect(Math.round(barBox.y)).toBeGreaterThanOrEqual(inA.strip!.y + inA.strip!.h);
  expect(Math.round(barBox.x)).toBeGreaterThanOrEqual(inA.column!.x);
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");
  await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  const inMain = await frame(page);
  inColumn(inMain);
  still(inMain, inA);
  expect(inMain.strip).toEqual(inA.strip);
  // Open child: the read-only notice of the pinned revision is in its canvas column too
  await cv.getByTestId("cmp-open-child").click();
  const v = viewOf(wf, childA, 1);
  await expect(v.getByTestId("ncv-readonly")).toBeVisible();
  const inView = await frame(page);
  inColumn(inView);
  still(inView, inA);
  const notice = (await v.getByTestId("ncv-readonly").boundingBox())!;
  expect(Math.round(notice.x)).toBeGreaterThanOrEqual(inView.column!.x);
  expect(Math.round(notice.y)).toBeGreaterThan(inView.strip!.y);
  await wf.locator('[data-testid="as-wtab"][data-mode="view"]').getByTestId("as-wtab-close").click();
  await expect(rootTab(wf)).toHaveAttribute("data-active", "true");

  // one side panel for every tab: folded in the child, it is folded in the root; its panel tab is shared
  await tabOf(wf, childA, "edit").getByTestId("as-wtab-go").click();
  await a.getByTestId("as-dock-toggle").click();
  await expect(a.getByTestId("as-dock")).toHaveAttribute("data-open", "false");
  const folded = await frame(page);
  await rootTab(wf).getByTestId("as-wtab-go").click();
  await expect(wf.getByTestId("as-dock").first()).toHaveAttribute("data-open", "false");
  still(await frame(page), folded);
  await wf.getByTestId("as-dock-toggle").first().click();
  await wf.getByTestId("as-tab-runs").first().click();
  await tabOf(wf, childA, "edit").getByTestId("as-wtab-go").click();
  await expect(a.getByTestId("as-dock")).toHaveAttribute("data-open", "true");
  await expect(a.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
  still(await frame(page), inA);
  await a.getByTestId("as-tab-inspector").click();
  await rootTab(wf).getByTestId("as-wtab-go").click();

  // Edit child B while its definition is still loading: the same frame; the tab can be left and closed
  const own = `/api/v1/studio/stores/${store}/definitions/${childB}`;
  let release = () => {};
  const held = new Promise<void>((r) => { release = r; });
  let failing = false;
  await page.route((u) => u.pathname === own && !u.search, async (r) => {
    if (failing) return r.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "unavailable", message: "store busy" } }) });
    await held;
    await r.fallback().catch(() => undefined);
  });
  try {
    await selectNode(cv, "B");
    await cv.getByTestId("as-d-call-edit").click();
    const b = wf.locator(`[data-testid="as-child-slot"][data-definition="${childB}"] > [data-testid="as-workflow"]`);
    await expect(b).toHaveAttribute("data-state", "loading");
    await expect(tabOf(wf, childB, "edit")).toHaveAttribute("data-active", "true");
    const loading = await frame(page);
    inColumn(loading);
    still(loading, inA);
    expect(loading.strip!.y).toBe(inA.strip!.y);
    // its side panel folds as the others do (one panel for all tabs)
    await b.getByTestId("as-dock-toggle").click();
    await expect(b.getByTestId("as-dock")).toHaveAttribute("data-open", "false");
    const loadingFolded = await frame(page);
    inColumn(loadingFolded);
    await rootTab(wf).getByTestId("as-wtab-go").click();
    await expect(wf.getByTestId("as-dock").first()).toHaveAttribute("data-open", "false");
    still(await frame(page), loadingFolded);
    await wf.getByTestId("as-dock-toggle").first().click();
    await expect(wf.getByTestId("as-dock").first()).toHaveAttribute("data-open", "true");
    await tabOf(wf, childB, "edit").getByTestId("as-wtab-go").click();
    still(await frame(page), loading);
    await rootTab(wf).getByTestId("as-wtab-go").click();
    await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "B");
    await tabOf(wf, childB, "edit").getByTestId("as-wtab-go").click();
    await expect(b).toHaveAttribute("data-state", "loading");
    await tabOf(wf, childB, "edit").getByTestId("as-wtab-close").click();
    await expect(tabOf(wf, childB, "edit")).toHaveCount(0);
    await expect(rootTab(wf)).toHaveAttribute("data-active", "true");

    // the read fails: the failed tab keeps the frame, Retry, and can be left and closed
    failing = true;
    await cv.getByTestId("as-d-call-edit").click();
    await expect(b).toHaveAttribute("data-state", "failed");
    await expect(b.getByTestId("as-load-retry")).toBeVisible();
    const failed = await frame(page);
    inColumn(failed);
    still(failed, inA);
    await tabOf(wf, childA, "edit").getByTestId("as-wtab-go").click();
    await expect(a.getByTestId("as-title").first()).toBeVisible();
    await tabOf(wf, childB, "edit").getByTestId("as-wtab-go").click();
    await expect(b.getByTestId("as-loading")).toContainText("could not be loaded");
    await tabOf(wf, childB, "edit").getByTestId("as-wtab-close").click();
    await expect(tabOf(wf, childB, "edit")).toHaveCount(0);
    await expect(wf.getByTestId("as-wtab")).toHaveCount(2);
  } finally {
    release();
  }
  expect(errs).toEqual([]);
});
