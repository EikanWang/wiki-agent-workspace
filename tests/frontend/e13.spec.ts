// E13 (requirements V7, acceptance/Skills.md): the author's view of a schema-2 run, opened in the UI, holds neither
// the reviewer's private note nor the researcher's query, in what the browser receives or in what the page shows.
import { expect, test, type Page, type Response } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";

const TOKEN = "test-access-token-0123456789abcdef";
const WIKI = "wiki-evidence-review";
// backend/app/workflows/fixtures_wiki4.py: PRIVATE_MARKER (a reviewer's reason), RESEARCH_MARKER (a researcher's query)
const MARKERS = ["PRIVATE-REVIEWER-NOTE-4417", "RESEARCHER-PRIVATE-MEMO-8821"];

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function login(page: Page) {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => { errs.push(`a browser dialog opened: ${d.message()}`); void d.dismiss(); });
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const call = (method: string, url: string) => page.evaluate(async ([method, url]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf } });
    return { status: r.status, text: await r.text() };
  }, [method, url] as const);
  return { errs, call };
}

const found = (text: string) => MARKERS.filter((m) => text.includes(m));

test("E13: the author's view of a schema-2 run opened in the UI holds neither the reviewer's note nor the researcher's query", async ({ page }) => {
  test.setTimeout(120_000);
  const { errs, call } = await login(page);
  await call("DELETE", `/workflows/${WIKI}`);
  // every run detail the browser receives, by the query it was asked with
  const got: { url: string; body: string }[] = [];
  page.on("response", (r: Response) => {
    if (/\/api\/v1\/workflows\/runs\/[0-9a-f-]{36}(\?|$)/.test(r.url())) void r.text().then((body) => got.push({ url: r.url(), body })).catch(() => undefined);
  });
  await openStudio(page, "workflows");
  await page.getByTestId("wf-template").selectOption(WIKI);
  await page.getByTestId("wf-install").click();
  const view = page.getByTestId("wf-view");
  await expect(view.getByTestId("wf-revision")).toHaveValue("4");
  await view.getByTestId("wf-tab-runs").click();
  // the seeded fixture whose reviewer writes a private note and whose researcher a private query (fixtures_wiki4.py)
  await view.locator('[data-testid="wf-start-fixture"][data-fixture="wiki4-private-marker"]').click();
  await expect(view.locator(".wf-run-item.selected .wf-status")).toHaveText("completed", { timeout: 60000 });

  // the host's whole run (the default) carries both markers: this is what the author's view must leave out
  await expect.poll(() => got.filter((g) => !g.url.includes("as=")).some((g) => found(g.body).length === 2)).toBe(true);
  await expect(view.getByTestId("wf-run-viewer")).toHaveValue("");

  // as the author: the run detail is fetched with ?as=author, holds no marker, and neither does the page
  const n = got.length;
  await view.getByTestId("wf-run-viewer").selectOption("author");
  await expect.poll(() => got.slice(n).filter((g) => g.url.includes("as=author")).length).toBeGreaterThan(0);
  const author = got.slice(n).filter((g) => g.url.includes("as=author"));
  for (const g of author) {
    expect(found(g.body), g.url).toEqual([]);
    expect(JSON.parse(g.body).viewer).toBe("author");
  }
  expect(got.slice(n).filter((g) => !g.url.includes("as=author"))).toEqual([]); // nothing else asked for the whole run
  await expect(view.locator(".wf-run-item.selected .wf-status")).toHaveText("completed");
  await expect(view).toContainText("restricted");
  expect(found(await page.content())).toEqual([]);
  expect(found(await page.locator("body").innerText())).toEqual([]);
  // the traces the author may ask for are counts and metadata only
  const tr = await call("GET", `/workflows/runs/${JSON.parse(author[0].body).id}/traces?as=author`);
  expect([tr.status, found(tr.text)]).toEqual([200, []]);
  expect(errs).toEqual([]);
});
