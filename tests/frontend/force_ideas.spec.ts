import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, login, openStudio, rename, selectNode, type Call } from "./agentstudio_helpers";

test.use({ viewport: { width: 1440, height: 950 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const proposals = [
  { objective: "Export the visible rows as CSV", tasks: [
    { id: "export", title: "Implement CSV export", pool: "engineers", worker: "engineers:3", dependsOn: [], criteria: "Keep the headers" },
    { id: "check", title: "Verify the downloaded rows", pool: "qa", dependsOn: ["export"], criteria: "Every visible row is included" },
  ] },
  { objective: "Document the new format", tasks: [
    { id: "docs", title: "Write the export guide", pool: "engineers", dependsOn: [], criteria: "Provide an example" },
  ] },
];

async function setup(page: Page) {
  const { call, errs } = await login(page);
  const store = `ideas-${Date.now().toString(36)}`;
  const { view, project, panel } = await blankProject(page, store, "Reports");
  const base = `/studio/stores/${store}/projects/${project}/task-forces`;
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-starter-add").click();
  await expect(view.getByTestId("tf-tab-forces")).toContainText("(1)");
  return { view, panel, call, errs, base, ideas: view.getByTestId("fi-idea") };
}

async function start(page: Page) {
  const ctx = await setup(page);
  const { view, ideas } = ctx;
  await view.getByTestId("tf-tab-ideas").click();
  await ideas.getByTestId("agent-picker-button").click();
  await ideas.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await page.keyboard.press("Escape");
  await ideas.getByTestId("fi-idea-start").click();
  await expect(ideas.getByTestId("fi-idea-text")).toBeVisible();
  return ctx;
}

async function plan(ideas: Locator, drafts = proposals) {
  await ideas.page().request.post("/e2e/agent-replies", { data: [JSON.stringify({ text: "Review each proposed mission.", drafts })] });
  await ideas.getByTestId("fi-idea-text").fill("CSV with headers, plus a separate user guide.");
  await ideas.getByTestId("fi-idea-plan").click();
  await expect(ideas.getByTestId("fi-idea-draft")).toHaveCount(drafts.length, { timeout: 30000 });
}

async function launch(draft: Locator) {
  await draft.getByTestId("fi-idea-launch").click();
  await draft.page().getByTestId("confirm-ok").click();
  await expect(draft).toHaveAttribute("data-state", "launched");
  return (await draft.getByTestId("fi-idea-open-mission").getAttribute("data-mission"))!;
}

test("a worker template opens its workflow for editing and keeps unsaved template changes", async ({ page }) => {
  const { view, errs } = await setup(page);
  await view.getByTestId("tf-tab-library").click();
  await view.locator('[data-testid="tf-template-item"][data-id="engineer-reviewed"]').click();
  await view.getByTestId("tf-template-instructions").fill("Review every change.");
  await view.getByTestId("tf-template-open").click();
  await expect(view.getByTestId("as-designer-slot")).toBeVisible();
  const workflow = view.getByTestId("as-workflow");
  await expect(workflow.getByTestId("as-title")).toHaveText("Engineer with review");
  await selectNode(workflow, "Reviewer");
  await rename(workflow, "ncv-name", "ReviewChanges");
  await workflow.getByTestId("as-d-freeze").click();
  await expect(workflow).toHaveAttribute("data-saved", "2");
  await workflow.getByTestId("as-revision").selectOption("1");
  await expect(workflow).toHaveAttribute("data-saved", "1");
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-template-open").click();
  await expect(workflow).toHaveAttribute("data-saved", "2");
  await view.getByTestId("as-tab-forces").click();
  await expect(view.getByTestId("tf-template-instructions")).toHaveValue("Review every change.");
  const revision = view.getByTestId("tf-template-workflow");
  await expect(revision.locator("option:checked")).toHaveText("Engineer with review r1");
  await revision.selectOption({ label: "Engineer with review r2" });
  await expect(revision.locator("option:checked")).toHaveText("Engineer with review r2");
  await view.getByTestId("tf-tab-ideas").click();
  await expect(view.getByTestId("fi-idea-start-form")).toBeVisible();
  await view.getByTestId("tf-discard").click();
  expect(errs).toEqual([]);
});

test("discuss, save edits, reopen, then launch two independent missions without a second planning step", async ({ page }) => {
  const { view, ideas, call, base, errs } = await start(page);
  await page.request.post("/e2e/agent-replies", { data: [JSON.stringify({ text: "Which file format and who will read the guide?", drafts: [] })] });
  await ideas.getByTestId("fi-idea-text").fill("Let users download reports. Include a guide.");
  await ideas.getByTestId("fi-idea-discuss").click();
  await expect(ideas.getByTestId("fi-idea-log")).toContainText("Which file format", { timeout: 30000 });
  await expect(ideas.getByTestId("fi-idea-draft")).toHaveCount(0);
  await plan(ideas);
  const thread = await ideas.getAttribute("data-thread");
  const drafts = ideas.getByTestId("fi-idea-draft"), first = drafts.first(), second = drafts.nth(1);
  await expect(first.getByTestId("tf-plan-worker").first()).toHaveValue("engineers:3");
  await first.getByTestId("tf-plan-id").first().fill("download");
  await first.getByTestId("tf-plan-id").first().press("Enter");
  await expect(first.locator('[data-testid="tf-plan-dep"][data-dep="download"]')).toBeChecked();
  await first.getByTestId("tf-plan-criteria").first().fill("Preserve column order and headers");
  await expect(first.getByTestId("fi-idea-launch")).toBeDisabled();
  await first.getByTestId("fi-idea-save").click();
  await expect(first).toHaveAttribute("data-state", "saved");
  expect((await call("GET", `${base}/missions`)).body.missions).toHaveLength(0);
  await page.reload();
  await openStudio(page, "projects");
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-tab-ideas").click();
  await expect(ideas).toHaveAttribute("data-thread", thread!);
  await expect(ideas.getByTestId("fi-idea-log")).toContainText("Which file format");
  await expect(first.getByTestId("tf-plan-criteria").first()).toHaveValue("Preserve column order and headers");
  const id = await launch(first);
  await expect(second).toHaveAttribute("data-state", "saved");
  await first.getByTestId("fi-idea-open-mission").click();
  await expect(view.getByTestId("fb-mission-view")).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  const run = (await call("GET", `${base}/missions/${id}`)).body;
  expect(run.manager.map((m: { phase: string }) => m.phase)).toEqual(["summary"]);
  expect(run.tasks[0]).toMatchObject({ id: "download", criteria: "Preserve column order and headers" });
  expect(run.tasks[1].dependsOn).toEqual(["download"]);
  await view.getByTestId("as-force-tab-design").click();
  expect(await launch(second)).not.toBe(id);
  await expect(ideas.getByTestId("fi-idea-launched")).toHaveCount(2);
  expect((await call("GET", `${base}/missions`)).body.missions).toHaveLength(2);
  expect(errs).toEqual([]);
});

test("unsent discussion survives Designer navigation and a cancelled leave; replanning keeps launched missions", async ({ page }) => {
  const { view, ideas, panel, call, base, errs } = await start(page);
  await plan(ideas);
  const id = await launch(ideas.getByTestId("fi-idea-draft").first());
  const text = ideas.getByTestId("fi-idea-text");
  await text.fill("Make the guide shorter");
  await view.getByTestId("tf-tab-launch").click();
  await panel.getByTestId("as-picker-project").selectOption("");
  await page.getByTestId("confirm-cancel").click();
  await view.getByTestId("tf-tab-ideas").click();
  await expect(text).toHaveValue("Make the guide shorter");
  await ideas.getByTestId("fi-idea-plan").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(ideas.getByTestId("fi-idea-objective")).toHaveValue(proposals[1].objective);
  await page.request.post("/e2e/agent-replies", { data: [JSON.stringify({ text: "One shorter guide", drafts: [{ ...proposals[1], objective: "Write one paragraph" }] })] });
  await ideas.getByTestId("fi-idea-plan").click();
  await page.getByTestId("confirm-ok").click();
  await expect(ideas.getByTestId("fi-idea-objective")).toHaveValue("Write one paragraph", { timeout: 30000 });
  await expect(ideas.getByTestId("fi-idea-open-mission")).toHaveAttribute("data-mission", id);
  await ideas.getByTestId("fi-idea-delete").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(ideas.getByTestId("fi-idea-objective")).toHaveValue("Write one paragraph");
  await ideas.getByTestId("fi-idea-delete").click();
  await page.getByTestId("confirm-ok").click();
  await expect(ideas.getByTestId("fi-idea-start-form")).toBeVisible();
  expect((await call("GET", `${base}/ideas`)).body.threads).toHaveLength(0);
  expect((await call("GET", `${base}/missions`)).body.missions).toHaveLength(1);
  expect(errs).toEqual([]);
});

test("a changed team blocks old plans until the user drafts again", async ({ page }) => {
  const { view, ideas, errs } = await start(page);
  await plan(ideas);
  await view.getByTestId("tf-tab-forces").click();
  await view.getByTestId("tf-force-name").fill("Reporting team");
  await view.getByTestId("tf-tab-ideas").click();
  await expect(ideas.getByTestId("fi-idea-team-dirty")).toBeVisible();
  await expect(ideas.getByTestId("fi-idea-launch").first()).toBeDisabled();
  await view.getByTestId("tf-save").click();
  await expect(ideas.getByTestId("fi-idea-stale")).toBeVisible();
  await expect(ideas.getByTestId("fi-idea-draft").first()).toHaveAttribute("data-state", "stale");
  await expect(ideas.getByTestId("fi-idea-launch")).toHaveCount(0);
  await expect(ideas.getByTestId("fi-idea-save")).toHaveCount(0);
  await expect(ideas.getByTestId("fi-idea-plan")).toBeEnabled();
  expect(errs).toEqual([]);
});

test("refreshing an edited draft preserves the local copy and prevents silent overwrite", async ({ page }) => {
  const { view, ideas, base, call, errs } = await start(page);
  await plan(ideas);
  const url = `${base}/ideas/${await ideas.getAttribute("data-thread")}`;
  const thread = (await call("GET", url)).body;
  const first = ideas.getByTestId("fi-idea-draft").first();
  await first.getByTestId("fi-idea-objective").fill("Local export objective");
  const other = await call("POST", url, {
    action: "save", version: thread.version, requestId: "second-window", draft: thread.drafts[0].id,
    objective: proposals[0].objective, tasks: [{ ...proposals[0].tasks[0], criteria: "Remote acceptance criteria" }],
  });
  expect(other.status).toBe(200);
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-tab-ideas").click();
  await expect(first.getByTestId("fi-idea-remote-changed")).toBeVisible();
  await expect(first.getByTestId("fi-idea-save")).toBeDisabled();
  await expect(first.getByTestId("fi-idea-objective")).toHaveValue("Local export objective");
  await first.getByTestId("fi-idea-take-saved").click();
  await expect(first.getByTestId("tf-plan-criteria").first()).toHaveValue("Remote acceptance criteria");
  await first.getByTestId("fi-idea-objective").fill("Unsaved before remote launch");
  const launched = await call("POST", url, {
    action: "launch", version: other.body.version, requestId: "launch-other-window", draft: thread.drafts[0].id,
  });
  expect(launched.status).toBe(200);
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-tab-ideas").click();
  await expect(ideas.getByTestId("fi-idea-orphan")).toContainText("Unsaved before remote launch");
  await expect(first.getByTestId("fi-idea-open-mission")).toHaveAttribute("data-mission", launched.body.mission);
  expect(errs).toEqual([]);
});

test("a delayed refresh cannot undo a launch in the conversation", async ({ page }) => {
  const { view, ideas, base, errs } = await start(page);
  await plan(ideas);
  const url = `/api/v1${base}/ideas/${await ideas.getAttribute("data-thread")}`;
  let release!: () => void, captured!: () => void;
  const hold = new Promise<void>((resolve) => { release = resolve; });
  const ready = new Promise<void>((resolve) => { captured = resolve; });
  await page.route(`**${url}`, async (route) => {
    const response = await route.fetch();
    captured();
    await hold;
    await route.fulfill({ response });
  }, { times: 1 });
  await view.getByTestId("tf-tab-launch").click();
  await view.getByTestId("tf-tab-ideas").click();
  await ready;
  const first = ideas.getByTestId("fi-idea-draft").first();
  const id = await launch(first);
  const refreshed = page.waitForResponse((r) => r.url().endsWith(url) && r.request().method() === "GET");
  release();
  await (await refreshed).finished();
  await ideas.getByTestId("fi-idea-text").fill("Continue reviewing the guide");
  await expect(first.getByTestId("fi-idea-open-mission")).toHaveAttribute("data-mission", id);
  expect(errs).toEqual([]);
});

test("conversations keep separate messages and drafts, even when the same team is selected", async ({ page }) => {
  const { ideas, base, call, errs } = await start(page);
  await plan(ideas);
  const original = await ideas.getAttribute("data-thread");
  const input = ideas.getByTestId("fi-idea-text");
  await input.fill("Unsent report question");
  await ideas.getByTestId("fi-idea-new").click();
  // the agent chosen for the first conversation was for that one: the next starts from the preferences again
  await ideas.getByTestId("agent-picker-button").click();
  await expect(ideas.getByTestId("agent-picker-reset")).toHaveCount(0);
  await expect(ideas.getByTestId("agent-picker-edit-provider")).toHaveValue("__inherit");
  await ideas.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await page.keyboard.press("Escape");
  await ideas.getByTestId("fi-idea-start").click();
  await expect(input).toHaveValue("");
  await expect(ideas.getByTestId("fi-idea-draft")).toHaveCount(0);
  const second = await ideas.getAttribute("data-thread");
  expect(second).not.toBe(original);
  await input.fill("Different topic");
  await ideas.locator(`[data-testid=fi-idea-thread][data-id="${original}"]`).click();
  await expect(input).toHaveValue("Unsent report question");
  await expect(ideas.getByTestId("fi-idea-draft")).toHaveCount(2);
  await ideas.locator(`[data-testid=fi-idea-thread][data-id="${second}"]`).click();
  await expect(input).toHaveValue("Different topic");
  expect((await call("GET", `${base}/ideas/${second}`)).body.messages).toEqual([]);
  const row = (id: string) => ideas.locator(`[data-testid=fi-idea-thread][data-id="${id}"]`);
  for (const id of [second!, original!]) {
    const path = `${base}/ideas/${id}`;
    const { version } = (await call("GET", path)).body;
    expect((await call("POST", path, { version, action: "delete", requestId: `delete-${id}` })).status).toBe(200);
    await row(id).click();
    await expect(row(id)).toHaveAttribute("data-gone", "true");
  }
  await ideas.getByTestId("fi-idea-new").click();
  await expect(ideas.getByTestId("fi-idea-start-form")).toBeVisible();
  await row(second!).click();
  await expect(ideas.getByTestId("fi-idea-gone-text")).toHaveText("Different topic");
  await row(original!).click();
  await expect(ideas.getByTestId("fi-idea-gone-text")).toHaveText("Unsent report question");
  await ideas.getByTestId("fi-idea-new").click();
  await expect(ideas.getByTestId("fi-idea-start-form")).toBeVisible();
  expect(errs).toEqual([]);
});

/** A Git checkout with one commit, made for this test only (`dirs` collects it for removal). */
function gitRepo(dirs: string[], name: string) {
  const dir = realpathSync(mkdtempSync(join(tmpdir(), `fi-target-${name}-`)));
  dirs.push(dir);
  const git = (...args: string[]) => execFileSync("git", ["-C", dir, "-c", "user.name=e2e", "-c", "user.email=e2e@example.com", ...args]);
  git("init", "-q");
  writeFileSync(join(dir, "README.md"), `${name}\n`);
  git("add", ".");
  git("commit", "-q", "-m", "init");
  return dir;
}

/** Saves the engineers pool of the project's task force with these Git targets, as another tab would. */
async function saveTargets(call: Call, base: string, targets: { id: string; repo: string }[]) {
  const cat = (await call("GET", base)).body;
  const forces = cat.forces.map((f: { pools: { id: string }[] }, i: number) => i ? f : { ...f, pools: f.pools.map((p) => p.id === "engineers" ? { ...p, targets } : p) });
  const saved = await call("POST", base, { generation: cat.generation, templates: cat.templates, forces, roleResources: cat.roleResources ?? {}, requestId: randomUUID() });
  expect(saved.status).toBe(200);
  return saved.body as { generation: number };
}

const targetDrafts = [{ objective: "Export from the app checkout", tasks: [
  { id: "export", title: "Implement CSV export", pool: "engineers", target: "app", dependsOn: [], criteria: "Keep the headers" },
  { id: "check", title: "Verify the downloaded rows", pool: "qa", dependsOn: ["export"], criteria: "Every visible row is included" },
] }];

/** A conversation of a team whose engineers pool lists two Git checkouts, read fresh by the page. */
async function startWithTargets(page: Page, dirs: string[]) {
  const ctx = await setup(page);
  const app = gitRepo(dirs, "app"), docs = gitRepo(dirs, "docs");
  await saveTargets(ctx.call, ctx.base, [{ id: "app", repo: app }, { id: "docs", repo: docs }]);
  await page.reload();
  await openStudio(page, "projects");
  await ctx.view.getByTestId("as-tab-forces").click();
  await ctx.view.getByTestId("tf-tab-ideas").click();
  await ctx.ideas.getByTestId("agent-picker-button").click();
  await ctx.ideas.getByTestId("agent-picker-edit-provider").selectOption("opencode");
  await page.keyboard.press("Escape");
  await ctx.ideas.getByTestId("fi-idea-start").click();
  await expect(ctx.ideas.getByTestId("fi-idea-text")).toBeVisible();
  await plan(ctx.ideas, targetDrafts);
  return { ...ctx, app, docs, url: `${ctx.base}/ideas/${await ctx.ideas.getAttribute("data-thread")}` };
}

/** Check the task's actual assignment against the selected checkout before removing it. */
async function settled(call: Call, base: string, id: string, repo: string) {
  await expect.poll(async () => (await call("GET", `${base}/missions/${id}`)).body.status, { timeout: 60000 }).toMatch(/^(completed|failed|cancelled)$/);
  const run = (await call("GET", `${base}/missions/${id}`)).body;
  expect(run.status).toBe("completed");
  const pool = run.snapshot.force.pools.find((p: { id: string }) => p.id === run.tasks[0].pool);
  expect(pool.targets.find((t: { id: string }) => t.id === run.tasks[0].target)).toMatchObject({
    repo, commit: execFileSync("git", ["-C", repo, "rev-parse", "HEAD"], { encoding: "utf8" }).trim(),
  });
  return run;
}

const targetsOf = (tasks: { id: string; target?: string }[]) => tasks.map((t) => [t.id, t.target ?? null]);

test("a draft for a pool with Git targets: its checkout is changed, saved and launched as saved", async ({ page }) => {
  const dirs: string[] = [];
  try {
    const { ideas, call, base, url, app, docs, errs } = await startWithTargets(page, dirs);
    const draft = ideas.getByTestId("fi-idea-draft").first();
    const target = draft.getByTestId("tf-plan-target").first();
    await expect(target).toHaveValue("app");
    await expect(target.locator("option:checked")).toContainText(app);
    await target.selectOption("docs");
    await expect(target.locator("option:checked")).toContainText(docs);
    await expect(draft).toHaveAttribute("data-state", "edited");
    await expect(draft.getByTestId("fi-idea-launch")).toBeDisabled();
    await draft.getByTestId("fi-idea-save").click();
    await expect(draft).toHaveAttribute("data-state", "saved");
    expect(targetsOf((await call("GET", url)).body.drafts[0].tasks)).toEqual([["export", "docs"], ["check", null]]);
    const id = await launch(draft);
    const run = await settled(call, base, id, docs);
    expect(targetsOf(run.tasks)).toEqual([["export", "docs"], ["check", null]]);
    expect(errs).toEqual([]);
  } finally { for (const d of dirs) rmSync(d, { recursive: true, force: true }); }
});

test("drafts redrafted elsewhere for a moved checkout stay read-only until this tab reads the task forces again", async ({ page }) => {
  const dirs: string[] = [];
  try {
    const { view, ideas, call, base, url, app, docs, errs } = await startWithTargets(page, dirs);
    const draft = ideas.getByTestId("fi-idea-draft").first();
    await expect(draft.getByTestId("tf-plan-target").first().locator("option:checked")).toContainText(app);
    // another tab moves the app checkout and drafts again for the team as it is now
    const moved = gitRepo(dirs, "moved");
    const saved = await saveTargets(call, base, [{ id: "app", repo: moved }, { id: "docs", repo: docs }]);
    const { version } = (await call("GET", url)).body;
    await page.request.post("/e2e/agent-replies", { data: [JSON.stringify({ text: "Redrafted.", drafts: [{ ...targetDrafts[0], objective: "Export from the moved checkout" }] })] });
    const replanned = await call("POST", url, { version, action: "plan", generation: saved.generation, text: "Use the moved checkout.", requestId: `replan-${Date.now().toString(36)}` });
    expect(replanned.status).toBe(200);
    // this tab reads the conversation again, but its task forces are held back
    const catalogUrl = new RegExp(`/api/v1${base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(\\?.*)?$`);
    let release!: () => void, held = 0;
    const hold = new Promise<void>((resolve) => { release = resolve; });
    await page.route(catalogUrl, async (route) => {
      if (route.request().method() !== "GET") return route.fallback();
      held++;
      await hold;
      await route.continue();
    });
    try {
      await view.getByTestId("tf-tab-launch").click();
      await view.getByTestId("tf-tab-ideas").click();
      await expect(ideas.getByTestId("fi-idea-catalog-behind")).toBeVisible();
      await expect(draft).toHaveAttribute("data-state", "behind");
      await expect(draft.getByTestId("fi-idea-objective-view")).toHaveText("Export from the moved checkout");
      await expect(ideas.getByTestId("tf-plan-target")).toHaveCount(0);
      await expect(ideas.getByTestId("fi-idea-save")).toHaveCount(0);
      await expect(ideas.getByTestId("fi-idea-launch")).toHaveCount(0);
      await expect(ideas.getByTestId("fi-idea-plan")).toBeDisabled();
      await expect.poll(() => held).toBeGreaterThan(0);
    } finally {
      release();
      await page.unrouteAll({ behavior: "wait" });
    }
    await expect(ideas.getByTestId("fi-idea-catalog-behind")).toHaveCount(0);
    await expect(draft).toHaveAttribute("data-state", "saved");
    const target = draft.getByTestId("tf-plan-target").first();
    await expect(target).toHaveValue("app");
    await expect(target.locator("option:checked")).toContainText(moved);
    await draft.getByTestId("tf-plan-criteria").first().fill("Keep the headers of the moved checkout");
    await draft.getByTestId("fi-idea-save").click();
    await expect(draft).toHaveAttribute("data-state", "saved");
    const id = await launch(draft);
    const run = await settled(call, base, id, moved);
    expect(targetsOf(run.tasks)).toEqual([["export", "app"], ["check", null]]);
    expect(run.tasks[0].criteria).toBe("Keep the headers of the moved checkout");
    expect(errs).toEqual([]);
  } finally { for (const d of dirs) rmSync(d, { recursive: true, force: true }); }
});
