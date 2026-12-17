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

async function draft(call: Call, store: string, project: string, name: string, layout: unknown) {
  const d = await call("POST", `/studio/stores/${store}/drafts`, { project, kind: "workflow", name, body: FLOW, layout, requestId: `d-${name}-${store}` });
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
async function isolate(page: Page, target: Locator) {
  await target.locator(":scope > rect").first().click({ button: "right" });
  await expect(menu(page)).toBeVisible();
  await page.getByTestId("ncv-menu-isolate").click();
  await expect(menu(page)).toHaveCount(0);
}
const shownOps = (cv: Locator) => cv.getByTestId("dat-op").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-node")).sort());
const shownData = (cv: Locator) => cv.getByTestId("dat-node").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-data")).sort());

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

  // a right-click opens the menu on its first item; Esc closes it and gives the focus back to the node
  await op(cv, "B").locator(":scope > rect").click({ button: "right" });
  await expect(menu(page)).toHaveAttribute("data-key", "B");
  await expect(menu(page)).toHaveAttribute("role", "menu");
  await expect(page.getByTestId("ncv-menu-isolate")).toBeFocused();
  await expect(page.getByTestId("ncv-menu-back")).toHaveCount(0);
  await page.keyboard.press("Escape");
  await expect(menu(page)).toHaveCount(0);
  await expect(op(cv, "B")).toBeFocused();
  await expect(bar).toHaveCount(0);
  // a click elsewhere dismisses it too
  await op(cv, "B").locator(":scope > rect").click({ button: "right" });
  await expect(menu(page)).toBeVisible();
  await page.mouse.click(5, 5);
  await expect(menu(page)).toHaveCount(0);

  // B's flow: its inputs a and y, its output b, a's producer A and b's consumer C; no route, no other node.
  // (Selecting End and right-clicking B scrolled the canvas: that pan, saved with the layout, is the view to return to.)
  await op(cv, "B").locator(":scope > rect").click({ button: "right" });
  await page.waitForTimeout(800);
  const pan = await box.evaluate((b) => [b.scrollLeft, b.scrollTop]);
  expect(pan[0]).toBeGreaterThan(0);
  const before = await stored(call, store, id);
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
  // the view is read-only for the layout: no resize grip, no drag of a card
  await expect(cv.getByTestId("ncv-resize")).toHaveCount(0);
  const was = await op(cv, "A").getAttribute("transform");
  const ab = (await op(cv, "A").boundingBox())!;
  await page.mouse.move(ab.x + 30, ab.y + 10); await page.mouse.down(); await page.mouse.move(ab.x + 120, ab.y + 90, { steps: 6 }); await page.mouse.up();
  expect(await op(cv, "A").getAttribute("transform")).toBe(was);

  // a data card's flow from inside the view: a is written by A and read by W, B and C; the menu offers Back too
  await dat(cv, "a").locator(":scope > rect").click({ button: "right" });
  await expect(page.getByTestId("ncv-menu-back")).toHaveText("Back to Combined");
  await page.getByTestId("ncv-menu-isolate").click();
  await expect(bar).toHaveAttribute("data-key", "data:a");
  await expect(bar).toHaveAttribute("data-producers", "1");
  await expect(bar).toHaveAttribute("data-consumers", "3");
  expect(await shownOps(cv)).toEqual(["A", "B", "C", "W"]);
  expect(await shownData(cv)).toEqual(["a"]);
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", "a");
  // the menu of the item shown already cannot isolate it again
  await dat(cv, "a").locator(":scope > rect").click({ button: "right" });
  await expect(page.getByTestId("ncv-menu-isolate")).toBeDisabled();
  await expect(page.getByTestId("ncv-menu-back")).toBeFocused();

  // Back (here from the menu) restores the pan, zoom and selection the first isolation left
  await page.getByTestId("ncv-menu-back").click();
  await expect(bar).toHaveCount(0);
  await expect(cv.getByTestId("dat-graph")).not.toHaveAttribute("data-isolated", /.*/);
  await expect(cv.getByTestId("ncv-zoom")).toHaveText("160%");
  await expect.poll(() => box.evaluate((b) => [b.scrollLeft, b.scrollTop])).toEqual(pan);
  await expect(inspector).toHaveAttribute("data-node", "End");
  expect(await cv.getByTestId("dat-op").count()).toBe(5);
  expect(await cv.getByTestId("dat-route").count()).toBeGreaterThan(0);
  // nothing of this was stored: the layout (its pan and zoom too) and the definition are as they were
  await page.waitForTimeout(800);
  expect(await stored(call, store, id)).toEqual(before);

  // the Agent by keyboard: Shift+F10 on the focused node, Enter on the item; Esc on the canvas goes back
  await op(cv, "W").focus();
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

  // an unconnected data card: it alone, and the bar says why
  await isolate(page, dat(cv, "u"));
  await expect(cv.getByTestId("ncv-iso-summary")).toHaveText("No node writes or reads u.");
  expect(await shownOps(cv)).toEqual([]);
  expect(await shownData(cv)).toEqual(["u"]);
  await cv.getByTestId("ncv-iso-exit").click();
  await expect(bar).toHaveCount(0);

  // still nothing stored but the pan a right-click scrolled to (the click scrolls u into view first)
  await expect(wf).not.toHaveAttribute("data-unsaved", "true");
  await page.waitForTimeout(800);
  const after = await stored(call, store, id);
  expect(after.body).toEqual(before.body);
  expect({ ...after.layout, view: { ...after.layout.view, x: 0, y: 0 } }).toEqual({ ...before.layout, view: { ...before.layout.view, x: 0, y: 0 } });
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
  await cv.getByTestId("ncv-mode-focus").click();
  await expect(cv.getByTestId("ncv-focus-bar")).toHaveAttribute("data-loops", "1");
  await expect(cv.getByTestId("dat-node")).toHaveCount(0);
  await selectNode(cv, "A");
  await wf.getByTestId("as-d-save").first().click();
  await expect(wf.getByTestId("as-d-unsaved").first()).toHaveText("saved");
  await page.waitForTimeout(800);
  const before = await stored(call, store, id);
  expect(before.layout.view.mode).toBe("focus");

  // A's flow shows the data Main flow hides, and the nodes inside the folded Loop that read a
  await isolate(page, op(cv, "A"));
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
  await isolate(page, op(cv, loop));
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
