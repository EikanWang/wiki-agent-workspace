/** Agent Studio Designer, the Focus view (NativeCanvas.tsx): the main workflow only, its Loops, child workflows and
 * data nodes folded and each opened on its own, in a compact layout with positions of its own; Full view shows
 * everything again. Folding is layout only: the definition and the full view's positions stay as they were, editing
 * still works, and the Focus state is kept across a reload. The graph is authored through the store API in a new
 * store's blank project and grouped into a Loop in the Designer; nothing calls a provider. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, dat, login, op, port, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const add = (left: string, right: string, value: string, next: string) =>
  ({ kind: "task", handler: "core.add@1", in: { left, right }, out: { value }, next: { done: { node: next } } });
const FLOW = {
  schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer", input: "y" }, a: { type: "Integer" }, b: { type: "Integer" }, c: { type: "Integer" }, r: { type: "Integer" } },
  nodes: {
    A: add("x", "x", "a", "B"), B: add("a", "y", "b", "C"), C: add("b", "a", "c", "End"),
    End: { kind: "end", handler: "core.value-end@1", in: { value: "c" }, out: { value: "r" } },
  },
};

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

const size = async (v: Locator) => {
  const g = v.getByTestId("dat-graph");
  const [, , w, h] = (await g.getAttribute("viewBox"))!.split(" ").map(Number);
  return { w, h };
};
const toggle = (v: Locator, what: "loop" | "data", node: string) => v.locator(`[data-testid="ncv-focus-${what}"][data-node="${node}"]`);

test("Agent Studio Focus view: only the main workflow is drawn; each Loop and each node's data opens on its own, in a compact layout of its own; Full view shows everything; folding never changes the definition and is kept across a reload", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `fcs-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const id = await frozen(call, store, project, "Flow", FLOW);
  const wf = await openFlow(page, view, store, "Flow");
  await expect(wf).toHaveAttribute("data-saved", "1");
  const cv = wf.getByTestId("as-d-canvas").first();

  // group B and C into a Loop: the definition the Focus view must keep
  await selectNode(cv, "B");
  await cv.locator('[data-testid="dat-op"][data-node="C"]').click({ modifiers: ["Shift"] });
  await cv.locator('[data-testid="dat-op"][data-node="B"]').click({ modifiers: ["Shift"] });
  await wf.getByTestId("as-more").click();
  await wf.getByTestId("ncv-group").click();
  const inspector = cv.getByTestId("ncv-node-inspector");
  await expect(inspector).toHaveAttribute("data-kind", "loop");
  const loop = (await inspector.getAttribute("data-node"))!;
  await expect(op(cv, `${loop}/B`)).toBeVisible();
  await expect(op(cv, `${loop}/C`)).toBeVisible();
  await wf.getByTestId("as-d-save").first().click();
  await expect(wf.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  const before = (await call("GET", `${api}/definitions/${id}`)).body.draft;
  const full = await size(cv);
  const dataCount = await cv.getByTestId("dat-node").count();
  expect(dataCount).toBeGreaterThan(5);

  // Focus: the main workflow, A → the Loop → End; the Loop is one node, every data node folded, no data ports drawn
  await cv.getByTestId("ncv-mode-focus").click();
  await expect(cv.getByTestId("dat-graph")).toHaveAttribute("data-mode", "focus");
  const bar = cv.getByTestId("ncv-focus-bar");
  await expect(bar).toHaveAttribute("data-loops", "1");
  await expect(bar).toHaveAttribute("data-nodes", "2");
  await expect(bar).toHaveAttribute("data-data", String(dataCount));
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);
  for (const n of ["A", loop, "End"]) await expect(op(cv, n)).toBeVisible();
  await expect(op(cv, `${loop}/B`)).toHaveCount(0);
  await expect(port(cv, "A", "left", "in")).toHaveCount(0);
  await expect(port(cv, "A", "done", "outcome")).toHaveCount(1);
  await expect(cv.locator(`[data-testid="dat-route"][data-from="A"][data-to="${loop}"]`)).toHaveCount(1);
  await expect(toggle(cv, "loop", loop)).toHaveAttribute("data-expanded", "false");
  await expect(toggle(cv, "loop", loop)).toHaveAttribute("data-count", "2");
  const compact = await size(cv);
  expect(compact.w).toBeLessThan(full.w);
  expect(compact.h).toBeLessThan(full.h);

  // open the Loop on its own (by keyboard): its body is drawn inside it, its data stay folded
  await toggle(cv, "loop", loop).focus();
  await page.keyboard.press("Enter");
  await expect(toggle(cv, "loop", loop)).toHaveAttribute("data-expanded", "true");
  await expect(op(cv, `${loop}/B`)).toBeVisible();
  await expect(op(cv, `${loop}/C`)).toBeVisible();
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);
  await expect(bar).toHaveAttribute("data-loops", "0");

  // the data of A on its own: its data nodes, ports and connectors appear; one of them is hidden again by itself
  await expect(toggle(cv, "data", "A")).toHaveAttribute("data-count", "2");
  await toggle(cv, "data", "A").click();
  await expect(toggle(cv, "data", "A")).toHaveAttribute("data-expanded", "true");
  await expect(dat(cv, "x")).toBeVisible();
  await expect(dat(cv, "a")).toBeVisible();
  await expect(dat(cv, "y")).toHaveCount(0);
  await expect(port(cv, "A", "left", "in")).toHaveCount(1);
  await expect(cv.locator('[data-testid="dat-flow"][data-data="x"][data-node="A"][data-port="left"]')).toHaveCount(1);
  await cv.locator('[data-testid="ncv-focus-hide"][data-data="x"]').click();
  await expect(dat(cv, "x")).toHaveCount(0);
  await expect(dat(cv, "a")).toBeVisible();
  await expect(toggle(cv, "data", "A")).toHaveAttribute("data-expanded", "false");

  // a node moved in Focus keeps a position of its own: the full view's layout is untouched
  const end = op(cv, "End"), was = await end.getAttribute("transform");
  const box = (await end.boundingBox())!;
  await page.mouse.move(box.x + 30, box.y + 12);
  await page.mouse.down();
  await page.mouse.move(box.x + 110, box.y + 92, { steps: 8 });
  await page.mouse.up();
  await expect.poll(() => end.getAttribute("transform")).not.toBe(was);

  // editing still works in Focus: an input rewired in the inspector, then undone
  await selectNode(cv, "A");
  await cv.getByTestId("ncv-in-right").selectOption("y");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await expect(toggle(cv, "data", "A")).toHaveAttribute("data-count", "3");
  await wf.getByTestId("as-d-undo").first().click();
  await expect(cv.getByTestId("ncv-in-right")).toHaveValue("x");

  // layout only: the stored body is the grouped one, the Focus state is stored beside the full view's positions
  await wf.getByTestId("as-d-save").first().click();
  await expect(wf.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  await expect.poll(async () => (await call("GET", `${api}/definitions/${id}`)).body.draft.layout.focus?.nodes?.End ?? null).not.toBeNull();
  const after = (await call("GET", `${api}/definitions/${id}`)).body.draft;
  expect(after.body).toEqual(before.body);
  expect(after.layout.nodes ?? {}).toEqual(before.layout.nodes ?? {});
  expect(after.layout.view.mode).toBe("focus");
  expect(after.layout.focus.open).toEqual([loop]);
  expect(after.layout.focus.shown).toEqual(["a"]);

  // a reload opens the same Focus view
  const again = await openFlow(page, view, store, "Flow");
  const cv2 = again.getByTestId("as-d-canvas").first();
  await expect(cv2.getByTestId("dat-graph")).toHaveAttribute("data-mode", "focus");
  await expect(op(cv2, `${loop}/B`)).toBeVisible();
  await expect(dat(cv2, "a")).toBeVisible();
  await expect(dat(cv2, "x")).toHaveCount(0);

  // Fold all: the main workflow again; Full view: every node, Loop body and data node, at the full view's positions
  await cv2.getByTestId("ncv-focus-fold-all").click();
  await expect(op(cv2, `${loop}/B`)).toHaveCount(0);
  await expect(cv2.getByTestId("dat-node")).toHaveCount(0);
  await cv2.getByTestId("ncv-full-view").click();
  await expect(cv2.getByTestId("dat-graph")).toHaveAttribute("data-mode", "combined");
  await expect(cv2.getByTestId("ncv-focus-bar")).toHaveCount(0);
  await expect(cv2.getByTestId("dat-node")).toHaveCount(dataCount);
  await expect(op(cv2, `${loop}/C`)).toBeVisible();
  await expect(port(cv2, "A", "left", "in")).toHaveCount(1);
  expect(await size(cv2)).toEqual(full);
  expect(errs).toEqual([]);
});
