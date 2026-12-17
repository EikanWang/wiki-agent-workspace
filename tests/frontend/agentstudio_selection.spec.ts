/** Agent Studio Designer canvas (NativeCanvas.tsx): the selected node and the marked nodes are outlined above every
 * node style (operations, data nodes, open Loops and the nodes inside them; light and dark), and a click on empty
 * canvas (the sheet, the space past the diagram, the empty body of an open Loop) selects nothing and unmarks every
 * node, while the selection rectangle, drags, wiring, Shift-clicks and the Loop's title bar work as before. The graph
 * is authored through the store API in a new store's blank project; nothing calls a provider. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, components, dat, login, op, port, selectData, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const add = (left: string, right: string, value: string, next: unknown) =>
  ({ kind: "task", handler: "core.add@1", in: { left, right }, out: { value }, next: { done: next } });
const FLOW = {
  schemaVersion: 4, registry: "studio@1", entry: "A", returns: ["completed"],
  data: { x: { type: "Integer", input: "x" }, a: { type: "Integer" }, y: { type: "Integer" } },
  nodes: {
    A: add("x", "x", "a", { node: "Iterate" }),
    Iterate: {
      kind: "loop", entry: "B", maxIterations: 2, iteration: "round", slots: {},
      data: { round: { type: "Iteration" }, s: { type: "Integer" }, t: { type: "Integer" } },
      nodes: { B: add("a", "a", "s", { node: "C" }), C: add("s", "s", "t", { exit: "done" }) },
      publish: { done: { value: "t" } }, out: { value: "y" }, next: { done: "End" },
    },
    // End's output is left unconnected: a port that starts no wire
    End: { kind: "end", handler: "core.value-end@1", in: { value: "y" }, out: {} },
  },
};
const L = "Iterate";

async function open(page: Page) {
  const { call, errs } = await login(page);
  const store = `sel-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const d = await call("POST", `/studio/stores/${store}/drafts`, { project, kind: "workflow", name: "Picks", body: FLOW, layout: {}, requestId: `picks-${store}` });
  expect(d.status, JSON.stringify(d.body)).toBe(201);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Picks"]').click();
  const wf = view.getByTestId("as-workflow").first();
  await expect(wf.getByTestId("as-title").first()).toHaveText("Picks");
  // the canvas and the inspector (in the Designer's side panel) are both in the workflow's view
  const cv = wf;
  await expect(op(cv, `${L}/B`)).toBeVisible();
  return { cv, errs };
}

const ring = (v: Locator, key: string, what: "selected" | "marked") => v.locator(`[data-testid="ncv-ring"][data-key="${key}"][data-ring="${what}"]`);
const inspected = (v: Locator) => v.getByTestId("ncv-node-inspector");

type Where = "sheet" | "loop" | "past";
/** A point of empty canvas within `area` (default: the whole canvas): the sheet itself, an open Loop's body, or the canvas past the diagram. */
async function empty(page: Page, cv: Locator, where: Where, area?: { x: number; y: number; width: number; height: number }) {
  const a = area ?? (await cv.getByTestId("ncv-box").boundingBox())!;
  const p = await page.evaluate(({ a, where }) => {
    const host = document.querySelector('[data-testid="ncv-box"]')!, sheet = host.querySelector('[data-testid="dat-graph"]');
    for (let y = a.y + 12; y < a.y + a.height - 12; y += 9) for (let x = a.x + 12; x < a.x + a.width - 12; x += 9) {
      const hits = [-8, 0, 8].flatMap((dx) => [-8, 0, 8].map((dy) => document.elementFromPoint(x + dx, y + dy)));
      const ok = hits.every((t) => where === "sheet" ? t === sheet : where === "past" ? t === host : !!t?.classList.contains("ncv-body"));
      if (ok) return { x, y };
    }
    return null;
  }, { a, where });
  expect(p, `empty canvas (${where})`).not.toBeNull();
  return p!;
}

/** [stroke colour, contrast to the page background, stroke width, dash] of a ring's outline */
const looks = (r: Locator) => r.locator(".ncv-ring-line").evaluate((el) => {
  const rgb = (s: string) => (s.match(/[\d.]+/g) ?? []).slice(0, 3).map(Number);
  const lum = (c: number[]) => { const [r, g, b] = c.map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
  const s = getComputedStyle(el), fg = lum(rgb(s.stroke)), bg = lum(rgb(getComputedStyle(document.body).backgroundColor));
  return { stroke: s.stroke, scaling: s.vectorEffect, contrast: (Math.max(fg, bg) + 0.05) / (Math.min(fg, bg) + 0.05), width: parseFloat(s.strokeWidth), dash: s.strokeDasharray, events: getComputedStyle(el.closest(".ncv-rings")!).pointerEvents };
});

async function zoomTo(cv: Locator, pct: string, button: "ncv-zoom-out" | "ncv-zoom-in") {
  for (let i = 0; i < 20 && (await cv.getByTestId("ncv-zoom").textContent()) !== pct; i++) await cv.getByTestId(button).click();
  await expect(cv.getByTestId("ncv-zoom")).toHaveText(pct);
}

async function encloses(r: Locator, node: Locator) {
  const o = (await r.boundingBox())!, n = (await node.locator(":scope > rect").boundingBox())!;
  expect(o.x).toBeLessThan(n.x);
  expect(o.y).toBeLessThan(n.y);
  expect(o.x + o.width).toBeGreaterThan(n.x + n.width);
  expect(o.y + o.height).toBeGreaterThan(n.y + n.height);
}

test("Move pans across nodes and ports, preserves marks and menus, and switches back to Select", async ({ page }) => {
  const { cv, errs } = await open(page);
  const box = cv.getByTestId("ncv-box"), node = op(cv, `${L}/B`), card = node.locator(":scope > rect");
  const tools = cv.locator(".as-viewport");
  await expect(tools.getByTestId("ncv-select")).toHaveAttribute("aria-pressed", "true");
  await selectNode(cv, "A");
  await card.click({ modifiers: ["Shift"] });
  await tools.getByTestId("ncv-hand").click();
  for (let i = 0; i < 10; i++) await tools.getByTestId("ncv-zoom-in").click();
  const pos = await node.getAttribute("transform");
  const scroll = () => box.evaluate((b) => b.scrollLeft);
  for (const target of [card, port(cv, `${L}/B`, "value", "out")]) {
    await target.evaluate((r) => r.scrollIntoView({ block: "center", inline: "center" }));
    await expect(target).toHaveCSS("cursor", "grab");
    const before = await scroll(), dx = before > 50 ? 50 : -50;
    const rect = (await target.boundingBox())!;
    const x = rect.x + rect.width / 2, y = rect.y + rect.height / 2;
    await page.mouse.move(x, y);
    await page.mouse.down();
    await expect(target).toHaveCSS("cursor", "grabbing");
    await page.mouse.move(x + dx, y, { steps: 5 });
    await expect(cv.getByTestId("ncv-marquee")).toHaveCount(0);
    await page.mouse.up();
    await expect.poll(scroll).toBe(before - dx);
    await expect(node).toHaveAttribute("transform", pos!);
    await expect(node).toHaveAttribute("data-marked", "true");
    await expect(inspected(cv)).toHaveAttribute("data-node", "A");
  }
  await card.click({ button: "right" });
  await expect(page.getByTestId("ncv-menu-isolate")).toBeEnabled();
  await page.keyboard.press("Escape");
  await tools.getByTestId("ncv-select").click();
  await expect(card).not.toHaveCSS("cursor", "grab");
  await card.click();
  await expect(inspected(cv)).toHaveAttribute("data-node", `${L}/B`);
  expect(errs).toEqual([]);
});

test("Agent Studio canvas: the selected node and the marked nodes are outlined above every node style, for operations, data nodes, open Loops and their nodes, in light and dark", async ({ page }) => {
  const { cv, errs } = await open(page);
  await expect(cv.getByTestId("ncv-ring")).toHaveCount(0);

  // one ring at a time, around the selected card: an operation, a data node, an open Loop, a node inside it
  await selectNode(cv, "A");
  await expect(cv.getByTestId("ncv-ring")).toHaveCount(1);
  await encloses(ring(cv, "A", "selected"), op(cv, "A"));
  await selectData(cv, "a");
  await expect(cv.getByTestId("ncv-ring")).toHaveCount(1);
  await encloses(ring(cv, "data:a", "selected"), dat(cv, "a"));
  await selectNode(cv, L);
  await encloses(ring(cv, L, "selected"), op(cv, L));
  await selectNode(cv, `${L}/C`);
  await expect(cv.getByTestId("ncv-ring")).toHaveCount(1);
  await encloses(ring(cv, `${L}/C`, "selected"), op(cv, `${L}/C`));
  // the card itself is tinted too
  const fill = (n: string) => op(cv, n).locator(":scope > rect").evaluate((el) => getComputedStyle(el).fill);
  expect(await fill(`${L}/C`)).not.toBe(await fill(`${L}/B`));

  // drawn after every node and edge (so on top of them), never in the way of a click
  const order = await cv.getByTestId("dat-graph").evaluate((svg) => {
    const rings = svg.querySelector(".ncv-rings")!;
    return [...svg.querySelectorAll(".wf-node, .wf-edge, .dat-flow")].every((n) => !!(n.compareDocumentPosition(rings) & Node.DOCUMENT_POSITION_FOLLOWING));
  });
  expect(order).toBe(true);
  const sel = ring(cv, `${L}/C`, "selected");
  const light = await looks(sel);
  expect(light.events).toBe("none");
  expect(light.width).toBeGreaterThanOrEqual(2.5);
  expect(light.scaling).toBe("non-scaling-stroke");
  expect(light.dash).toBe("none");
  expect(light.contrast).toBeGreaterThanOrEqual(4.5);
  await expect(sel.locator(".ncv-ring-halo")).toHaveCount(1);

  // marks: a dashed ring each, a selected and marked node has both rings
  await op(cv, "A").locator("rect").first().click({ modifiers: ["Shift"] });
  await op(cv, `${L}/C`).locator("rect").first().click({ modifiers: ["Control"] });
  await expect(op(cv, "A")).toHaveAttribute("data-marked", "true");
  await expect(ring(cv, "A", "marked")).toHaveCount(1);
  await expect(ring(cv, `${L}/C`, "marked")).toHaveCount(1);
  await expect(sel).toHaveCount(1);
  const mark = await looks(ring(cv, "A", "marked"));
  expect(mark.dash).not.toBe("none");
  await expect(ring(cv, "A", "marked").locator(".ncv-ring-halo")).toHaveCount(0);
  await encloses(ring(cv, `${L}/C`, "marked"), op(cv, `${L}/C`));
  const outer = (await ring(cv, `${L}/C`, "marked").boundingBox())!, inner = (await sel.boundingBox())!;
  expect(outer.width).toBeGreaterThan(inner.width); // the mark's ring around the selection's

  // at the smallest zoom the outlines keep their width on screen (no scaling stroke) and their distance from the card,
  // the mark's around the selection's, and stay inside the canvas even for the leftmost, topmost card
  const gaps = async () => {
    const n = (await op(cv, `${L}/C`).locator(":scope > rect").boundingBox())!, s = (await sel.locator(".ncv-ring-line").boundingBox())!, m = (await ring(cv, `${L}/C`, "marked").locator(".ncv-ring-line").boundingBox())!;
    return { sel: n.x - s.x, mark: n.x - m.x };
  };
  const near = await gaps();
  await zoomTo(cv, "30%", "ncv-zoom-out");
  const far = await gaps();
  expect(Math.abs(far.sel - near.sel)).toBeLessThan(1.5);
  expect(Math.abs(far.mark - near.mark)).toBeLessThan(1.5);
  expect(far.mark - far.sel).toBeGreaterThanOrEqual(2.5);
  expect((await looks(sel)).scaling).toBe("non-scaling-stroke");
  expect((await looks(ring(cv, `${L}/C`, "marked"))).scaling).toBe("non-scaling-stroke");
  // the first data node is the leftmost and topmost card; A, marked and selected, is at the top
  const sheet = (await cv.getByTestId("dat-graph").boundingBox())!;
  const inside = async (r: Locator) => {
    const b = (await r.boundingBox())!; // with its stroke and halo
    expect(b.x).toBeGreaterThanOrEqual(sheet.x);
    expect(b.y).toBeGreaterThanOrEqual(sheet.y);
  };
  await selectData(cv, "x");
  await inside(ring(cv, "data:x", "selected"));
  await selectNode(cv, "A");
  await inside(ring(cv, "A", "marked"));
  await zoomTo(cv, "100%", "ncv-zoom-in");
  await selectNode(cv, `${L}/C`);

  // dark: another colour, as clearly visible on the dark canvas
  await page.emulateMedia({ colorScheme: "dark" });
  const dark = await looks(sel);
  expect(dark.stroke).not.toBe(light.stroke);
  expect(dark.contrast).toBeGreaterThanOrEqual(4.5);
  expect((await looks(ring(cv, "A", "marked"))).contrast).toBeGreaterThanOrEqual(4.5);
  await page.emulateMedia({ colorScheme: "light" });

  // the ring follows a card while it is dragged
  await selectNode(cv, "End");
  const before = (await ring(cv, "End", "selected").boundingBox())!, card = (await op(cv, "End").locator(":scope > rect").boundingBox())!;
  await page.mouse.move(card.x + card.width / 2, card.y + 10);
  await page.mouse.down();
  await page.mouse.move(card.x + card.width / 2 + 40, card.y + 40, { steps: 5 });
  const during = (await ring(cv, "End", "selected").boundingBox())!;
  expect(Math.round(during.x - before.x)).toBeGreaterThan(20);
  await page.mouse.up();
  await expect(inspected(cv)).toHaveAttribute("data-node", "End");
  expect(errs).toEqual([]);
});

test("Agent Studio canvas: a click on empty canvas, inside an open Loop or past the diagram, selects nothing and unmarks; drags, wiring, Shift-clicks and the Loop's title bar work as before", async ({ page }) => {
  const { cv, errs } = await open(page);
  const unmarked = async () => {
    await expect(cv.getByTestId("ncv-ring")).toHaveCount(0);
    for (const n of ["A", "End", `${L}/B`, `${L}/C`]) await expect(op(cv, n)).toHaveAttribute("data-marked", "false");
  };
  const pickAndMark = async (node: string, marks: string[]) => {
    await selectNode(cv, node);
    for (const m of marks) await op(cv, m).locator("rect").first().click({ modifiers: ["Shift"] });
    for (const m of marks) await expect(op(cv, m)).toHaveAttribute("data-marked", "true");
  };

  // the sheet between the cards
  await pickAndMark("A", ["A", "End"]);
  let p = await empty(page, cv, "sheet");
  await page.mouse.click(p.x, p.y);
  await expect(inspected(cv)).toHaveCount(0);
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveCount(0);
  await unmarked();

  // a click on a port is not a click on empty canvas: an input port, an output that starts no wire, a data node's handle
  await pickAndMark("A", ["A", "End"]);
  const handle = cv.locator('[data-testid="ncv-data-handle"][data-data="x"]');
  for (const pt of [port(cv, "A", "left", "in"), port(cv, "End", "value", "in"), port(cv, "End", "value", "out"), handle]) {
    await pt.click();
    await expect(inspected(cv)).toHaveAttribute("data-node", "A");
    for (const m of ["A", "End"]) await expect(op(cv, m)).toHaveAttribute("data-marked", "true");
    await expect(ring(cv, "A", "selected")).toHaveCount(1);
  }
  p = await empty(page, cv, "sheet"); // the notice of the wire not connected moved the canvas
  await page.mouse.click(p.x, p.y);
  await unmarked();

  // a data node's selection too
  await selectData(cv, "a");
  await page.mouse.click(p.x, p.y);
  await expect(cv.getByTestId("ncv-data-inspector")).toHaveCount(0);
  await expect(cv.getByTestId("ncv-ring")).toHaveCount(0);

  // the empty body of an open Loop: neither the Loop nor anything else is selected
  await pickAndMark(`${L}/B`, [`${L}/B`, `${L}/C`]);
  const loop = (await op(cv, L).locator(":scope > rect").boundingBox())!;
  const inLoop = await empty(page, cv, "loop", { x: loop.x, y: loop.y + 40, width: loop.width, height: loop.height - 40 });
  await page.mouse.click(inLoop.x, inLoop.y);
  await expect(inspected(cv)).toHaveCount(0);
  await unmarked();

  // past the diagram, zoomed out so the canvas is larger than it
  for (let i = 0; i < 3; i++) await cv.getByTestId("ncv-zoom-out").click();
  await pickAndMark("End", ["A"]);
  const past = await empty(page, cv, "past");
  await page.mouse.click(past.x, past.y);
  await expect(inspected(cv)).toHaveCount(0);
  await unmarked();
  for (let i = 0; i < 3; i++) await cv.getByTestId("ncv-zoom-in").click();

  // with Shift or Ctrl held, a click on empty canvas keeps the selection and the marks
  await pickAndMark("A", ["End"]);
  p = await empty(page, cv, "sheet");
  for (const key of ["Shift", "Control"]) {
    await page.keyboard.down(key);
    await page.mouse.click(p.x, p.y);
    await page.keyboard.up(key);
  }
  await expect(inspected(cv)).toHaveAttribute("data-node", "A");
  await expect(op(cv, "End")).toHaveAttribute("data-marked", "true");

  // the Loop's title bar still selects the Loop
  const head = (await op(cv, L).locator(":scope > rect").boundingBox())!;
  await page.mouse.click(head.x + 60, head.y + 8);
  await expect(inspected(cv)).toHaveAttribute("data-node", L);
  await expect(op(cv, "End")).toHaveAttribute("data-marked", "true");

  // a wire dropped on empty canvas connects nothing and keeps the selection
  await selectNode(cv, "A");
  const out = (await port(cv, "A", "value", "out").boundingBox())!;
  p = await empty(page, cv, "sheet");
  await page.mouse.move(out.x + out.width / 2, out.y + out.height / 2);
  await page.mouse.down();
  await page.mouse.move(p.x, p.y, { steps: 6 });
  await expect(cv.getByTestId("ncv-wire")).toBeVisible();
  await page.mouse.up();
  await expect(cv.getByTestId("ncv-wire")).toHaveCount(0);
  await expect(inspected(cv)).toHaveAttribute("data-node", "A");

  // a rectangle dragged on the Loop's body marks the nodes it encloses (and leaves no selection); the next click unmarks
  const loopAt = await op(cv, L).getAttribute("transform");
  const b = (await op(cv, `${L}/B`).locator(":scope > rect").boundingBox())!;
  const from = await empty(page, cv, "loop", { x: b.x - 30, y: b.y - 30, width: 30, height: 30 });
  await page.mouse.move(from.x, from.y);
  await page.mouse.down();
  await page.mouse.move(b.x + b.width + 6, b.y + b.height + 6, { steps: 6 });
  await expect(cv.getByTestId("ncv-marquee")).toBeVisible();
  await page.mouse.up();
  await expect(op(cv, `${L}/B`)).toHaveAttribute("data-marked", "true");
  await expect(op(cv, `${L}/C`)).toHaveAttribute("data-marked", "false");
  await expect(op(cv, L)).toHaveAttribute("transform", loopAt!); // the Loop stayed where it was
  await expect(ring(cv, `${L}/B`, "marked")).toHaveCount(1);
  p = await empty(page, cv, "sheet");
  await page.mouse.click(p.x, p.y);
  await unmarked();

  // a card dragged and released stays selected, and the next empty click still clears it
  await selectNode(cv, "End");
  const card = (await op(cv, "End").locator(":scope > rect").boundingBox())!;
  const at0 = await op(cv, "End").getAttribute("transform");
  await page.mouse.move(card.x + card.width / 2, card.y + 10);
  await page.mouse.down();
  await page.mouse.move(card.x + card.width / 2 + 30, card.y + 50, { steps: 5 });
  await page.mouse.up();
  await expect(op(cv, "End")).not.toHaveAttribute("transform", at0!);
  await expect(inspected(cv)).toHaveAttribute("data-node", "End");
  p = await empty(page, cv, "sheet");
  await page.mouse.click(p.x, p.y);
  await expect(inspected(cv)).toHaveCount(0);
  expect(errs).toEqual([]);
});
