/** Exercise the real Engineering endpoints. The e2e host serves GitHub sign-in locally. */
import { expect, test, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { TOKEN } from "./agentstudio_helpers";

async function engineering(page: Page) {
  await expect(page.getByTestId("account-menu")).toBeVisible();
  const response = page.waitForResponse(/\/api\/v1\/engineering$/);
  await page.getByTestId("activity-engineering").click();
  return response;
}

// Keep layout writes local to this page. All Engineering and Studio routes are real.
test.beforeEach(async ({ page }) => {
  const state = {};
  await page.route("**/api/v1/ui-state**", route => {
    if (route.request().method() === "PUT") Object.assign(state, route.request().postDataJSON().state);
    return route.fulfill({ json: { state } });
  });
});

test("Engineering provisions a Studio rehearsal, validates dependencies and reports mixed dispatch", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-github").click();
  await expect(page.getByTestId("account-menu")).toBeVisible();
  const { csrf_token } = await (await page.request.get("/api/v1/bootstrap")).json();
  const headers = { "X-CSRF-Token": csrf_token, Origin: new URL(page.url()).origin };
  const post = async (path: string, data: object) => {
    const r = await page.request.post(`/api/v1${path}`, { headers, data });
    expect(r.ok(), await r.text()).toBeTruthy();
    return r.json();
  };
  const store = "/studio/stores/default";
  const api = "/engineering";
  const path = mkdtempSync(join(tmpdir(), "eng-rehearsal-"));
  const slug = `e2e-user/${path.split("/").pop()}`;
  let project = "", rid = "";
  const items = async () => (await (await page.request.get(`/api/v1${api}`)).json()).items.filter((i: {repo_id: string}) => i.repo_id === rid);
  try {
    expect((await post(`${store}/init`, { requestId: randomUUID() })).ready).toBe(true);
    project = (await post(`${store}/projects`, { name: `Rehearsal ${randomUUID()}`, requestId: randomUUID() })).project;
    const team = await post(`${api}/teams`, { project_id: project, name: `Team ${randomUUID()}` });
    expect(team).toMatchObject({ project_id: project, rehearsal: true, provider: "" });
    const git = (...args: string[]) => execFileSync("git", ["-C", path, ...args]);
    git("init", "-q", "-b", "main");
    git("-c", "user.name=Owner", "-c", "user.email=owner@example.org", "commit", "-q", "--allow-empty", "-m", "Initial");
    // The temporary checkout serves its own main via upload-pack. No ssh client or network.
    git("config", "core.sshCommand", "sh -c 'exec git upload-pack .'");
    git("config", "ssh.variant", "simple");
    git("remote", "add", "origin", `git@github.com:${slug}.git`);
    rid = (await post(`${api}/repos`, { slug, path, base: "main" })).id;
    const repo = `${api}/repos/${rid}`;
    await post(repo, { project_id: project, team_id: team.team_id, max_attempts: 1, paused: true });
    const a = await post(`${repo}/tasks`, { title: "Rehearse", queue: true });
    const b = await post(`${repo}/tasks`, { title: "Wait for rehearsal", queue: false });
    expect(a.actions).toEqual(["hold", "edit"]);
    expect(b.actions).toEqual(["queue", "hold", "edit"]);
    for (const row of [a, b]) expect(row).toMatchObject({ attempts_left: 1, observation: "", observation_data: {}, revision_instructions: "", candidates: [], feedback_oversized: 0 });
    await post(`${api}/items/${b.id}/edit`, { depends_on: [a.id], conflicts: ["schema"] });
    expect(await post(`${api}/items/${b.id}/edit`, { priority: "high" })).toMatchObject({ depends_on: [a.id], conflicts: ["schema"] });
    const cycle = await page.request.post(`/api/v1${api}/items/${a.id}/edit`, { headers, data: { depends_on: [b.id] } });
    expect(cycle.status()).toBe(409);
    expect((await cycle.json()).error.code).toBe("DEPENDENCY_CYCLE");
    await post(repo, { paused: false });
    await expect.poll(async () => (await items()).find((i: {id: string}) => i.id === a.id), { timeout: 65000 }).toMatchObject({ attempt: 1, attempts_left: 0, status: "failed", actions: ["hold", "edit"] });
    await post(repo, { paused: true });
    expect(await post(`${repo}/dispatch`, { ids: [a.id, b.id], observation: {} })).toEqual({ queued: [b.id], released: [], merged: [],
      statuses: { [a.id]: "failed", [b.id]: "queued" }, skipped: [{ id: a.id, code: "ATTEMPTS_EXHAUSTED", message: "all 1 attempts are used (1 made)" }] });
  } finally {
    try {
      if (rid) {
        await expect.poll(async () => (await items()).some((i: {status: string}) => i.status === "running"), { timeout: 15000 }).toBe(false);
        expect((await page.request.delete(`/api/v1${api}/repos/${rid}`, { headers })).ok()).toBeTruthy();
      }
    } finally {
      rmSync(path, { recursive: true, force: true });
      if (project) await post(`${store}/projects/${project}/remove`, { confirm: project });
    }
  }
});

test("Engineering denies an access-token session and explains owner sign-in", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  expect((await engineering(page)).status()).toBe(403);
  await expect(page.getByTestId("eng-load-error")).toContainText("Sign in with GitHub as the server's owner");
});

test("Engineering owner connects a checkout, edits, queues and holds a local task, reads usage and removes it", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("login-github").click();
  expect((await engineering(page)).status()).toBe(200);
  const path = mkdtempSync(join(tmpdir(), "engineering-"));
  const slug = `e2e-user/${path.split("/").pop()}`;
  const id = (name: string) => page.getByTestId(`eng-${name}`);
  const api = "/api/v1/engineering";
  try {
    execFileSync("git", ["init", "-q", "-b", "main", path]);
    execFileSync("git", ["-C", path, "-c", "user.name=Owner", "-c", "user.email=owner@example.org", "commit", "-q", "--allow-empty", "-m", "Initial"]);
    await id("nav-repos").click();
    await expect(id("repos")).toBeVisible();
    if (await id("connect-open").isVisible()) await id("connect-open").click();
    await id("connect-slug").fill(slug);
    await id("connect-path").fill(path);
    await id("connect-submit").click();
    const created = page.waitForResponse(`**${api}/repos`);
    await page.getByTestId("confirm-ok").click();
    const { id: rid } = await (await created).json();
    await expect(id(`repo-${rid}`)).toContainText(slug);
    const { csrf_token } = await (await page.request.get("/api/v1/bootstrap")).json();
    const invalid = await page.request.post(`${api}/repos/${rid}`, {
      headers: { "X-CSRF-Token": csrf_token, Origin: new URL(page.url()).origin }, data: { team_id: "missing-project" },
    });
    expect(invalid.status()).toBe(400);
    expect((await invalid.json()).error).toMatchObject({ code: "VALIDATION_ERROR", message: "A team requires its project" });
    // Keep the scheduler from claiming the item between Queue and Hold.
    await id("nav-automation").click();
    await id(`pause-${rid}`).click();
    await expect(id(`pause-${rid}`)).toHaveText("Resume");
    await id("nav-backlog").click();
    await id("task-open").click();
    await id("task-repo").selectOption(rid);
    await id("task-text").fill(`Check ${slug}\nOnly in this checkout.`);
    const added = page.waitForResponse(`**${api}/repos/${rid}/tasks`);
    await id("task-submit").click();
    const task = await (await added).json();
    expect(task).toMatchObject({ launching: false, publication_pending: false, abandoned_prs: [], reason_code: "", issue_closed: false, feedback_omitted: 0 });
    expect(task.actions).toEqual(["queue", "hold", "edit"]);
    expect(task.marker).toContain(task.id);
    const iid = task.id;
    const invalidChoice = await page.request.post(`${api}/items/${iid}/refresh`, {
      headers: { "X-CSRF-Token": csrf_token, Origin: new URL(page.url()).origin }, data: { pr_number: 1 },
    });
    expect(invalidChoice.status()).toBe(409);
    expect((await invalidChoice.json()).error).toMatchObject({ code: "BAD_STATUS", message: "Choose a positive PR number only when refreshing an unidentified publication" });
    await expect(id(`pr-number-${iid}`)).toHaveCount(0);
    const row = id(`item-${iid}`);
    await row.locator(".eng-title").click();
    await id("triage-priority").selectOption("high");
    await id("triage-conflicts").fill("schema");
    await id("triage-save").click();
    await expect(row).toContainText("apart: schema");
    await expect(row).toContainText("high");
    await id(`queue-${iid}`).click();
    await page.getByTestId("confirm-ok").click();
    await expect(row).toContainText("Queued");
    const held = page.waitForResponse(`**${api}/items/${iid}/hold`);
    await id(`hold-${iid}`).click();
    expect(await (await held).json()).toMatchObject({ reason_code: "owner_hold", actions: ["queue", "edit"], issue_closed: false, feedback_omitted: 0 });
    await expect(row).toContainText("Held by you");
    await expect(row).toContainText("Held");
    const usage = page.waitForResponse(`**${api}/repos/${rid}/usage`);
    await id("nav-analytics").click();
    expect(await (await usage).json()).toHaveProperty("items");
    await id("nav-repos").click();
    // validate_checkout reads local Git configuration only. No remote fetch or GitHub call.
    const replacement = join(path, "second");
    execFileSync("git", ["init", "-q", "-b", "main", replacement]);
    await id(`replace-${rid}`).click();
    await id(`replace-path-${rid}`).fill(replacement);
    const refused = page.waitForResponse(`**${api}/repos/${rid}/replace-checkout`);
    await id(`replace-save-${rid}`).click();
    expect((await (await refused).json()).error.code).toBe("ENG_GH_REMOTE");
    await expect(id(`replace-error-${rid}`)).toContainText(`no remote of ${replacement} points at github.com/${slug}`);
    execFileSync("git", ["-C", replacement, "remote", "add", "origin", `https://github.com/${slug}.git`]);
    await id(`replace-save-${rid}`).click();
    await expect(id(`repo-${rid}`).locator(".mono").first()).toContainText(`${replacement} · main`);
    await expect(id(`replace-path-${rid}`)).toHaveCount(0);
    await id(`repo-${rid}`).getByText("Remove repository").click();
    await page.getByTestId("confirm-ok").click();
    await expect(id(`repo-${rid}`)).toHaveCount(0);
  } finally {
    try {
      const { repos } = await (await page.request.get(api)).json();
      const remaining = repos.find((r: { slug: string }) => r.slug === slug);
      if (remaining) {
        const { csrf_token } = await (await page.request.get("/api/v1/bootstrap")).json();
        const headers = { "X-CSRF-Token": csrf_token, Origin: new URL(page.url()).origin };
        expect((await page.request.delete(`${api}/repos/${remaining.id}`, { headers })).ok()).toBeTruthy();
      }
    } finally { rmSync(path, { recursive: true, force: true }); }
  }
});
