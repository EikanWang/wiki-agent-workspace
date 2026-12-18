/** Engineering: the owner's top-level workspace from backlog to reviewed change. The Engineering API is answered by
 * a fake held in each test (page.route): no GitHub, agent or Git call happens, and every test makes its own state. */
import { expect, test, Page, Route } from "@playwright/test";

test.beforeEach(async ({ page }) => {
  const state: Json = {};
  await page.route("**/api/v1/ui-state**", async (route) => {
    if (route.request().method() === "PUT") Object.assign(state, route.request().postDataJSON().state);
    await route.fulfill({ json: { state } });
  });
});

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

type Json = Record<string, any>;
const repo = (over: Json = {}): Json => ({
  id: "r1", slug: "acme/widgets", path: "/srv/widgets", base: "main", project_id: "", team_id: "", setup: "", mode: "assisted",
  paused: false, concurrency: 1, max_attempts: 3, token_limit: 0, labels: [], auto_sync: false, error: "", synced_at: "", ...over,
});
const item = (over: Json = {}): Json => ({
  missions: [], source: "github", held_from: "", intent: "", published_sha: "", created_at: "", updated_at: "", merge_queued: false, pr_base: "",
  id: "i1", repo_id: "r1", title: "Fix the widget", body: "", number: 1, url: "https://github.com/acme/widgets/issues/1", labels: [],
  priority: "medium", depends_on: [], conflicts: [], status: "backlog", detail: "", mission_id: "", attempt: 0, commit: "", branch: "",
  base_sha: "", evidence: "", pr_number: null, pr_url: "", pr_state: "", ci: "", feedback: "", head_sha: "", approved: false, ...over,
});

interface Fake { state: Json; reads: string[]; calls: { method: string; path: string; body: any }[]; fail: Map<string, { status: number; message: string; code?: string }> }

function queue(it: Json) {
  if (it.status === "held" && ["review", "verified"].includes(it.held_from)) {
    Object.assign(it, { status: it.held_from, held_from: "", detail: "Released" });
    return;
  }
  if (["backlog", "closed"].includes(it.status) || it.pr_state === "closed") Object.assign(it, {
    mission_id: "", commit: "", branch: "", base_sha: "", evidence: "", pr_number: null, pr_url: "", pr_state: "", ci: "",
    head_sha: "", approved: false, published_sha: "", feedback: "", merge_queued: false, pr_base: "",
  });
  Object.assign(it, { status: "queued", held_from: "", detail: "Queued" });
}

/** The Engineering API of one test: GET answers `state`; POSTs are recorded and change it like the server would. */
async function fake(page: Page, state: Json): Promise<Fake> {
  const f: Fake = { state: { repos: [], items: [], teams: [], ...state }, reads: [], calls: [], fail: new Map() };
  await page.route("**/api/v1/engineering**", async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace(/^\/api\/v1/, "");
    const body = req.postDataJSON?.() ?? null;
    if (req.method() !== "GET") f.calls.push({ method: req.method(), path, body });
    else f.reads.push(path);
    const failure = f.fail.get(`${req.method()} ${path}`);
    if (failure) {
      await route.fulfill({ status: failure.status, json: { error: { code: failure.code ?? "FAKE", message: failure.message, details: {} } } });
      return;
    }
    if (path.endsWith("/usage")) return route.fulfill({ json: { items: state.usage?.[path.split("/")[3]] ?? {} } });
    if (path.endsWith("/projects")) return route.fulfill({ json: state.options });
    if (path.endsWith("/teams")) {
      const team = { project_id: body.project_id, team_id: `team${f.state.teams.length}`, name: body.name ?? "Engineering issues", description: "Engineer and independent QA",
        rehearsal: !body.provider, provider: body.provider ?? "", project_name: state.options.projects.find((p: Json) => p.project_id === body.project_id).name };
      f.state.teams.push(team);
      return route.fulfill({ json: team });
    }
    if (path.endsWith("/triage")) return route.fulfill({ json: { suggestions: state.suggestions } });
    if (path.endsWith("/dispatch")) {
      const skipped = (state.skipped ?? []).filter((s: Json) => body.ids.includes(s.id));
      const queued = body.ids.filter((id: string) => !skipped.some((s: Json) => s.id === id));
      for (const i of f.state.items) if (queued.includes(i.id)) queue(i);
      return route.fulfill({ json: { queued, skipped } });
    }
    if (req.method() === "GET") {
      const { repos, items, teams, errors } = f.state;
      return route.fulfill({ json: { repos, items, teams, errors } });
    }
    if (req.method() === "DELETE") {
      const id = path.split("/")[3];
      f.state.repos = f.state.repos.filter((r: Json) => r.id !== id);
      f.state.items = f.state.items.filter((i: Json) => i.repo_id !== id);
      return route.fulfill({ json: { ok: true } });
    }
    let m: RegExpMatchArray | null;
    if (path === "/engineering/repos") {
      const created = repo({ id: `r${f.state.repos.length + 1}`, ...body });
      f.state.repos.push(created);
      return route.fulfill({ json: created });
    } else if ((m = path.match(/^\/engineering\/repos\/([^/]+)$/))) {
      const updated = Object.assign(f.state.repos.find((r: Json) => r.id === m![1]), body);
      return route.fulfill({ json: updated });
    } else if ((m = path.match(/^\/engineering\/repos\/([^/]+)\/tasks$/))) {
      const created = item({ id: `t${f.state.items.length + 1}`, repo_id: m[1], number: null, url: "", source: "manual", status: body.queue === false ? "backlog" : "queued", title: body.title, body: body.body });
      f.state.items.push(created);
      return route.fulfill({ json: created });
    }
    else if ((m = path.match(/^\/engineering\/items\/([^/]+)\/(\w+)$/))) {
      const it = f.state.items.find((i: Json) => i.id === m![1]);
      const repository = f.state.repos.find((r: Json) => r.id === it.repo_id);
      if (m[2] === "edit") Object.assign(it, body);
      else if (m[2] === "revise") Object.assign(it, { status: "queued", held_from: "", detail: "Revision queued", feedback: body.feedback });
      else if (m[2] === "publish") Object.assign(it, { status: "review", pr_number: it.pr_number ?? 77, pr_state: "draft", ci: "pending", approved: false,
        head_sha: it.commit, published_sha: it.commit, feedback: "", detail: `Pull request #${it.pr_number ?? 77} ${it.pr_number ? "updated" : "opened"}` });
      else if (m[2] === "ready") Object.assign(it, { pr_state: "open", detail: "Pull request marked ready for review" });
      else if (m[2] === "merge" && state.queueMerge) Object.assign(it, { detail: "Queued to merge on GitHub; awaiting confirmation", approved: false, merge_queued: true });
      else if (m[2] === "merge") Object.assign(it, { status: "merged", pr_state: "merged", detail: "Merged" });
      else if (m[2] === "queue") queue(it);
      else if (m[2] === "hold") Object.assign(it, { held_from: it.status, status: "held", detail: "Held by you" });
      else if (m[2] === "retry") Object.assign(it, { status: "queued", held_from: "", detail: `Retry queued (attempt ${it.attempt + 1} of ${repository.max_attempts})` });
      return route.fulfill({ json: it });
    }
    await route.fulfill({ json: { ok: true } });
  });
  return f;
}

async function open(page: Page, section?: string) {
  await page.getByTestId("activity-engineering").click();
  await expect(page.getByTestId("engineering")).toBeVisible();
  if (section) await page.getByTestId(`eng-nav-${section}`).click();
}
const posted = (f: Fake, path: string) => f.calls.filter((c) => c.path === path);

test("Engineering confirms wider labels and spending without a policy change", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ mode: "maintenance", labels: ["bug"], token_limit: 1000 })] });
  await login(page);
  await open(page, "automation");
  const labels = page.getByTestId("eng-labels-r1"), attempts = page.getByTestId("eng-attempts-r1"), tokens = page.getByLabel(/Token limit per issue/);
  for (const [field, value, scope, detail] of [
    [labels, "", "every open issue", "1000"], [labels, "bug, docs", "bug, docs", "1000"],
    [attempts, "4", "labels: bug", "Attempts per item: 4"], [tokens, "1200", "labels: bug", "Token limit per issue: 1200"],
    [tokens, "0", "labels: bug", "Token limit per issue: none"],
  ] as const) {
    await field.fill(value);
    await page.getByTestId("eng-auto-save-r1").click();
    for (const text of [scope, detail, "Issue text goes to the team's model provider"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
    await page.getByTestId("confirm-cancel").click();
    await page.getByText("Discard changes").click();
  }
  expect(f.calls).toEqual([]);
});

test("Engineering keeps dirty drafts on refresh and invalidates suggestions after a manual scheduling edit", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item(), item({ id: "peer", number: 2 })],
    suggestions: [{ id: "i1", priority: "high", depends_on: [], conflicts: ["api"], reason: "Regression" }] });
  await login(page);
  await open(page, "automation");
  const attempts = page.getByTestId("eng-attempts-r1");
  const reload = page.getByRole("button", { name: "Reload saved values" });
  await attempts.fill("4");
  f.state.repos[0].max_attempts = 5;
  await page.getByTestId("eng-reload").click();
  await expect(reload).toBeVisible();
  await expect(attempts).toHaveValue("4");
  await reload.click();
  await expect(attempts).toHaveValue("5");
  await page.getByTestId("eng-nav-backlog").click();
  const row = page.getByTestId("eng-item-i1");
  await row.locator(".eng-title").click();
  const keys = page.getByTestId("eng-triage-conflicts");
  await keys.fill("manual");
  f.state.items[0].priority = "low";
  await page.getByTestId("eng-reload").click();
  await expect(reload).toBeVisible();
  await expect(keys).toHaveValue("manual");
  await reload.click();
  await expect(page.getByTestId("eng-triage-priority")).toHaveValue("low");
  await row.getByRole("checkbox").check();
  await page.getByTestId("triage-run").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("triage-apply")).toBeVisible();
  await keys.fill("manual");
  await page.getByTestId("eng-triage-dep-peer").check();
  await page.getByTestId("eng-triage-save").click();
  await expect(row).toContainText("apart: manual");
  await expect(row).toContainText("after #2");
  await expect(page.getByTestId("triage-apply")).toHaveCount(0);
});

test("Engineering settings distinguish queued inputs from running work and surface a refusal", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ status: "queued" })] });
  f.fail.set("POST /engineering/repos/r1", { status: 409, message: "Unlanded work remains" });
  await login(page);
  await open(page, "repos");
  await page.getByTestId("eng-repo-edit-r1").click();
  await page.getByTestId("eng-settings-base").fill("trunk");
  await page.getByTestId("eng-settings-save").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("Running missions keep their original inputs. Queued and future missions use the new checkout, base and setup.");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Unlanded work remains");
});

test("Engineering explains missing stores and empty projects and links to the default workspace", async ({ page }) => {
  await studio(page);
  const f = await fake(page, { repos: [repo()], options: { projects: [], providers: [], live_enabled: false } });
  f.fail.set("GET /engineering/projects", { status: 404, code: "store_missing", message: "store not initialized" });
  await login(page);
  await open(page, "teams");
  const panel = page.getByTestId("eng-team-r1"), create = panel.getByText("Create a ready-made team");
  await create.click();
  await expect(panel).toContainText("set up the default workspace");
  await create.click();
  f.fail.clear();
  await create.click();
  await expect(panel).toContainText("No project yet");
  await panel.getByText("Open Agent Studio").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "personal");
  await expect(page.getByTestId("as-section")).toHaveValue("projects");
});

test("Engineering PRs reconcile bases, preview local revisions and restrict GitHub links", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ base: "trunk" })], items: [
    item({ pr_base: "main", status: "review", attempt: 1, pr_number: 18, pr_state: "open", ci: "passed", url: "http://github.com/acme/widgets/issues/1", pr_url: "https://github.com.example/pull/18" }),
    item({ id: "local", number: null, source: "manual", status: "verified", branch: "fix", pr_number: 19, pr_state: "open", approved: true,
      commit: "new", published_sha: "old", head_sha: "old", body: "Private notes\n".repeat(120), evidence: "42 checks passed", pr_url: "https://github.com/acme/widgets/pull/19" }),
  ] });
  await login(page);
  await open(page, "prs");
  const card = page.getByTestId("eng-pr-i1"), local = page.getByTestId("eng-pr-local");
  await expect(card).toContainText("This PR targets main. Reconcile it with the repository base (trunk)");
  await expect(card.getByRole("link")).toHaveCount(0);
  await expect(card).toContainText("#18");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await expect(local).toContainText("Verified revision awaiting publication");
  await expect(local).not.toContainText("head changed");
  await expect(local.getByRole("link")).toHaveAttribute("href", "https://github.com/acme/widgets/pull/19");
  await page.getByTestId("eng-publish-local").click();
  for (const text of ["local task's title and description on GitHub", "Private notes", "42 checks passed"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await expect(page.getByTestId("confirm-ok")).toBeInViewport();
  await page.getByTestId("confirm-ok").click();
  for (const text of ["draft", "CI pending", "not approved"]) await expect(local).toContainText(text);
  f.state.items[0].pr_base = "";
  await page.getByTestId("eng-reload").click();
  await page.getByTestId("eng-merge-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("PR's base branch (unknown)");
  await page.getByTestId("confirm-cancel").click();
  await page.getByTestId("eng-nav-missions").click();
  await expect(page.getByTestId("eng-mission-i1")).toContainText("#18");
  await expect(page.getByTestId("eng-mission-i1").getByRole("link")).toHaveCount(0);
});

test("Engineering slow polls settle before another starts and explicit refresh wins", async ({ page }) => {
  const f = await fake(page, { repos: [repo({ max_attempts: 20 })], items: [item({ status: "queued" })] });
  await login(page);
  await page.clock.install();
  await open(page, "backlog");
  const row = page.getByTestId("eng-item-i1");
  await expect(row).toContainText("Queued");
  const pending: Route[] = [];
  await page.route("**/api/v1/engineering", (route) => { pending.push(route); });
  await page.clock.fastForward(4100);
  await expect.poll(() => pending.length).toBe(1);
  await page.clock.fastForward(12000);
  await pending[0].fulfill({ json: { ...f.state, items: [item({ status: "running" })] } });
  await expect(row).toContainText("Running");
  expect(pending).toHaveLength(1);
  await page.clock.fastForward(4100);
  await expect.poll(() => pending.length).toBe(2);
  await page.getByTestId("eng-reload").click();
  await expect.poll(() => pending.length).toBe(3);
  await pending[2].fulfill({ json: { ...f.state, items: [item({ status: "failed", attempt: 20 })] } });
  await expect(row).toContainText("All 20 attempts used");
  await pending[1].fulfill({ json: f.state });
  await expect(row).toContainText("finish the work manually");
  await expect(row).not.toContainText("Raise Attempts");
});

test("Engineering: a top-level view; connect a repository after checks and a confirmation; load errors offer a retry", async ({ page }) => {
  const f = await fake(page, {});
  f.fail.set("GET /engineering", { status: 500, message: "database is locked" });
  await login(page);
  await open(page);
  await expect(page.getByTestId("eng-load-error")).toContainText("database is locked");
  f.fail.clear();
  await page.getByTestId("eng-load-error").getByRole("button", { name: "Retry" }).click();
  await expect(page.getByTestId("eng-load-error")).toHaveCount(0);
  await page.getByTestId("eng-overview-connect").click();

  const form = page.getByTestId("eng-connect-form");
  await page.getByTestId("eng-connect-slug").fill("not a slug");
  await page.getByTestId("eng-connect-path").fill("relative/path");
  await page.getByTestId("eng-connect-submit").click();
  await expect(form).toContainText("Use owner/repository.");
  await expect(page.getByTestId("eng-connect-path")).toHaveAttribute("aria-invalid", "true");
  expect(f.calls).toEqual([]);

  await page.getByTestId("eng-connect-slug").fill("acme/widgets");
  await page.getByTestId("eng-connect-path").fill("/srv/widgets");
  await page.getByTestId("eng-connect-base").fill("trunk");
  await page.getByTestId("eng-connect-submit").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("does not start an agent");
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toEqual([]);
  await page.getByTestId("eng-connect-submit").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Connected acme/widgets");
  expect(posted(f, "/engineering/repos").map((c) => c.body)).toEqual([{ slug: "acme/widgets", path: "/srv/widgets", base: "trunk" }]);
  await expect(page.getByTestId("eng-repo-r1")).toContainText("/srv/widgets · trunk");
  await expect(page.getByRole("button", { name: "Remove repository" })).toBeEnabled();

  // a failed sync names the reason; the view keeps working
  f.fail.set("POST /engineering/repos/r1/sync", { status: 502, message: "gh: authentication required" });
  await page.getByTestId("eng-sync-r1").click();
  await expect(page.getByTestId("eng-notice")).toHaveAttribute("role", "alert");
  await expect(page.getByTestId("eng-notice")).toContainText("gh: authentication required");

  // the view stays after a reload
  await page.reload();
  await expect(page.getByTestId("engineering")).toBeVisible({ timeout: 15000 });
  await expect(page.getByTestId("eng-repo-r1")).toBeVisible();
});

test("Engineering backlog: filter, bulk queue the eligible items, describe a task in words and triage an item", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo({ team_id: "t", project_id: "p" })],
    teams: [{ project_id: "p", team_id: "t", name: "Fixers", description: "" }],
    items: [
      item({ id: "a", number: 11, title: "Crash on empty input", priority: "high", labels: ["bug"] }),
      item({ id: "b", number: 12, title: "Faster ranking", priority: "low" }),
      item({ id: "c", number: 13, title: "Already running", status: "running", attempt: 1 }),
      item({ id: "d", number: 14, title: "Old work", status: "merged" }),
    ],
  });
  await login(page);
  await open(page, "backlog");
  const rows = page.getByTestId("eng-backlog-table").locator("tbody > tr");
  await expect(rows).toHaveCount(3); // open items only, high priority first
  await expect(rows.first()).toContainText("Crash on empty input");
  await page.getByTestId("eng-filter-label").selectOption("bug");
  await expect(rows).toHaveCount(1);
  await page.getByRole("button", { name: "Clear filters" }).click();
  await page.getByTestId("eng-filter-q").fill("#12");
  await expect(rows).toHaveCount(1);
  await page.getByTestId("eng-filter-q").fill("");

  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("eng-bulk")).toContainText("3 selected");
  await expect(page.getByTestId("eng-bulk-queue")).toHaveText("Queue 2");
  await page.getByTestId("eng-bulk-queue").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("1 selected cannot be queued");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queued 2 items");
  expect(f.calls).toEqual([{ method: "POST", path: "/engineering/repos/r1/dispatch", body: { ids: ["a", "b"] } }]);
  await expect(page.getByTestId("eng-bulk")).toHaveCount(0);

  // a local task from plain words: first line the title, the rest the description
  await page.getByTestId("eng-task-open").click();
  await page.getByTestId("eng-task-text").fill("Reject non-Boolean feasibility values\n\nStrings, null and numbers raise an error.");
  await expect(page.getByTestId("eng-task-title")).toHaveValue("Reject non-Boolean feasibility values");
  await page.getByTestId("eng-task-submit").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Added a local task to acme/widgets");
  expect(posted(f, "/engineering/repos/r1/tasks").map((c) => c.body)).toEqual([{ title: "Reject non-Boolean feasibility values", body: "Strings, null and numbers raise an error.", queue: false }]);
  await expect(page.getByTestId("eng-item-t5")).toContainText("local");

  // triage: priority, a prerequisite and a conflict key
  await page.getByTestId("eng-item-t5").locator(".eng-title").click();
  const tri = page.getByTestId("eng-triage-t5");
  await tri.getByTestId("eng-triage-priority").selectOption("high");
  await tri.getByTestId("eng-triage-dep-a").check();
  await tri.getByTestId("eng-triage-conflicts").fill("migrations, migrations , schema");
  await tri.getByTestId("eng-triage-save").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved triage");
  expect(posted(f, "/engineering/items/t5/edit").map((c) => c.body)).toEqual([{ priority: "high", depends_on: ["a"], conflicts: ["migrations", "schema"] }]);
  await expect(page.getByTestId("eng-item-t5")).toContainText("apart: migrations, schema");
});

test("Engineering triage refuses a dependency cycle; bulk priority keeps the order fields", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo()],
    items: [item({ id: "a", number: 1, title: "First", depends_on: ["b"], conflicts: ["k"] }), item({ id: "b", number: 2, title: "Second" })],
  });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-item-b").locator(".eng-title").click();
  await page.getByTestId("eng-triage-b").getByTestId("eng-triage-dep-a").check();
  await expect(page.getByTestId("eng-triage-b").getByRole("alert")).toContainText("cycle");
  await expect(page.getByTestId("eng-triage-save")).toBeDisabled();

  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("eng-bulk-priority").selectOption("low");
  await expect(page.getByTestId("triage-run")).toHaveText("Suggest triage (2)");
  await expect(page.getByTestId("eng-notice")).toContainText("Set low priority on 2 items");
  expect(posted(f, "/engineering/items/a/edit")[0].body).toEqual({ priority: "low", depends_on: ["b"], conflicts: ["k"] });
});

async function studio(page: Page) {
  await page.route("**/api/v1/studio/stores**", async (route) => {
    const path = new URL(route.request().url()).pathname;
    const stores = ["personal", "other"].map(name => ({ name, exists: true, ready: true, default: name === "personal" }));
    if (path.endsWith("/stores")) return route.fulfill({ json: { default: "personal", stores } });
    if (path.endsWith("/projects")) return route.fulfill({ json: { projects: [path.includes("/personal/")
      ? { project: "proj1", name: "Widgets" } : { project: "old", name: "Previous" }] } });
    if (path.endsWith("/catalog")) return route.fulfill({ json: { definitions: [] } });
    if (path.endsWith("/task-forces")) {
      const forces = ["First", "Bug squad"].map((name, i) => ({ id: `force${i}`, name, version: 1, manager: "eng", pools: [],
        concurrency: 2, budget: 8, maxTasks: 8, maxAttempts: 2, review: false, failFast: false }));
      return route.fulfill({ json: { roles: [], workflows: [], templates: [], forces, generation: 1 } });
    }
    return route.fulfill({ json: { missions: [] } });
  });
}

test("Engineering teams: choose a Studio team, guard unsaved changes and open the right workspace, project and force", async ({ page }) => {
  await studio(page);
  const f = await fake(page, {
    repos: [repo()],
    teams: [{ project_id: "proj1", team_id: "force1", name: "Bug squad", description: "Implementer and QA", provider: "local", project_name: "Widgets" }],
  });
  await login(page);
  await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-section").selectOption("projects");
  await page.getByTestId("as-store").selectOption("other");
  await page.getByTestId("as-picker-project").selectOption("old");
  await page.getByTestId("as-tab-forces").click();
  await page.getByTestId("tf-force-name").fill("Unsaved force");
  await expect(page.getByTestId("tf-dirty")).toBeVisible();
  await open(page);
  await expect(page.getByTestId("eng-attention")).toContainText("acme/widgets has no team");
  await page.getByTestId("eng-nav-teams").click();
  await expect(page.getByTestId("eng-team-save-r1")).toBeDisabled();
  expect(f.reads).not.toContain("/engineering/projects");
  await page.getByTestId("eng-team-select-r1").selectOption({ label: "Bug squad · Widgets · local" });
  await page.getByTestId("eng-team-save-r1").click();
  await expect(page.getByTestId("eng-notice")).toContainText("now works with Bug squad");
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body)).toEqual([{ project_id: "proj1", team_id: "force1" }]);
  await page.getByTestId("eng-team-design-r1").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "old");
  await expect(page.getByTestId("tf-force-name")).toHaveValue("Unsaved force");
  await open(page, "teams");
  await page.getByRole("button", { name: "Open in Studio" }).click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-store", "personal");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "proj1");
  await expect(page.getByTestId("tf-force-name")).toHaveValue("Bug squad");
  await expect(page.getByTestId("view-agentstudio")).toBeVisible();
  await expect(page.getByTestId("activity-agentstudio")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("activity-engineering").click();
  await expect(page.getByTestId("eng-team-r1")).toBeVisible();
});

test("Engineering missions and pull requests: evidence, publish and merge after confirmations, revision feedback", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo({ project_id: "p", team_id: "t" })],
    teams: [{ project_id: "p", team_id: "t", name: "Fixers", description: "" }],
    items: [
      item({ id: "v", number: 21, title: "Verified fix", status: "verified", attempt: 1, mission_id: "m-1", commit: "abcdef1234567", branch: "eng/21", evidence: "pytest -q: 14 passed" }),
      item({ id: "x", number: 22, title: "Broken one", status: "failed", attempt: 1, detail: "QA: test_rank failed" }),
      item({ id: "p", number: 23, title: "In review", status: "held", held_from: "review", pr_number: 9, pr_state: "open", pr_url: "https://github.com/acme/widgets/pull/9", ci: "passed", published_sha: "1111111", commit: "1111111", head_sha: "2222222" }),
    ],
  });
  await login(page);
  await open(page, "missions");
  await page.getByTestId("eng-evidence-v").locator("summary").click();
  await expect(page.getByTestId("eng-evidence-v")).toContainText("14 passed");
  await expect(page.getByTestId("eng-mission-x")).toContainText("QA: test_rank failed");
  await page.getByTestId("eng-retry-x").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("attempt 2 of 3");
  await page.getByTestId("confirm-ok").click();
  await expect.poll(() => posted(f, "/engineering/items/x/retry").length).toBe(1);

  await page.getByTestId("eng-nav-prs").click();
  await page.getByTestId("eng-publish-v").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("eng/21");
  await expect(page.getByTestId("confirm-dialog")).toContainText("pytest -q: 14 passed");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-v")).toContainText("#77");

  const pr = page.getByTestId("eng-pr-p");
  await expect(pr).toContainText("head changed since publication");
  await expect(page.getByTestId("eng-merge-p")).toHaveCount(0);
  expect(posted(f, "/engineering/items/p/merge")).toEqual([]);

  await page.getByTestId("eng-revise-open-p").click();
  await expect(page.getByTestId("eng-revise-submit-p")).toBeDisabled();
  await page.getByTestId("eng-revise-text-p").fill("Rename the flag to strict_bool.");
  f.fail.set("POST /engineering/items/p/revise", { status: 409, message: "the PR head moved" });
  await page.getByTestId("eng-revise-submit-p").click();
  await expect(page.getByTestId("eng-notice")).toContainText("the PR head moved");
  await expect(page.getByTestId("eng-revise-text-p")).toHaveValue("Rename the flag to strict_bool.");
  f.fail.clear();
  await page.getByTestId("eng-revise-submit-p").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Asked for a revision");
  expect(posted(f, "/engineering/items/p/revise").map((c) => c.body)).toEqual([{ feedback: "Rename the flag to strict_bool." }, { feedback: "Rename the flag to strict_bool." }]);
});

test("Engineering automation: a wider policy asks first, limits are checked, pause and resume; analytics count the items", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo()],
    items: [item({ id: "m1", status: "merged", attempt: 1 }), item({ id: "m2", status: "merged", attempt: 3 }), item({ id: "f1", status: "failed", attempt: 3 }), item({ id: "q1", status: "queued" })],
  });
  await login(page);
  await open(page, "automation");
  const card = page.getByTestId("eng-auto-r1");
  await page.getByTestId("eng-concurrency-r1").fill("0");
  await expect(card).toContainText("1 to 16");
  await expect(page.getByTestId("eng-auto-save-r1")).toBeDisabled();
  await page.getByTestId("eng-concurrency-r1").fill("2");
  await page.getByTestId("eng-mode-r1-automatic").check();
  await page.getByTestId("eng-labels-r1").fill("bug, good first issue");
  await page.getByTestId("eng-auto-save-r1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("without you");
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toEqual([]);
  await page.getByTestId("eng-auto-save-r1").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved the automation");
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body)).toEqual([{ mode: "automatic", concurrency: 2, labels: ["bug", "good first issue"] }]);
  await expect(page.getByTestId("eng-auto-save-r1")).toBeDisabled();

  await page.getByTestId("eng-pause-r1").click();
  await expect(card).toContainText("paused");
  await page.getByTestId("eng-pause-r1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("1 queued item may start");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pause-r1")).toHaveText("Pause");
  expect(posted(f, "/engineering/repos/r1").slice(1).map((c) => c.body)).toEqual([{ paused: true }, { paused: false }]);

  await page.getByTestId("eng-nav-analytics").click();
  await expect(page.getByTestId("eng-merge-rate")).toHaveText("67%");
  await expect(page.getByTestId("eng-analytics")).toContainText("unknown");
});

test("Engineering at a narrow width: the sections scroll in a row and the backlog becomes cards", async ({ page }) => {
  await fake(page, { repos: [repo()], items: [item({ id: "a", title: "A long title that has to wrap on a narrow screen without overflowing" })] });
  await page.setViewportSize({ width: 1000, height: 800 });
  await login(page);
  await open(page, "backlog");
  await page.setViewportSize({ width: 620, height: 800 });
  const nav = page.locator(".eng-nav");
  await expect.poll(() => nav.evaluate((n) => getComputedStyle(n).flexDirection)).toBe("row");
  await expect(page.locator(".eng-backlog thead")).toBeHidden();
  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("triage-run")).toBeVisible();
  const overflow = await page.locator(".eng-main").evaluate((m) => m.scrollWidth - m.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await page.getByTestId("eng-nav-analytics").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("eng-nav-analytics")).toHaveAttribute("aria-current", "page");
});

test("Engineering AI triage: one repository, at most forty, titles and explicit application", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo(), repo({ id: "r2", slug: "acme/tools" })],
    items: [...Array.from({ length: 41 }, (_, n) => item({ id: `a${n}`, number: n + 1, title: `Task ${n}` })), item({ repo_id: "r2" })],
    suggestions: [{ id: "a0", priority: "high", depends_on: ["a1"], conflicts: ["schema"], category: "bug", complexity: "small", duplicate_of: "a2", reason: "Regression" }],
  });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await expect(page.getByTestId("eng-backlog")).toContainText("one repository for AI triage");
  await page.getByTestId("eng-repo-filter").selectOption("r1");
  await expect(page.getByTestId("eng-backlog")).toContainText("at most 40");
  await expect(page.getByTestId("triage-run")).toHaveCount(0);
  await page.getByTestId("eng-select-all").uncheck();
  for (const id of ["a0", "a1", "a2"]) await page.getByTestId(`eng-item-${id}`).getByRole("checkbox").check();
  await page.getByTestId("triage-run").click();
  expect(f.calls).toEqual([]);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("triage-list")).toContainText("Depends on: Task 1");
  await expect(page.getByTestId("triage-duplicate")).toContainText("Task 2");
  expect(f.calls).toEqual([{ method: "POST", path: "/engineering/repos/r1/triage", body: { ids: ["a0", "a1", "a2"] } }]);
  await page.getByTestId("triage-apply").click();
  await expect(page.getByTestId("eng-item-a0")).toContainText("apart: schema");
  await expect(page.getByTestId("eng-item-a0")).toContainText("after #2");
  expect(posted(f, "/engineering/items/a0/edit")[0].body).toEqual({ priority: "high", depends_on: ["a1"], conflicts: ["schema"] });
});

test("Engineering dispatch groups repositories and reports skips; removal handles cancellation and busy state", async ({ page }) => {
  const f = await fake(page, { repos: [repo(), repo({ id: "r2", slug: "acme/tools" })],
    items: [item(), item({ id: "skip", number: 2 }), item({ id: "other", repo_id: "r2" })],
    skipped: [{ id: "skip", code: "ITEM_BUSY", message: "Already launching" }] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-select-all").check();
  await page.getByTestId("eng-bulk-queue").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Queued 2 of 3. #2: Already launching");
  expect(f.calls.map((c) => [c.path, c.body.ids])).toEqual([["/engineering/repos/r1/dispatch", ["i1", "skip"]], ["/engineering/repos/r2/dispatch", ["other"]]]);
  await page.getByTestId("eng-nav-repos").click();
  const remove = page.getByTestId("eng-repo-r1").getByRole("button", { name: "Remove repository" });
  await remove.click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("local tasks");
  await page.getByTestId("confirm-cancel").click();
  expect(f.calls).toHaveLength(2);
  f.fail.set("DELETE /engineering/repos/r1", { status: 409, message: "GitHub action in progress" });
  await remove.click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("GitHub action in progress");
  f.fail.clear();
  await remove.click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-repo-r1")).toHaveCount(0);
  await expect(page.getByTestId("eng-repo-r2")).toBeVisible();
});

test("Engineering PRs: draft readiness, queued merge, GitHub intent and release before republishing", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], queueMerge: true, items: [
    item({ status: "review", pr_number: 4, pr_state: "draft", ci: "passed", approved: true, pr_base: "main" }),
    item({ id: "lock", status: "verified", branch: "fix", intent: "publish" }),
    item({ id: "held", status: "held", held_from: "verified", branch: "work", pr_number: 7, pr_state: "open", attempt: 3, detail: "Publishing was interrupted" }),
    item({ id: "conflict", status: "review", pr_state: "conflict", pr_number: 8, ci: "failed" }),
  ] });
  await login(page);
  await open(page, "prs");
  await expect(page.getByTestId("eng-merge-conflict")).toHaveCount(0);
  await expect(page.getByTestId("eng-ready-conflict")).toHaveCount(0);
  await expect(page.getByTestId("eng-pr-conflict")).toContainText("CI failed");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await page.getByTestId("eng-ready-i1").click();
  await expect(page.getByTestId("confirm-ok")).toHaveText("Mark ready for review");
  await page.getByTestId("confirm-ok").click();
  await page.getByTestId("eng-merge-i1").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("merge into main");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("Merge pending");
  await expect(page.getByTestId("eng-pr-i1")).toContainText("not approved");
  await expect(page.getByTestId("eng-merge-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-revise-open-i1")).toHaveCount(0);
  await expect(page.getByTestId("eng-refresh-i1")).toBeVisible();
  await expect(page.getByTestId("eng-pr-i1")).toContainText("In review");
  await expect(page.getByTestId("eng-pr-lock")).toContainText("Publish in progress or interrupted");
  await expect(page.getByTestId("eng-publish-lock")).toHaveCount(0);
  await expect(page.getByTestId("eng-pr-held")).toContainText("Check GitHub");
  await expect(page.getByTestId("eng-queue-held")).toHaveText("Release");
  await page.getByTestId("eng-queue-held").click();
  await page.getByTestId("confirm-ok").click();
  await page.getByTestId("eng-publish-held").click();
  await expect(page.getByTestId("confirm-ok")).toHaveText("Update PR");
  await expect(page.getByTestId("confirm-dialog")).toContainText("replace an edited PR title and body and return the PR to draft");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-held")).toContainText("CI pending");
  await expect(page.getByTestId("eng-pr-held")).toContainText("draft");
  expect(f.calls.map((c) => c.path)).toEqual(["/engineering/items/i1/ready", "/engineering/items/i1/merge", "/engineering/items/held/queue", "/engineering/items/held/publish"]);
});

test("Engineering item actions respect branches, holds, closed PRs and exhausted attempts", async ({ page }) => {
  await fake(page, { repos: [repo()], items: [
    item({ status: "closed" }), item({ id: "fail", status: "failed", branch: "fix", attempt: 1 }),
    item({ id: "stop", status: "held", held_from: "failed", pr_number: 3, pr_state: "closed" }),
    item({ id: "spent", status: "failed", attempt: 3, branch: "spent" }),
    item({ id: "missing", status: "verified", attempt: 1 }), item({ id: "run", status: "running", mission_id: "m1" }),
    item({ id: "review", status: "review", pr_number: 9, pr_state: "open", ci: "unknown" }),
  ] });
  await login(page);
  await open(page, "backlog");
  await page.getByTestId("eng-filter-status").selectOption("all");
  for (const action of ["queue-i1", "queue-fail", "retry-stop", "hold-missing", "hold-review"]) await expect(page.getByTestId(`eng-${action}`)).toBeVisible();
  await page.getByTestId("eng-item-i1").locator(".eng-title").click();
  await expect(page.getByTestId("eng-triage-i1")).toBeVisible();
  await page.getByTestId("eng-nav-missions").click();
  await expect(page.getByTestId("eng-refresh-run")).toBeVisible();
  await expect(page.getByTestId("eng-mission-spent")).toContainText("Attempt limit reached");
  for (const action of ["hold-run", "retry-spent", "queue-spent", "publish-missing"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
  await page.getByTestId("eng-nav-prs").click();
  await expect(page.getByTestId("eng-revise-open-fail")).toBeVisible();
  for (const action of ["revise-open-spent", "revise-open-stop", "merge-review"]) await expect(page.getByTestId(`eng-${action}`)).toHaveCount(0);
});

test("Engineering limits and cumulative modes; lazy mission history and partial usage totals", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item({ attempt: 2, status: "running", missions: [
    { attempt: 1, kind: "run", status: "failed", mission_id: "original", run_key: "a", started_at: "2026-01-01T10:00Z", finished_at: "2026-01-01T11:00Z", detail: "QA found a regression" },
    { attempt: 2, kind: "revision", status: "running", mission_id: "second", run_key: "b", started_at: "2026-01-02T10:00Z", finished_at: "" },
  ] }), item({ id: "opaque", attempt: 1, status: "failed" })], usage: { r1: {
    i1: { tokens: 541, tokens_complete: true, cost_usd: 0.0123, complete: true, reasons: [] },
    opaque: { tokens: null, tokens_complete: false, cost_usd: null, complete: false, reasons: ["CLI reports no counts"] },
  } } });
  await login(page);
  await open(page, "automation");
  const input = page.getByLabel(/Token limit per issue/);
  await expect(page.getByTestId("eng-auto-r1")).toContainText("holds the issue if usage cannot be measured");
  await input.fill("-1");
  await expect(page.getByTestId("eng-auto-save-r1")).toBeDisabled();
  await input.fill("2000");
  await page.getByTestId("eng-mode-r1-automatic").check();
  await page.getByTestId("eng-auto-save-r1").click();
  for (const text of ["Refreshes PR status", "updates PRs", "retries failed runs", "current approval"]) await expect(page.getByTestId("confirm-dialog")).toContainText(text);
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Saved");
  expect(f.calls[0].body).toEqual({ token_limit: 2000, mode: "automatic" });
  const reads = () => f.reads.filter((s) => s.endsWith("/usage")).length;
  expect(reads()).toBe(0);
  await page.getByTestId("eng-nav-missions").click();
  await page.getByText("Attempt history (2)").click();
  const card = page.getByTestId("eng-mission-i1");
  await expect(card).toContainText("QA found a regression");
  await expect(card).toContainText("revision · running · second");
  await expect(card).toContainText("Tokens: 541 · Cost: $0.0123");
  await expect(page.getByTestId("eng-mission-opaque")).toContainText("Tokens: unknown · Cost: unknown");
  await expect(page.getByTestId("eng-mission-opaque")).toContainText("CLI reports no counts");
  f.state.items[0].detail = "Fresh status";
  await page.getByTestId("eng-reload").click();
  await expect(card).toContainText("Fresh status");
  expect(reads()).toBe(1);
  await page.getByTestId("eng-nav-analytics").click();
  await expect(page.getByTestId("eng-analytics")).toContainText("$0.0123 (partial)");
  await expect(page.getByTestId("eng-analytics")).toContainText("541 (partial)");
  f.state.usage.r1.opaque = { tokens: 9, tokens_complete: true, cost_usd: 0, complete: true, reasons: [] };
  await page.getByRole("button", { name: "Refresh usage" }).click();
  await expect(page.getByTestId("eng-analytics")).toContainText("550");
  await expect(page.getByTestId("eng-analytics")).not.toContainText("partial");
});

test("Engineering creates and assigns simulated and live Studio teams", async ({ page }) => {
  const f = await fake(page, { repos: [repo()], items: [item(), item({ id: "retry", number: 2, status: "failed", attempt: 1 })], options: { projects: [{ project_id: "p", name: "Widgets" }], live_enabled: true, providers: ["local", "other"] } });
  await login(page);
  await open(page, "teams");
  const create = page.getByRole("button", { name: "Create a ready-made team" });
  await create.click();
  await expect(page.getByTestId("eng-team-r1")).toContainText("replies are simulated");
  await page.getByLabel("Team name").fill("Practice");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("p::team0");
  await expect(page.getByTestId("eng-team-select-r1").locator("option:checked")).toHaveText("Practice · Widgets · Rehearsal (simulated)");
  await page.getByTestId("eng-nav-repos").click();
  await expect(page.getByTestId("eng-team-link-r1")).toHaveText("Practice · Widgets · Rehearsal (simulated)");
  await page.getByTestId("eng-nav-backlog").click();
  await page.getByTestId("eng-select-all").check();
  for (const action of ["queue-i1", "retry-retry", "bulk-queue"]) {
    await page.getByTestId(`eng-${action}`).click();
    await expect(page.getByTestId("confirm-dialog")).toContainText("changes no code, so this run cannot produce a verified commit or a PR");
    await page.getByTestId("confirm-cancel").click();
  }
  await page.getByTestId("eng-nav-teams").click();
  expect(f.calls.map((c) => c.body)).toEqual([{ project_id: "p", name: "Practice" }, { project_id: "p", team_id: "team0" }]);
  await create.click();
  await page.getByLabel("Team type").selectOption("live");
  const provider = page.getByTestId("eng-team-r1").getByRole("combobox", { name: "Provider" });
  await expect(provider).toBeVisible();
  await provider.selectOption("other");
  await page.getByTestId("eng-team-r1").getByRole("textbox", { name: "Model" }).fill("fast");
  await page.getByRole("button", { name: "Create and use team" }).click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("send issue text and code to other");
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-team-select-r1")).toHaveValue("p::team1");
  await expect(page.getByTestId("eng-team-select-r1").locator("option:checked")).toHaveText("Engineering issues · Widgets · other");
  expect(f.calls.slice(2).map((c) => c.body)).toEqual([{ project_id: "p", provider: "other", model: "fast" }, { project_id: "p", team_id: "team1" }]);
});
