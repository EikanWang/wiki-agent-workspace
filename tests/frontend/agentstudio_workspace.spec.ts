/** Agent Studio workspace continuity in the Designer: a child Loop is grouped in a draft beside a Fork / Join, the
 * placed Agent is expanded in the dock, the Skill's caller is followed from the library, the Skill is edited, and
 * half of the Join is offered for extraction. The canvas, its viewport and layout, the keyboard focus and the draft
 * stay as they were; the extraction is refused at the boundary and the revision a run executes keeps its pins.
 *
 * Each test adds its own store, so nothing depends on an earlier test. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, catalog, components, create, freeze, input, latest, login, op, place, rename, route, selectNode, skill } from "./agentstudio_helpers";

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
const defOf = async (call: Call, store: string, def: string) => (await call("GET", `/studio/stores/${store}/definitions/${def}`)).body;
async function valid(wf: Locator) {
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
  await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
}
async function routeTo(wf: Locator, from: string, outcome: string, to: string) {
  await selectNode(wf, from);
  await wf.getByTestId(`ncv-route-kind-${outcome}`).selectOption("node");
  await wf.getByTestId(`ncv-route-target-${outcome}`).selectOption(to);
  await expect(route(wf, from, outcome)).toHaveAttribute("data-to", to);
}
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
/** Run the frozen revision n with remaining 5, width 3; back to the design; the run's id. */
async function runOnce(wf: Locator, n: number) {
  const run = wf.getByTestId("as-run");
  const before = (await run.count()) ? await run.getAttribute("data-run") : null;
  await wf.getByTestId("as-d-run").click();
  await wf.getByTestId("as-launch-from").selectOption("blank");  // not the last launch's versions
  await wf.getByTestId("as-run-revision").selectOption(String(n));
  await wf.locator('[data-testid="as-run-input"][data-port="remaining"]').fill("5");
  await wf.locator('[data-testid="as-run-input"][data-port="width"]').fill("3");
  await wf.getByTestId("as-launch-go").click();
  await expect(wf.getByTestId("as-launch-dialog")).toHaveCount(0);
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
  if (before) await expect(run).not.toHaveAttribute("data-run", before);
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  const rid = (await run.getAttribute("data-run"))!;
  await wf.getByTestId("as-run-bar").getByTestId("as-r-design").click();
  await expect(wf).toHaveAttribute("data-selection", "design");
  return rid;
}
/** What the author looks at: the zoom, the scroll of the canvas, where each node is drawn, the selected node. */
async function sight(wf: Locator) {
  const box = wf.getByTestId("ncv-box");
  return {
    zoom: await wf.getByTestId("ncv-zoom").textContent(),
    scroll: await box.evaluate((el) => [el.scrollLeft, el.scrollTop]),
    nodes: await wf.getByTestId("dat-op").evaluateAll((els) => els.map((e) => `${e.getAttribute("data-node")}@${e.getAttribute("transform")}`).sort()),
    selected: await wf.getByTestId("ncv-node-inspector").getAttribute("data-node"),
  };
}
async function pinsOf(call: Call, store: string, rid: string) {
  const p = (await call("GET", `/studio/stores/${store}/runs/${rid}/pins`)).body;
  return { access: p.sourceAccess, pins: (p.pins as { kind: string; revision: string; digest: string; resolution: string }[]).map((x) => `${x.kind}:${x.revision}:${x.digest}:${x.resolution}`).sort() };
}
async function showWorkflow(page: Page, view: Locator, name: string) {
  await components(view);
  await view.locator(`[data-testid="as-item"][data-kind="workflow"][data-name="${name}"]`).click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title").first()).toHaveText(name);
}

test("Agent Studio workspace: UIX-03 — a child Loop is grouped, the Agent expanded, the caller followed and a Skill edited in one workspace that keeps its viewport, layout, focus and draft; half a Join gives a boundary error and the executable pin is unchanged", async ({ page }) => {
  test.setTimeout(240000);
  const { call, errs } = await login(page);
  const store = `uw-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  const agent = await takeAgent(view, call, store, project);
  const items0 = await catalog(call, store, project);
  const skill1 = latest(items0, "Take skill");

  // remaining, width -> Fork F: arm take runs the Agent A, arm sum adds -> Join J -> End; frozen as revision 1 and run
  const wf = await create(view, "workflow", "Outer");
  const definition = (await wf.getAttribute("data-definition"))!;
  await input(wf, "remaining");
  await input(wf, "width");
  await place(page, wf, "fork", "F");
  await place(page, wf, `agent.${agent}`, "A");
  await wf.getByTestId("ncv-in-remaining").selectOption("remaining");
  await wf.getByTestId("ncv-in-width").selectOption("width");
  await place(page, wf, "core.add@1", "S");
  await wf.getByTestId("ncv-in-left").selectOption("remaining");
  await wf.getByTestId("ncv-in-right").selectOption("width");
  await wf.getByTestId("ncv-out-open-value").click();
  await rename(wf, "ncv-data-name", "sum");
  await place(page, wf, "join", "J");
  await wf.getByTestId("ncv-join-fork").selectOption("F");
  for (const [p, d] of [["left", "left"], ["total", "sum"]]) {
    await wf.getByTestId("ncv-join-in-new").fill(p);
    await wf.getByTestId("ncv-join-in-add").click();
    await wf.getByTestId(`ncv-in-${p}`).selectOption(d);
  }
  await place(page, wf, "core.pair-end@1", "End");
  await wf.getByTestId("ncv-in-left").selectOption("left");
  await wf.getByTestId("ncv-in-taken").selectOption("taken");
  await selectNode(wf, "F");
  await wf.getByTestId("ncv-fork-join").selectOption("J");
  for (const [arm, to] of [["take", "A"], ["sum", "S"]]) {
    await wf.getByTestId("ncv-arm-new").fill(arm);
    await wf.getByTestId("ncv-arm-add").click();
    await wf.getByTestId(`ncv-arm-node-${arm}`).selectOption(to);
  }
  await routeTo(wf, "A", "done", "J");
  await routeTo(wf, "S", "done", "J");
  await routeTo(wf, "J", "done", "End");
  await valid(wf);
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  const r1 = await defOf(call, store, definition);
  expect(r1.body.entry).toBe("F");
  expect(r1.body.nodes.A).toMatchObject({ kind: "agent", handler: `agent.${agent}` });
  const first = await runOnce(wf, 1);
  expect((await call("GET", `/studio/stores/${store}/runs/${first}`)).body.outputs).toMatchObject({ status: "completed", outputs: { left: 2, taken: 3 } });
  const pins1 = await pinsOf(call, store, first);
  expect(pins1.access).toBe("available");
  expect(pins1.pins.some((p) => p.startsWith(`agent:${agent}:`))).toBe(true);
  expect(pins1.pins.some((p) => p.startsWith(`skill:${skill1}:`))).toBe(true);

  // Group a child Loop: the sum arm becomes a Loop in the draft (the Fork's arm now enters it); the draft is saved
  await selectNode(wf, "S");
  await wf.getByTestId("as-more").click();
  await wf.getByTestId("ncv-group").click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-kind", "loop");
  await rename(wf, "ncv-name", "Again");
  await expect(op(wf, "Again/S")).toBeVisible();
  await selectNode(wf, "F");
  await expect(wf.getByTestId("ncv-arm-node-sum")).toHaveValue("Again");
  // the viewport and the layout: zoomed, scrolled, End moved
  // the canvas may have fitted the graph when it opened: zoom in two steps from there
  // The canvas is as tall as the designer (its tools are in the side panel): zoom far enough to scroll down.
  const zoomed = `${Math.min(200, parseInt((await wf.getByTestId("ncv-zoom").textContent())!, 10) + 80)}%`;
  for (let i = 0; i < 8; i++) await wf.getByTestId("ncv-zoom-in").click();
  await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoomed);
  await op(wf, "End").scrollIntoViewIfNeeded();
  const end = (await op(wf, "End").locator("rect").first().boundingBox())!;
  await page.mouse.move(end.x + 20, end.y + 10);
  await page.mouse.down();
  await page.mouse.move(end.x + 40, end.y + 60, { steps: 4 });
  await page.mouse.move(end.x + 60, end.y + 110, { steps: 4 });
  await page.mouse.up();
  const box = wf.getByTestId("ncv-box");
  await box.hover();
  await page.mouse.wheel(0, 120);
  await expect.poll(() => box.evaluate((el) => el.scrollTop)).toBeGreaterThan(0);
  await page.waitForTimeout(500);  // the scroll is stored in the layout's view after a pause
  const bar = wf.getByTestId("as-design-bar");
  await bar.getByTestId("as-d-save").click();
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  await selectNode(wf, "A");
  await op(wf, "A").focus();
  // selecting may scroll A into view: that scroll is the layout's own view, stored after a pause
  await page.waitForTimeout(800);
  await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  const draft = (await defOf(call, store, definition)).draft;
  expect(`${Math.round(draft.layout.view.zoom * 100)}%`).toBe(zoomed);
  expect(draft.body.nodes.Again).toMatchObject({ kind: "loop", nodes: { S: { kind: "task" } } });
  expect(draft.layout.nodes.End).toBeTruthy();
  const seen = await sight(wf);
  expect(seen.selected).toBe("A");
  const canvas = await wf.getByTestId("as-d-canvas").elementHandle();
  /** The workspace is the one left: the same canvas element, viewport, layout, selection and stored draft. */
  const same = async () => {
    expect(await canvas!.evaluate((el) => el.isConnected)).toBe(true);
    expect(await sight(wf)).toEqual(seen);
    const now = (await defOf(call, store, definition)).draft;
    expect({ generation: now.generation, body: now.body, layout: now.layout }).toEqual({ generation: draft.generation, body: draft.body, layout: draft.layout });
    await expect(bar.getByTestId("as-d-unsaved")).toHaveText("saved");
  };

  // expand the Agent: its form opens in the dock with its exact pins
  await wf.getByTestId("as-d-bound").getByTestId("as-d-bound-open").click();
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "component");
  let form = wf.getByTestId("as-editor");
  await expect(form).toHaveAttribute("data-kind", "agent");
  await expect(form.getByTestId("as-title")).toHaveText("Take");
  await expect(form.getByTestId("as-agent-skill")).toHaveValue(skill1);
  await same();

  // follow the caller: the Skill's caller in the library is the Agent, opened in Library without replacing the dock editor
  await view.getByTestId("as-tab-library").click();
  await view.getByTestId("as-library-catalog").click();
  const lib = view.getByTestId("as-library");
  const sk = lib.locator(`[data-testid="lib-item"][data-kind="skill"][data-id="${items0.find((i) => i.name === "Take skill")!.definition}"]`);
  await expect(sk.getByTestId("lib-item-callers")).toHaveText(" 1 caller");
  await sk.click();
  const caller = lib.locator(`[data-testid="lib-revision"][data-ref="${skill1}"] [data-testid="lib-caller"]`);
  await expect(caller).toHaveCount(1);
  await expect(caller).toContainText("Take");
  await caller.getByTestId("lib-open-caller").click();
  const callerForm = view.getByTestId("as-library-space").getByTestId("as-editor");
  await expect(callerForm).toHaveAttribute("data-kind", "agent");
  await expect(callerForm.getByTestId("as-title")).toHaveText("Take");
  await view.getByTestId("as-tab-designer").click();
  await expect(form).toHaveAttribute("data-kind", "agent");
  await same();

  // edit the Skill in the dock: a new package snapshot in the Skill's own draft
  await wf.locator('[data-testid="ncv-def"][data-kind="skill"][data-name="Take skill"]').getByTestId("ncv-def-open").click();
  form = wf.getByTestId("as-editor");
  await expect(form).toHaveAttribute("data-kind", "skill");
  const skp = form.getByTestId("skp-view");
  await skp.getByTestId("skp-source").fill(SKILL.replace("Take at most width from remaining.", "Take at most width from remaining, never more."));
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  await same();

  // leave the workspace (the keyboard on A) for the Skill's own editor and come back: the focus is where it was
  await op(wf, "A").focus();
  await page.keyboard.press("Enter");
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "A");
  await same();
  await components(view);
  await expect(wf).toBeHidden();
  await view.locator('[data-testid="as-item"][data-kind="skill"][data-name="Take skill"]').click();
  await expect(wf).toBeHidden();
  await expect(view.getByTestId("as-editor").filter({ visible: true }).getByTestId("as-title")).toHaveText("Take skill");
  await showWorkflow(page, view, "Outer");
  await expect(wf).toBeVisible();
  await expect(op(wf, "A")).toBeFocused();
  // A chosen on the canvas showed its inspector in the side panel, and the panel came back on it
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "inspector");
  await same();

  // half a Join: the Loop of one arm and J, without the Fork and the other arm (both scrolled into sight first: a
  // scroll is the layout's own view, stored after a pause)
  await op(wf, "Again").scrollIntoViewIfNeeded();
  await op(wf, "J").scrollIntoViewIfNeeded();
  await page.waitForTimeout(800);
  const look = await sight(wf);
  const pre = (await defOf(call, store, definition)).draft;
  expect({ body: pre.body, nodes: pre.layout.nodes, zoom: pre.layout.view.zoom }).toEqual({ body: draft.body, nodes: draft.layout.nodes, zoom: draft.layout.view.zoom });
  // the Loop by the right end of its title bar: its left end may be scrolled out with J in sight (a click there would scroll)
  const loop = op(wf, "Again").locator("rect").first();
  await loop.click({ modifiers: ["Shift"], position: { x: (await loop.boundingBox())!.width - 30, y: 8 } });
  await op(wf, "J").locator("rect").first().click({ modifiers: ["Shift"] });
  await expect(op(wf, "J")).toHaveAttribute("data-marked", "true");
  await expect(op(wf, "J")).toBeFocused();
  const ex = wf.getByTestId("cmp-extract");
  await expect(ex).toHaveAttribute("data-nodes", "Again,J");
  const cut = ex.locator('[data-testid="cmp-extract-diags"] li[data-code="incomplete_boundary"]');
  await expect(cut).toHaveCount(1);
  await expect(cut).toContainText("the selection cuts the Fork F: A, F are outside it");
  await expect(cut).toContainText("select A, F too");
  await expect(ex.getByTestId("cmp-extract-go")).toBeDisabled();
  await expect(op(wf, "J")).toBeFocused();
  // the store refuses it too, and nothing changes: no new component, the same draft, the same revision
  const refused = await call("POST", `/studio/stores/${store}/drafts/${draft.draft}/extract`, { nodes: ["Again", "J"], generation: pre.generation, requestId: `x-${Date.now()}` });
  expect(refused.status).toBeGreaterThanOrEqual(400);
  expect(JSON.stringify(refused.body)).toContain("not_extractable");
  expect((await catalog(call, store, project)).map((i) => `${i.kind}:${i.name}:${i.revisions.length}`).sort()).toEqual(items0.map((i) => `${i.kind}:${i.name}:${i.revisions.length}`).concat("workflow:Outer:1").sort());
  const after = await defOf(call, store, definition);
  expect(after.revisions).toHaveLength(1);
  expect(after.body).toEqual(r1.body);
  expect({ generation: after.draft.generation, body: after.draft.body, layout: after.draft.layout }).toEqual({ generation: pre.generation, body: pre.body, layout: pre.layout });
  expect(await canvas!.evaluate((el) => el.isConnected)).toBe(true);
  expect(await sight(wf)).toEqual(look);

  // the executable pin: revision 1 runs again with the same pinned Agent and Skill bytes and the same result
  const second = await runOnce(wf, 1);
  expect((await call("GET", `/studio/stores/${store}/runs/${second}`)).body.outputs).toMatchObject({ status: "completed", outputs: { left: 2, taken: 3 } });
  expect(await pinsOf(call, store, second)).toEqual(pins1);
  expect(errs).toEqual([]);
});
