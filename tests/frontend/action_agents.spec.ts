/** The agent of one-shot actions (document previews, answer rewrites): the picker starts from the session the run
 * will keep and follows saved preferences; the preview's warning is about the agent that will actually run. */
import { expect, test, Page } from "@playwright/test";

const TOKEN = "test-access-token-0123456789abcdef";
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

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

async function openGuide(page: Page) {
  const dir = page.locator(".tree-row.dir", { hasText: "docs" });
  if ((await page.getByTestId("tree-file-docs/guide.md").count()) === 0) await dir.locator(".chev").click();
  await page.getByTestId("tree-file-docs/guide.md").click();
  await expect(page.getByTestId("markdown-body").locator("h1")).toContainText("Guide");
}

const reset = async (page: Page, feature: string) => {
  await call(page, "PUT", "/agent-preferences", { feature, scope: "feature", config: {} });
  await call(page, "PUT", "/agent-preferences", { feature, scope: "project", config: {} });
};

function counter(page: Page, re: RegExp) {
  const seen = { n: 0 };
  page.on("request", (r) => { if (r.method() === "GET" && re.test(new URL(r.url()).pathname)) seen.n++; });
  return seen;
}

test("preview: the warning is about the agent that runs, and the picker follows saved preferences", async ({ page }) => {
  // the default agent (opencode) runs as a server here: it cannot work in the preview's copy
  await page.route("**/api/v1/bootstrap", async (route) => {
    const r = await route.fetch();
    const b = await r.json();
    for (const [name, c] of Object.entries<any>(b.providers ?? {})) if (name === b.default_provider) c.mode = "server";
    await route.fulfill({ response: r, json: b });
  });
  await login(page);
  await reset(page, "preview");
  const team = (await call(page, "POST", "/agent-systems", { template: "blank" })).body;
  expect((await call(page, "PUT", `/agent-systems/${team.id}`, {
    name: "Copy editors", entry: "lead", edges: [], agents: [{ id: "lead", name: "Lead", role: "edit", provider: "codex" }],
  })).status).toBe(200);
  try {
    await openGuide(page);
    const agentReads = counter(page, /\/documents\/[^/]+\/previews\/agent$/);
    await page.getByRole("button", { name: "Preview change" }).click();
    const dlg = page.getByTestId("preview-dialog");
    await dlg.locator("select").first().selectOption("__default__");
    // inherited: nothing chosen, the default agent runs (a server)
    await expect(dlg.getByTestId("preview-provider-warning")).toContainText("server");
    await expect.poll(() => agentReads.n).toBeGreaterThan(0);

    // a team runs: its own agents are checked when it starts, not the default one
    await dlg.getByTestId("agent-picker-button").click();
    const pop = page.getByTestId("agent-picker-popover");
    await pop.getByTestId("agent-picker-edit-system_id").selectOption(team.id);
    await expect(dlg.getByTestId("preview-provider-warning")).toHaveCount(0);
    await pop.getByTestId("agent-picker-reset").click();
    await expect(dlg.getByTestId("preview-provider-warning")).toContainText("server");

    // another agent, saved as the Previews default: the warning goes, and the session the preview keeps is read again
    await pop.getByTestId("agent-picker-edit-provider").selectOption("codex");
    await expect(dlg.getByTestId("preview-provider-warning")).toHaveCount(0);
    const before = agentReads.n;
    await pop.getByTestId("agent-picker-save-feature").click();
    await expect.poll(() => agentReads.n).toBeGreaterThan(before);
    await expect(dlg.getByTestId("preview-provider-warning")).toHaveCount(0);
    await expect(dlg.getByTestId("agent-picker-button")).toContainText("codex");
  } finally {
    await reset(page, "preview");
    await call(page, "DELETE", `/agent-systems/${team.id}`);
  }
});

test("rewrite: the agent the rewrite starts from is read again after preferences are saved", async ({ page }) => {
  await login(page);
  await reset(page, "rendering");
  try {
    await openGuide(page);
    if ((await page.getByTestId("mode-individual").getAttribute("aria-selected")) !== "true") await page.getByTestId("mode-individual").click();
    const back = page.getByTestId("thread-back");
    if (await back.isVisible()) await back.click();
    await page.getByTestId("ask-document-input").fill("Explain the guide briefly");
    await page.getByTestId("ask-document-send").click();
    const last = page.getByTestId("message-agent").last();
    await expect(last).toHaveAttribute("data-status", "completed", { timeout: 30000 });
    const answer = page.locator(`[data-message-id="${await last.getAttribute("data-message-id")}"]`);
    const reads = counter(page, /\/messages\/[^/]+\/form\/agent$/);
    await answer.getByTestId("answer-rewrite-open").click();
    const row = answer.getByTestId("answer-rewrite-run");
    await expect(row.getByTestId("agent-picker-button")).toBeVisible();
    await expect.poll(() => reads.n).toBeGreaterThan(0);
    await row.getByTestId("agent-picker-button").click();
    const pop = page.getByTestId("agent-picker-popover");
    await pop.getByTestId("agent-picker-edit-provider").selectOption("codex");
    const before = reads.n;
    await pop.getByTestId("agent-picker-save-feature").click();
    await expect.poll(() => reads.n).toBeGreaterThan(before);
    await expect(row.getByTestId("agent-picker-button")).toContainText("codex");  // (the picker stayed, now without the answer's session)
  } finally {
    await reset(page, "rendering");
  }
});
