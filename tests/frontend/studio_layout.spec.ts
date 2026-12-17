/** Agent Studio layout: resizable and foldable lists, a team graph that fits its box, the run view that folds the team
 * list, one compact header per workspace. Synthetic teams with fake provider CLIs; sizes are checked at 1024x768 and
 * 1366x768. Each test resets the account's layout first, so the tests do not depend on each other. */
import { randomUUID } from "node:crypto";
import { expect, test, type Locator, type Page, type TestInfo } from "@playwright/test";
import { components, login, newStore, openStudio, reopenStudio, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1366, height: 768 } });
test.skip(!!process.env.WAW_REAL_AGENT, "The layout checks use the fake-provider e2e server");

async function fresh(page: Page) {
  const reset = await page.request.post("/e2e/reset-ui-state");
  expect(reset.status()).toBe(200);
  return login(page);
}

/** A saved two-agent team (a wide graph: the second box sits far right) and a way to read its design back. */
async function team(page: Page, spread = 900) {
  const { call, errs } = await fresh(page);
  const name = `Layout ${randomUUID().slice(0, 8)}`;
  const made = await call("POST", "/agent-systems", { template: "blank", name });
  expect(made.status).toBe(201);
  const path = `/agent-systems/${made.body.id}`;
  const saved = await call("PUT", path, {
    name, description: "Layout fixture", entry: "reader", limits: { max_turns: 6, max_rounds: 1 },
    agents: [
      { id: "reader", name: "Reader", role: "Wiki researcher", instructions: "Answer.", provider: "opencode", model: "fake/alpha", read_only: true, x: 35, y: 60 },
      { id: "checker", name: "Checker", role: "Evidence reviewer", instructions: "Check.", provider: "codex", read_only: true, x: spread, y: 300 },
    ],
    edges: [{ source: "reader", target: "checker", kind: "review", note: "" }],
  });
  expect(saved.status).toBe(200);
  await openStudio(page, "teams");
  await page.getByTestId("agentsys-item").filter({ hasText: name }).click();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(name);
  const agents = async () => (await call("GET", path)).body.agents as { id: string; x: number; y: number }[];
  return { name, path, call, errs, agents };
}

async function shoot(page: Page, info: TestInfo, state: string) {
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await page.screenshot({ path: info.outputPath(`${state}-${width}.png`) });
  }
  await page.setViewportSize({ width: 1366, height: 768 });
}

const width = async (el: Locator) => Math.round((await el.boundingBox())!.width);
const fits = (el: Locator) => el.evaluate((e) => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1);

test("Teams design: the team list resizes by keyboard and drag, folds from the header, and keeps its width and fold after a reload", async ({ page }, info) => {
  const t = await team(page);
  const pane = page.getByTestId("as-team-pane"), bar = page.getByTestId("as-team-splitter");
  const w0 = await width(pane);
  await bar.focus();
  await page.keyboard.press("Shift+ArrowRight");
  await expect.poll(() => width(pane)).toBe(w0 + 64);
  await page.keyboard.press("ArrowLeft");
  await expect.poll(() => width(pane)).toBe(w0 + 48);
  const bb = (await bar.boundingBox())!;
  await page.mouse.move(bb.x + bb.width / 2, bb.y + 200);
  await page.mouse.down();
  await page.mouse.move(bb.x + bb.width / 2 + 60, bb.y + 200, { steps: 5 });
  await page.mouse.up();
  await expect.poll(() => width(pane)).toBe(w0 + 108);
  await page.reload();
  await expect(page.getByTestId("agentsys-name")).toHaveValue(t.name);
  await expect.poll(() => width(page.getByTestId("as-team-pane"))).toBe(w0 + 108);
  // Home: the default width again; the header button folds the list and the strip left in its place shows it again
  await page.getByTestId("as-team-splitter").focus();
  await page.keyboard.press("Home");
  await expect.poll(() => width(pane)).toBe(w0);
  await page.getByTestId("as-team-list").click();
  await expect(page.getByTestId("as-team-list")).toHaveAttribute("aria-expanded", "false");
  await expect(pane).toHaveCount(0);
  await reopenStudio(page, "teams");
  await expect(pane).toHaveCount(0);
  await shoot(page, info, "teams-list-folded");
  await page.getByTestId("as-team-splitter-fold").click();
  await expect(pane).toBeVisible();
  await expect(page.getByTestId("as-team-list")).toHaveAttribute("aria-expanded", "true");
  expect(t.errs).toEqual([]);
});

test("Teams design: the graph fits its box without clipping, 100% scrolls, and dragging a box in a shrunk graph moves it by the pointer's distance", async ({ page }, info) => {
  const t = await team(page, 800);
  const box = page.getByRole("region", { name: "Team graph" });
  const checker = page.locator('[data-testid="agentsys-node"][data-agent="checker"]');
  for (const w of [1366, 1024]) {
    await page.setViewportSize({ width: w, height: 768 });
    await expect(box).toHaveAttribute("data-fit", "true");
    await expect.poll(() => fits(box)).toBe(true);
    await expect(checker).toBeInViewport({ ratio: 1 });
    await page.screenshot({ path: info.outputPath(`teams-fit-${w}.png`) });
  }
  const scale = Number(await box.getAttribute("data-scale"));
  expect(scale).toBeLessThan(1);
  // drag the reader 100 px to the right on screen: in the team's own coordinates that is 100 / scale
  const reader = page.locator('[data-testid="agentsys-node"][data-agent="reader"]');
  const r = (await reader.locator("rect").first().boundingBox())!;
  await page.mouse.move(r.x + r.width / 3, r.y + r.height / 2);
  await page.mouse.down();
  await page.mouse.move(r.x + r.width / 3 + 100, r.y + r.height / 2, { steps: 8 });
  await page.mouse.up();
  await expect(page.getByTestId("agentsys-save")).toHaveText("saved", { timeout: 10000 });
  await expect.poll(async () => (await t.agents()).find((a) => a.id === "reader")!.x).toBeGreaterThan(35 + Math.round(100 / scale) - 4);
  expect((await t.agents()).find((a) => a.id === "reader")!.x).toBeLessThan(35 + Math.round(100 / scale) + 4);
  // actual size: the graph is wider than the box and scrolls; Find agent brings the far box into view
  await page.getByTestId("agentsys-actual").click();
  await expect(box).toHaveAttribute("data-fit", "false");
  await expect.poll(() => fits(box)).toBe(false);
  await page.getByLabel("Find agent").selectOption("checker");
  await expect(checker).toBeInViewport({ ratio: 0.99 });
  await expect(page.getByTestId("agentsys-agent-role")).toHaveValue("Evidence reviewer");
  await page.reload();
  await expect(page.getByRole("region", { name: "Team graph" })).toHaveAttribute("data-fit", "false");
  await page.getByTestId("agentsys-fit").click();
  await expect(box).toHaveAttribute("data-fit", "true");
  await expect(page.getByTestId("agentsys-fit")).toHaveAttribute("aria-pressed", "true");
  expect(t.errs).toEqual([]);
});

test("Teams design: the inspector resizes from the keyboard, the legend folds, and the design row stays one line at 1024", async ({ page }) => {
  const t = await team(page);
  const insp = page.getByTestId("agentsys-inspector"), bar = page.getByTestId("agentsys-inspector-splitter");
  const w0 = await width(insp);
  await bar.focus();
  await page.keyboard.press("ArrowLeft");
  await expect.poll(() => width(insp)).toBe(w0 + 16);
  await page.keyboard.press("Home");
  await expect.poll(() => width(insp)).toBe(360);
  const legend = page.getByTestId("agentsys-legend");
  await expect(legend).not.toHaveAttribute("open", "");
  await legend.locator("summary").click();
  await expect(legend).toContainText("entry agent");
  await page.reload();
  await expect(page.getByTestId("agentsys-legend")).toHaveAttribute("open", "");
  await page.getByTestId("agentsys-legend").locator("summary").click();
  await page.setViewportSize({ width: 1024, height: 768 });
  const tools = page.locator(".agentsys-toolbar");
  expect((await tools.boundingBox())!.height).toBeLessThan(44);
  const head = page.getByTestId("as-nav");
  expect((await head.boundingBox())!.height).toBeLessThan(44);
  expect(t.errs).toEqual([]);
});

async function run(page: Page, t: Awaited<ReturnType<typeof team>>, task: string) {
  await page.getByTestId("agentsys-task").fill(task);
  const started = page.waitForResponse((r) => r.request().method() === "POST" && r.url().endsWith(`${t.path}/runs`));
  await page.getByTestId("agentsys-run").click();
  const id: string = (await (await started).json()).id;
  await expect(page.getByTestId("agentsys-run-view")).toHaveAttribute("data-run", id);
  await expect(page.getByTestId("agentsys-run-status")).toHaveText("completed", { timeout: 30000 });
  return id;
}

test("Deploy & runs: showing runs folds the team list, it can be opened there, and the design view keeps its own choice", async ({ page }, info) => {
  const t = await team(page, 520);
  const pane = page.getByTestId("as-team-pane"), teams = page.getByTestId("as-teams");
  await expect(pane).toBeVisible();
  await page.getByTestId("agentsys-tab-runs").click();
  await expect(teams).toHaveAttribute("data-tab", "runs");
  await expect(pane).toHaveCount(0);
  await run(page, t, "Summarize the guide");
  // the run's graph fits its box; the jump buttons sit in the run's own header
  const graph = page.getByTestId("agentsys-run-view").getByRole("region", { name: "Team graph" });
  await expect.poll(() => fits(graph)).toBe(true);
  const nav = page.getByRole("navigation", { name: "Run navigation" });
  await nav.getByRole("button", { name: "Result" }).click();
  await expect(page.getByTestId("agentsys-result")).toBeInViewport();
  await nav.getByRole("button", { name: "Graph" }).click();
  await expect(graph).toBeFocused();
  await expect(page.locator('[data-testid="agentsys-run-view"] [data-agent="checker"][data-testid="agentsys-node"]')).toBeInViewport({ ratio: 1 });
  await shoot(page, info, "runs-folded");
  // open the list from the header while runs are shown; it opens beside the run history
  await page.getByTestId("as-team-list").click();
  await expect(pane).toBeVisible();
  await expect(page.getByTestId("agentsys-run-list")).toBeVisible();
  await shoot(page, info, "runs-list");
  // the design view still shows its list (its own choice); a second visit to runs folds it again
  await page.getByTestId("agentsys-tab-design").click();
  await expect(pane).toBeVisible();
  await page.getByTestId("as-team-list").click();
  await expect(pane).toHaveCount(0);
  await page.getByTestId("agentsys-tab-runs").click();
  await expect(pane).toHaveCount(0);
  await page.getByTestId("as-team-splitter-fold").click();
  await expect(pane).toBeVisible();
  await page.getByTestId("agentsys-tab-design").click();
  await expect(pane).toHaveCount(0);
  await page.getByTestId("as-team-list").click();
  await expect(pane).toBeVisible();
  expect(t.errs).toEqual([]);
});

test("Deploy & runs: at 1024x768 the task box, history and run header share the width; history folds and resizes from the keyboard", async ({ page }, info) => {
  const t = await team(page, 520);
  await page.setViewportSize({ width: 1024, height: 768 });
  await page.getByTestId("agentsys-tab-runs").click();
  await run(page, t, "Explain the guide");
  const start = page.locator(".agentsys-start");
  expect((await start.boundingBox())!.height).toBeLessThan(48);
  const list = page.getByTestId("agentsys-run-list");
  await expect(list).toBeVisible();
  const w0 = await width(list);
  await page.getByTestId("agentsys-runlist-splitter").focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => width(list)).toBe(w0 + 16);
  await page.keyboard.press("Home");
  await page.getByTestId("agentsys-history").click();
  await expect(list).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Show history" })).toBeInViewport();
  const view = page.getByTestId("agentsys-run-view");
  expect(await width(view)).toBeGreaterThan(900);
  await page.screenshot({ path: info.outputPath("runs-wide-1024.png") });
  await page.getByTestId("agentsys-history").click();
  await expect(list).toBeVisible();
  expect(t.errs).toEqual([]);
});

const height = async (el: Locator) => Math.round((await el.boundingBox())!.height);

test("Every workspace: one compact header row at 1024 and 1366, the same height in all five", async ({ page }, info) => {
  const { errs } = await fresh(page);
  const heights: number[] = [];
  for (const area of ["projects", "teams", "workflows", "packages", "components"] as const) {
    await openStudio(page, area);
    const nav = page.getByTestId("as-nav");
    await expect(nav).toHaveAttribute("data-section", area);
    for (const w of [1366, 1024]) {
      await page.setViewportSize({ width: w, height: 768 });
      heights.push(await height(nav));
      expect(await page.getByTestId("as-view").evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
    }
    await page.setViewportSize({ width: 1366, height: 768 });
    await page.screenshot({ path: info.outputPath(`header-${area}.png`) });
  }
  expect(Math.max(...heights)).toBeLessThan(44);
  expect(Math.max(...heights) - Math.min(...heights)).toBeLessThanOrEqual(2);
  expect(errs).toEqual([]);
});

test("Workflows: title, views, revision, status and More share one bar; Export and Delete are in More; the legend is a menu", async ({ page }, info) => {
  const { call, errs } = await fresh(page);
  const id = `layout-${randomUUID().slice(0, 8)}`;
  const template = await call("POST", "/workflows/templates/skill-editor-probe");
  expect((await call("POST", "/workflows/import", { text: JSON.stringify({ ...template.body.definition, id }) })).status).toBeLessThan(300);
  try {
    await openStudio(page, "workflows");
    await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
    const view = page.getByTestId("wf-view");
    await expect(view).toHaveAttribute("data-native", "true");
    const bar = view.getByRole("toolbar", { name: "Workflow" });
    for (const w of [1366, 1024]) {
      await page.setViewportSize({ width: w, height: 768 });
      expect(await height(bar)).toBeLessThan(44);
      for (const t of ["wf-title", "wf-tab-design", "wf-tab-runs", "wf-revision", "wf-more"]) await expect(bar.getByTestId(t)).toBeInViewport({ ratio: 1 });
      await page.screenshot({ path: info.outputPath(`workflow-bar-${w}.png`) });
    }
    await expect(view.getByTestId("wf-export")).toBeHidden();
    await view.getByTestId("wf-more").click();
    await expect(view.getByTestId("wf-export")).toBeVisible();
    await expect(view.getByTestId("wf-delete")).toBeVisible();
    await expect(view.getByTestId("wf-release")).toContainText("registry");
    await page.screenshot({ path: info.outputPath("workflow-more-1024.png") });
    await page.keyboard.press("Escape");
    await expect(view.getByTestId("wf-export")).toBeHidden();
    await expect(view.getByTestId("wf-more")).toBeFocused();
    // the canvas keeps its view, zoom and replay tools in sight; data folds, grouping, delete and the legend are in its More
    const tools = view.getByRole("toolbar", { name: "Canvas tools" });
    await expect(tools.getByTestId("ncv-replay")).toBeVisible();
    await expect(view.locator(".agentsys-legend")).toBeHidden();
    await expect(tools.getByTestId("ncv-group")).toBeHidden();
    await tools.getByTestId("ncv-more").click();
    await expect(view.locator(".agentsys-legend")).toContainText("data node");
    await expect(tools.getByTestId("ncv-fold-all")).toBeVisible();
    await page.screenshot({ path: info.outputPath("workflow-canvas-more-1024.png") });
    await tools.getByTestId("ncv-more").click();
    await expect(tools.getByTestId("ncv-fold-all")).toBeHidden();
    // the views still switch from the bar
    await view.getByTestId("wf-tab-json").click();
    await expect(view.getByTestId("wf-json")).toBeVisible();
  } finally {
    expect((await call("DELETE", `/workflows/${id}`)).status).toBeLessThan(300);
  }
  expect(errs).toEqual([]);
});

test("Workflows and Skill packages: their lists resize from the keyboard and fold from the header", async ({ page }) => {
  const { call, errs } = await fresh(page);
  const id = `layout-${randomUUID().slice(0, 8)}`;
  const template = await call("POST", "/workflows/templates/skill-editor-probe");
  expect((await call("POST", "/workflows/import", { text: JSON.stringify({ ...template.body.definition, id }) })).status).toBeLessThan(300);
  const made = await call("POST", "/skill-packages/drafts", { kind: "new", name: id, description: "Layout notes" });
  expect(made.status).toBeLessThan(300);
  for (const [area, key, item] of [["workflows", "workflow", `[data-testid="wf-item"][data-wf="${id}"]`], ["packages", "package", `[data-testid="skp-item"][data-id="${made.body.id}"]`]] as const) {
    await openStudio(page, area);
    await page.locator(item).click();
    const pane = page.getByTestId(`as-${key}-pane`), bar = page.getByTestId(`as-${key}-splitter`);
    await expect(pane).toBeVisible();
    const w0 = await width(pane);
    await bar.focus();
    await page.keyboard.press("Shift+ArrowRight");
    await expect.poll(() => width(pane)).toBe(w0 + 64);
    await page.reload();
    await expect(page.getByTestId("as-section")).toHaveValue(area);
    await expect.poll(() => width(page.getByTestId(`as-${key}-pane`))).toBe(w0 + 64);
    await page.getByTestId(`as-${key}-splitter`).focus();
    await page.keyboard.press("Home");
    await expect.poll(() => width(pane)).toBe(w0);
    const toggle = page.getByTestId("as-resource-list");
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-expanded", "false");
    await expect(pane).toBeHidden();
    await toggle.click();
    await expect(pane).toBeVisible();
  }
  expect((await call("DELETE", `/workflows/${id}`)).status).toBeLessThan(300);
  expect((await call("DELETE", `/skill-packages/drafts/${made.body.id}`)).status).toBeLessThan(300);
  expect(errs).toEqual([]);
});

test("Skill packages: details and the side panel fold so the editor takes the room; the bound identity stays readable", async ({ page }, info) => {
  const { call, errs } = await fresh(page);
  const name = `layout-${randomUUID().slice(0, 8)}`;
  const made = await call("POST", "/skill-packages/drafts", { kind: "new", name, description: "Layout notes" });
  expect(made.status).toBeLessThan(300);
  try {
    await openStudio(page, "packages");
    await page.locator(`[data-testid="skp-item"][data-id="${made.body.id}"]`).click();
    const ed = page.getByTestId("as-packages").getByTestId("skp-view");
    await expect(ed.getByTestId("skp-source")).toHaveValue(new RegExp(name));
    // the identity row is folded by default; its values are still there for copy and for tools
    await expect(ed.getByTestId("skp-identity")).toBeHidden();
    await expect(ed.getByTestId("skp-dirty")).toBeVisible();
    await expect(ed.getByTestId("skp-token")).not.toHaveText("");
    await ed.getByTestId("skp-details").click();
    await expect(ed.getByTestId("skp-details")).toHaveAttribute("aria-expanded", "true");
    await expect(ed.getByTestId("skp-origin")).toBeVisible();
    await page.reload();
    await expect(page.getByTestId("skp-identity")).toBeVisible();
    await page.getByTestId("skp-details").click();
    await expect(page.getByTestId("skp-identity")).toBeHidden();
    const source = page.getByTestId("skp-source");
    const before = await width(source);
    await page.getByTestId("skp-side-toggle").click();
    await expect(page.locator("#skp-side")).toBeHidden();
    await expect.poll(() => width(source)).toBeGreaterThan(before + 200);
    await shoot(page, info, "package-editor-wide");
    await page.getByTestId("skp-side-toggle").click();
    await expect(page.getByTestId("skp-tab-review")).toBeVisible();
  } finally {
    expect((await call("DELETE", `/skill-packages/drafts/${made.body.id}`)).status).toBeLessThan(300);
  }
  expect(errs).toEqual([]);
});

test("Component library: the list resizes and folds, keeps its width, and a component opens in titled sections", async ({ page }, info) => {
  const { errs } = await fresh(page);
  await openStudio(page, "components");
  const list = page.getByTestId("lib-list"), bar = page.getByTestId("lib-splitter");
  await expect(page.getByTestId("lib-item").first()).toBeVisible();
  const w0 = await width(list);
  await bar.focus();
  await page.keyboard.press("Shift+ArrowRight");
  await expect.poll(() => width(list)).toBe(w0 + 64);
  await page.reload();
  await expect.poll(() => width(page.getByTestId("lib-list"))).toBe(w0 + 64);
  await page.getByTestId("lib-item").first().click();
  const head = page.getByTestId("lib-detail-head");
  await expect(head).toBeVisible();
  await expect(head.locator("h3")).not.toHaveText("");
  await expect(page.getByTestId("lib-detail").locator(".lib-section, .lib-rev").first()).toBeVisible();
  await shoot(page, info, "library-detail");
  await page.getByTestId("lib-splitter").focus();
  await page.keyboard.press("Home");
  await expect.poll(() => width(list)).toBe(w0);
  expect(errs).toEqual([]);
});

test("Projects: the side panel holds the inspector and the dock's tabs, folds to its tabs on the edge, and Focus keeps the canvas as it was", async ({ page }, info) => {
  const { errs } = await fresh(page);
  const { panel, view } = await newStore(page, `layout${randomUUID().slice(0, 6)}`);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Layout");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow"), dock = wf.getByTestId("as-dock");
  await expect(wf.getByTestId("as-title")).toHaveText("Layout");
  const zoom = await wf.getByTestId("ncv-zoom").textContent();
  // one panel on the right: the inspector first, the other tabs beside it, the canvas as tall as the designer's body
  await expect(dock).toHaveAttribute("data-open", "true");
  await expect(dock).toHaveAttribute("data-tab", "inspector");
  await expect(wf.getByTestId("wf-inspector")).toBeVisible();
  const side = (await dock.boundingBox())!, cv = (await wf.getByTestId("as-d-canvas").boundingBox())!;
  expect(side.x).toBeGreaterThanOrEqual(cv.x + cv.width - 1);
  expect(Math.abs(side.height - cv.height)).toBeLessThan(2);
  await shoot(page, info, "side-inspector");
  await wf.getByTestId("as-tab-diagnostics").click();
  await expect(dock).toHaveAttribute("data-tab", "diagnostics");
  await expect(wf.getByTestId("wf-inspector")).toBeHidden();
  await expect(wf.getByTestId("as-d-diagnostics")).toBeVisible();
  // a node clicked on the canvas shows its inspector again
  await selectNode(wf, "End");
  await expect(dock).toHaveAttribute("data-tab", "inspector");
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "End");
  // folded: the canvas takes the room, the tabs stay on the edge (with no resize bar), a tab opens the panel again
  const w0 = (await wf.getByTestId("as-d-canvas").boundingBox())!.width;
  await wf.getByTestId("as-dock-toggle").click();
  await expect(dock).toHaveAttribute("data-open", "false");
  await expect(wf.getByTestId("ncv-inspector-splitter")).toBeHidden();
  await expect(wf.getByTestId("as-tab-runs")).toBeVisible();
  expect((await dock.boundingBox())!.width).toBeLessThan(48);
  expect((await wf.getByTestId("as-d-canvas").boundingBox())!.width).toBeGreaterThan(w0 + 250);
  await shoot(page, info, "side-folded");
  await wf.getByTestId("as-tab-runs").click();
  await expect(dock).toHaveAttribute("data-open", "true");
  await expect(dock).toHaveAttribute("data-tab", "runs");
  // Focus: the panel takes the whole designer, the canvas is kept as it was
  await wf.getByTestId("as-dock-focus").click();
  await expect(dock).toHaveAttribute("data-focus", "true");
  await expect(wf.getByTestId("as-d-canvas")).toBeHidden();
  expect((await dock.boundingBox())!.width).toBeGreaterThan(side.width + cv.width - 260);
  await shoot(page, info, "dock-focus");
  await expect(wf.getByTestId("as-dock-focus")).toHaveAttribute("aria-pressed", "true");
  await wf.getByTestId("as-dock-focus").click();
  await expect(dock).toHaveAttribute("data-focus", "false");
  await expect(wf.getByTestId("as-d-canvas")).toBeVisible();
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoom!);
  expect(Math.abs((await dock.boundingBox())!.width - side.width)).toBeLessThan(2);
  // the project library's component list resizes too
  await components(view);
  const comps = view.getByTestId("as-components");
  const c0 = await width(comps);
  await view.getByTestId("as-components-splitter").focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => width(comps)).toBe(c0 + 16);
  await page.keyboard.press("Home");
  expect(errs).toEqual([]);
});

test("Projects: the palette and the inspector resize by drag and keyboard, keep the canvas room, and keep their widths after a reload", async ({ page }, info) => {
  const { errs } = await fresh(page);
  const { panel, view } = await newStore(page, `panes${randomUUID().slice(0, 6)}`);
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Panes");
  await panel.getByTestId("as-new-project-go").click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf.getByTestId("as-title")).toHaveText("Panes");
  const pal = wf.getByTestId("ncv-palette"), insp = wf.getByTestId("wf-inspector"), canvas = wf.locator(".agentsys-canvas");
  const palBar = wf.getByTestId("ncv-palette-splitter"), inspBar = wf.getByTestId("ncv-inspector-splitter");
  await expect(palBar).toHaveAttribute("role", "separator");
  await expect(palBar).toHaveAttribute("aria-valuemin", "150");
  await expect(inspBar).toHaveAttribute("aria-valuemin", "240");
  const p0 = await width(pal), i0 = await width(insp);
  expect(p0).toBe(196);
  expect(i0).toBe(320);
  // keyboard: the arrows step 16 px (Shift: 64) toward the pane they grow, Home is the default width
  await palBar.focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => width(pal)).toBe(p0 + 16);
  await expect(palBar).toHaveAttribute("aria-valuenow", String(p0 + 16));
  await page.keyboard.press("Home");
  await expect.poll(() => width(pal)).toBe(p0);
  await inspBar.focus();
  await page.keyboard.press("Shift+ArrowLeft");
  await expect.poll(() => width(insp)).toBe(i0 + 64);
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => width(insp)).toBe(i0 + 48);
  await page.keyboard.press("Home");
  await expect.poll(() => width(insp)).toBe(i0);
  // drag: the palette grows to the right, the inspector to the left
  const drag = async (bar: Locator, dx: number) => {
    const b = (await bar.boundingBox())!;
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2);
    await page.mouse.down();
    await page.mouse.move(b.x + b.width / 2 + dx / 2, b.y + b.height / 2, { steps: 4 });
    await page.mouse.move(b.x + b.width / 2 + dx, b.y + b.height / 2, { steps: 4 });
    await page.mouse.up();
  };
  await drag(palBar, 60);
  await expect.poll(() => width(pal)).toBe(p0 + 60);
  await drag(inspBar, -80);
  await expect.poll(() => width(insp)).toBe(i0 + 80);
  const both = await width(canvas);
  await palBar.hover();
  await palBar.getByRole("button", { name: "Fold the palette" }).click();
  await expect(pal).toBeHidden();
  await expect.poll(() => width(canvas)).toBeGreaterThan(both);
  await palBar.getByRole("button", { name: "Show the palette" }).click();
  await expect.poll(() => width(pal)).toBe(p0 + 60);
  await inspBar.hover();
  await inspBar.getByRole("button", { name: "Fold the side panel" }).click();
  await expect(insp).toBeHidden();
  await wf.getByTestId("as-tab-inspector").click();
  await expect.poll(() => width(insp)).toBe(i0 + 80);
  await inspBar.hover();
  await inspBar.getByRole("button", { name: "Fold the canvas" }).click();
  await expect(canvas).toBeHidden();
  await wf.getByTestId("as-dock-focus").click();
  await expect.poll(() => width(canvas)).toBe(both);
  // the limits: never narrower than the minimum, never so wide that the canvas loses its room
  const room = () => width(wf.getByTestId("as-d-main")); // the canvas with its side panel
  const body = await room();
  await drag(palBar, -400);
  await expect.poll(() => width(pal)).toBe(150);
  await drag(palBar, 900);
  const palMax = Math.min(420, Math.round(body * 0.3));
  await expect.poll(() => width(pal)).toBe(palMax);
  await drag(inspBar, -900);
  await expect.poll(() => width(insp)).toBe(Math.max(240, Math.min(960, Math.round(body * 0.6), body - palMax - 372)));
  expect(await width(canvas)).toBeGreaterThanOrEqual(358);
  await shoot(page, info, "designer-panes-wide");
  await palBar.dblclick();
  await expect.poll(() => width(pal)).toBe(p0);
  await inspBar.focus();
  await page.keyboard.press("Home");
  await drag(inspBar, -40);
  await expect.poll(() => width(insp)).toBe(i0 + 40);
  // narrow window: the limits follow the room (the canvas keeps its share), and under 900 px the panes stack
  await page.setViewportSize({ width: 1024, height: 768 });
  await expect.poll(room).toBeLessThan(1000);
  const narrow = await room();
  await expect.poll(() => width(insp)).toBe(Math.max(240, Math.min(i0 + 40, Math.round(narrow * 0.6), narrow - p0 - 372)));
  expect(await width(canvas)).toBeGreaterThanOrEqual(358);
  await page.setViewportSize({ width: 860, height: 768 });
  await expect(palBar).toBeHidden();
  await expect(inspBar).toBeHidden();
  await page.setViewportSize({ width: 1366, height: 768 });
  await expect(palBar).toBeVisible();
  await expect.poll(() => width(insp)).toBe(i0 + 40);
  // the widths are the account's: a reload keeps them
  await page.reload();
  const again = page.getByTestId("as-workflow");
  await expect(again.getByTestId("as-title")).toHaveText("Panes");
  await expect.poll(() => width(again.getByTestId("wf-inspector"))).toBe(i0 + 40);
  await expect.poll(() => width(again.getByTestId("ncv-palette"))).toBe(p0);
  expect(errs).toEqual([]);
});
