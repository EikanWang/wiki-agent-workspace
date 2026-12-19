import { randomUUID } from "node:crypto";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, login } from "./agentstudio_helpers";

async function project(page: Page) {
  await page.request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `flow-${randomUUID().slice(0, 12)}`;
  const { view, project } = await blankProject(page, store, "Handoffs");
  const base = `/studio/stores/${store}/projects/${project}/task-forces`;
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-starter-add").click();
  await expect(view.getByTestId("tf-tab-forces")).toContainText("(1)", { timeout: 15000 });
  await view.getByTestId("tf-tab-forces").click();
  await view.getByTestId("tf-ftab-flow").click();
  await expect(view.getByTestId("tf-fpanel-flow")).toBeVisible();
  return { view, call, errs, base };
}

/** Drag the outcome port `port` of the stage `from` onto the stage `to` in the editor's graph (pointer events). */
async function wire(page: Page, graph: Locator, from: string, port: string, to: string) {
  await graph.locator(`[data-testid=dat-op][data-node="${to}"]`).scrollIntoViewIfNeeded();
  await graph.locator(`[data-testid=ncv-port][data-node="${from}"][data-port="${port}"]`).scrollIntoViewIfNeeded();
  const a = await graph.locator(`[data-testid=ncv-port][data-node="${from}"][data-port="${port}"]`).boundingBox();
  const b = await graph.locator(`[data-testid=dat-op][data-node="${to}"]`).boundingBox();
  if (!a || !b) throw new Error(`no port ${from}.${port} or stage ${to} drawn`);
  await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2);
  await page.mouse.down();
  await page.mouse.move(b.x + 20, b.y + 12, { steps: 5 });
  await page.mouse.up();
}

/** A point of the editor's graph (relative to its box) with no stage, port or arrow under it. */
async function background(graph: Locator) {
  const box = graph.locator(".agentsys-graph-box");
  await box.scrollIntoViewIfNeeded();
  const p = await box.evaluate((el) => {
    const r = el.getBoundingClientRect();
    for (let y = r.bottom - 12; y > r.top; y -= 10)
      for (let x = r.right - 12; x > r.left; x -= 10) {
        const hit = document.elementFromPoint(x, y);
        if (hit && el.contains(hit) && !hit.closest('[data-testid="dat-op"], [data-testid="ncv-port"], [data-testid="dat-route"]')) return { x: x - r.left, y: y - r.top };
      }
    return null;
  });
  if (!p) throw new Error("the graph has no free background");
  return { box, p };
}

test("Team workflow tab: stages are added from the pool palette and wired by dragging their ports", async ({ page }) => {
  const { view, call, errs, base } = await project(page);
  await expect(view.getByTestId("tf-flow-off")).toBeVisible();
  await view.getByTestId("tf-force-mode-workflow").check();
  const graph = view.getByTestId("tf-flow-graph");
  const stages = view.getByTestId("tf-flow-stage");
  await expect(graph).toHaveAttribute("data-editing", "true");
  await expect(stages).toHaveCount(2);
  const [first, second] = [await stages.nth(0).getAttribute("data-id"), await stages.nth(1).getAttribute("data-id")] as string[];
  // a pool dropped on a stage adds a stage that waits for it
  await view.getByTestId("tf-flow-close").click();
  const qa = view.locator('[data-testid=tf-flow-pool-stencil][data-pool="qa"]');
  await qa.dragTo(view.locator(`[data-testid=dat-op][data-node="${first}"]`));
  await expect(stages).toHaveCount(3);
  const third = await stages.nth(2).getAttribute("data-id") as string;
  await expect(view.getByTestId("tf-flow-stage-form")).toHaveAttribute("data-id", third);
  await expect(graph.locator(`[data-testid=dat-route][data-from="${first}"][data-to="${third}"]`)).toBeVisible();
  // dragging `then` connects, dragging it onto the same stage again disconnects
  const edge = graph.locator(`[data-testid=dat-route][data-from="${second}"][data-to="${third}"]`);
  await wire(page, graph, second, "then", third);
  await expect(edge).toBeVisible();
  await wire(page, graph, second, "then", third);
  await expect(edge).toHaveCount(0);
  await wire(page, graph, second, "then", third);
  await expect(edge).toBeVisible();
  // an arrow dragged onto a stage that already waits merges into it; one that would loop is refused
  const direct = graph.locator(`[data-testid=dat-route][data-from="${first}"][data-to="${third}"]`);
  await wire(page, graph, first, `→ ${third}`, second);
  await expect(direct).toHaveCount(0);
  await expect(view.getByTestId("tf-msg")).toHaveText(`${third} no longer waits for ${first}; ${second} already did.`);
  await wire(page, graph, second, `→ ${third}`, first);
  await expect(view.getByTestId("tf-msg")).toHaveText(`${first} cannot wait for ${second}: ${second} already waits for ${first}.`);
  await expect(edge).toBeVisible();
  // REWORK onto an earlier stage of a straight chain sets the return path; onto a later one is refused
  await wire(page, graph, third, "REWORK", second);
  await expect(graph.locator(`[data-testid=dat-route][data-from="${third}"][data-kind=repeat]`)).toHaveCount(1);
  await wire(page, graph, second, "REWORK", third);
  await expect(view.getByTestId("tf-msg")).toContainText("only to a stage it waits for");
  // the other tabs show where a problem is: a stage without a title is the Team workflow's
  await expect(view.getByTestId("tf-ftab-flow")).toHaveAttribute("data-bad", "true");
  await expect(view.getByTestId("tf-ftab-general")).toHaveAttribute("data-bad", "false");
  await stages.nth(2).click();
  await view.getByTestId("tf-flow-title").fill("Check the change");
  await view.getByTestId("tf-flow-criteria").fill("The change passes");
  await expect(view.getByTestId("tf-ftab-flow")).toHaveAttribute("data-bad", "false");
  await view.getByTestId("tf-save").click();
  await expect(view.getByTestId("tf-dirty")).toHaveCount(0);
  const force = (await call("GET", base)).body.forces[0];
  expect(force.orchestration).toBe("workflow");
  expect(force.stages.find((s: { id: string }) => s.id === third)).toMatchObject({ pool: "qa", rework: second, dependsOn: [second] });
  expect(errs).toEqual([]);
});

test("Team workflow tab: a pool dropped on the background starts at once, an arrow moves to another stage, a pool dropped on a listed stage waits for it", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 1100 }); // the pools and the stage list on screen together: a test's drag cannot scroll the page
  const { view, errs } = await project(page);
  await view.getByTestId("tf-force-mode-workflow").check();
  const graph = view.getByTestId("tf-flow-graph");
  const stages = view.getByTestId("tf-flow-stage");
  await expect(stages).toHaveCount(2);
  const [first, second] = [await stages.nth(0).getAttribute("data-id"), await stages.nth(1).getAttribute("data-id")] as string[];
  await view.getByTestId("tf-flow-close").click();
  const { box, p } = await background(graph);
  await view.locator('[data-testid=tf-flow-pool-stencil][data-pool="engineers"]').dragTo(box, { targetPosition: p });
  await expect(stages).toHaveCount(3);
  const third = await stages.nth(2).getAttribute("data-id") as string;
  await expect(view.getByTestId("tf-msg")).toContainText("starting at once");
  await expect(stages.nth(2)).toContainText("starts at once");
  await expect(graph.locator(`[data-testid=dat-route][data-to="${third}"]`)).toHaveCount(0);
  // the first stage's arrow to the second now points to the new stage
  await wire(page, graph, first, `→ ${second}`, third);
  await expect(view.getByTestId("tf-msg")).toHaveText(`${third} now waits for ${first} instead of ${second}.`);
  await expect(graph.locator(`[data-testid=dat-route][data-from="${first}"][data-to="${third}"]`)).toBeVisible();
  await expect(graph.locator(`[data-testid=dat-route][data-to="${second}"]`)).toHaveCount(0);
  await expect(stages.nth(1)).toContainText("starts at once");
  await view.locator('[data-testid=tf-flow-pool-stencil][data-pool="qa"]').dragTo(stages.nth(2));
  await expect(stages).toHaveCount(4);
  const fourth = await stages.nth(3).getAttribute("data-id") as string;
  await expect(stages.nth(3)).toContainText(`after ${third}`);
  await expect(graph.locator(`[data-testid=dat-route][data-from="${third}"][data-to="${fourth}"]`)).toBeVisible();
  expect(errs).toEqual([]);
});

test("Hybrid plan: two employees hand off to a required approval and the employee runs remain inspectable", async ({ page }) => {
  const { view, call, errs, base } = await project(page);
  await view.getByTestId("tf-force-mode-hybrid").check();
  for (const [i, stage] of ["write", "verify"].entries()) {
    await view.getByTestId("tf-flow-stage").nth(i).click();
    await view.getByTestId("tf-flow-id").fill(stage);
    await view.getByTestId("tf-flow-id").press("Enter");
    await view.getByTestId("tf-flow-criteria").fill(`Complete ${stage}  `);
    if (!i) await view.getByTestId("tf-flow-approval").check();
  }
  await view.getByTestId("tf-save").click();
  await expect(view.getByTestId("tf-dirty")).toHaveCount(0);
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-launch-objective").fill("Review two examples");
  await view.getByTestId("tf-launch-mode-manual").check();
  await view.getByTestId("tf-plan-json").click();
  const tasks = ["alpha", "beta"].map((id) => ({ id, pool: "engineers", title: `Write ${id}`, stage: "write", dependsOn: [], criteria: "Include a sample" }));
  const apply = async () => {
    await view.getByTestId("tf-plan-json-text").fill(JSON.stringify({ tasks }));
    await view.getByTestId("tf-plan-json-apply").click();
  };
  await apply();
  await expect(view.getByTestId("tf-launch-go")).toBeDisabled();
  await view.getByTestId("tf-plan-json").click();
  tasks.push({ id: "review", pool: "qa", title: "Check examples", stage: "verify", dependsOn: [], criteria: "Both work" });
  await apply();
  await view.getByTestId("tf-launch-go").click();
  const board = view.getByTestId("fb-mission-view");
  await expect(board).toHaveAttribute("data-mode", "hybrid");
  await board.getByTestId("fb-tab-graph").click();
  const node = (id: string) => board.locator(`[data-testid=fb-node][data-task="${id}"]`);
  await expect(board.getByTestId("fb-add-open")).toHaveCount(0);
  for (const id of ["alpha", "beta"]) {
    await expect(node(id)).toHaveAttribute("data-status", "submitted", { timeout: 30000 });
    await expect(node("review")).toHaveAttribute("data-status", "blocked");
    await node(id).click();
    await board.getByTestId("fb-accept").click();
    await expect(node(id)).toHaveAttribute("data-status", "accepted");
    await board.getByTestId("fb-task-close").click();
  }
  await expect(board).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  const [entry] = (await call("GET", base + "/missions")).body.missions;
  const m = (await call("GET", base + "/missions/" + entry.id)).body;
  expect(m.tasks[2].dependsOn.sort()).toEqual(["alpha", "beta"]);
  expect(m.manager.map((a: { phase: string }) => a.phase)).toEqual(["summary"]);
  await node("review").click();
  await board.getByTestId("fb-attempt").first().getByTestId("fb-open-run").click();
  await expect(view.getByTestId("as-run-bar")).toHaveAttribute("data-run", m.tasks[2].attempts[0].run);
  expect(errs).toEqual([]);
});

test("Workflow designer: connect stages, save an approval and return path, then run the frozen design", async ({ page }) => {
  const { view, call, errs, base } = await project(page);
  await view.getByTestId("tf-force-mode-workflow").check();
  const graph = view.getByTestId("tf-flow-graph");
  const stages = view.getByTestId("tf-flow-stage");
  const form = view.getByTestId("tf-flow-stage-form");
  await expect(stages).toHaveCount(2);
  const edit = async (index: number, id: string, title: string, pool: string) => {
    await stages.nth(index).click();
    await form.getByTestId("tf-flow-id").fill(id);
    await form.getByTestId("tf-flow-id").press("Enter");
    await expect(form).toHaveAttribute("data-id", id);
    await form.getByTestId("tf-flow-title").fill(title);
    await form.getByTestId("tf-flow-pool").selectOption(pool);
    await form.getByTestId("tf-flow-criteria").fill(`Complete ${title}`);
  };
  await edit(0, "assemble", "Assemble examples", "engineers");
  await form.getByTestId("tf-flow-output").fill("Example report");
  await edit(1, "inspect", "Inspect examples", "qa");
  await form.getByTestId("tf-flow-worker").selectOption("qa:1");
  await form.getByTestId("tf-flow-approval").check();
  await form.getByTestId("tf-flow-input").fill("Example report");
  await form.getByTestId("tf-flow-retries").fill("1");
  const edge = graph.locator('[data-testid=dat-route][data-from="assemble"][data-to="inspect"]');
  await form.locator('[data-testid=tf-flow-dep][data-dep="assemble"]').uncheck();
  await expect(edge).toHaveCount(0);
  await stages.first().click();
  await view.getByTestId("tf-flow-connect").click();
  await graph.locator('[data-testid=dat-op][data-node="inspect"]').click();
  await expect(edge).toBeVisible();
  await stages.last().click();
  await form.getByTestId("tf-flow-rework").selectOption("assemble");
  await expect(graph.locator('[data-testid=dat-route][data-kind=repeat]')).toHaveCount(1);
  await view.getByTestId("tf-save").click();
  await expect(view.getByTestId("tf-dirty")).toHaveCount(0);
  const force = (await call("GET", base)).body.forces[0];
  expect(force.stages).toMatchObject([
    { id: "assemble", output: "Example report", pool: "engineers" },
    { id: "inspect", input: "Example report", pool: "qa", approval: true, dependsOn: ["assemble"], retries: 1, rework: "assemble" },
  ]);
  await view.getByTestId("tf-tab-launch").click();
  await expect(view.getByTestId("tf-launch-flow-task")).toHaveCount(2);
  await expect(view.getByTestId("tf-launch-mode-manual")).toHaveCount(0);
  await view.getByTestId("tf-launch-objective").fill("Check the examples");
  await view.getByTestId("tf-launch-go").click();
  const board = view.getByTestId("fb-mission-view");
  await expect(board).toHaveAttribute("data-mode", "workflow");
  await board.getByTestId("fb-tab-graph").click();
  const progress = board.getByTestId("fb-stage-progress");
  await expect(progress).toHaveAttribute("data-accepted", "1", { timeout: 30000 });
  const inspect = board.locator('[data-testid=fb-node][data-task="inspect"]');
  await expect(inspect).toHaveAttribute("data-status", "submitted", { timeout: 30000 });
  await inspect.click();
  await board.getByTestId("fb-task-note").fill("Include a second example in the report");
  await board.getByTestId("fb-revise").click();
  await expect(board.getByTestId("fb-attempt")).toHaveCount(2);
  await expect(inspect).toHaveAttribute("data-status", "submitted", { timeout: 30000 });
  await board.getByTestId("fb-accept").click();
  await expect(board).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  await expect(progress).toHaveAttribute("data-accepted", "2");
  await board.getByTestId("fb-tab-stages").click();
  await expect(board.getByTestId("fb-tab-stages")).toHaveAttribute("aria-selected", "true");
  expect(errs).toEqual([]);
});
