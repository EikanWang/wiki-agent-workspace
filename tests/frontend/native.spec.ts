/** Native workflows: the profile demonstration through the Data editor (requirements V7 fixtures/profile). Install
 * workflow A, run it, create B by editing A's mapping (Preview binding, Commit binding), compare it with the supplied
 * workflow B, run B, inspect what changed, and view the run as the simulated reviewer. */
import { expect, test, type Page } from "@playwright/test";
import fs from "fs";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const PROFILE = path.join(__dirname, "..", "..", "backend", "app", "workflows", "native", "profile");

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function login(page: Page) {
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
}

test("Data editor: edit workflow A's mapping into workflow B, run both and compare", async ({ page }) => {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => void d.accept());
  await login(page);
  const call = (method: string, url: string, body?: unknown) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return r.json();
  }, [method, url, body] as const);
  await call("DELETE", "/workflows/profile-analysis");

  await page.getByTestId("activity-agentsys").click();
  await page.getByTestId("wf-template").selectOption("profile-analysis");
  await page.getByTestId("wf-install").click();
  const view = page.locator('[data-testid="wf-view"][data-native="true"]');
  await expect(view.getByTestId("wf-title")).toHaveText("profile-analysis");
  await expect(view.getByTestId("dat-node")).toHaveCount(5);
  await expect(view.getByTestId("dat-op")).toHaveCount(3);
  await expect(view.getByTestId("wf-release")).toContainText("profile-demo@1");

  // A + expanded: the Analyst receives bandwidth only (the new L2 row is a new data version, not a new Agent input)
  await view.getByTestId("wf-tab-runs").click();
  await view.locator('[data-testid="wf-start-fixture"][data-fixture="profile-expanded"]').click();
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  await expect(view.getByTestId("dat-invocation")).toContainText('"bandwidth"');
  await expect(view.getByTestId("dat-invocation")).not.toContainText("l2_hit");
  await expect(view.getByTestId("dat-invocation")).not.toContainText("trace");
  await expect(view.getByTestId("dat-run-versions")).toContainText('{"restricted":"reviewer"}');  // author view

  // Values: import the expanded example (a stored, versioned input)
  await view.getByTestId("wf-tab-design").click();
  await view.locator('[data-testid="dat-node"][data-data="source"] rect').click();
  await expect(view.getByTestId("dat-inspector")).toHaveAttribute("data-data", "source");
  await view.getByTestId("dat-view-values").click();
  await view.getByTestId("dat-import-expanded").click();
  await expect(view.getByTestId("wf-msg")).toContainText("saved profile version 1");
  await expect(view.getByTestId("dat-edit-source_trace")).toContainText("restricted");

  // Mapping on the Analyst's input: select l2_hit too, preview with the server's projection, commit
  await view.locator('[data-testid="dat-node"][data-data="visible"] rect').click();
  await view.getByTestId("dat-view-mapping").click();
  await expect(view.getByTestId("dat-consumer")).toHaveText("analyze.profile");
  await view.locator('[data-testid="dat-map-id"][data-id="l2_hit"]').check();
  await view.getByTestId("dat-preview").click();
  await expect(view.getByTestId("dat-preview-result")).toContainText("2 rows");
  await expect(view.getByTestId("dat-preview-value")).toContainText("l2_hit");
  await view.getByTestId("dat-commit").click();
  await expect(view.getByTestId("wf-msg")).toContainText("revision 2 bound to profile-demo@2");
  await expect(view.getByTestId("wf-revision")).toHaveValue("2");
  await expect(view.getByTestId("wf-release")).toContainText("profile-demo@2");
  // the revision made in the editor is the supplied workflow B
  const saved = await call("GET", "/workflows/profile-analysis");
  expect(saved.definition).toEqual(JSON.parse(fs.readFileSync(path.join(PROFILE, "workflow-B.json"), "utf-8")));

  // B + reordered: the selection order, not the row order; B + initial: rejected before any model call
  await view.getByTestId("wf-tab-runs").click();
  await view.locator('[data-testid="wf-start-fixture"][data-fixture="profile-reordered"]').click();
  await expect(view.getByTestId("dat-run-status")).toHaveText("completed");
  await expect(view.getByTestId("dat-invocation")).toContainText('"l2_hit"');
  await view.locator('[data-testid="wf-start-fixture"][data-fixture="profile-initial"]').click();
  await expect(view.getByTestId("dat-run-status")).toHaveText("failed");
  await expect(view.getByTestId("dat-no-invocation")).toBeVisible();
  await expect(view.getByTestId("dat-run-output")).toContainText("missing_selected_id");

  // the simulated reviewer sees the trace reference with its digest; the author does not
  await view.getByTestId("dat-viewer").selectOption("reviewer");
  await expect(view.getByTestId("dat-run-versions")).toContainText("fixture/trace-7");
  await view.getByTestId("dat-viewer").selectOption("author");
  await expect(view.getByTestId("dat-run-versions")).not.toContainText("fixture/trace-7");

  // History: compare A + expanded with B + reordered (rows match by id, so the order is no value change): the changed projection and the first differing value
  const runs = (await call("GET", "/workflows/runs/list?workflow=profile-analysis")).runs as { id: string; revision: number; fixture: string }[];
  const runA = runs.find((r) => r.revision === 1)!;
  const runB = runs.find((r) => r.revision === 2 && r.fixture === "profile-reordered")!;
  await view.getByTestId("wf-tab-design").click();
  await view.locator('[data-testid="dat-node"][data-data="visible"] rect').click();
  await view.getByTestId("dat-view-history").click();
  await view.getByTestId("dat-history-row").nth(runs.findIndex((r) => r.id === runB.id)).click();
  await view.getByTestId("dat-compare-with").selectOption(runA.id);
  await view.getByTestId("dat-compare").click();
  await expect(view.getByTestId("dat-compare-binding")).toContainText("projection.requiredIds");
  await expect(view.getByTestId("dat-first-difference")).toContainText("visible.counters[id=l2_hit]");
  // Lineage of the historical A: revision 1 still projected bandwidth only
  await view.getByTestId("dat-history-row").nth(runs.findIndex((r) => r.id === runA.id)).click();
  await view.getByTestId("dat-view-lineage").click();
  await expect(view.getByTestId("dat-lineage")).toContainText("revision 1");
  await expect(view.getByTestId("dat-lineage-version")).toContainText("project.view");

  // pinning a row of the folded collection is layout only: no new revision
  await view.locator('[data-testid="dat-node"][data-data="source"] rect').click();
  await view.getByTestId("dat-view-mapping").click();
  await view.locator('[data-testid="dat-pin"][data-id="l2_hit"]').check();
  await expect(view.locator('[data-testid="dat-node"][data-data="source"] [data-testid="dat-pinned"]')).toHaveText("📌 l2_hit");
  await expect.poll(async () => (await call("GET", "/workflows/profile-analysis")).revisions.length).toBe(2);
  expect(errs).toEqual([]);
});
