/** Agent preferences (Account → Agent preferences…): the global layer is the default agent and model, features and
 * projects override single fields, a model is saved with the agent it is for, a team keeps each agent's own agent
 * unless one is applied to all of them, and everything survives a reload. */
import { expect, test as base, Page } from "@playwright/test";
import * as cp from "child_process";
import { randomUUID } from "crypto";
import * as fs from "fs";
import * as os from "os";
import * as path from "path";

const E2E_URL = new URL(process.env.WAW_E2E_URL || "http://127.0.0.1:8799");
const E2E_PORT = E2E_URL.port || "80";

/** `guide()` opens a document of this test alone (other tests on the server discuss the shared guide, whose last
 * open discussion is restored when it is opened): it has no discussion, so its ask box is shown and stays. Its app
 * history (discussions, jobs, reading state) is deleted afterwards, once the page is gone and its agent turns ended,
 * then the file. (The document's row stays, like that of any deleted file, with nothing in it: only GET /documents
 * lists it, under this test's own path; Recent and Chats leave it out.) */
const ACTIVE_JOB = ["queued", "running", "waiting_provider_permission"];
const test = base.extend<{ guide: () => Promise<string> }>({
  guide: async ({ page }, use) => {
    const ws = fs.readFileSync(`/tmp/waw-e2e-workspace-${E2E_PORT}`, "utf-8").trim();
    const name = `prefs-${randomUUID().slice(0, 8)}`;
    const rel = `docs/${name}.md`;
    const file = path.join(ws, rel);
    let docId: string | null = null;
    // the page's own requests about the document (e.g. the reading position it saves when it is hidden)
    const pending = new Set<import("@playwright/test").Request>();
    const track = (r: import("@playwright/test").Request) => { if (docId && r.url().includes(`/documents/${docId}/`)) pending.add(r); };
    const settle = (r: import("@playwright/test").Request) => { pending.delete(r); };
    const ctx = page.context();
    ctx.on("request", track);
    ctx.on("requestfinished", settle);
    ctx.on("requestfailed", settle);
    // (page.request: works once the page has left the app, and is not routed by the test)
    const api = async (method: string, p: string) => {
      const csrf = (await (await page.request.get("/api/v1/bootstrap")).json()).csrf_token;
      const r = await page.request.fetch(`/api/v1${p}`, { method, headers: { "X-CSRF-Token": csrf, Origin: E2E_URL.origin } });
      return { status: r.status(), body: await r.json().catch(() => null) };
    };
    try {
      await use(async () => {
        expect(docId, "guide() opens one document per test").toBeNull();
        fs.writeFileSync(file, `# Guide ${name}\n\nAgent preferences are asked about here.\n`);
        await page.getByTestId("tree-refresh").click();
        const item = page.getByTestId(`tree-file-${rel}`);
        if (!(await page.getByTestId("tree-file-docs/guide.md").isVisible())) await page.locator(".tree-row.dir", { hasText: "docs" }).locator(".chev").click();
        await expect(item).toBeVisible();
        const opened = page.waitForResponse((r) => r.request().method() === "GET" && new URL(r.url()).pathname.endsWith("/documents/open") && new URL(r.url()).searchParams.get("path") === rel);
        await item.click();
        const res = await opened;
        expect(res.ok()).toBe(true);
        docId = (await res.json()).document_id as string;
        expect(docId).toBeTruthy();
        await expect(page.getByTestId("markdown-body").locator("h1")).toHaveText(`Guide ${name}`);
        const panel = page.getByTestId("discussion-panel");
        await expect(panel.getByTestId("thread-back")).toHaveCount(0);
        await expect(panel.getByTestId("thread-item")).toHaveCount(0);
        await expect(panel.getByTestId("ask-document")).toBeVisible();
        return name;
      });
      if (docId) {
        const id = docId;
        // leaving the app makes it save the reading position (pagehide): that lands before the history goes
        await page.goto("about:blank");
        await expect.poll(() => pending.size).toBe(0);
        // an agent turn still running keeps the history (DOCUMENT_BUSY): wait until every job of it has ended
        await expect.poll(async () => {
          const threads = (await api("GET", `/documents/${id}/threads`)).body.threads as { messages: { job_id: string | null; renderings?: { job_id: string | null }[] }[] }[];
          const jobs = threads.flatMap((t) => t.messages.flatMap((m) => [m.job_id, ...(m.renderings ?? []).map((x) => x.job_id)])).filter((j): j is string => !!j);
          const states = await Promise.all(jobs.map(async (j) => (await api("GET", `/jobs/${j}`)).body.status as string));
          return states.filter((st) => ACTIVE_JOB.includes(st));
        }, { timeout: 30000 }).toEqual([]);
        const del = await api("DELETE", `/documents/${id}/history`);
        expect(del.status, JSON.stringify(del.body)).toBe(200);
        expect((await api("GET", `/documents/${id}/threads`)).body.threads).toEqual([]);
        const recent = (await api("GET", "/recent?include_hidden=true&all=true&limit=500")).body.items as { document_id: string }[];
        expect(recent.map((x) => x.document_id)).not.toContain(id);
      }
    } finally {
      ctx.off("request", track);
      ctx.off("requestfinished", settle);
      ctx.off("requestfailed", settle);
      fs.rmSync(file, { force: true });
    }
  },
});

const TOKEN = "test-access-token-0123456789abcdef";
const FEATURES = ["review", "diff", "discussion"];

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

async function call(page: Page, method: string, path: string, body?: unknown): Promise<{ status: number; body: any }> {
  return page.evaluate(async ({ method, path, body }) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${path}`, {
      method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body),
    });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, { method, path, body });
}

const prefs = async (page: Page, feature: string) => (await call(page, "GET", `/agent-preferences?feature=${feature}`)).body;

async function resetAll(page: Page) {
  for (const feature of FEATURES) {
    expect((await call(page, "PUT", "/agent-preferences", { feature, scope: "feature", config: {} })).status).toBe(200);
    await call(page, "PUT", "/agent-preferences", { feature, scope: "project", config: {} }); // (only with an open project)
  }
  expect((await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "global", config: {} })).status).toBe(200);
}

async function openPrefs(page: Page) {
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-preferences").click();
  const dlg = page.getByTestId("agent-preferences-dialog");
  await expect(dlg).toBeVisible();
  await expect(dlg.getByTestId("agent-pref-edit")).toBeVisible();
  return dlg;
}

async function typeModel(page: Page, id: string) {
  const dlg = page.getByTestId("agent-preferences-dialog");
  await dlg.getByTestId("agent-pref-edit-model").selectOption("__custom");
  await dlg.getByTestId("agent-pref-edit-model-input").fill(id);
}

test.beforeEach(async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  await login(page);
  await resetAll(page);
});
test.afterEach(async ({ page }) => { await resetAll(page).catch(() => undefined); });

test("Agent preferences: the global layer is the default agent and model, and the old dialog stays", async ({ page }) => {
  const dlg = await openPrefs(page);
  await expect(dlg.getByTestId("agent-pref-feature-review")).toBeVisible();
  await expect(dlg.getByTestId("agent-pref-feature-studio")).toBeVisible();
  await dlg.getByTestId("agent-pref-scope-global").click();
  await dlg.getByTestId("agent-pref-edit-provider").selectOption("codex");
  await typeModel(page, "gpt-5");
  await dlg.getByTestId("agent-pref-edit-variant").selectOption("high");
  await expect(dlg.getByTestId("agent-pref-effective-provider")).toHaveAttribute("data-source", "global");
  await dlg.getByTestId("agent-pref-save").click();
  await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
  const d = (await call(page, "GET", "/agent-defaults")).body;
  expect([d.provider, d.model, d.variant]).toEqual(["codex", "gpt-5", "high"]);

  // the existing dialog shows the same default
  await dlg.getByTestId("agent-preferences-close").click();
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-defaults").click();
  const old = page.getByTestId("agent-defaults-dialog");
  await expect(old.getByTestId("agent-defaults-provider")).toHaveValue("codex");
  await expect(old.getByTestId("agent-defaults-model")).toHaveValue("gpt-5");
  await old.getByRole("button", { name: "Cancel" }).click();

  // reset: everything inherits again (the configuration's default agent)
  const again = await openPrefs(page);
  await again.getByTestId("agent-pref-scope-global").click();
  await expect(again.getByTestId("agent-pref-edit-provider")).toHaveValue("codex");
  await again.getByTestId("agent-pref-reset-layer").click();
  await expect.poll(async () => (await call(page, "GET", "/agent-defaults")).body.provider).toBeNull();
  await expect(again.getByTestId("agent-pref-edit-provider")).toHaveValue("__inherit");
});

test("Agent preferences: a feature overrides single fields, a model keeps its agent, sources, reload and inherit", async ({ page }) => {
  expect((await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "global", config: { provider: "codex" } })).status).toBe(200);
  const dlg = await openPrefs(page);
  await dlg.getByTestId("agent-pref-feature-review").click();
  await dlg.getByTestId("agent-pref-scope-feature").click();
  await expect(dlg.getByTestId("agent-pref-effective-provider")).toHaveAttribute("data-source", "global");
  // only a model under the inherited agent: the agent is recorded with it (else the server refuses the model)
  await typeModel(page, "gpt-5-mini");
  await expect(dlg.getByTestId("agent-pref-edit-provider")).toHaveValue("codex");
  await dlg.getByTestId("agent-pref-edit-instructions").fill("Focus on security.");
  await expect(dlg.getByTestId("agent-pref-effective-instructions")).toHaveAttribute("data-source", "feature");
  await dlg.getByTestId("agent-pref-save").click();
  await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
  let p = await prefs(page, "review");
  expect(p.layers.feature).toEqual({ provider: "codex", model: "gpt-5-mini", instructions: "Focus on security." });
  expect(p.effective.model).toBe("gpt-5-mini");
  expect(p.sources.instructions).toBe("feature");
  // other features keep inheriting
  expect((await prefs(page, "diff")).effective.instructions ?? null).toBeNull();

  // persisted: reload, reopen
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const re = await openPrefs(page);
  await re.getByTestId("agent-pref-feature-review").click();
  await expect(re.getByTestId("agent-pref-edit-instructions")).toHaveValue("Focus on security.");
  await expect(re.getByTestId("agent-pref-effective-model")).toHaveAttribute("data-source", "feature");
  await re.getByTestId("agent-layers").locator("summary").click();
  await expect(re.getByTestId("agent-layer-feature")).toContainText("gpt-5-mini");

  // another agent drops the model chosen for the previous one
  await re.getByTestId("agent-pref-edit-provider").selectOption("opencode");
  await expect(re.getByTestId("agent-pref-edit-model")).toHaveValue("__inherit");
  await re.getByTestId("agent-pref-discard").click();
  await expect(re.getByTestId("agent-pref-edit-provider")).toHaveValue("codex");

  // inherit the instructions again: only that field leaves the layer
  await re.getByTestId("agent-pref-edit-instructions-inherit").click();
  await re.getByTestId("agent-pref-save").click();
  await expect.poll(async () => (await prefs(page, "review")).layers.feature).toEqual({ provider: "codex", model: "gpt-5-mini" });

  // a project overrides the feature
  await re.getByTestId("agent-pref-scope-project").click();
  await re.getByTestId("agent-pref-edit-instructions").fill("Project rules.");
  await re.getByTestId("agent-pref-save").click();
  await expect.poll(async () => (await prefs(page, "review")).sources.instructions).toBe("project");
  p = await prefs(page, "review");
  expect(p.effective.instructions).toBe("Project rules.");
  await re.getByTestId("agent-pref-reset-layer").click();
  await expect.poll(async () => (await prefs(page, "review")).layers.project).toEqual({});
});

test("Agent preferences: a team keeps each agent's own agent unless one is applied to all", async ({ page }) => {
  const team = await call(page, "POST", "/agent-systems", { template: "blank", name: `Prefs team ${Date.now()}` });
  expect(team.status).toBe(201);
  try {
    expect((await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "global", config: { provider: "codex", model: "gpt-5" } })).status).toBe(200);
    const dlg = await openPrefs(page);
    await dlg.getByTestId("agent-pref-feature-review").click();
    await dlg.getByTestId("agent-pref-scope-feature").click();
    await dlg.getByTestId("agent-pref-edit-system_id").selectOption(team.body.id);
    await expect(dlg.getByTestId("agent-pref-edit-system-note")).toBeVisible();
    // the app's default agent is not applied to the team's agents; a model needs an agent first
    await expect(dlg.getByTestId("agent-pref-effective-provider")).toHaveAttribute("data-source", "agents");
    await expect(dlg.getByTestId("agent-pref-edit-provider")).toHaveValue("__inherit");
    await expect(dlg.getByTestId("agent-pref-edit-model")).toBeDisabled();
    await dlg.getByTestId("agent-pref-save").click();
    await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
    let p = await prefs(page, "review");
    expect(p.layers.feature).toEqual({ system_id: team.body.id });
    expect(p.effective.system_id).toBe(team.body.id);
    expect(p.effective.team_provider ?? null).toBeNull();
    expect(p.effective.team_model ?? null).toBeNull();
    await expect(dlg.getByTestId("agent-pref-effective")).toHaveAttribute("data-system", "on");
    await expect(dlg.getByTestId("agent-pref-effective-model")).toHaveAttribute("data-value", "");

    // an agent applied to every agent of the team
    await dlg.getByTestId("agent-pref-edit-provider").selectOption("codex");
    await typeModel(page, "gpt-5-mini");
    await expect(dlg.getByTestId("agent-pref-effective-provider")).toHaveAttribute("data-value", "codex");
    await dlg.getByTestId("agent-pref-save").click();
    await expect.poll(async () => (await prefs(page, "review")).effective.team_provider).toBe("codex");
    p = await prefs(page, "review");
    expect(p.effective.team_model).toBe("gpt-5-mini");
    await expect(dlg.getByTestId("agent-pref-effective-provider")).toHaveAttribute("data-source", "feature");

    // a project clears the model for the team's agents (bound to the team's agent): their agent's default
    await dlg.getByTestId("agent-pref-scope-project").click();
    await dlg.getByTestId("agent-pref-edit-model").selectOption("");
    await expect(dlg.getByTestId("agent-pref-effective-model")).toHaveAttribute("data-value", "");
    await expect(dlg.getByTestId("agent-pref-effective-model")).toContainText("codex's default model");
    await dlg.getByTestId("agent-pref-save").click();
    await expect.poll(async () => (await prefs(page, "review")).effective.team_model).toBe("");
    p = await prefs(page, "review");
    expect(p.sources.team_model).toBe("project");
    await dlg.getByTestId("agent-pref-reset-layer").click();
    await expect.poll(async () => (await prefs(page, "review")).effective.team_model).toBe("gpt-5-mini");

    // features no team can do do not offer one
    await dlg.getByTestId("agent-pref-feature-development").click();
    await dlg.getByTestId("agent-pref-scope-feature").click();
    await expect(dlg.getByTestId("agent-pref-edit-system_id")).toHaveCount(0);
  } finally {
    await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "feature", config: {} });
    await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "project", config: {} });
    await call(page, "DELETE", `/agent-systems/${team.body.id}`);
  }
});

test("Agent preferences: a global team keeps the single-agent default and applies nothing to the team's agents", async ({ page }) => {
  const team = await call(page, "POST", "/agent-systems", { template: "blank", name: `Global team ${Date.now()}` });
  expect(team.status).toBe(201);
  try {
    expect((await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "global", config: { provider: "codex", model: "gpt-5" } })).status).toBe(200);
    const dlg = await openPrefs(page);
    await dlg.getByTestId("agent-pref-feature-review").click();
    await dlg.getByTestId("agent-pref-scope-global").click();
    await dlg.getByTestId("agent-pref-edit-system_id").selectOption(team.body.id);
    // the agent and model stay: they are the default of single-agent work
    await expect(dlg.getByTestId("agent-pref-edit-provider")).toHaveValue("codex");
    await expect(dlg.getByTestId("agent-pref-edit-model")).toHaveValue("gpt-5");
    await expect(dlg.getByTestId("agent-pref-edit-system-note")).toContainText("single-agent");
    await expect(dlg.getByTestId("agent-pref-effective-provider")).toHaveAttribute("data-source", "agents");
    await expect(dlg.getByTestId("agent-pref-effective-members")).toContainText("of its design");
    await dlg.getByTestId("agent-pref-save").click();
    await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
    const d = (await call(page, "GET", "/agent-defaults")).body;
    expect([d.provider, d.model]).toEqual(["codex", "gpt-5"]);
    const p = await prefs(page, "review");
    expect(p.effective.system_id).toBe(team.body.id);
    expect(p.effective.team_provider ?? null).toBeNull();
    expect(p.effective.team_model ?? null).toBeNull();
    await expect(dlg.getByTestId("agent-pref-effective-model")).toHaveAttribute("data-value", "");
    // a feature no team answers keeps the single agent
    const dev = await prefs(page, "development");
    expect(dev.effective.system_id ?? null).toBeNull();
    expect([dev.effective.provider, dev.effective.model]).toEqual(["codex", "gpt-5"]);
  } finally {
    await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "global", config: {} });
    await call(page, "DELETE", `/agent-systems/${team.body.id}`);
  }
});

test("Agent preferences: a feature switch never shows the earlier draft, saving locks the navigation", async ({ page }) => {
  const dlg = await openPrefs(page);
  await dlg.getByTestId("agent-pref-feature-review").click();
  await dlg.getByTestId("agent-pref-scope-feature").click();
  await dlg.getByTestId("agent-pref-edit-instructions").fill("Draft for reviews.");
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route(/\/api\/v1\/agent-preferences\?feature=diff/, async (route) => { await held; await route.continue(); });
  await dlg.getByTestId("agent-pref-feature-diff").click();
  // until the diff preferences arrive nothing is editable (not the review draft under the diff name)
  await expect(dlg.getByTestId("agent-preferences-loading")).toBeVisible();
  await expect(dlg.getByTestId("agent-pref-edit")).toHaveCount(0);
  release();
  await expect(dlg.getByTestId("agent-pref-edit-instructions")).toHaveValue("");
  await expect(dlg.getByTestId("agent-pref-save")).toBeDisabled();
  await page.unroute(/\/api\/v1\/agent-preferences\?feature=diff/);

  // a slow save: features and layers cannot be switched meanwhile
  await dlg.getByTestId("agent-pref-edit-instructions").fill("Explain briefly.");
  let done!: () => void;
  const slow = new Promise<void>((r) => { done = r; });
  await page.route("**/api/v1/agent-preferences", async (route) => {
    if (route.request().method() === "PUT") await slow;
    await route.continue();
  });
  await dlg.getByTestId("agent-pref-save").click();
  await expect(dlg.getByTestId("agent-pref-feature-review")).toBeDisabled();
  await expect(dlg.getByTestId("agent-pref-scope-global")).toBeDisabled();
  done();
  await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
  await page.unroute("**/api/v1/agent-preferences");
  await expect(dlg.getByTestId("agent-pref-feature-review")).toBeEnabled();
  expect((await prefs(page, "diff")).layers.feature).toEqual({ instructions: "Explain briefly." });
  expect((await prefs(page, "review")).layers.feature).toEqual({});
});

test("Agent preferences: a new model drops the level chosen for another, the same agent keeps the inherited model", async ({ page }) => {
  await page.route("**/api/v1/providers/codex/models", (route) => route.fulfill({
    json: {
      provider: "codex", variants: ["low"], can_select_model: true, default_model: null, default_variant: null,
      models: [{ id: "m-a", label: "Model A", variants: ["low", "high"] }, { id: "m-b", label: "Model B", variants: ["low", "xhigh"] }],
    },
  }));
  await page.reload(); // (model lists are read once per page)
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const dlg = await openPrefs(page);
  await dlg.getByTestId("agent-pref-feature-review").click();
  await dlg.getByTestId("agent-pref-scope-feature").click();
  await dlg.getByTestId("agent-pref-edit-provider").selectOption("codex");
  await dlg.getByTestId("agent-pref-edit-model").selectOption("m-a");
  await dlg.getByTestId("agent-pref-edit-variant").selectOption("high");
  await dlg.getByTestId("agent-pref-edit-model").selectOption("m-b");
  await expect(dlg.getByTestId("agent-pref-edit-variant")).toHaveValue("__inherit");
  await dlg.getByTestId("agent-pref-save").click();
  await expect.poll(async () => (await prefs(page, "review")).layers.feature).toEqual({ provider: "codex", model: "m-b" });

  // the same agent as below: its model is inherited (no model chosen here drops it)
  await dlg.getByTestId("agent-pref-scope-project").click();
  await dlg.getByTestId("agent-pref-edit-provider").selectOption("codex");
  await expect(dlg.getByTestId("agent-pref-edit-model").locator("option").first()).toHaveText("Inherit: m-b");
  await expect(dlg.getByTestId("agent-pref-effective-model")).toHaveAttribute("data-value", "m-b");
  await dlg.getByTestId("agent-pref-discard").click();
  await dlg.getByTestId("agent-preferences-close").click();

  // the Default agent and model dialog: a level chosen for another model is dropped
  await page.getByTestId("account-menu").click();
  await page.getByTestId("agent-defaults").click();
  const old = page.getByTestId("agent-defaults-dialog");
  await old.getByTestId("agent-defaults-provider").selectOption("codex");
  await old.getByTestId("agent-defaults-model").fill("m-a");
  await old.getByTestId("agent-defaults-variant").selectOption("high");
  await old.getByTestId("agent-defaults-model").fill("m-b");
  await expect(old.getByTestId("agent-defaults-variant")).toHaveValue("");
  await old.getByRole("button", { name: "Cancel" }).click();
});

test("Agent preferences: a project's preferences stay in their workspace", async ({ page }) => {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), "waw-prefs-ws-"));
  cp.execSync("git init -q", { cwd: root });
  const first = ((await call(page, "GET", "/workspaces")).body.workspaces as { id: string; primary: boolean }[]).find((w) => w.primary)!.id;
  const added = await call(page, "POST", "/workspaces", { root, name: "Prefs second" });
  expect(added.status).toBe(201);
  const second = added.body.id as string;
  try {
    await page.reload();
    await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
    let dlg = await openPrefs(page);
    await dlg.getByTestId("agent-pref-feature-review").click();
    await dlg.getByTestId("agent-pref-scope-project").click();
    await dlg.getByTestId("agent-pref-edit-instructions").fill("Rules of the first project.");
    await dlg.getByTestId("agent-pref-save").click();
    await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
    await dlg.getByTestId("agent-preferences-close").click();

    await page.getByTestId("workspace-switch").selectOption(second);
    await expect(page.getByTestId("workspace-switch")).toHaveValue(second);
    dlg = await openPrefs(page);
    await dlg.getByTestId("agent-pref-feature-review").click();
    await dlg.getByTestId("agent-pref-scope-project").click();
    // the other workspace's project layer, not the first one's (cached) answer
    await expect(dlg.getByTestId("agent-pref-edit-instructions")).toHaveValue("");
    await dlg.getByTestId("agent-pref-edit-instructions").fill("Rules of the second project.");
    await dlg.getByTestId("agent-pref-save").click();
    await expect(dlg.getByTestId("agent-preferences-saved")).toBeVisible();
    const a = (await call(page, "GET", `/agent-preferences?feature=review&project=${first}`)).body;
    const b = (await call(page, "GET", `/agent-preferences?feature=review&project=${second}`)).body;
    expect(a.layers.project).toEqual({ instructions: "Rules of the first project." });
    expect(b.layers.project).toEqual({ instructions: "Rules of the second project." });
    await dlg.getByTestId("agent-preferences-close").click();

    await page.getByTestId("workspace-switch").selectOption(first);
    dlg = await openPrefs(page);
    await dlg.getByTestId("agent-pref-feature-review").click();
    await dlg.getByTestId("agent-pref-scope-project").click();
    await expect(dlg.getByTestId("agent-pref-edit-instructions")).toHaveValue("Rules of the first project.");
  } finally {
    for (const project of [first, second]) await call(page, "PUT", "/agent-preferences", { feature: "review", scope: "project", project, config: {} });
    await call(page, "DELETE", `/workspaces/${second}`);
    fs.rmSync(root, { recursive: true, force: true });
  }
});

/** A discussion of this test's document with an answer: its reply composer's picker is for the thread's last session. */
async function replyPicker(page: Page, guide: () => Promise<string>) {
  const name = await guide();
  if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
  const question = `Preferences of this session? (${name})`;
  await page.getByTestId("ask-document-input").fill(question);
  await page.getByTestId("ask-document-send").click();
  await expect(page.getByTestId("thread-back")).toBeVisible();
  await expect(page.getByTestId("message-user").first()).toContainText(question);
  await expect(page.getByTestId("message-agent").last()).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  await expect(page.getByTestId("reply-input")).toBeVisible();
  const row = page.locator(".composer-row", { has: page.getByTestId("reply-session") });
  await expect(row.getByTestId("agent-picker-button")).toBeVisible();
  return { row };
}

test("Agent preferences: the picker edits and resets the session's own layer; a slow save locks it", async ({ page, guide }) => {
  const { row } = await replyPicker(page, guide);
  await row.getByTestId("agent-picker-button").click();
  const pop = page.getByTestId("agent-picker-popover");
  const sess = pop.getByTestId("agent-picker-session");
  await expect(sess.getByTestId("agent-picker-session-empty")).toBeVisible();
  // the popover stays inside the window
  const box = (await pop.boundingBox())!;
  const vp = page.viewportSize()!;
  expect(box.y).toBeGreaterThanOrEqual(0);
  expect(box.y + box.height).toBeLessThanOrEqual(vp.height);
  expect(box.x + box.width).toBeLessThanOrEqual(vp.width);

  await sess.getByTestId("agent-picker-session-edit").click();
  // the inherited agent of the session layer is the session's own one (it wins over the layers below)
  await expect(sess.getByTestId("agent-picker-session-layer-provider").locator("option").first()).toContainText("opencode");
  await sess.getByTestId("agent-picker-session-layer-instructions").fill("Session rules.");
  // while the session's own settings are edited, the action cannot be saved over them
  await pop.getByTestId("agent-picker-edit-instructions").fill("Only this action.");
  await expect(pop.getByTestId("agent-picker-save-session")).toBeDisabled();
  await expect(pop.getByTestId("agent-picker-save-feature")).toBeEnabled();
  await pop.getByTestId("agent-picker-reset").click();

  // a slow save: nothing can be changed meanwhile
  let done!: () => void;
  const slow = new Promise<void>((r) => { done = r; });
  let sessionId = "";
  await page.route("**/api/v1/agent-preferences", async (route) => {
    if (route.request().method() === "PUT") { sessionId = route.request().postDataJSON().session_id ?? ""; await slow; }
    await route.continue();
  });
  await sess.getByTestId("agent-picker-session-save").click();
  await expect(sess.getByTestId("agent-picker-session-save")).toBeDisabled();
  await expect(sess.getByTestId("agent-picker-session-cancel")).toBeDisabled();
  await expect(pop.getByTestId("agent-picker-edit-provider")).toBeDisabled();
  await expect(sess.getByTestId("agent-picker-session-layer-instructions")).toBeDisabled();
  done();
  await expect(pop.getByTestId("agent-picker-note")).toContainText("this session");
  await page.unroute("**/api/v1/agent-preferences");
  expect(sessionId).not.toBe("");
  const q = `/agent-preferences?feature=discussion&session_id=${sessionId}`;
  expect((await call(page, "GET", q)).body.layers.session).toEqual({ instructions: "Session rules." });
  await expect(pop.getByTestId("agent-picker-effective-instructions")).toHaveAttribute("data-source", "session");

  await sess.getByTestId("agent-picker-session-reset").click();
  await expect(sess.getByTestId("agent-picker-session-empty")).toBeVisible();
  expect((await call(page, "GET", q)).body.layers.session).toEqual({});
});

test("Agent preferences: a save that finishes after the picker moved to another session is not shown there", async ({ page, guide }) => {
  const { row } = await replyPicker(page, guide);
  await row.getByTestId("agent-picker-button").click();
  const pop = page.getByTestId("agent-picker-popover");
  await pop.getByTestId("agent-picker-session").getByTestId("agent-picker-session-edit").click();
  await pop.getByTestId("agent-picker-session-layer-instructions").fill("Late rules.");
  let done!: () => void;
  const slow = new Promise<void>((r) => { done = r; });
  let sessionId = "";
  await page.route("**/api/v1/agent-preferences", async (route) => {
    if (route.request().method() === "PUT") { sessionId = route.request().postDataJSON().session_id ?? ""; await slow; }
    await route.continue();
  });
  await pop.getByTestId("agent-picker-session-save").click();
  await expect.poll(() => sessionId).not.toBe("");
  // the composer switches to a new session meanwhile: the picker has no session layer any more
  await row.getByTestId("reply-session").selectOption("new");
  const saved = page.waitForResponse((r) => r.request().method() === "PUT" && new URL(r.url()).pathname.endsWith("/agent-preferences"));
  done();
  expect((await saved).ok()).toBe(true);
  await page.unroute("**/api/v1/agent-preferences");
  await expect.poll(async () => (await call(page, "GET", `/agent-preferences?feature=discussion&session_id=${sessionId}`)).body.layers.session)
    .toEqual({ instructions: "Late rules." });
  if (await pop.isVisible()) {
    await expect(pop.getByTestId("agent-picker-session")).toHaveCount(0);
    await expect(pop.getByTestId("agent-picker-note")).toHaveCount(0);
    await expect(pop.getByTestId("agent-picker-effective-instructions")).not.toHaveAttribute("data-source", "session");
  }
  await call(page, "PUT", "/agent-preferences", { feature: "discussion", scope: "session", session_id: sessionId, config: {} });
});

test("Agent preferences: a model list that cannot be read offers a typed id and a retry", async ({ page }) => {
  let fail = true;
  await page.route("**/api/v1/providers/codex/models", (route) => fail
    ? route.fulfill({ status: 502, json: { error: { code: "PROVIDER_FAILED", message: "codex is not answering" } } })
    : route.fulfill({ json: { provider: "codex", variants: [], can_select_model: true, default_model: null, default_variant: null, models: [{ id: "m-a", label: "Model A" }] } }));
  await page.reload(); // (model lists are read once per page)
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const dlg = await openPrefs(page);
  await dlg.getByTestId("agent-pref-feature-review").click();
  await dlg.getByTestId("agent-pref-scope-feature").click();
  await dlg.getByTestId("agent-pref-edit-provider").selectOption("codex");
  // a failure, not "loading": a typed id is saved with its agent
  await expect(dlg.getByTestId("agent-pref-edit-model-error")).toContainText("codex is not answering");
  await expect(dlg.getByTestId("agent-pref-edit-model").locator("option").first()).not.toHaveText("Loading models…");
  await dlg.getByTestId("agent-pref-edit-model-manual").click();
  await dlg.getByTestId("agent-pref-edit-model-input").fill("typed-model");
  await expect(dlg.getByTestId("agent-pref-edit-model-manual")).toHaveCount(0);
  await dlg.getByTestId("agent-pref-save").click();
  await expect.poll(async () => (await prefs(page, "review")).layers.feature).toEqual({ provider: "codex", model: "typed-model" });

  // the list answers again: retry shows it
  await dlg.getByTestId("agent-pref-scope-project").click();
  await expect(dlg.getByTestId("agent-pref-edit-model-error")).toBeVisible();
  fail = false;
  await dlg.getByTestId("agent-pref-edit-model-retry").click();
  await expect(dlg.getByTestId("agent-pref-edit-model-error")).toHaveCount(0);
  await expect(dlg.getByTestId("agent-pref-edit-model").locator("option", { hasText: "Model A" })).toHaveCount(1);
  await dlg.getByTestId("agent-pref-edit-model").selectOption("m-a");
  await dlg.getByTestId("agent-pref-save").click();
  await expect.poll(async () => (await prefs(page, "review")).layers.project).toEqual({ provider: "codex", model: "m-a" });
});

test("Agent preferences: a save without a project answers the next read of the workspace's project", async ({ page, guide }) => {
  const project = ((await call(page, "GET", "/workspaces")).body.workspaces as { id: string; primary: boolean }[]).find((w) => w.primary)!.id;
  const gets: URLSearchParams[] = [];
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (r.method() === "GET" && u.pathname.endsWith("/agent-preferences")) gets.push(u.searchParams);
  });
  await guide();
  // the ask box's picker is given no project: it reads (and saves) the workspace's one
  const ask = page.getByTestId("ask-document");
  await ask.getByTestId("agent-picker-button").click();
  const pop = page.getByTestId("agent-picker-popover");
  await expect(pop.getByTestId("agent-picker-loading")).toHaveCount(0);
  await expect.poll(() => gets.filter((q) => q.get("feature") === "discussion").length).toBeGreaterThan(0);
  for (const q of gets.filter((q) => q.get("feature") === "discussion")) expect(q.get("project")).toBe(project);

  await pop.getByTestId("agent-picker-edit-instructions").fill("Shared answer.");
  const put = page.waitForRequest((r) => r.method() === "PUT" && new URL(r.url()).pathname.endsWith("/agent-preferences"));
  const answered = page.waitForResponse((r) => r.request().method() === "PUT" && new URL(r.url()).pathname.endsWith("/agent-preferences"));
  const readsBeforeSave = gets.slice();
  await pop.getByTestId("agent-picker-save-feature").click();
  const body = (await put).postDataJSON();
  expect(body.project).toBe(project);
  await answered;
  const mine = (q: URLSearchParams) => q.get("feature") === "discussion" && q.get("project") === project && (q.get("session_id") ?? "") === (body.session_id ?? "");
  const before = readsBeforeSave.filter(mine).length;
  await expect(pop.getByTestId("agent-picker-note")).toBeVisible();
  await expect(pop.getByTestId("agent-picker-effective-instructions")).toHaveAttribute("data-source", "feature");
  // the picker reads its preferences again (in an effect) after the save and once more when reopened
  await page.keyboard.press("Escape");
  await expect(pop).toHaveCount(0);
  await ask.getByTestId("agent-picker-button").click();
  await expect(pop.getByTestId("agent-picker-loading")).toHaveCount(0);
  await expect(pop.getByTestId("agent-picker-effective-instructions")).toHaveAttribute("data-source", "feature");
  await expect(pop.getByTestId("agent-picker-edit-instructions")).toHaveValue("");
  // the save's answer is what the picker shows: its own preferences are not read again
  expect(gets.filter(mine).length).toBe(before);
});

async function selectInside(el: import("@playwright/test").Locator, needle: string) {
  await el.evaluate((root, needle) => {
    const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    for (let n = walker.nextNode() as Text | null; n; n = walker.nextNode() as Text | null) {
      const i = n.data.indexOf(needle);
      if (i < 0) continue;
      const r = document.createRange();
      r.setStart(n, i);
      r.setEnd(n, i + needle.length);
      const sel = window.getSelection()!;
      sel.removeAllRanges();
      sel.addRange(r);
      n.parentElement!.dispatchEvent(new MouseEvent("mouseup", { bubbles: true }));
      return;
    }
    throw new Error("text not found: " + needle);
  }, needle);
}

/** Asks about a selected part of the last answer; returns the reply request's body. */
async function quotedAsk(page: Page, question: string, pick?: (box: import("@playwright/test").Locator) => Promise<void>) {
  const answers = page.getByTestId("message-agent");
  const before = await answers.count();
  await selectInside(page.locator('[data-testid="message-agent"] .msg-body').last(), "echo");
  await page.getByTestId("thread-sel-ask-open").click();
  const box = page.getByTestId("thread-sel-ask");
  await expect(box.getByTestId("agent-picker-button")).toBeVisible();
  if (pick) await pick(box);
  await box.getByTestId("thread-sel-ask-input").fill(question);
  const sent = page.waitForRequest((r) => r.method() === "POST" && /\/threads\/[^/]+\/messages$/.test(r.url()));
  await box.getByTestId("thread-sel-ask-send").click();
  const body = (await sent).postDataJSON();
  await expect(answers).toHaveCount(before + 1);
  await expect(answers.last()).toHaveAttribute("data-status", "completed", { timeout: 30000 });
  return body;
}

for (const mode of ["individual", "flat"] as const) {
  test(`Agent preferences: a quoted follow-up (${mode}) runs with the agent chosen for it, once`, async ({ page, guide }) => {
    await replyPicker(page, guide);
    if (mode === "flat") await page.getByTestId("mode-flat").click();
    const first = await quotedAsk(page, "Quoted with codex", async (box) => {
      await box.getByTestId("agent-picker-button").click();
      await page.getByTestId("agent-picker-popover").getByTestId("agent-picker-edit-provider").selectOption("codex");
      await expect(box.getByTestId("agent-picker-button")).toContainText("codex");
      await box.getByTestId("agent-picker-button").click(); // (closes the popover)
    });
    expect(first.agent_config?.provider).toBe("codex");
    // a one-shot choice: the next quoted question uses the preferences again
    const second = await quotedAsk(page, "Quoted with the preferences", async (box) => {
      await expect(box.getByTestId("agent-picker-button")).not.toHaveClass(/overridden/);
    });
    expect(second.agent_config ?? null).toBeNull();
  });
}

test("Agent preferences: a receipt shows the team run's snapshot, never today's team", async ({ page, guide }) => {
  const sysReads = { n: 0 };
  page.on("request", (r) => { if (r.method() === "GET" && /\/agent-systems(\?|$)/.test(new URL(r.url()).pathname + new URL(r.url()).search)) sysReads.n++; });
  await page.route("**/api/v1/documents/*/threads*", async (route) => {
    if (route.request().method() !== "GET") return route.continue();
    const res = await route.fetch();
    const body = await res.json();
    for (const t of body.threads ?? []) for (const m of t.messages ?? []) {
      if (m.role !== "agent") continue;
      m.agent_config = {
        system_id: "sys-gone", provider: "opencode",
        team_run: {
          system_id: "sys-gone", system_name: "Editors as they ran", overrides: { provider: "codex", model: null }, read_only: true, checked: true,
          team_agents: [{ id: "lead", name: "Lead", provider: "codex", model: null, variant: null, path: "" },
            { id: "check", name: "Checker", provider: "codex", model: "gpt-5", variant: "high", path: "" }],
        },
      };
    }
    await route.fulfill({ response: res, json: body });
  });
  await replyPicker(page, guide);
  const receipt = page.getByTestId("msg-agent-config").last().getByTestId("agent-receipt");
  await expect(receipt).toHaveAttribute("data-snapshot", "1");
  await expect(receipt.getByTestId("agent-receipt-system")).toContainText("Editors as they ran");
  await expect(receipt.getByTestId("agent-receipt-team-provider")).toContainText("codex");
  await expect(receipt.getByTestId("agent-receipt-team-model")).toContainText("default model");
  await expect(receipt.getByTestId("agent-receipt-members")).toContainText("Lead (codex)");
  await expect(receipt.getByTestId("agent-receipt-members")).toContainText("Checker (codex gpt-5)");
  await expect(receipt.getByTestId("agent-receipt-read-only")).toBeVisible();
  expect(sysReads.n).toBe(0);
});
