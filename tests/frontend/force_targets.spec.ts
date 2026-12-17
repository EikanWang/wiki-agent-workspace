/* Task Forces Git targets (studio/ForceDesigner.tsx, ForceBoard.tsx): a pool's approved checkouts are edited and
   saved clean, a task of a pool with targets names one (the sole one by itself) in a manual launch, its JSON and a
   task added on the board, and the board shows the commit the mission froze. The projects are real; the task force
   endpoints are served by the test (page.route) so the bodies sent can be checked. */
import { expect, test, type Route } from "@playwright/test";
import { blankProject, login } from "./agentstudio_helpers";

const now = () => Date.now() / 1000;
const template = { id: "eng", name: "Engineer", role: "rv_role", workflow: "rv_flow", instructions: "", workspace: "scratch" };
const base = { id: "squad", name: "Squad", version: 1, manager: "eng", pools: [{ id: "devs", name: "Devs", template: "eng", min: 0, max: 2, concurrency: 1 }],
  concurrency: 2, budget: 8, maxTasks: 8, maxAttempts: 2, review: false, failFast: false };
type Body = Record<string, any>; // eslint-disable-line @typescript-eslint/no-explicit-any
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, json: body }).then(() => true);

test("Pool Git targets: edited and saved clean, required per task in a manual launch, JSON and board, with the frozen commit shown", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tftarget-${Date.now().toString(36)}`;
  let catalog: Body = { roles: [{ revision: "rv_role", name: "Role", number: 1 }], workflows: [{ revision: "rv_flow", name: "Flow", number: 1 }],
    templates: [template], forces: [base], generation: 1 };
  let mission: Body | null = null;
  const sent: { save?: Body; launch?: Body; action?: Body } = {};
  await page.route(new RegExp(`/api/v1/studio/stores/${store}/projects/[^/]+/task-forces(/.*)?(\\?.*)?$`), async (route) => {
    const path = new URL(route.request().url()).pathname.replace(/^.*\/task-forces/, "");
    const method = route.request().method();
    if (path === "" && method === "GET") return json(route, catalog);
    if (path === "" && method === "POST") {
      sent.save = route.request().postDataJSON();
      catalog = { ...catalog, templates: sent.save!.templates, roleResources: sent.save!.roleResources,
        forces: sent.save!.forces.map((f: Body) => ({ ...f, version: f.version + 1 })), generation: 2 };
      return json(route, catalog);
    }
    if (path === "/missions" && method === "GET") return json(route, { missions: mission ? [{ id: mission.id, objective: mission.objective, status: mission.status, created: now(), updated: now(), forceName: "Squad" }] : [] });
    if (path === "/missions" && method === "POST") {
      sent.launch = route.request().postDataJSON();
      const force = structuredClone(catalog.forces[0]);
      force.pools[0].targets[1].commit = "0123456789abcdef0123456789abcdef01234567";
      mission = { id: "m-1", project: "p", objective: sent.launch!.objective, status: "running", created: now(), updated: now(), manager: [], events: [],
        tasks: sent.launch!.tasks.map((t: Body, i: number) => ({ ...t, status: i ? "failed" : "ready", attempts: [] })),
        snapshot: { force, templates: [template], roleNames: { rv_role: "Role" } } };
      return json(route, mission);
    }
    if (path === "/missions/m-1" && method === "GET") return json(route, mission);
    if (path === "/missions/m-1" && method === "POST") {
      sent.action = route.request().postDataJSON();
      mission = { ...mission!, tasks: [...mission!.tasks, ...sent.action!.tasks.map((t: Body) => ({ ...t, status: "ready", attempts: [] }))] };
      return json(route, mission);
    }
    return route.fulfill({ json: { error: { code: "not_faked", message: path } }, status: 404 });
  });
  const { view } = await blankProject(page, store, "Targets");
  await view.getByTestId("as-tab-forces").click();
  const designer = view.getByTestId("tf-designer");
  await designer.locator('[data-testid=tf-pool-node][data-id="devs"] .tf-node-main').click();
  const pool = designer.getByTestId("tf-pool-form");

  // two targets on Devs: a relative checkout is refused; the revision is trimmed, an empty one means HEAD
  await pool.getByTestId("tf-target-add").click();
  const first = pool.getByTestId("tf-target").nth(0);
  await first.getByTestId("tf-target-repo").fill("srv/app");
  await expect(pool.locator('[data-testid=tf-error][data-path="forces.squad.pools.devs.targets.0.repo"]')).toBeVisible();
  await first.getByTestId("tf-target-repo").fill("/srv/app");
  for (const bad of ["-main", "a..b", "main.lock", "my branch"]) {
    await first.getByTestId("tf-target-revision").fill(bad);
    await expect(pool.locator('[data-testid=tf-error][data-path="forces.squad.pools.devs.targets.0.revision"]')).toBeVisible();
  }
  await first.getByTestId("tf-target-revision").fill("  main ");
  await pool.getByTestId("tf-target-add").click();
  const second = pool.getByTestId("tf-target").nth(1);
  await second.getByTestId("tf-target-id").fill("repo");
  await expect(pool.locator('[data-testid=tf-error][data-path="forces.squad.pools.devs.targets.1.id"]')).toBeVisible();
  await second.getByTestId("tf-target-id").fill("docs-site");
  await second.getByTestId("tf-target-repo").fill("/srv/docs");
  await expect(pool.getByTestId("tf-error")).toHaveCount(0);

  // a duplicated pool gets its own copy of the targets: removing one there leaves Devs' two
  await pool.getByTestId("tf-pool-duplicate").click();
  await expect(pool.getByTestId("tf-pool-name")).toHaveValue("Devs (copy)");
  await expect(pool.getByTestId("tf-target")).toHaveCount(2);
  await pool.getByTestId("tf-target").nth(1).getByTestId("tf-target-remove").click();
  await expect(pool.getByTestId("tf-target")).toHaveCount(1);
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  await expect(designer.getByTestId("tf-dirty")).toHaveCount(0);
  const pools = sent.save!.forces[0].pools;
  expect(pools.map((p: Body) => [p.id, p.targets])).toEqual([
    ["devs", [{ id: "repo", repo: "/srv/app", revision: "main" }, { id: "docs-site", repo: "/srv/docs" }]],
    ["devs-2", [{ id: "repo", repo: "/srv/app", revision: "main" }]],
  ]);

  // manual launch: Devs has two targets, so its task must name one; Devs (copy) has one, chosen by itself
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-objective").fill("Ship the docs and the app");
  await designer.getByTestId("tf-launch-mode-manual").check();
  const tasks = designer.getByTestId("tf-plan-task");
  await tasks.nth(0).getByTestId("tf-plan-title").fill("Update the docs");
  await expect(tasks.nth(0).getByTestId("tf-plan-target")).toHaveValue("");
  await expect(designer.locator('[data-testid=tf-error][data-path="tasks.0.target"]')).toBeVisible();
  await expect(designer.getByTestId("tf-launch-go")).toBeDisabled();
  await tasks.nth(0).getByTestId("tf-plan-target").selectOption("docs-site");
  await designer.getByTestId("tf-plan-add").click();
  await tasks.nth(1).getByTestId("tf-plan-pool").selectOption("devs-2");
  await expect(tasks.nth(1).getByTestId("tf-plan-target")).toHaveValue("repo");
  await tasks.nth(1).getByTestId("tf-plan-title").fill("Fix the app");
  // the JSON keeps the targets, and a target read from it is checked like a chosen one
  await designer.getByTestId("tf-plan-json").click();
  const text = designer.getByTestId("tf-plan-json-text");
  expect(JSON.parse(await text.inputValue()).tasks.map((t: Body) => t.target)).toEqual(["docs-site", "repo"]);
  await text.fill((await text.inputValue()).replace('"docs-site"', '"nowhere"'));
  await designer.getByTestId("tf-plan-json-apply").click();
  await expect(designer.locator('[data-testid=tf-error][data-path="tasks.0.target"]')).toContainText("nowhere");
  await tasks.nth(0).getByTestId("tf-plan-target").selectOption("docs-site");
  await designer.getByTestId("tf-launch-go").click();
  expect(sent.launch!.tasks.map((t: Body) => [t.pool, t.target])).toEqual([["devs", "docs-site"], ["devs-2", "repo"]]);

  // the board: the task's checkout, revision and frozen commit; an added task needs a target too
  const board = view.getByTestId("fb-mission-view");
  await board.locator('[data-testid=fb-node][data-task="task-1"]').click();
  const target = board.getByTestId("fb-task-target");
  await expect(target).toContainText("/srv/docs");
  await expect(target).toContainText("HEAD");
  await expect(board.getByTestId("fb-task-target-commit")).toHaveText("0123456789ab");
  await board.getByTestId("fb-task-close").click();
  // a failed task with a target is retried in its own pool only
  await board.locator('[data-testid=fb-node][data-task="task-2"]').click();
  await expect(board.getByTestId("fb-task-pinned")).toBeVisible();
  expect(await board.getByTestId("fb-task-worker").locator("option").evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value)))
    .toEqual(["", "devs-2:1", "devs-2:2"]);
  await board.getByTestId("fb-task-close").click();
  await board.getByTestId("fb-add-open").click();
  const add = board.getByTestId("fb-add");
  await add.getByTestId("fb-add-pool").selectOption("devs-2");
  await expect(add.getByTestId("fb-add-target")).toHaveValue("repo");
  await add.getByTestId("fb-add-pool").selectOption("devs");
  await add.getByTestId("fb-add-title").fill("Check the links");
  await add.getByTestId("fb-add-submit").click();
  await expect(add.getByTestId("fb-add-problems")).toContainText("Choose the Git target");
  expect(sent.action).toBeUndefined();
  await add.getByTestId("fb-add-target").selectOption("docs-site");
  await add.getByTestId("fb-add-submit").click();
  await expect(board.locator('[data-testid=fb-node][data-task="t3"]')).toBeVisible();
  expect(sent.action!.tasks).toEqual([{ id: "t3", title: "Check the links", pool: "devs", target: "docs-site", dependsOn: [], criteria: "" }]);
  expect(errs).toEqual([]);
});
