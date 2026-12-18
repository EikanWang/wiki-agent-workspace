/* Task Forces navigation and request races (studio/ForcePanel.tsx, AgentStudio.tsx). The projects are real; the task
   force endpoints are served by the test (page.route) so each answer can be held back or failed on purpose. */
import { expect, test, type Page, type Route } from "@playwright/test";
import { blankProject, designerCanvas, login, stencil } from "./agentstudio_helpers";

const now = () => Date.now() / 1000;
const template = { id: "eng", name: "Engineer", role: "rv_role", workflow: "rv_flow", instructions: "", workspace: "scratch" };
const force = { id: "squad", name: "Squad", version: 1, manager: "eng", pools: [{ id: "devs", name: "Devs", template: "eng", min: 0, max: 2, concurrency: 1 }],
  concurrency: 2, budget: 8, maxTasks: 8, maxAttempts: 2, review: false, failFast: false };
const catalog = (generation = 1) => ({ roles: [{ revision: "rv_role", name: "Role", number: 1 }], workflows: [{ revision: "rv_flow", name: "Flow", number: 1 }],
  templates: [template], forces: [force], generation });
const mission = (id: string, objective: string, status: string, tasks: unknown[] = []) => ({
  id, project: "p", objective, status, created: now(), updated: now(), tasks, manager: [], events: [],
  snapshot: { force, templates: [template], roleNames: { rv_role: "Role" } },
});
const summary = (id: string, objective: string, status: string) => ({ id, objective, status, created: now(), updated: now(), forceName: "Squad" });
type Handler = (route: Route, path: string, method: string) => Promise<unknown> | unknown;

/** Serve `…/task-forces…` of `store` with `handle` (path relative to the task forces base, '' for the catalog). */
async function fakeForces(page: Page, store: string, handle: Handler) {
  await page.route(new RegExp(`/api/v1/studio/stores/${store}/projects/[^/]+/task-forces(/.*)?(\\?.*)?$`), async (route) => {
    const url = new URL(route.request().url());
    const path = url.pathname.replace(/^.*\/task-forces/, "");
    const answered = await handle(route, path, route.request().method());
    if (answered === undefined) await route.fulfill({ json: { error: { code: "not_faked", message: path } }, status: 404 });
  });
}
const json = (route: Route, body: unknown, status = 200) => route.fulfill({ status, json: body }).then(() => true);
const gate = () => { let open!: () => void; const p = new Promise<void>((r) => { open = r; }); return { p, open }; };

async function openForces(page: Page) {
  const view = page.getByTestId("as-view");
  await view.getByTestId("as-tab-forces").click();
  await expect(view.getByTestId("as-forces")).toBeVisible();
  return view;
}

test("Unsaved task force edits are kept or explicitly discarded when leaving the project or Studio", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfnav-${Date.now().toString(36)}`;
  await fakeForces(page, store, (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") return json(route, { missions: [] });
  });
  const { panel } = await blankProject(page, store, "First");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Second");
  await panel.getByTestId("as-new-project-go").click();
  const view = page.getByTestId("as-view");
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Second");
  const second = await view.getAttribute("data-project");
  await openForces(page);
  await view.getByTestId("tf-tab-library").click();
  await view.getByTestId("tf-template-add").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();

  // another project: cancelled keeps the project and the edits
  await panel.getByTestId("as-picker-project").selectOption({ label: "First" });
  await expect(page.getByTestId("confirm-dialog")).toBeVisible();
  await page.getByTestId("confirm-cancel").click();
  await expect(view).toHaveAttribute("data-project", second!);
  await expect(view.getByTestId("tf-dirty")).toBeVisible();

  // a new project asks before anything is created
  let posts = 0;
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith(`/studio/stores/${store}/projects`)) posts++; });
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Third");
  await panel.getByTestId("as-new-project-go").click();
  await page.getByTestId("confirm-cancel").click();
  expect(posts).toBe(0);
  await expect(view.getByTestId("tf-dirty")).toBeVisible();

  // leaving Studio and coming back keeps the edits
  await page.getByTestId("activity-sessions").click();
  await expect(page.getByTestId("as-view")).toBeHidden();
  await page.getByTestId("activity-agentstudio").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();

  // discarding them opens the other project
  await panel.getByTestId("as-picker-project").selectOption({ label: "First" });
  await page.getByTestId("confirm-ok").click();
  await expect(view.getByTestId("as-designer-slot")).toBeVisible();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("First");
  expect(errs).toEqual([]);
});

test("An action's answer for one mission does not drop the pending read of the mission opened meanwhile", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfrace-${Date.now().toString(36)}`;
  const action = gate(), beta = gate();
  // the list says nothing runs, so no poll reads Beta again: only the first read can show it
  await fakeForces(page, store, async (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") return json(route, { missions: [summary("m-a", "Alpha", "completed"), summary("m-b", "Beta", "completed")] });
    if (path === "/missions/m-a" && method === "GET") return json(route, mission("m-a", "Alpha", "running"));
    if (path === "/missions/m-a" && method === "POST") { await action.p; return json(route, mission("m-a", "Alpha", "paused")); }
    if (path === "/missions/m-b" && method === "GET") { await beta.p; return json(route, mission("m-b", "Beta", "completed")); }
  });
  await blankProject(page, store, "Race");
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-board").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-a"]').click();
  await expect(view.getByTestId("fb-objective")).toHaveText("Alpha");
  await view.getByTestId("fb-pause").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-b"]').click();
  action.open();
  await expect(view.getByTestId("as-force-busy")).toBeHidden();
  beta.open();
  await expect(view.getByTestId("fb-objective")).toHaveText("Beta");
  expect(errs).toEqual([]);
});

test("Polling never overlaps a slow read of the same resource", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfpoll-${Date.now().toString(36)}`;
  const live = { list: 0, mission: 0 }, most = { list: 0, mission: 0 }, reads = { mission: 0 };
  const slow = async (key: "list" | "mission", ms: number, answer: () => Promise<unknown>) => {
    live[key]++; most[key] = Math.max(most[key], live[key]);
    await new Promise((r) => setTimeout(r, ms));
    live[key]--;
    return answer();
  };
  await fakeForces(page, store, (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") return slow("list", 3000, () => json(route, { missions: [summary("m-a", "Alpha", "running")] }));
    if (path === "/missions/m-a" && method === "GET") { reads.mission++; return slow("mission", 4500, () => json(route, mission("m-a", "Alpha", "running"))); }
  });
  await blankProject(page, store, "Poll");
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-board").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-a"]').click();
  await expect(view.getByTestId("fb-objective")).toHaveText("Alpha", { timeout: 10000 });
  await expect.poll(() => reads.mission, { timeout: 20000 }).toBeGreaterThanOrEqual(3);
  expect(most).toEqual({ list: 1, mission: 1 });
  expect(errs).toEqual([]);
});

test("A failed reload after a save conflict is shown and can be tried again without losing the edits", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfconf-${Date.now().toString(36)}`;
  let reads = 0;
  await fakeForces(page, store, (route, path, method) => {
    if (path === "" && method === "GET") {
      reads++;
      return reads === 2 ? json(route, { error: { code: "unavailable", message: "store busy" } }, 503) : json(route, catalog(reads > 2 ? 2 : 1));
    }
    if (path === "" && method === "POST") return json(route, { error: { code: "stale_generation", message: "The task forces were changed elsewhere." } }, 409);
    if (path === "/missions" && method === "GET") return json(route, { missions: [] });
  });
  await blankProject(page, store, "Conflict");
  const view = await openForces(page);
  await view.getByTestId("tf-tab-library").click();
  await view.getByTestId("tf-template-add").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  await view.getByTestId("tf-save").click();
  const banner = view.getByTestId("as-force-error");
  await expect(banner).toContainText("changed elsewhere");
  await banner.getByTestId("as-force-retry").click();
  await expect(banner).toContainText("could not be read again");
  await expect(view.getByTestId("tf-designer")).toBeVisible();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  await banner.getByTestId("as-force-retry").click();
  await expect(banner).toBeHidden();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  expect(reads).toBe(3);
  expect(errs).toEqual([]);
});

test("Automatic acceptance still shows a submission held for review", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfheld-${Date.now().toString(36)}`;
  const task = { id: "fix", title: "Fix the regression", pool: "devs", dependsOn: [], criteria: "Tests pass", status: "submitted",
    attempts: [{ id: "a1", worker: "devs:1", template: "eng", status: "completed", started: now(), ended: now(),
      output: "The test failed.", phase: "work" }] };
  await fakeForces(page, store, (route, path, method) => {
    if (method !== "GET") return;
    if (path === "") return json(route, catalog());
    if (path === "/missions") return json(route, { missions: [summary("m-a", "Alpha", "attention")] });
    if (path === "/missions/m-a") return json(route, mission("m-a", "Alpha", "attention", [task]));
  });
  await blankProject(page, store, "Review a report");
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-board").click();
  await view.getByTestId("fb-mission").click();
  const alert = view.getByTestId("fb-attention-task");
  await expect(alert).toHaveText("fix (review)");
  await alert.click();
  const detail = view.getByTestId("fb-task");
  await expect(detail).toContainText("Review this report");
  await expect(detail.getByTestId("fb-accept")).toBeEnabled();
  await detail.getByTestId("fb-task-note").fill("Fix the failing test.");
  await expect(detail.getByTestId("fb-revise")).toBeEnabled();
  expect(errs).toEqual([]);
});

test("A run lookup answered after another navigation does nothing", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfrun-${Date.now().toString(36)}`;
  const task = { id: "t1", title: "Build it", pool: "devs", dependsOn: [], criteria: "works", status: "failed",
    attempts: [{ id: "a1", worker: "devs:1", template: "eng", status: "failed", started: now(), ended: now(), run: "run-late", error: "boom", phase: "work" }] };
  await fakeForces(page, store, (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") return json(route, { missions: [summary("m-a", "Alpha", "attention")] });
    if (path === "/missions/m-a" && method === "GET") return json(route, mission("m-a", "Alpha", "attention", [task]));
  });
  const lookup = gate();
  let answered = false;
  await page.route(`**/api/v1/studio/stores/${store}/runs/run-late`, async (route) => {
    await lookup.p;
    await route.fulfill({ json: { run: "run-late", revision: "rv_not_here" } });
    answered = true;
  });
  await blankProject(page, store, "Runs");
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-board").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-a"]').click();
  await view.locator('[data-testid="fb-node"][data-task="t1"]').click();
  await view.getByTestId("fb-open-run").first().click();
  await view.getByTestId("as-tab-library").click();
  await expect(view.getByTestId("as-library-space")).toBeVisible();
  lookup.open();
  await expect.poll(() => answered).toBe(true);
  await page.waitForTimeout(300);
  await expect(view.getByTestId("as-library-space")).toBeVisible();
  await expect(page.getByTestId("as-panel").getByTestId("as-msg")).toHaveText("");
  expect(errs).toEqual([]);
});

test("Agreeing to discard then failing to create a project still asks before the next leave", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfkeep-${Date.now().toString(36)}`;
  await fakeForces(page, store, (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") return json(route, { missions: [] });
  });
  const { panel } = await blankProject(page, store, "First");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Second");
  await panel.getByTestId("as-new-project-go").click();
  const view = page.getByTestId("as-view");
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Second");
  await openForces(page);
  await view.getByTestId("tf-tab-library").click();
  await view.getByTestId("tf-template-add").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  await page.route(`**/api/v1/studio/stores/${store}/projects`, (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 503, json: { error: { code: "unavailable", message: "try later" } } }) : route.continue());
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Third");
  await panel.getByTestId("as-new-project-go").click();
  await page.getByTestId("confirm-ok").click();
  await expect(panel.getByTestId("as-msg")).toHaveAttribute("data-error", "true");
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  await panel.getByTestId("as-picker-project").selectOption({ label: "First" });
  await expect(page.getByTestId("confirm-dialog")).toBeVisible();
  await page.getByTestId("confirm-cancel").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  expect(errs).toEqual([]);
});

/** A mission with one task whose attempt ran `run`; the run's lookup is held until `lookup` opens. */
async function runFixture(page: Page, store: string, run: string, revision: string) {
  const task = { id: "t1", title: "Build it", pool: "devs", dependsOn: [], criteria: "works", status: "failed",
    attempts: [{ id: "a1", worker: "devs:1", template: "eng", status: "failed", started: now(), ended: now(), run, error: "boom", phase: "work" }] };
  await fakeForces(page, store, (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") return json(route, { missions: [summary("m-a", "Alpha", "attention"), summary("m-b", "Beta", "completed")] });
    if (path === "/missions/m-a" && method === "GET") return json(route, mission("m-a", "Alpha", "attention", [task]));
    if (path === "/missions/m-b" && method === "GET") return json(route, mission("m-b", "Beta", "completed"));
  });
  const lookup = gate();
  let answered = 0;
  await page.route(`**/api/v1/studio/stores/${store}/runs/${run}`, async (route) => {
    if (answered++) return route.fulfill({ status: 404, json: { error: { code: "not_found", message: "no such run" } } });
    await lookup.p;
    await route.fulfill({ json: { run, project: "p", revision } });
  });
  return { lookup, answered: () => answered };
}
async function openAttemptRun(page: Page) {
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-board").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-a"]').click();
  await view.locator('[data-testid="fb-node"][data-task="t1"]').click();
  await view.getByTestId("fb-open-run").first().click();
  return view;
}

test("Open run shows the run's workflow in its Designer", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await login(page);
  const store = `tfrunok-${Date.now().toString(36)}`;
  // the project's starter workflow is given a frozen revision for the run to name
  await page.route(new RegExp(`/api/v1/studio/stores/${store}/projects/[^/]+/catalog$`), async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const wf = body.definitions.find((d: { kind: string }) => d.kind === "workflow");
    wf.revisions = [...wf.revisions, { revision: "rv_ran", number: wf.revisions.length + 1, digest: "d" }];
    await route.fulfill({ response, json: body });
  });
  const { lookup } = await runFixture(page, store, "run-ok", "rv_ran");
  await blankProject(page, store, "Ran");
  const view = await openAttemptRun(page);
  lookup.open();
  await expect(view.getByTestId("as-designer-slot")).toHaveAttribute("data-shown", "true");
  await expect(view.getByTestId("as-forces-slot")).toBeHidden();
  await expect(view.getByTestId("as-tab-designer")).toHaveAttribute("aria-pressed", "true");
});

for (const [what, away] of [
  ["another Task Forces tab", async (view: ReturnType<Page["getByTestId"]>) => { await view.getByTestId("as-force-tab-design").click(); }],
  ["another mission", async (view: ReturnType<Page["getByTestId"]>) => { await view.locator('[data-testid="fb-mission"][data-id="m-b"]').click(); }],
  ["another Studio section", async (view: ReturnType<Page["getByTestId"]>) => {
    await view.page().getByTestId("as-section").selectOption("teams");
    await view.page().getByTestId("as-section").selectOption("projects");
  }],
] as const) {
  test(`A run lookup is dropped after going to ${what}`, async ({ page, request }) => {
    await request.post("/e2e/reset-ui-state");
    const { errs } = await login(page);
    const store = `tfrunx-${Date.now().toString(36)}`;
    await page.route(new RegExp(`/api/v1/studio/stores/${store}/projects/[^/]+/catalog$`), async (route) => {
      const response = await route.fetch();
      const body = await response.json();
      const wf = body.definitions.find((d: { kind: string }) => d.kind === "workflow");
      wf.revisions = [...wf.revisions, { revision: "rv_ran", number: wf.revisions.length + 1, digest: "d" }];
      await route.fulfill({ response, json: body });
    });
    const fx = await runFixture(page, store, "run-late2", "rv_ran");
    await blankProject(page, store, "Away");
    const view = await openAttemptRun(page);
    await away(view);
    fx.lookup.open();
    await expect.poll(fx.answered).toBe(1);
    await page.waitForTimeout(300);
    await expect(view.getByTestId("as-forces-slot")).toBeVisible();
    await expect(view.getByTestId("as-designer-slot")).toHaveAttribute("data-shown", "false");
    expect(errs).toEqual([]);
  });
}

test("A mission list read older than an action never replaces what the action returned", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tflist-${Date.now().toString(36)}`;
  const held = gate();
  let lists = 0, holding = false;
  await fakeForces(page, store, async (route, path, method) => {
    if (path === "" && method === "GET") return json(route, catalog());
    if (path === "/missions" && method === "GET") {
      const n = ++lists;
      if (n === 1) return json(route, { missions: [summary("m-a", "Alpha", "running")] });
      if (n === 2) { holding = true; await held.p; return json(route, { missions: [summary("m-a", "Alpha", "running")] }); }
      return json(route, { error: { code: "unavailable", message: "busy" } }, 503);
    }
    if (path === "/missions/m-a" && method === "GET") return json(route, mission("m-a", "Alpha", "running"));
    if (path === "/missions/m-a" && method === "POST") return json(route, { ...mission("m-a", "Alpha", "paused"), updated: now() + 5 });
  });
  await blankProject(page, store, "List");
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-board").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-a"]').click();
  await expect(view.getByTestId("fb-objective")).toHaveText("Alpha");
  await expect.poll(() => holding, { timeout: 10000 }).toBe(true);
  await view.getByTestId("fb-pause").click();
  const item = view.locator('[data-testid="fb-mission"][data-id="m-a"]');
  await expect(item).toHaveAttribute("data-status", "paused");
  held.open();
  await expect.poll(() => lists).toBeGreaterThanOrEqual(3);
  await page.waitForTimeout(300);
  await expect(item).toHaveAttribute("data-status", "paused");
  expect(errs).toEqual([]);
});

test("A run lookup answered while Studio is left (kept for unsaved edits) does not navigate", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfrunhide-${Date.now().toString(36)}`;
  await page.route(new RegExp(`/api/v1/studio/stores/${store}/projects/[^/]+/catalog$`), async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const wf = body.definitions.find((d: { kind: string }) => d.kind === "workflow");
    wf.revisions = [...wf.revisions, { revision: "rv_ran", number: wf.revisions.length + 1, digest: "d" }];
    await route.fulfill({ response, json: body });
  });
  const fx = await runFixture(page, store, "run-hidden", "rv_ran");
  await blankProject(page, store, "Hidden");
  const view = await openForces(page);
  await view.getByTestId("as-force-tab-design").click();
  await view.getByTestId("tf-tab-library").click();
  await view.getByTestId("tf-template-add").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  await view.getByTestId("as-force-tab-board").click();
  await view.locator('[data-testid="fb-mission"][data-id="m-a"]').click();
  await view.locator('[data-testid="fb-node"][data-task="t1"]').click();
  await view.getByTestId("fb-open-run").first().click();
  await page.getByTestId("activity-sessions").click();
  await expect(view).toBeHidden();
  fx.lookup.open();
  await expect.poll(fx.answered).toBe(1);
  await page.waitForTimeout(300);
  await page.getByTestId("activity-agentstudio").click();
  await expect(view.getByTestId("as-forces-slot")).toBeVisible();
  await expect(view.getByTestId("as-designer-slot")).toHaveAttribute("data-shown", "false");
  await view.getByTestId("as-force-tab-design").click();
  await expect(view.getByTestId("tf-dirty")).toBeVisible();
  expect(errs).toEqual([]);
});

test("Open run of another workflow asks before the Designer's unsaved edits are discarded", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const store = `tfrunask-${Date.now().toString(36)}`;
  // the run's revision belongs to a second workflow of the project, which no tab of the Designer edits
  await page.route(new RegExp(`/api/v1/studio/stores/${store}/projects/[^/]+/catalog$`), async (route) => {
    const response = await route.fetch();
    const body = await response.json();
    const wf = body.definitions.find((d: { kind: string }) => d.kind === "workflow");
    body.definitions.push({ ...wf, definition: "wo_other", name: "Other", revisions: [{ revision: "rv_other", number: 1, digest: "d" }] });
    await route.fulfill({ response, json: body });
  });
  const { lookup, answered } = await runFixture(page, store, "run-other", "rv_other");
  const { view } = await blankProject(page, store, "Ran");
  await view.getByTestId("as-tab-designer").click();
  const wf = view.getByTestId("as-workflow").first();
  await stencil(designerCanvas(wf), "data").click();
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  await openAttemptRun(page);
  lookup.open();
  await expect.poll(answered).toBe(1);
  const dialog = page.getByTestId("confirm-dialog");
  await expect(dialog).toContainText("Opening Other at the run closes Ran");
  await expect(dialog).toContainText("Ran has unsaved changes");
  await dialog.getByTestId("confirm-cancel").click();
  await expect(dialog).toHaveCount(0);
  await expect(view.getByTestId("as-forces-slot")).toBeVisible();
  await expect(view.getByTestId("as-designer-slot")).toHaveAttribute("data-shown", "false");
  await view.getByTestId("as-tab-designer").click();
  await expect(wf.getByTestId("as-title").first()).toHaveText("Ran");
  await expect(wf).toHaveAttribute("data-unsaved", "true");
  expect(errs).toEqual([]);
});
