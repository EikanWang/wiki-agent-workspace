/** Agent Studio Designer, "View data flow only" (NativeCanvas.tsx, NodeMenu and isolatedGeometry): a right-click (or
 * the Menu key / Shift+F10) on a node, an Agent, a Loop or a data card opens a context menu; its item draws only that
 * item and what is connected to it through data (inputs, outputs, producers, consumers), with no control route. The
 * view has its own zoom and pan; Back or Esc restores the view it left (pan, zoom, selection, Main flow's folding), and
 * the stored layout and definition never change. The graphs are authored through the store API; nothing calls a
 * provider. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, dat, designerCanvas, login, op, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const add = (left: string, right: string, value: string, next: string) =>
  ({ kind: "task", handler: "core.add@1", in: { left, right }, out: { value }, next: { done: { node: next } } });
const WRITER = { title: "Writer", role: "", instructions: "Write about the number.", model: { adapter: "agent-cli", settings: {} }, skill: "workflow.agent@1", tools: [],
  inputs: { n: { type: "Integer" } }, outputs: { w: { type: "Integer" } }, outcomes: { done: ["w"] } };
const FLOW = {
  schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"], agents: { Writer: WRITER },
  data: { x: { type: "Integer", input: "x" }, y: { type: "Integer", input: "y" }, a: { type: "Integer" }, b: { type: "Integer" }, c: { type: "Integer" }, r: { type: "Integer" },
    w: { type: "Integer" }, u: { type: "Integer", literal: 7 } },
  nodes: {
    A: add("x", "x", "a", "W"),
    W: { kind: "agent", handler: "agent:Writer", role: "agent.Writer", skill: "workflow.agent@1", in: { n: "a" }, out: { w: "w" }, next: { done: { node: "B" } } },
    B: add("a", "y", "b", "C"), C: add("b", "a", "c", "End"),
    End: { kind: "end", handler: "core.value-end@1", in: { value: "c" }, out: { value: "r" } },
  },
};

async function draft(call: Call, store: string, project: string, name: string, layout: unknown, body: unknown = FLOW) {
  const d = await call("POST", `/studio/stores/${store}/drafts`, { project, kind: "workflow", name, body, layout, requestId: `d-${name}-${store}` });
  expect(d.status, JSON.stringify(d.body)).toBe(201);
  return d.body.definition as string;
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
const stored = async (call: Call, store: string, id: string) => {
  const d = (await call("GET", `/studio/stores/${store}/definitions/${id}`)).body.draft;
  return { body: d.body, layout: d.layout };
};
const menu = (page: Page) => page.getByTestId("ncv-menu");
const panOf = (box: Locator) => box.evaluate((b) => [b.scrollLeft, b.scrollTop]);
/** A real right-click near the top left of the part of `target` the canvas box shows (locator.click would scroll it
    into view first). */
async function rightClick(page: Page, box: Locator, target: Locator) {
  const b = (await box.boundingBox())!, t = (await target.locator(":scope > rect").first().boundingBox())!;
  const x0 = Math.max(b.x, t.x), y0 = Math.max(b.y, t.y), x1 = Math.min(b.x + b.width - 16, t.x + t.width), y1 = Math.min(b.y + b.height - 16, t.y + t.height);
  expect(x1 - x0, "a visible part to click").toBeGreaterThan(14);
  expect(y1 - y0, "a visible part to click").toBeGreaterThan(12);
  await page.mouse.click(x0 + 8, y0 + 8, { button: "right" });
}
/** Keyboard focus without the browser's scroll into view. */
const focusOnly = (target: Locator) => target.evaluate((el) => (el as SVGGElement).focus({ preventScroll: true }));
async function isolate(page: Page, box: Locator, target: Locator) {
  await rightClick(page, box, target);
  await expect(menu(page)).toBeVisible();
  await page.getByTestId("ncv-menu-isolate").click();
  await expect(menu(page)).toHaveCount(0);
}
const shownOps = (cv: Locator) => cv.getByTestId("dat-op").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-node")).sort());
const shownData = (cv: Locator) => cv.getByTestId("dat-node").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-data")).sort());

test("Canvas menu tidies Main flow in one undoable step; node and data menus control clutter", async ({ page }) => {
  const { call } = await login(page);
  const store = `tidy-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const id = await draft(call, store, project, "Tidy", { view: { mode: "focus" }, nodes: { A: { x: 70, y: 60 } },
    focus: { nodes: { A: { x: 40, y: 320, w: 340 } }, shown: ["x"] } });
  const cv = designerCanvas(await openFlow(page, view, store, "Tidy")), box = cv.getByTestId("ncv-box");
  const action = (name: string) => menu(page).getByRole("menuitem", { name, exact: true }).click();
  const a = op(cv, "A");
  await expect(a).toBeVisible();
  const before = await a.getAttribute("transform");
  await box.click({ button: "right", position: { x: 5, y: 5 } });
  await action("Tidy layout");
  await expect(a).not.toHaveAttribute("transform", before!);
  await expect.poll(async () => (await stored(call, store, id)).layout.focus.nodes).toEqual({});
  const saved = await stored(call, store, id);
  expect(saved.layout.nodes.A).toEqual({ x: 70, y: 60 });
  expect(saved.layout.focus.shown).toEqual(["x"]);
  await page.keyboard.press("Control+z");
  await expect(a).toHaveAttribute("transform", before!);
  await focusOnly(a);
  await page.keyboard.press("Shift+F10");
  await action("Show connected data");
  await expect(dat(cv, "a")).toBeVisible();
  await focusOnly(dat(cv, "a"));
  await page.keyboard.press("Shift+F10");
  await action("Hide data card");
  await expect(dat(cv, "a")).toHaveCount(0);
  await box.focus();
  await page.keyboard.press("Shift+F10");
  await action("Add data here");
  await expect(cv.getByTestId("dat-node")).toHaveCount(2);
});

test("Control and data arrows point toward the Agent and stop clear of its card and input", async ({ page }) => {
  const { call } = await login(page);
  const store = `arrows-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  await draft(call, store, project, "Arrows", { view: { mode: "combined", zoom: 1 } });
  const cv = designerCanvas(await openFlow(page, view, store, "Arrows"));
  const card = op(cv, "W").locator(":scope > rect").first();
  const input = cv.locator('[data-testid="ncv-port"][data-node="W"][data-dir="in"] circle');
  for (const [selector, target] of [
    ['[data-testid="dat-route"][data-from="A"][data-to="W"] path', card],
    ['[data-testid="dat-flow"][data-node="W"][data-dir="in"] path', input],
  ] as const) {
    const path = cv.locator(selector);
    await expect(path).toBeVisible();
    const tip = await path.evaluate((el: SVGPathElement) => {
      const marker = document.getElementById(el.getAttribute("marker-end")!.slice(5, -1));
      if (!(marker instanceof SVGMarkerElement) || marker.ownerSVGElement !== el.ownerSVGElement) throw new Error("Missing local arrowhead");
      const length = el.getTotalLength();
      const end = el.getPointAtLength(length), back = el.getPointAtLength(length - 10);
      return { x: end.matrixTransform(el.getScreenCTM()!).x, dx: end.x - back.x };
    });
    expect(tip.dx).toBeCloseTo(10, 1);
    const gap = (await target.boundingBox())!.x - tip.x;
    expect(gap).toBeGreaterThan(1);
    expect(gap).toBeLessThan(12);
  }
});

test("View data flow only: a node's, an Agent's and a data card's flow by right-click or keyboard, empty and dismissed cases, and Back restores pan, zoom and selection without touching the layout", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dfl-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const id = await draft(call, store, project, "Flow", { view: { mode: "combined", zoom: 1.6, x: 150, y: 0 } });
  const wf = await openFlow(page, view, store, "Flow");
  const cv = designerCanvas(wf), box = cv.getByTestId("ncv-box"), bar = cv.getByTestId("ncv-iso-bar");
  const inspector = cv.getByTestId("ncv-node-inspector");
  await expect(cv.getByTestId("ncv-zoom")).toHaveText("160%");
  await expect.poll(() => box.evaluate((b) => [b.scrollLeft, b.scrollTop])).toEqual([150, 0]);
  await selectNode(cv, "End");
  expect(await cv.getByTestId("dat-route").count()).toBeGreaterThan(0);
  await expect(cv.getByTestId("ncv-size")).toHaveCount(1);
  // pan so that B is cut by the right edge of the canvas, and let that pan be stored: it is the view to return to
  const bb = (await box.boundingBox())!, tb = (await op(cv, "B").boundingBox())!;
  await box.evaluate((el, dx) => { el.scrollLeft += dx; }, Math.round(tb.x - (bb.x + bb.width - 16 - 60)));
  await page.waitForTimeout(800);
  const pan = await panOf(box);
  const cutB = (await op(cv, "B").boundingBox())!;
  expect(cutB.x + cutB.width).toBeGreaterThan(bb.x + bb.width - 16);
  const before = await stored(call, store, id);
  expect(before.layout.view).toEqual({ mode: "combined", zoom: 1.6, x: pan[0], y: pan[1] });

  // a right-click on the visible part opens the menu on its first item without scrolling the canvas; Esc closes it
  // and gives the focus back to the node, still without a scroll
  await rightClick(page, box, op(cv, "B"));
  await expect(menu(page)).toHaveAttribute("data-key", "B");
  await expect(menu(page)).toHaveAttribute("role", "menu");
  await expect(page.getByTestId("ncv-menu-isolate")).toBeFocused();
  await expect(page.getByTestId("ncv-menu-back")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(menu(page)).toHaveCount(0);
  await expect(op(cv, "B")).toBeFocused();
  await expect(bar).toHaveCount(0);
  expect(await panOf(box)).toEqual(pan);
  // a click elsewhere dismisses it too
  await rightClick(page, box, op(cv, "B"));
  await expect(menu(page)).toBeVisible();
  await page.mouse.click(5, 5);
  await expect(menu(page)).toHaveCount(0);

  // B's flow: its inputs a and y, its output b, a's producer A and b's consumer C; no route, no other node
  await rightClick(page, box, op(cv, "B"));
  expect(await panOf(box)).toEqual(pan);
  await page.getByTestId("ncv-menu-isolate").click();
  await expect(bar).toHaveAttribute("data-key", "B");
  await expect(bar).toHaveAttribute("data-ins", "2");
  await expect(bar).toHaveAttribute("data-outs", "1");
  await expect(bar).toHaveAttribute("data-producers", "1");
  await expect(bar).toHaveAttribute("data-consumers", "1");
  expect(await shownOps(cv)).toEqual(["A", "B", "C"]);
  expect(await shownData(cv)).toEqual(["a", "b", "y"]);
  await expect(cv.getByTestId("dat-route")).toHaveCount(0);
  await expect(cv.getByTestId("ncv-start")).toHaveCount(0);
  await expect(cv.getByTestId("dat-graph")).toHaveAttribute("data-isolated", "B");
  const flows = await cv.getByTestId("dat-flow").evaluateAll((xs) => xs.map((x) => `${x.getAttribute("data-node")}.${x.getAttribute("data-port")}:${x.getAttribute("data-data")}`).sort());
  // C also reads a, which is not B's output: that connector is not B's flow
  expect(flows).toEqual(["A.value:a", "B.left:a", "B.right:y", "B.value:b", "C.left:b"]);
  await expect(inspector).toHaveAttribute("data-node", "B");
  await expect(op(cv, "B")).toBeFocused();
  // the view has its own zoom and starts at the top left, fitted at most 100%
  await expect.poll(() => box.evaluate((b) => [b.scrollLeft, b.scrollTop])).toEqual([0, 0]);
  const z = Number((await cv.getByTestId("ncv-zoom").textContent())!.replace("%", ""));
  expect(z).toBeLessThanOrEqual(100);
  await cv.getByTestId("ncv-zoom-in").click();
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(`${Math.min(200, z + 10)}%`);
  // the view is read-only for the layout: no resize grip, no Width / Height fields, no drag of a card
  await expect(cv.getByTestId("ncv-resize")).toHaveCount(0);
  await expect(cv.getByTestId("ncv-size")).toHaveCount(0);
  const was = await op(cv, "A").getAttribute("transform");
  const ab = (await op(cv, "A").boundingBox())!;
  await page.mouse.move(ab.x + 30, ab.y + 10); await page.mouse.down(); await page.mouse.move(ab.x + 120, ab.y + 90, { steps: 6 }); await page.mouse.up();
  expect(await op(cv, "A").getAttribute("transform")).toBe(was);

  // a data card's flow from inside the view: a is written by A and read by W, B and C; the menu offers Back too
  await rightClick(page, box, dat(cv, "a"));
  await expect(page.getByTestId("ncv-menu-back")).toHaveText("Back to Combined");
  await page.getByTestId("ncv-menu-isolate").click();
  await expect(bar).toHaveAttribute("data-key", "data:a");
  await expect(bar).toHaveAttribute("data-producers", "1");
  await expect(bar).toHaveAttribute("data-consumers", "3");
  expect(await shownOps(cv)).toEqual(["A", "B", "C", "W"]);
  expect(await shownData(cv)).toEqual(["a"]);
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", "a");
  // the menu of the item shown already cannot isolate it again
  await rightClick(page, box, dat(cv, "a"));
  await expect(page.getByTestId("ncv-menu-isolate")).toBeDisabled();
  await expect(page.getByTestId("ncv-menu-back")).toBeFocused();

  // Back (here from the menu) restores the pan, zoom and selection the first isolation left
  await page.getByTestId("ncv-menu-back").click();
  await expect(bar).toHaveCount(0);
  await expect(cv.getByTestId("dat-graph")).not.toHaveAttribute("data-isolated", /.*/);
  await expect(cv.getByTestId("ncv-zoom")).toHaveText("160%");
  await expect.poll(() => box.evaluate((b) => [b.scrollLeft, b.scrollTop])).toEqual(pan);
  await expect(inspector).toHaveAttribute("data-node", "End");
  await expect(cv.getByTestId("ncv-size")).toHaveCount(1);
  expect(await cv.getByTestId("dat-op").count()).toBe(5);
  expect(await cv.getByTestId("dat-route").count()).toBeGreaterThan(0);
  // nothing of this was stored: the layout (its pan and zoom too) and the definition are as they were
  await page.waitForTimeout(800);
  expect(await stored(call, store, id)).toEqual(before);

  // the Agent by keyboard: Shift+F10 on the focused node, Enter on the item; Esc on the canvas goes back
  await focusOnly(op(cv, "W"));
  await page.keyboard.press("Shift+F10");
  await expect(menu(page)).toHaveAttribute("data-key", "W");
  await page.keyboard.press("Enter");
  await expect(bar).toHaveAttribute("data-key", "W");
  expect(await shownOps(cv)).toEqual(["A", "W"]);
  expect(await shownData(cv)).toEqual(["a", "w"]);
  await expect(bar).toHaveAttribute("data-consumers", "0");
  await expect(op(cv, "W")).toBeFocused();
  await page.keyboard.press("Escape");
  await expect(bar).toHaveCount(0);
  await expect(inspector).toHaveAttribute("data-node", "End");
  await expect.poll(() => panOf(box)).toEqual(pan);

  // an unconnected data card (by keyboard, wherever it is): it alone, and the bar says why
  await focusOnly(dat(cv, "u"));
  await page.keyboard.press("ContextMenu");
  await expect(menu(page)).toHaveAttribute("data-key", "data:u");
  await page.keyboard.press("Enter");
  await expect(cv.getByTestId("ncv-iso-summary")).toHaveText("No node writes or reads u.");
  expect(await shownOps(cv)).toEqual([]);
  expect(await shownData(cv)).toEqual(["u"]);
  await cv.getByTestId("ncv-iso-exit").click();
  await expect(bar).toHaveCount(0);

  // nothing of all this was stored, the pan included
  await expect.poll(() => panOf(box)).toEqual(pan);
  await expect(wf).not.toHaveAttribute("data-unsaved", "true");
  await page.waitForTimeout(800);
  expect(await stored(call, store, id)).toEqual(before);
  expect(errs).toEqual([]);
});

test("View data flow only in Main flow: hidden data and nodes inside a folded Loop are shown, a Loop is one node, and Back returns to the same folding", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dfm-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const id = await draft(call, store, project, "Main", {});
  const wf = await openFlow(page, view, store, "Main");
  const cv = designerCanvas(wf), bar = cv.getByTestId("ncv-iso-bar");

  // group B and C into a Loop, save, and enter Main flow: the Loop folded, every data node hidden
  await selectNode(cv, "B");
  await op(cv, "C").click({ modifiers: ["Shift"] });
  await op(cv, "B").click({ modifiers: ["Shift"] });
  await wf.getByTestId("as-more").click();
  await wf.getByTestId("ncv-group").click();
  const inspector = cv.getByTestId("ncv-node-inspector");
  await expect(inspector).toHaveAttribute("data-kind", "loop");
  const loop = (await inspector.getAttribute("data-node"))!;
  await cv.getByTestId("ncv-mode").selectOption("focus");
  await expect(cv.getByTestId("ncv-focus-bar")).toHaveAttribute("data-loops", "1");
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);
  await selectNode(cv, "A");
  await wf.getByTestId("as-d-save").first().click();
  await expect(wf.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  await page.waitForTimeout(800);
  const before = await stored(call, store, id);
  expect(before.layout.view.mode).toBe("focus");

  // A's flow shows the data Main flow hides, and the nodes inside the folded Loop that read a
  await isolate(page, cv.getByTestId("ncv-box"), op(cv, "A"));
  await expect(cv.getByTestId("ncv-focus-bar")).toHaveCount(0);
  await expect(bar).toHaveAttribute("data-key", "A");
  expect(await shownData(cv)).toEqual(["a", "x"]);
  const ops = await shownOps(cv);
  expect(ops).toContain("A");
  expect(ops).toContain("W");
  expect(ops.some((p) => p === loop || p!.startsWith(`${loop}/`))).toBe(true);
  expect(ops).not.toContain("End");
  await expect(cv.getByTestId("dat-route")).toHaveCount(0);
  await cv.getByTestId("ncv-iso-exit").click();
  await expect(cv.getByTestId("ncv-focus-bar")).toHaveAttribute("data-loops", "1");

  // the Loop's flow: it is one node (not opened around its body), with the data it reads and writes
  await isolate(page, cv.getByTestId("ncv-box"), op(cv, loop));
  await expect(bar).toHaveAttribute("data-key", loop);
  await expect(bar).toHaveAttribute("data-found", "true");
  await expect(op(cv, loop)).toBeVisible();
  await expect(op(cv, loop).locator(":scope > rect.ncv-body")).toHaveCount(0);
  await expect(cv.getByTestId("ncv-focus-loop")).toHaveCount(0);
  expect(await cv.getByTestId("dat-node").count()).toBeGreaterThan(0);
  await expect(cv.getByTestId("dat-route")).toHaveCount(0);

  // Back: Main flow as it was, the Loop folded and its data hidden, A selected again; the stored state is unchanged
  await cv.getByTestId("ncv-iso-exit").click();
  await expect(cv.getByTestId("ncv-focus-bar")).toHaveAttribute("data-loops", "1");
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);
  await expect(cv.getByTestId("dat-graph")).toHaveAttribute("data-mode", "focus");
  await expect(inspector).toHaveAttribute("data-node", "A");
  await expect(wf.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  await page.waitForTimeout(800);
  expect(await stored(call, store, id)).toEqual(before);
  expect(errs).toEqual([]);
});

/** A Loop whose slot `acc` starts at x, is current as s, and takes the body's s2 back on repeat (feedback), so the
 * body node Step both produces what the Loop reads and consumes what the Loop writes. Echo reads and writes o. */
const LONG_LOOP = "Outer_loop_with_a_very_long_descriptive_name_for_the_menu";
const LONG_STEP = "Inner_step_with_an_even_longer_descriptive_name_that_has_to_wrap_in_the_menu";
const LOOPED = {
  schemaVersion: 4, registry: "studio@1", entry: "Count", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, o: { type: "Integer" }, r2: { type: "Integer" }, r: { type: "Integer" } },
  nodes: {
    Count: {
      kind: "loop", entry: "Step", maxIterations: 3, iteration: "round",
      slots: { acc: { initial: "x", current: "s", feedback: { Step: "s2" } } },
      data: { round: { type: "Iteration" }, s: { type: "Integer" }, s2: { type: "Integer" } },
      nodes: { Step: { kind: "task", handler: "core.add@1", in: { left: "s", right: "s" }, out: { value: "s2" }, next: { done: { repeat: "Step" } } } },
      next: {},
    },
    P: add("x", "x", "o", "Echo"),
    Echo: { kind: "task", handler: "core.add@1", in: { left: "o", right: "x" }, out: { value: "o" }, next: { done: { node: "Q" } } },
    Q: add("o", "o", "r2", "End"),
    End: { kind: "end", handler: "core.value-end@1", in: { value: "r2" }, out: { value: "r" } },
    [LONG_LOOP]: {
      kind: "loop", entry: LONG_STEP, maxIterations: 1, data: { z: { type: "Integer" } },
      nodes: { [LONG_STEP]: { kind: "task", handler: "core.add@1", in: { left: "x", right: "x" }, out: { value: "z" }, next: { done: { exit: "done" } } } },
      next: {},
    },
  },
};
const connectors = (cv: Locator) => cv.locator('[data-testid="dat-flow"], [data-testid="ncv-feedback"]').evaluateAll((xs) =>
  xs.map((x) => `${x.getAttribute("data-testid") === "ncv-feedback" ? "feedback " : ""}${x.getAttribute("data-node")}${x.getAttribute("data-port") ? `.${x.getAttribute("data-port")}` : ""}:${x.getAttribute("data-data")}`).sort());

test("View data flow only keeps both roles: a Loop and its body node feeding back to each other, a node reading and writing one value; the menu stays on screen with long nested names", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dfb-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const id = await draft(call, store, project, "Looped", { view: { mode: "combined", zoom: 1, x: 0, y: 0 } }, LOOPED);
  const wf = await openFlow(page, view, store, "Looped");
  const cv = designerCanvas(wf), box = cv.getByTestId("ncv-box"), bar = cv.getByTestId("ncv-iso-bar");
  await expect(op(cv, "Count/Step")).toBeVisible();
  const before = await stored(call, store, id);

  // the Loop: it reads x (initial) and s2 (feedback), writes s (current) and round; Step produces s2 and reads s
  await focusOnly(op(cv, "Count"));
  await page.keyboard.press("Shift+F10");
  await expect(menu(page)).toHaveAttribute("data-key", "Count");
  await page.keyboard.press("Enter");
  await expect(bar).toHaveAttribute("data-key", "Count");
  await expect(bar).toHaveAttribute("data-producers", "1");
  await expect(bar).toHaveAttribute("data-consumers", "1");
  await expect(bar).toHaveAttribute("data-ins", "2");
  await expect(bar).toHaveAttribute("data-outs", "2");
  expect(await shownOps(cv)).toEqual(["Count", "Count/Step"]);
  expect(await shownData(cv)).toEqual(["Count/round", "Count/s", "Count/s2", "x"]);
  const loopFlows = await connectors(cv);
  // both directions between the Loop and Step: s2 back into the Loop, s out of it into Step
  expect(loopFlows).toContain("Count/Step.value:s2");
  expect(loopFlows).toContain("feedback Count:s2");
  expect(loopFlows).toContain("Count.slots.acc.current:s");
  expect(loopFlows).toContain("Count/Step.left:s");
  expect(loopFlows).toContain("Count/Step.right:s");
  // Step is drawn once
  await expect(op(cv, "Count/Step")).toHaveCount(1);

  // Step: it reads s, which the Loop writes, and writes s2, which the Loop reads back
  await isolate(page, box, op(cv, "Count/Step"));
  await expect(bar).toHaveAttribute("data-key", "Count/Step");
  await expect(bar).toHaveAttribute("data-producers", "1");
  await expect(bar).toHaveAttribute("data-consumers", "1");
  expect(await shownOps(cv)).toEqual(["Count", "Count/Step"]);
  expect(await shownData(cv)).toEqual(["Count/s", "Count/s2"]);
  expect(await connectors(cv)).toEqual(["Count.slots.acc.current:s", "Count/Step.left:s", "Count/Step.right:s", "Count/Step.value:s2", "feedback Count:s2"]);
  await cv.getByTestId("ncv-iso-exit").click();
  await expect(bar).toHaveCount(0);

  // Echo reads and writes o: o is drawn once, among its inputs; its producer P and its consumer Q both stay
  await focusOnly(op(cv, "Echo"));
  await page.keyboard.press("Shift+F10");
  await page.keyboard.press("Enter");
  await expect(bar).toHaveAttribute("data-key", "Echo");
  await expect(bar).toHaveAttribute("data-ins", "2");
  await expect(bar).toHaveAttribute("data-outs", "1");
  await expect(bar).toHaveAttribute("data-producers", "1");
  await expect(bar).toHaveAttribute("data-consumers", "1");
  expect(await shownOps(cv)).toEqual(["Echo", "P", "Q"]);
  expect(await shownData(cv)).toEqual(["o", "x"]);
  await expect(dat(cv, "o")).toHaveCount(1);
  expect(await connectors(cv)).toEqual(["Echo.left:o", "Echo.right:x", "Echo.value:o", "P.value:o", "Q.left:o", "Q.right:o"]);
  await cv.getByTestId("ncv-iso-exit").click();
  await expect(bar).toHaveCount(0);

  // a long nested name, the menu opened at the bottom right corner: it wraps, is flipped onto the screen, and fits
  const long = op(cv, `${LONG_LOOP}/${LONG_STEP}`);
  for (const [fx, fy] of [[1, 1], [0, 1], [1, 0]]) {
    await long.evaluate((el, [fx, fy]) => {
      el.dispatchEvent(new MouseEvent("contextmenu", { bubbles: true, cancelable: true, clientX: fx ? window.innerWidth - 3 : 3, clientY: fy ? window.innerHeight - 3 : 3 }));
    }, [fx, fy]);
    await expect(menu(page)).toHaveAttribute("data-key", `${LONG_LOOP}/${LONG_STEP}`);
    await expect(page.getByTestId("ncv-menu-isolate")).toBeFocused();
    const m = (await menu(page).boundingBox())!, vp = page.viewportSize()!;
    expect(m.x).toBeGreaterThanOrEqual(8);
    expect(m.y).toBeGreaterThanOrEqual(8);
    expect(m.x + m.width).toBeLessThanOrEqual(vp.width - 7);
    expect(m.y + m.height).toBeLessThanOrEqual(vp.height - 7);
    expect(m.width).toBeLessThanOrEqual(360);
    // the name is all there, wrapped: nothing overflows the menu
    expect(await menu(page).evaluate((el) => [...el.children].every((c) => c.scrollWidth <= c.clientWidth + 1))).toBe(true);
    await page.keyboard.press("Escape");
    await expect(menu(page)).toHaveCount(0);
  }

  await page.waitForTimeout(800);
  expect(await stored(call, store, id)).toEqual(before);
  expect(errs).toEqual([]);
});

const SIMPLE = {
  schemaVersion: 4, registry: "studio@1", entry: "X", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, b: { type: "Integer" }, r: { type: "Integer" } },
  nodes: { X: add("x", "x", "a", "Y"), Y: add("a", "a", "b", "End"), End: { kind: "end", handler: "core.value-end@1", in: { value: "b" }, out: { value: "r" } } },
};

test("View data flow only ends on a switch between design and a run replay, and leaves neither context's pan or selection changed", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dfr-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  await draft(call, store, project, "Simple", { view: { mode: "combined", zoom: 1, x: 0, y: 0 } }, SIMPLE);
  const wf = await openFlow(page, view, store, "Simple");
  const cv = designerCanvas(wf), box = cv.getByTestId("ncv-box"), bar = cv.getByTestId("ncv-iso-bar");
  const inspector = cv.getByTestId("ncv-node-inspector");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-draft", "false");
  await wf.getByTestId("as-d-run").click();
  await wf.locator('[data-testid="as-run-input"][data-port="x"]').fill("2");
  await wf.getByTestId("as-launch-go").click();
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(cv.getByTestId("dat-op")).toHaveCount(3);

  // in the replay: isolate Y, then go to design: the full design graph, its own selection (X), the isolation gone
  await wf.getByTestId("as-r-design").click();
  await expect(wf).toHaveAttribute("data-selection", "design");
  await selectNode(cv, "X");
  await wf.getByTestId("as-d-to-run").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(cv.getByTestId("ncv-replay-banner")).toBeVisible();
  await isolate(page, box, op(cv, "Y"));
  await expect(bar).toHaveAttribute("data-key", "Y");
  expect(await shownOps(cv)).toEqual(["End", "X", "Y"]);
  await expect(cv.getByTestId("dat-route")).toHaveCount(0);
  await wf.getByTestId("as-r-design").click();
  await expect(wf).toHaveAttribute("data-selection", "design");
  await expect(bar).toHaveCount(0);
  await expect(cv.getByTestId("dat-graph")).not.toHaveAttribute("data-isolated", /.*/);
  expect(await cv.getByTestId("dat-route").count()).toBeGreaterThan(0);
  await expect(inspector).toHaveAttribute("data-node", "X");

  // in design: isolate End (selected there), then to the run: no isolation in the replay; back in design the
  // selection is X again, not the isolated End, and the pan is the one the isolation left
  await page.waitForTimeout(800);
  const pan = await panOf(box);
  await isolate(page, box, op(cv, "End"));
  await expect(bar).toHaveAttribute("data-key", "End");
  await expect(inspector).toHaveAttribute("data-node", "End");
  await wf.getByTestId("as-tab-runs").click();
  await wf.getByTestId("as-d-to-run").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(bar).toHaveCount(0);
  // giving the design back its selection does not bring the inspector forward over the run's tab
  await page.waitForTimeout(300);
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
  await expect(cv.getByTestId("dat-op")).toHaveCount(3);
  await expect(cv.getByTestId("dat-graph")).not.toHaveAttribute("data-isolated", /.*/);
  await wf.getByTestId("as-r-design").click();
  await expect(wf).toHaveAttribute("data-selection", "design");
  await expect(bar).toHaveCount(0);
  await expect(inspector).toHaveAttribute("data-node", "X");
  await expect.poll(() => panOf(box)).toEqual(pan);

  // the same node selected in both contexts: the run has Y selected, the design isolates Y (so selects it too); the
  // switch gives the design back X and leaves the run on Y
  const runInspector = cv.getByTestId("ncv-replay-inspector");
  await wf.getByTestId("as-d-to-run").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await focusOnly(op(cv, "Y"));
  await page.keyboard.press("Enter");
  await expect(runInspector).toHaveAttribute("data-node", "Y");
  await wf.getByTestId("as-r-design").click();
  await expect(inspector).toHaveAttribute("data-node", "X");
  await isolate(page, box, op(cv, "Y"));
  await expect(bar).toHaveAttribute("data-key", "Y");
  await expect(inspector).toHaveAttribute("data-node", "Y");
  await wf.getByTestId("as-d-to-run").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(bar).toHaveCount(0);
  await expect(runInspector).toHaveAttribute("data-node", "Y");
  await page.waitForTimeout(300);
  await expect(runInspector).toHaveAttribute("data-node", "Y");
  await wf.getByTestId("as-r-design").click();
  await expect(inspector).toHaveAttribute("data-node", "X");
  // and the other way: isolating in the run gives the run back its Y, the design keeps X
  await wf.getByTestId("as-d-to-run").click();
  await isolate(page, box, op(cv, "X"));
  await expect(bar).toHaveAttribute("data-key", "X");
  await expect(runInspector).toHaveAttribute("data-node", "X");
  await wf.getByTestId("as-r-design").click();
  await expect(bar).toHaveCount(0);
  await expect(inspector).toHaveAttribute("data-node", "X");
  await wf.getByTestId("as-d-to-run").click();
  await expect(runInspector).toHaveAttribute("data-node", "Y");
  await expect(wf).not.toHaveAttribute("data-unsaved", "true");
  expect(errs).toEqual([]);
});

const CHAIN = {
  schemaVersion: 4, registry: "studio@1", entry: "X", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, b: { type: "Integer" }, c: { type: "Integer" }, d: { type: "Integer" }, r: { type: "Integer" } },
  nodes: { X: add("x", "x", "a", "Y"), Y: add("a", "a", "b", "Z"), Z: add("b", "b", "c", "V"), V: add("c", "c", "d", "End"),
    End: { kind: "end", handler: "core.value-end@1", in: { value: "d" }, out: { value: "r" } } },
};

test("View data flow only while the debugger is held: a node away from the stop stays isolated, and stepping on to a stop outside the flow shows the full view", async ({ page }) => {
  test.setTimeout(120_000);
  const { call, errs } = await login(page);
  const store = `dfd-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  await draft(call, store, project, "Chain", { view: { mode: "combined", zoom: 1, x: 0, y: 0 } }, CHAIN);
  const wf = await openFlow(page, view, store, "Chain");
  const cv = designerCanvas(wf), box = cv.getByTestId("ncv-box"), bar = cv.getByTestId("ncv-iso-bar");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-draft", "false");
  await wf.getByTestId("as-d-debug").click();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue("debug");
  for (const site of ["X", "End"]) {
    await wf.getByTestId("as-run-rule-site").selectOption(site);
    await wf.getByTestId("as-run-rule-add").click();
  }
  await wf.locator('[data-testid="as-run-input"][data-port="x"]').fill("1");
  await wf.getByTestId("as-launch-go").click();
  const runBar = wf.getByTestId("as-run-bar");
  await expect(runBar.getByTestId("as-r-state")).toHaveText(/held at X/, { timeout: 20000 });
  await expect(cv.getByTestId("ncv-pointer")).toHaveAttribute("data-node", "X");

  // held at X: Z's flow (Y, Z, V) does not draw X, and it stays; so does isolating V from there
  await isolate(page, box, op(cv, "Z"));
  await expect(bar).toHaveAttribute("data-key", "Z");
  expect(await shownOps(cv)).toEqual(["V", "Y", "Z"]);
  await page.waitForTimeout(600);
  await expect(bar).toHaveAttribute("data-key", "Z");
  await isolate(page, box, op(cv, "V"));
  await expect(bar).toHaveAttribute("data-key", "V");
  await page.waitForTimeout(600);
  await expect(bar).toHaveAttribute("data-key", "V");
  await isolate(page, box, op(cv, "Z"));
  await page.waitForTimeout(600);
  await expect(bar).toHaveAttribute("data-key", "Z");

  // Continue: the run is held at End, outside Z's flow: the full view shows the stop
  await runBar.getByTestId("as-r-continue").click();
  await expect(runBar.getByTestId("as-r-state")).toHaveText(/held at End/, { timeout: 20000 });
  await expect(bar).toHaveCount(0);
  await expect(cv.getByTestId("dat-op")).toHaveCount(5);
  await expect(cv.getByTestId("ncv-pointer")).toHaveAttribute("data-node", "End");
  await runBar.getByTestId("as-r-continue").click();
  await expect(runBar.getByTestId("as-r-state")).toHaveText("completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});
