/** Agent Studio Designer, the Main flow view (NativeCanvas.tsx; the layout mode "focus"): the main workflow only, its
 * Loops, child workflows and data nodes folded and each opened on its own, in a compact layout with positions of its
 * own; Full view shows everything again. Folding is layout only: the definition and the full view's positions and
 * call expansion stay as they were, editing still works, a hidden selection moves to what is drawn, and the state is
 * kept across a reload. The graphs are authored through the store API in a new store's blank project (a Loop is
 * grouped in the Designer); nothing calls a provider. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, dat, login, op, port, rename, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const add = (left: string, right: string, value: string, next: string) =>
  ({ kind: "task", handler: "core.add@1", in: { left, right }, out: { value }, next: { done: { node: next } } });
const FLOW = {
  schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer", input: "y" }, a: { type: "Integer" }, b: { type: "Integer" }, c: { type: "Integer" }, r: { type: "Integer" }, u: { type: "Integer", literal: 7 } },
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

test("Main flow: saved cards above and left of zero are visible and selectable at zoom", async ({ page }) => {
  const { call } = await login(page);
  const store = `edges-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const layout = { view: { mode: "focus", zoom: 0.7, x: 477, y: 0 }, focus: {
    shown: ["x", "y", "u"], data: { x: { x: 1557, y: -57 }, y: { x: 1301, y: -43 }, u: { x: -220, y: 150 } },
  } };
  const draft = await call("POST", `/studio/stores/${store}/drafts`, {
    project, kind: "workflow", name: "Edges", body: FLOW, layout, requestId: `edges-${store}`,
  });
  expect(draft.status).toBe(201);
  const wf = await openFlow(page, view, store, "Edges");
  for (const key of ["x", "y", "u"]) {
    if (key === "u") await wf.getByTestId("ncv-fit").click();
    const card = dat(wf, key).locator(":scope > rect");
    await expect(card).toBeInViewport({ ratio: 0.99 });
    await card.click();
    await expect(wf.getByTestId("ncv-data-name")).toHaveValue(key);
  }
});

test("Agent Studio Main flow view: only the main workflow is drawn; each Loop and each node's data opens on its own, in a compact layout of its own; Full view shows everything; folding never changes the definition and is kept across a reload", async ({ page }) => {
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

  // a node inside the Loop is selected in the full view: entering Main flow moves the selection to the folded Loop
  await selectNode(cv, `${loop}/C`);
  await expect(inspector).toHaveAttribute("data-node", `${loop}/C`);

  // Main flow: the main workflow, A → the Loop → End; the Loop is one node, every data node folded, no data ports drawn
  await expect(cv.getByTestId("ncv-mode-focus")).toHaveText("Main flow");
  await cv.getByTestId("ncv-mode-focus").click();
  await expect(inspector).toHaveAttribute("data-node", loop);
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

  // the folded Loop's data toggle offers only the values outside it (its own iteration data stay inside), and toggles back
  const values = cv.getByTestId("ncv-focus-values"), value = (key: string) => values.locator(`[data-testid="ncv-focus-value"][data-data="${key}"]`);
  await values.locator("summary").click();
  const inner = (await values.getByTestId("ncv-focus-value").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-data")!))).filter((k) => k.startsWith(`${loop}/`));
  expect(inner.length).toBeGreaterThan(0);
  const outer = Number(await toggle(cv, "data", loop).getAttribute("data-count"));
  expect(outer).toBeGreaterThan(0);
  await toggle(cv, "data", loop).click();
  await expect(toggle(cv, "data", loop)).toHaveAttribute("data-expanded", "true");
  await expect(cv.getByTestId("dat-node")).toHaveCount(outer);
  for (const k of inner) await expect(dat(cv, k)).toHaveCount(0);
  await toggle(cv, "data", loop).click();
  await expect(toggle(cv, "data", loop)).toHaveAttribute("data-expanded", "false");
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);

  // the chooser shows one value by itself: an unconnected literal, then a value inside the folded Loop (opening it)
  await expect(value("u")).toHaveAccessibleName("Show u");
  await value("u").check();
  await expect(dat(cv, "u")).toBeVisible();
  await expect(cv.getByTestId("dat-node")).toHaveCount(1);
  await value("u").uncheck();
  await expect(dat(cv, "u")).toHaveCount(0);
  await expect(value(inner[0])).toHaveAccessibleName(`Show ${inner[0].slice(loop.length + 1)} in the Loop ${loop} (opens ${loop})`);
  await value(inner[0]).check();
  await expect(dat(cv, inner[0])).toBeVisible();
  await expect(cv.getByTestId("dat-node")).toHaveCount(1);
  await expect(toggle(cv, "loop", loop)).toHaveAttribute("data-expanded", "true");
  await value(inner[0]).uncheck();
  await expect(dat(cv, inner[0])).toHaveCount(0);
  await values.locator("summary").click();

  // Fold all with a node inside the Loop selected: the selection (and so the delete target) moves to the folded Loop
  await selectNode(cv, `${loop}/B`);
  await cv.getByTestId("ncv-focus-fold-all").click();
  await expect(op(cv, `${loop}/B`)).toHaveCount(0);
  await expect(inspector).toHaveAttribute("data-node", loop);
  await expect(cv.getByTestId("ncv-focus-fold-all")).toHaveCount(0);
  // a later diagnostic of a node inside the folded Loop still opens it and selects that node
  await wf.getByTestId("as-d-validate").click();
  const diag = wf.locator(`[data-testid="as-d-diagnostic"][data-node^="${loop}/"]`).first();
  const target = (await diag.getAttribute("data-node"))!;
  await diag.getByTestId("as-d-diagnostic-go").click();
  await expect(toggle(cv, "loop", loop)).toHaveAttribute("data-expanded", "true");
  await expect(op(cv, target)).toBeVisible();
  await expect(inspector).toHaveAttribute("data-node", target);
  await toggle(cv, "loop", loop).click();
  await expect(inspector).toHaveAttribute("data-node", loop);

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

const LONG = "a_long_loop_name_that_the_values_chooser_has_to_wrap";
for (const width of [1024, 1680]) {
  test(`Agent Studio Main flow view: the Values chooser stays inside the canvas and its long scoped names stay usable at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 900 });
    const { call, errs } = await login(page);
    const store = `fcv-${width}-${Date.now().toString(36)}`;
    const { view, project } = await blankProject(page, store);
    await frozen(call, store, project, "Flow", { ...FLOW, data: { ...FLOW.data, [`${LONG}_unconnected`]: { type: "Integer", literal: 1 } } });
    const wf = await openFlow(page, view, store, "Flow");
    const cv = wf.getByTestId("as-d-canvas").first();
    await selectNode(cv, "B");
    await cv.locator('[data-testid="dat-op"][data-node="C"]').click({ modifiers: ["Shift"] });
    await cv.locator('[data-testid="dat-op"][data-node="B"]').click({ modifiers: ["Shift"] });
    await wf.getByTestId("as-more").click();
    await wf.getByTestId("ncv-group").click();
    await expect(cv.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "loop");
    await rename(cv, "ncv-name", LONG);
    await expect(op(cv, `${LONG}/B`)).toBeVisible();

    await cv.getByTestId("ncv-mode-focus").click();
    const values = cv.getByTestId("ncv-focus-values"), list = cv.getByTestId("ncv-focus-list");
    await values.locator("summary").click();
    await expect(list).toBeVisible();
    const keys = await list.getByTestId("ncv-focus-value").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-data")!));
    const scoped = keys.filter((k) => k.startsWith(`${LONG}/`));
    expect(scoped.length).toBeGreaterThan(0);
    const inside = async () => {
      const c = (await cv.getByTestId("ncv-box").boundingBox())!, l = (await list.boundingBox())!, s = (await values.locator("summary").boundingBox())!;
      expect(l.x).toBeGreaterThanOrEqual(c.x);
      expect(l.x + l.width).toBeLessThanOrEqual(c.x + c.width + 0.5);
      expect(l.x + l.width).toBeLessThanOrEqual(width);
      expect(l.y).toBeGreaterThanOrEqual(s.y + s.height);
      // under its summary where the canvas allows: its left edge never lies right of the summary's
      expect(l.x).toBeLessThanOrEqual(s.x + 0.5);
      return l;
    };
    const l = await inside();
    for (const k of [...scoped, `${LONG}_unconnected`]) {
      const row = list.locator("label").filter({ has: page.locator(`[data-data="${k}"]`) }), r = (await row.boundingBox())!;
      expect(r.x + r.width).toBeLessThanOrEqual(l.x + l.width + 0.5);
      // the checkbox stays beside the start of its (wrapped) name
      const b = (await row.getByTestId("ncv-focus-value").boundingBox())!;
      expect(b.y).toBeLessThan(r.y + 12);
      expect((await row.locator("span").first().boundingBox())!.x).toBeGreaterThan(b.x + b.width - 0.5);
    }
    // each long-named value is shown by itself from its own checkbox, and hidden again
    for (const k of [scoped[0], `${LONG}_unconnected`]) {
      const box = list.locator(`[data-testid="ncv-focus-value"][data-data="${k}"]`);
      await box.check();
      await expect(dat(cv, k)).toBeVisible();
      await expect(cv.getByTestId("dat-node")).toHaveCount(1);
      await expect(list).toBeVisible();
      await inside();
      await box.uncheck();
      await expect(dat(cv, k)).toHaveCount(0);
    }
    expect(errs).toEqual([]);
  });
}

const CHILD = {
  schemaVersion: 4, registry: "studio@1", entry: "Add", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer" }, r: { type: "Integer" } },
  nodes: {
    Add: { kind: "task", handler: "core.add@1", in: { left: "x", right: "x" }, out: { value: "y" }, next: { done: { node: "End" } } },
    End: { kind: "end", handler: "core.value-end@1", in: { value: "y" }, out: { value: "r" } },
  },
};
const callOf = (id: string, x: string, value: string, next: string) =>
  ({ kind: "workflowAgent", workflow: { id, revision: 1 }, in: { x }, out: { value }, next: { completed: { node: next } } });

test("Agent Studio Main flow view: child workflows fold independently of the full view; Expand all and Fold all cover calls, Loops and data and are offered only when they do something", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `fcc-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const child = await frozen(call, store, project, "Child", CHILD);
  await frozen(call, store, project, "Caller", {
    schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
    data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, b: { type: "Integer" }, r: { type: "Integer" } },
    nodes: { A: callOf(child, "x", "a", "B"), B: callOf(child, "a", "b", "End"), End: { kind: "end", handler: "core.value-end@1", in: { value: "b" }, out: { value: "r" } } },
  });
  const wf = await openFlow(page, view, store, "Caller");
  const cv = wf.getByTestId("as-d-canvas").first();
  const callToggle = (n: string) => cv.locator(`[data-testid="ncv-call-toggle"][data-node="${n}"]`);

  // the full view expands A inline
  await callToggle("A").click();
  await expect(callToggle("A")).toHaveAttribute("data-expanded", "true");
  await expect(callToggle("B")).toHaveAttribute("data-expanded", "false");

  // Main flow starts with both children folded: its own expansion, not the full view's
  await cv.getByTestId("ncv-mode-focus").click();
  const bar = cv.getByTestId("ncv-focus-bar");
  for (const n of ["A", "B"]) await expect(callToggle(n)).toHaveAttribute("data-expanded", "false");
  await expect(bar).toHaveAttribute("data-calls", "2");
  await expect(bar.getByTestId("ncv-focus-fold-all")).toHaveCount(0);

  // one child on its own, then Expand all opens every child (and shows the data): nothing is left to expand
  await callToggle("B").click();
  await expect(callToggle("B")).toHaveAttribute("data-expanded", "true");
  await expect(bar).toHaveAttribute("data-calls", "1");
  await bar.getByTestId("ncv-focus-expand-all").click();
  for (const n of ["A", "B"]) await expect(callToggle(n)).toHaveAttribute("data-expanded", "true");
  await expect(cv.getByTestId("dat-node")).toHaveCount(4);
  await expect(bar).toHaveAttribute("data-calls", "0");
  await expect(bar.getByTestId("ncv-focus-expand-all")).toHaveCount(0);
  await wf.getByTestId("as-more").click();
  await expect(wf.getByTestId("ncv-expand-all")).toBeDisabled();
  await expect(wf.getByTestId("ncv-fold-all")).toBeEnabled();
  // Fold all (the More menu's) folds the children again
  await wf.getByTestId("ncv-fold-all").click();
  for (const n of ["A", "B"]) await expect(callToggle(n)).toHaveAttribute("data-expanded", "false");
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);
  await expect(bar.getByTestId("ncv-focus-fold-all")).toHaveCount(0);
  await expect(bar.getByTestId("ncv-focus-expand-all")).toBeVisible();

  // the full view kept its own expansion
  await bar.getByTestId("ncv-full-view").click();
  await expect(callToggle("A")).toHaveAttribute("data-expanded", "true");
  await expect(callToggle("B")).toHaveAttribute("data-expanded", "false");
  expect(errs).toEqual([]);
});
