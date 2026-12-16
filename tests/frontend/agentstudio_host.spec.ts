/** The Designer as a host of the shared canvas (review round 2 part B, items 5–8), asserted on the rendered page at
 * 1680×1100 with the WAW sidebar open: one bar and Studio's words (no draft banner, Publish, "never published"
 * notice or second Undo / Redo from the canvas; a selected run hides the edit-only tools), the canvas size, the
 * graph kept in view, one searchable stencil and definitions panel, the component column folded away, the store,
 * project and workflow restored after a reload, the picker inside the view with the sidebar folded and the
 * "Interaction mode" label. The Workflows view keeps its own banner, Publish and Undo / Redo. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import fs from "fs";
import path from "path";
import { blankProject, create, input, login, op, place, selectNode, stencil } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

/** The reviewer's graph: two run inputs, Sum of them, its value returned by End. */
async function flow(page: Page, view: Locator, name = "Flow"): Promise<Locator> {
  const wf = await create(view, "workflow", name);
  await input(wf, "a");
  await input(wf, "b");
  await place(page, wf, "core.add@1", "Sum");
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-in-value").selectOption("value");
  await selectNode(wf, "Sum");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
  return wf;
}
/** Whether `inner` is drawn wholly inside `outer` (both visible on the page). */
async function inside(outer: Locator, inner: Locator): Promise<boolean> {
  const a = (await outer.boundingBox())!, b = (await inner.boundingBox())!;
  return b.x >= a.x - 1 && b.y >= a.y - 1 && b.x + b.width <= a.x + a.width + 1 && b.y + b.height <= a.y + a.height + 1;
}
/** Reload the page and come back to Agent Studio (the app may open on another view). */
async function reload(page: Page) {
  await page.reload();
  await expect(page.getByTestId("view-document").or(page.getByTestId("as-view")).first()).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-view").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await expect(page.getByTestId("as-panel")).toBeVisible();
}
/** How many times `text` is shown as a whole text in the Studio view: visible text nodes equal to it, outside
 * closed pickers (`select`) and `except`. */
const shownTimes = (view: Locator, text: string, except = "") => view.evaluate((root, [text, except]) => {
  let n = 0;
  const walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let t = walk.nextNode(); t; t = walk.nextNode()) {
    const el = t.parentElement;
    if (t.textContent?.trim() !== text || !el || el.closest("select") || (except && el.closest(except))) continue;
    if (el.checkVisibility() && el.getClientRects().length) n++;
  }
  return n;
}, [text, except] as const);
const BAR = ["as-d-undo", "as-d-redo", "as-d-save", "as-d-validate", "as-d-freeze", "as-d-run", "as-d-debug"];
/** The design bar on one row: its buttons (and New / Open) at the same height within a few px, the bar one row high. */
async function designBarRow(wf: Locator) {
  const bar = (await wf.getByTestId("as-design-bar").boundingBox())!;
  const boxes = await Promise.all([...BAR, "as-d-new", "as-d-open", "as-title"].map(async (t) => [t, (await wf.getByTestId(t).boundingBox())!] as const));
  const top = boxes[0][1];
  for (const [t, b] of boxes) expect(Math.abs(b.y + b.height / 2 - (top.y + top.height / 2)), `${t} is on the row of Undo`).toBeLessThanOrEqual(4);
  expect(bar.height, "the design bar is one row high").toBeLessThan(top.height * 2);
}
const width = async (l: Locator) => (await l.boundingBox())!.width;

test("Agent Studio host canvas: the Designer has one bar in Studio's words — no canvas draft banner, Publish, never-published notice or second Undo/Redo, and a selected run hides Undo, Redo, Group into Loop and Delete; the Workflows view keeps its own", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  const { view } = await blankProject(page, `uh-${Date.now().toString(36)}`);
  const wf = await flow(page, view);
  // a never-frozen draft: the design bar is the only bar
  await expect(wf).toHaveAttribute("data-draft", "true");
  for (const t of ["wf-draft-banner", "wf-save", "wf-save-draft", "wf-discard", "wf-discard-draft", "ncv-unsaved", "ncv-exec", "ncv-undo", "ncv-redo"]) await expect(wf.getByTestId(t)).toHaveCount(0);
  await expect(wf).not.toContainText(/never published|unpublished|Publish/);
  for (const t of ["as-d-undo", "as-d-redo", "as-d-save", "as-d-freeze"]) await expect(wf.getByTestId(t)).toHaveCount(1);
  await expect(wf.getByTestId("as-d-undo")).toBeEnabled();

  // Studio's words: a draft is frozen as a revision
  await wf.getByTestId("as-d-save").click();
  await expect(wf.getByTestId("ncv-notice")).toHaveText("Draft saved (unfrozen): it does not run until it is frozen as a revision.");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await expect(wf.getByTestId("as-msg").first()).toHaveText("Frozen as revision 1.");
  await expect(wf.getByTestId("ncv-exec")).toHaveText("▶ Revision 1 is frozen: Runs start it.");
  await selectNode(wf, "Sum");
  await wf.getByTestId("ncv-in-right").selectOption("a");
  await expect(wf.getByTestId("ncv-exec")).toHaveText("▶ Unfrozen changes: Runs start the frozen revision 1 until this graph is frozen.");
  await wf.getByTestId("as-d-undo").click();
  await expect(wf.getByTestId("ncv-exec")).toHaveText("▶ Revision 1 is frozen: Runs start it.");
  await expect(wf).not.toContainText(/never published|unpublished|Publish/);

  // in design selection the edit tools are there; in a selected run they are not
  await wf.getByTestId("as-more").click();
  for (const t of ["ncv-group", "ncv-delete"]) await expect(wf.getByTestId(t)).toBeVisible();
  await wf.getByTestId("as-d-run").click();
  await wf.locator('[data-testid="as-run-input"][data-port="a"]').fill("2");
  await wf.locator('[data-testid="as-run-input"][data-port="b"]').fill("9");
  await wf.getByTestId("as-launch-go").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  await expect(wf.getByTestId("as-run-bar")).toBeVisible();
  await expect(wf.getByTestId("ncv-replay-banner")).toBeVisible();
  for (const t of ["ncv-undo", "ncv-redo", "ncv-group", "ncv-delete", "ncv-exec", "as-d-undo", "as-d-redo", "ncv-palette"]) await expect(wf.getByTestId(t)).toHaveCount(0);
  await wf.getByTestId("as-r-design").click();
  await wf.getByTestId("as-more").click();
  await expect(wf.getByTestId("ncv-group")).toBeVisible();

  // the Workflows view (no host options) keeps its banner, Publish, never-published status and Undo / Redo
  const id = `uh-waw-${Date.now().toString(36)}`;
  const def = JSON.parse(fs.readFileSync(path.join(__dirname, "..", "..", "backend", "app", "workflows", "native", "canvas", "latency-canvas.json"), "utf-8"));
  delete def.revision;
  def.id = id;
  expect((await call("PUT", `/workflows/${id}/draft`, { definition: def, layout: {}, baseRevision: 0, token: null })).status).toBe(200);
  await page.getByTestId("as-workspace").selectOption("workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
  const waw = page.locator('[data-testid="wf-view"][data-native="true"]');
  await expect(waw.getByTestId("dat-graph")).toBeVisible();
  await expect(waw.getByTestId("wf-draft-banner")).toContainText("unpublished draft");
  await expect(waw.getByTestId("wf-save")).toHaveText("Publish");
  await expect(waw.getByTestId("ncv-exec")).toContainText("Blocked: this draft was never published");
  for (const t of ["ncv-undo", "ncv-redo"]) await expect(waw.getByTestId(t)).toBeVisible();
  // grouping and delete sit in the canvas's More menu of the Workflows view
  await waw.getByTestId("ncv-more").click();
  for (const t of ["ncv-group", "ncv-delete"]) await expect(waw.getByTestId(t)).toBeVisible();
  await waw.getByTestId("ncv-more").click();
  await expect(waw.getByTestId("ncv-palette-search")).toHaveCount(0);
  await expect(waw.getByTestId("ncv-defs")).toHaveCount(0);
  await call("DELETE", `/workflows/${id}`);
  expect(errs).toEqual([]);
});

test("Agent Studio host canvas: at 1680 px with the sidebar open the canvas is wide enough, End is in view once placed, one searchable panel lists the stencils and definitions with kind, revision and usage, and the component column folds away", async ({ page }) => {
  test.setTimeout(180_000);
  const { errs } = await login(page);
  const { view } = await blankProject(page, `uw-${Date.now().toString(36)}`);
  await expect(page.getByTestId("as-panel")).toBeVisible();
  await create(view, "type", "MyType");
  await create(view, "agent", "MyAgent");
  const wf = await flow(page, view);
  const box = wf.getByTestId("ncv-box");
  // opening the workflow folded the component column away: the palette is the one list, the canvas has the width
  await expect(view.getByTestId("as-components")).toBeHidden();
  await expect(view.getByTestId("as-tab-library")).toBeVisible();
  for (const name of ["MyType", "MyAgent"]) expect(await shownTimes(view, name), `${name} is listed once`).toBe(1);
  expect(await shownTimes(view, "Flow", '[data-testid="as-title"]'), "Flow is listed once besides its title").toBe(1);
  const folded = await width(box);
  expect(folded).toBeGreaterThanOrEqual(800);
  // the design bar is one row: every button on the same line, the bar one button high
  await designBarRow(wf);
  // narrower, the bar wraps by whole groups: the buttons stay together
  await page.setViewportSize({ width: 1180, height: 1100 });
  await expect(wf.getByTestId("as-d-actions")).toBeVisible();
  expect(new Set(await Promise.all(BAR.map(async (t) => Math.round((await wf.getByTestId(t).boundingBox())!.y)))).size, "the buttons share a row").toBe(1);
  await page.setViewportSize({ width: 1680, height: 1100 });
  await designBarRow(wf);
  for (const n of ["Sum", "End"]) expect(await inside(box, op(wf, n)), `${n} is inside the canvas viewport`).toBe(true);

  // one panel: no second definitions list, the stencils and the definitions in the same searchable palette
  await expect(wf.getByTestId("as-d-left")).toHaveCount(0);
  const pal = wf.getByTestId("ncv-palette");
  const search = pal.getByTestId("ncv-palette-search");
  // the search box stays at the top of the palette after placing (and however far the palette is scrolled)
  await expect(search).toBeInViewport();
  expect(await inside(pal, search)).toBe(true);
  await pal.evaluate((e) => { e.scrollTop = e.scrollHeight; });
  expect(await pal.evaluate((e) => e.scrollTop)).toBeGreaterThan(0);
  await expect(search).toBeInViewport();
  expect(await inside(pal, search)).toBe(true);
  const def = (name: string) => pal.locator(`[data-testid="ncv-def"][data-name="${name}"]`);
  await expect(def("MyType").getByTestId("ncv-def-meta")).toHaveText("type · draft · port and data type");
  await expect(def("MyAgent").getByTestId("ncv-def-meta")).toHaveText("agent · draft · freeze to place");
  await expect(def("Flow").getByTestId("ncv-def-meta")).toHaveText("workflow · draft · open here");
  await expect(def("Flow")).toHaveClass(/active/);
  await search.fill("end");
  await expect(stencil(wf, "core.value-end@1")).toBeVisible();
  await expect(stencil(wf, "core.add@1")).toHaveCount(0);
  await expect(stencil(wf, "data")).toHaveCount(0);
  await expect(def("MyType")).toHaveCount(0);
  await search.fill("data type");
  await expect(def("MyType")).toBeVisible();
  await expect(pal.getByTestId("ncv-stencil")).toHaveCount(0);
  await search.fill("");
  await expect(stencil(wf, "core.add@1")).toBeVisible();
  // a definition opens in the dock from its row; the canvas stays
  await def("MyType").getByTestId("ncv-def-open").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "component");
  await expect(wf.getByTestId("as-tab-component")).toHaveText("MyType");
  await expect(op(wf, "End")).toBeVisible();

  // Visit Library and return to the same Designer with the same canvas width.
  await view.getByTestId("as-tab-library").click();
  await expect(view.getByTestId("as-components")).toBeVisible();
  await expect(pal).toBeHidden();
  await expect(wf).toBeHidden();
  await view.getByTestId("as-tab-designer").click();
  expect(await width(box)).toBeGreaterThanOrEqual(folded - 1);
  await wf.getByTestId("as-d-save").click();
  await expect(wf).toHaveAttribute("data-unsaved", "false");
  await reload(page);
  await expect(wf).toHaveAttribute("data-definition", /.+/);
  await expect(pal).toBeVisible();
  await view.getByTestId("as-tab-library").click();
  await expect(view.getByTestId("as-components")).toBeVisible();
  // folded again: the canvas has at least the folded width, with the graph in view
  await view.getByTestId("as-tab-designer").click();
  await expect(view.getByTestId("as-components")).toBeHidden();
  await expect(view.getByTestId("as-tab-library")).toBeVisible();
  expect(await width(box)).toBeGreaterThanOrEqual(folded - 1);
  for (const n of ["Sum", "End"]) expect(await inside(box, op(wf, n))).toBe(true);
  await reload(page);
  await expect(view.getByTestId("as-tab-library")).toBeVisible();
  expect(errs).toEqual([]);
});

test("Agent Studio host canvas: a reload restores the store, project, open workflow, selection and viewport, and with the sidebar folded the view offers the store and project picker", async ({ page }) => {
  test.setTimeout(180_000);
  const { errs } = await login(page);
  const store = `ur-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const wf = await flow(page, view);
  const definition = (await wf.getAttribute("data-definition"))!;
  await wf.getByTestId("as-d-save").click();
  await expect(wf).toHaveAttribute("data-unsaved", "false");
  const zoom = `${parseInt((await wf.getByTestId("ncv-zoom").textContent())!, 10) - 10}%`;
  await wf.getByTestId("ncv-zoom-out").click();
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoom);
  await page.waitForTimeout(800); // the layout (the view) is stored with the draft
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Sum");

  await reload(page);
  await expect(view).toHaveAttribute("data-store", store);
  await expect(view).toHaveAttribute("data-project", project);
  await expect(view.getByTestId("as-empty")).toHaveCount(0);
  await expect(wf).toHaveAttribute("data-definition", definition);
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "Sum");
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoom);
  await expect(op(wf, "End")).toBeVisible();

  // One picker regardless of sidebar state.
  await expect(view.getByTestId("as-picker")).toHaveCount(1);
  await page.getByTestId("toggle-sidebar").click();
  await expect(page.getByTestId("as-panel")).toBeVisible();
  const picker = view.getByTestId("as-picker");
  await expect(picker).toBeVisible();
  await expect(picker.getByTestId("as-store")).toHaveValue(store);
  await expect(picker.getByTestId("as-picker-project")).toHaveValue(project);
  await picker.getByTestId("as-picker-project").selectOption("");
  await expect(view.getByTestId("as-empty")).toContainText("Open a project");
  await picker.getByTestId("as-picker-project").selectOption(project);
  await expect(view).toHaveAttribute("data-project", project);
  await wf.getByTestId("as-d-open").selectOption({ label: "Flow" });
  await expect(wf).toHaveAttribute("data-definition", definition);
  await page.getByTestId("toggle-sidebar").click();
  await expect(view.getByTestId("as-picker")).toHaveCount(1);
  expect(errs).toEqual([]);
});

test("Agent Studio host canvas: the Run Time / Design Time group is labelled Interaction mode", async ({ page }) => {
  const { errs } = await login(page);
  const { view } = await blankProject(page, `um-${Date.now().toString(36)}`);
  await expect(view.getByTestId("as-panel").getByRole("group", { name: "Interaction mode" })).toHaveCount(0);
  await view.getByTestId("as-tab-designer").click();
  await view.getByRole("tab", { name: "Interact" }).click();
  const ip = view.getByTestId("as-interaction");
  const mode = ip.getByRole("group", { name: "Interaction mode" });
  await expect(mode).toBeVisible();
  await expect(mode.getByTestId("as-ip-runtime")).toHaveAttribute("aria-pressed", "true");
  await expect(mode.getByTestId("as-ip-design")).toBeDisabled();
  await expect(ip).toContainText("Draft only");
  await ip.getByTestId("as-ip-text").fill("Keep this until freeze");
  await expect(ip.getByTestId("as-ip-send")).toBeDisabled();
  expect(errs).toEqual([]);
});
