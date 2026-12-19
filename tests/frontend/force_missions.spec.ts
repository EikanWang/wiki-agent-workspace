import { expect, test, type Page } from "@playwright/test";
import { blankProject, login } from "./agentstudio_helpers";

async function example(page: Page) {
  const { call, errs } = await login(page);
  const store = `force-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-starter-add").click();
  await expect(view.getByTestId("tf-tab-forces")).toContainText("(1)", { timeout: 15000 });
  await view.getByTestId("tf-tab-forces").click();
  return { view, errs, call, missions: `/studio/stores/${store}/projects/${project}/task-forces/missions` };
}

test("Task Forces: three independent engineers, QA, summary, and a lesson for the next mission", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { view, errs } = await example(page);
  const slot = (id: string) => view.locator(`[data-testid=tf-slot][data-slot="${id}"]`);
  await expect(view.getByTestId("tf-slot")).toHaveCount(4);
  await expect(slot("engineers:1")).toHaveClass(/over/);
  await expect(slot("engineers:1")).toContainText("Engineer (review loop)");
  await expect(slot("engineers:2")).toHaveText("2");
  await expect(slot("engineers:3")).toHaveClass(/over/);
  await expect(slot("engineers:3")).toContainText("Engineer (reviewed)");
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-launch-objective").fill("Plan the settings change and verify the release.");
  await view.getByTestId("tf-launch-go").click();
  const board = view.getByTestId("fb-mission-view");
  await expect(board).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  await expect(board.getByTestId("fb-node")).toHaveCount(4);
  const title = board.getByTestId("fb-node").first().locator(".fb-node-title");
  expect(await title.evaluate(el => el.clientHeight >= 2 * parseFloat(getComputedStyle(el).lineHeight) - 1)).toBe(true);
  await expect(board.getByTestId("fb-result")).toBeVisible();
  await board.getByTestId("fb-tab-team").click();
  await expect(board.getByTestId("fb-slot")).toHaveCount(4);
  await board.getByTestId("fb-tab-manager").click();
  await expect(board.getByTestId("fb-manager").getByTestId("fb-open-run")).toHaveCount(2);
  // The older planning run must remain addressable after visiting the newer summary.
  const opened: string[] = [];
  for (const index of [1, 0, 1]) {
    await board.getByTestId("fb-manager").getByTestId("fb-open-run").nth(index).click();
    const run = view.getByTestId("as-run-bar");
    await expect(run).toBeVisible();
    await expect(run).toHaveAttribute("data-status", "completed");
    if (opened.length) await expect(run).not.toHaveAttribute("data-run", opened.at(-1)!);
    opened.push((await run.getAttribute("data-run"))!);
    await view.getByTestId("as-tab-forces").click();
    await expect(board.getByTestId("fb-manager")).toBeVisible();
  }
  expect(opened[2]).toBe(opened[0]);
  await view.getByTestId("as-force-tab-insights").click();
  await expect(view.getByTestId("as-fi")).toHaveCSS("display", "flex");
  await view.getByTestId("as-fi-mission-toggle").click();
  await view.getByTestId("as-fi-write").click();
  const lesson = "Check the release settings before verification.";
  await view.getByTestId("as-fi-draft").fill(lesson);
  await view.getByTestId("as-fi-draft-enabled").check();
  await view.getByTestId("as-fi-draft-save").click();
  await expect(view.getByTestId("as-fi-lesson")).toContainText(lesson);
  await view.getByTestId("as-force-tab-design").click();
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-launch-objective").fill("Repeat verification with the new guidance.");
  await view.getByTestId("tf-launch-go").click();
  await expect(board.getByTestId("fb-notes")).toContainText(lesson);
  await expect(board).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  await expect(view.getByTestId("fb-mission")).toHaveCount(2);
  expect(errs).toEqual([]);
});

test("Task Forces: save review settings, assign a manual task, revise on a different slot, and accept", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { view, errs } = await example(page);
  await view.getByTestId("tf-force-review").check();
  await view.getByTestId("tf-save").click();
  await expect(view.getByTestId("tf-dirty")).toBeHidden();
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-launch-objective").fill("Document the change");
  await view.getByTestId("tf-launch-mode-manual").check();
  await view.getByTestId("tf-plan-worker").selectOption("engineers:1");
  await view.getByTestId("tf-plan-title").fill("Write a release note.");
  await view.getByTestId("tf-plan-criteria").fill("Include examples");
  await view.getByTestId("tf-launch-go").click();
  const board = view.getByTestId("fb-mission-view");
  const node = board.getByTestId("fb-node");
  await expect(node).toHaveAttribute("data-status", "submitted", { timeout: 20000 });
  await node.click();
  await board.getByTestId("fb-task-note").fill("Add an example for a new project.");
  await board.getByTestId("fb-task-worker").selectOption("engineers:3");
  await board.getByTestId("fb-revise").click();
  await expect(board.getByTestId("fb-attempt")).toHaveCount(2);
  await expect(node).toHaveAttribute("data-status", "submitted", { timeout: 20000 });
  await expect(board.getByTestId("fb-attempt").first()).toContainText("Engineers #3");
  await board.getByTestId("fb-accept").click();
  await expect(board).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(node).toHaveAttribute("data-status", "accepted");
  expect(errs).toEqual([]);
});

test("Task Forces: another reviewer's revision cannot silently take over a draft", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { view, errs, call, missions } = await example(page);
  await view.getByTestId("tf-force-review").check();
  await view.getByTestId("tf-force-maxattempts").fill("3");
  await view.getByTestId("tf-save").click();
  await expect(view.getByTestId("tf-dirty")).toBeHidden();
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-launch-objective").fill("Review a proposal");
  await view.getByTestId("tf-launch-mode-manual").check();
  await view.getByTestId("tf-plan-title").fill("Write the proposal");
  await view.getByTestId("tf-plan-criteria").fill("Include the timeline");
  await view.getByTestId("tf-launch-go").click();
  const board = view.getByTestId("fb-mission-view");
  await expect(board.getByTestId("fb-node")).toHaveAttribute("data-status", "submitted", { timeout: 20000 });
  await board.getByTestId("fb-node").click();
  await board.getByTestId("fb-task-note").fill("Add milestone dates");
  await board.getByTestId("fb-task-worker").selectOption("engineers:3");
  const id = await view.getByTestId("fb-mission").getAttribute("data-id");
  const task = await board.getByTestId("fb-task").getAttribute("data-task");
  const expectedAttempt = await board.getByTestId("fb-attempt").getAttribute("data-id");
  const other = await call("POST", `${missions}/${id}`, { action: "revise", task, expectedAttempt,
    requestId: "other-review", note: "Clarify the delivery plan", worker: "engineers:2" });
  expect(other.status).toBe(200);
  await expect(board.getByTestId("fb-stale-draft")).toContainText("attempt #1", { timeout: 20000 });
  await expect(board.getByTestId("fb-node")).toHaveAttribute("data-status", "submitted", { timeout: 20000 });
  await expect(board.getByTestId("fb-accept")).toBeDisabled();
  await expect(board.getByTestId("fb-revise")).toBeDisabled();
  await expect(board.getByTestId("fb-task-note")).toHaveValue("Add milestone dates");
  await expect(board.getByTestId("fb-task-worker")).toBeDisabled();
  await board.getByTestId("fb-stale-keep").click();
  await board.getByTestId("fb-revise").click();
  await expect(board.getByTestId("fb-attempt")).toHaveCount(3);
  await expect(board.getByTestId("fb-node")).toHaveAttribute("data-status", "submitted", { timeout: 20000 });
  await expect(board.getByTestId("fb-attempt").first()).toContainText("Engineers #3");
  await expect(board.getByTestId("fb-attempt").nth(1).getByTestId("fb-revision-note")).toContainText("Add milestone dates");
  await expect(board.getByTestId("fb-attempt").last().getByTestId("fb-revision-note")).toContainText("Clarify the delivery plan");
  await board.getByTestId("fb-accept").click();
  await expect(board).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});
