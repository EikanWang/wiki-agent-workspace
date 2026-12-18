/** Engineering: the owner's top-level workspace from backlog to reviewed change. The Engineering API is answered by
 * a fake held in each test (page.route): no GitHub, agent or Git call happens, and every test makes its own state. */
import { expect, test, Page, Route } from "@playwright/test";

const TOKEN = "test-access-token-0123456789abcdef";
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

type Json = Record<string, any>;
const repo = (over: Json = {}): Json => ({
  id: "r1", slug: "acme/widgets", path: "/srv/widgets", base: "main", project_id: "", team_id: "", setup: "", mode: "assisted",
  paused: false, concurrency: 1, max_attempts: 3, labels: [], auto_sync: false, error: "", ...over,
});
const item = (over: Json = {}): Json => ({
  id: "i1", repo_id: "r1", title: "Fix the widget", body: "", number: 1, url: "https://github.com/acme/widgets/issues/1", labels: [],
  priority: "medium", depends_on: [], conflicts: [], status: "backlog", detail: "", mission_id: "", attempt: 0, commit: "", branch: "",
  base_sha: "", evidence: "", pr_number: null, pr_url: "", pr_state: "", ci: "", feedback: "", head_sha: "", approved: false, ...over,
});

interface Fake { state: Json; calls: { method: string; path: string; body: any }[]; fail: Map<string, { status: number; message: string }> }

/** The Engineering API of one test: GET answers `state`; POSTs are recorded and change it like the server would. */
async function fake(page: Page, state: Json): Promise<Fake> {
  const f: Fake = { state: { repos: [], items: [], teams: [], ...state }, calls: [], fail: new Map() };
  await page.route("**/api/v1/engineering**", async (route: Route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname.replace(/^\/api\/v1/, "");
    const body = req.postDataJSON?.() ?? null;
    if (req.method() !== "GET") f.calls.push({ method: req.method(), path, body });
    const failure = f.fail.get(`${req.method()} ${path}`);
    if (failure) {
      await route.fulfill({ status: failure.status, json: { error: { code: "FAKE", message: failure.message, details: {} } } });
      return;
    }
    if (req.method() === "GET") { await route.fulfill({ json: f.state }); return; }
    let m: RegExpMatchArray | null;
    if (path === "/engineering/repos") f.state.repos.push(repo({ id: `r${f.state.repos.length + 1}`, ...body }));
    else if ((m = path.match(/^\/engineering\/repos\/([^/]+)$/))) Object.assign(f.state.repos.find((r: Json) => r.id === m![1]), body);
    else if ((m = path.match(/^\/engineering\/repos\/([^/]+)\/tasks$/))) f.state.items.push(item({ id: `t${f.state.items.length + 1}`, repo_id: m[1], number: null, url: "", ...body }));
    else if ((m = path.match(/^\/engineering\/items\/([^/]+)\/(\w+)$/))) {
      const it = f.state.items.find((i: Json) => i.id === m![1]);
      const next: Record<string, string> = { queue: "queued", hold: "held", retry: "queued", publish: "review", merge: "merged" };
      if (m[2] === "edit") Object.assign(it, body);
      else if (m[2] === "revise") Object.assign(it, { status: "queued", feedback: body.feedback });
      else if (m[2] === "publish") Object.assign(it, { status: "review", pr_number: 77, pr_url: "https://github.com/acme/widgets/pull/77", pr_state: "OPEN" });
      else if (next[m[2]]) it.status = next[m[2]];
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
  expect(f.calls.map((c) => c.path).sort()).toEqual(["/engineering/items/a/queue", "/engineering/items/b/queue"]);
  await expect(page.getByTestId("eng-bulk")).toHaveCount(0);

  // a local task from plain words: first line the title, the rest the description
  await page.getByTestId("eng-task-open").click();
  await page.getByTestId("eng-task-text").fill("Reject non-Boolean feasibility values\n\nStrings, null and numbers raise an error.");
  await expect(page.getByTestId("eng-task-title")).toHaveValue("Reject non-Boolean feasibility values");
  await page.getByTestId("eng-task-submit").click();
  await expect(page.getByTestId("eng-notice")).toContainText("Added a local task to acme/widgets");
  expect(posted(f, "/engineering/repos/r1/tasks").map((c) => c.body)).toEqual([{ title: "Reject non-Boolean feasibility values", body: "Strings, null and numbers raise an error." }]);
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
  await expect(page.getByTestId("eng-notice")).toContainText("Set low priority on 2 items");
  expect(posted(f, "/engineering/items/a/edit")[0].body).toEqual({ priority: "low", depends_on: ["b"], conflicts: ["k"] });
});

test("Engineering teams: choose a Studio team for a repository and open it in the designer", async ({ page }) => {
  const f = await fake(page, {
    repos: [repo()],
    teams: [{ project_id: "proj1", team_id: "force1", name: "Bug squad", description: "Implementer and QA" }],
  });
  await login(page);
  await open(page);
  await expect(page.getByTestId("eng-attention")).toContainText("acme/widgets has no team");
  await page.getByTestId("eng-nav-teams").click();
  await expect(page.getByTestId("eng-team-save-r1")).toBeDisabled();
  await page.getByTestId("eng-team-select-r1").selectOption({ label: "Bug squad" });
  await page.getByTestId("eng-team-save-r1").click();
  await expect(page.getByTestId("eng-notice")).toContainText("now works with Bug squad");
  expect(posted(f, "/engineering/repos/r1").map((c) => c.body)).toEqual([{ project_id: "proj1", team_id: "force1" }]);
  await page.getByTestId("eng-team-design-r1").click();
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
      item({ id: "p", number: 23, title: "In review", status: "review", pr_number: 9, pr_url: "https://github.com/acme/widgets/pull/9", ci: "SUCCESS", approved: true, commit: "1111111", head_sha: "2222222" }),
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
  await page.getByTestId("confirm-ok").click();
  await expect(page.getByTestId("eng-pr-v")).toContainText("#77");

  const pr = page.getByTestId("eng-pr-p");
  await expect(pr).toContainText("head changed since verification");
  await page.getByTestId("eng-merge-p").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText("the head is not the verified commit");
  await page.getByTestId("confirm-cancel").click();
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
  await expect(card).toContainText("1 to 32");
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
  const overflow = await page.locator(".eng-main").evaluate((m) => m.scrollWidth - m.clientWidth);
  expect(overflow).toBeLessThanOrEqual(1);
  await page.getByTestId("eng-nav-analytics").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("eng-nav-analytics")).toHaveAttribute("aria-current", "page");
});
