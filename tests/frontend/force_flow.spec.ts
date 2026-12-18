import { randomUUID } from "node:crypto";
import { expect, test, type Page } from "@playwright/test";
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
  return { view, call, errs, base };
}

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
