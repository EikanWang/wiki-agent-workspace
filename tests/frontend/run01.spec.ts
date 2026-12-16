// RUN-01: the profile sample, the latency canvas and the count loop started from the UI and from the API run the
// same revisions to the same recorded transitions and results, on the one scheduler of the server.
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";

const TOKEN = "test-access-token-0123456789abcdef";
const COUNT = "run01-count";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;

async function login(page: Page): Promise<{ call: Call; errs: string[] }> {
  const errs: string[] = [];
  page.on("pageerror", (e) => errs.push(String(e)));
  page.on("dialog", (d) => { errs.push(`a browser dialog opened: ${d.message()}`); void d.dismiss(); });
  await page.goto("/");
  await page.getByTestId("login-token").fill(TOKEN);
  await page.getByTestId("login-token").press("Enter");
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  const call: Call = (method, url, body) => page.evaluate(async ([method, url, body]) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    const r = await fetch(`/api/v1${url}`, { method, headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) });
    return { status: r.status, body: await r.json().catch(() => null) };
  }, [method, url, body] as const);
  return { call, errs };
}

const runIds = async (call: Call, wf: string) => ((await call("GET", `/workflows/runs/list?workflow=${wf}`)).body.runs as { id: string }[]).map((r) => r.id);

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
/** A value with every run-specific identity (a data version id) replaced by a placeholder. */
const anon = (v: unknown): unknown => typeof v === "string" && UUID.test(v) ? "<id>" : Array.isArray(v) ? v.map(anon)
  : v && typeof v === "object" ? Object.fromEntries(Object.entries(v).map(([k, x]) => [k, anon(x)])) : v;

/** The recorded transitions of a run, without ids and times. */
async function steps(call: Call, rid: string) {
  const d = (await call("GET", `/workflows/runs/${rid}`)).body;
  return {
    pin: [d.status, d.exitReason ?? null, d.revision, d.release],
    output: anon(d.output),
    transitions: (d.transitions as any[]).filter((t) => t.kind !== "start").map((t) => [t.kind, t.iteration, t.node, t.outcome]),
  };
}

/** Start a run on the Runs tab (`start` clicks the button) and wait until THAT run has ended: its id. */
async function fromUi(view: Locator, call: Call, wf: string, start: () => Promise<void>, status: Locator): Promise<string> {
  await view.getByTestId("wf-tab-runs").click();
  const before = await runIds(call, wf);
  await start();
  let id = "";
  await expect.poll(async () => { id = (await runIds(call, wf)).find((x) => !before.includes(x)) ?? ""; return id; }, { timeout: 30000 }).not.toBe("");
  await expect(status).toHaveText("completed", { timeout: 30000 });
  return id;
}

async function fromApi(call: Call, wf: string, body: unknown): Promise<string> {
  const r = await call("POST", `/workflows/${wf}/runs?wait=true`, body);
  expect(r.status, JSON.stringify(r.body)).toBe(201);
  return r.body.id;
}

test("RUN-01: the profile sample, the latency canvas and the count loop started from the UI and from the API record the same transitions and results", async ({ page }) => {
  test.setTimeout(180_000);
  const { call, errs } = await login(page);
  for (const wf of ["profile-analysis", "latency-canvas", COUNT]) await call("DELETE", `/workflows/${wf}`);
  const count = {
    schemaVersion: 2, id: COUNT, registry: "test@1", entry: "loop",
    nodes: {
      loop: {
        kind: "loop", entry: "add_one", maxIterations: 3, carry: ["count"],
        nodes: {
          add_one: { kind: "task", handler: "test.add_one", next: { done: { node: "add_two" } } },
          add_two: { kind: "task", handler: "test.add_two", next: { done: { node: "compare" } } },
          compare: { kind: "task", handler: "test.compare", next: { below: { repeat: "add_one" }, reached: { exit: "complete" } } },
        },
        next: { budget_exhausted: "result", complete: "result" },
      },
      result: { kind: "end", handler: "test.result" },
    },
  };
  expect((await call("PUT", `/workflows/${COUNT}`, { definition: count, baseRevision: 0 })).status).toBe(200);
  await openStudio(page, "workflows");
  const native = page.locator('[data-testid="wf-view"][data-native="true"]');
  const results: Record<string, [string, string]> = {};

  // ---- the two native workflows: installed from the template picker, started with a fixture on the Runs tab
  for (const [wf, fixture] of [["profile-analysis", "profile-initial"], ["latency-canvas", "latency-default"]] as const) {
    await page.getByTestId("wf-template").selectOption(wf);
    await page.getByTestId("wf-install").click();
    await expect(native).toHaveAttribute("data-saved", "1");
    await expect(native.getByTestId("wf-title")).toHaveText(wf);
    const ui = await fromUi(native, call, wf, async () => {
      await native.getByTestId("wf-fixture").selectOption(fixture);
      await native.getByTestId("wf-start").click();
    }, native.getByTestId("dat-run-status"));
    await expect(native.getByTestId("dat-run")).toHaveAttribute("data-run", ui);
    results[wf] = [ui, await fromApi(call, wf, { fixture })];
  }

  // ---- the count loop (schema 2): opened from the list, started with typed inputs
  await page.locator(`[data-testid="wf-item"][data-wf="${COUNT}"]`).click();
  const view = page.getByTestId("wf-view");
  await expect(view.getByTestId("wf-title")).toHaveText(COUNT);
  const ui = await fromUi(view, call, COUNT, async () => {
    await view.getByTestId("wf-run-inputs").fill('{"start": 0, "limit": 6}');
    await view.getByTestId("wf-start-inputs").click();
  }, view.getByTestId("wf-run-status"));
  results[COUNT] = [ui, await fromApi(call, COUNT, { inputs: { start: 0, limit: 6 } })];

  // ---- the same revision, the same transitions and the same result from either entry point
  for (const [wf, [a, b]] of Object.entries(results)) {
    const [x, y] = [await steps(call, a), await steps(call, b)];
    expect(x, wf).toEqual(y);
    expect(x.pin[0], wf).toBe("completed");
    expect(x.transitions.length, wf).toBeGreaterThan(2);
  }
  expect((await steps(call, results["profile-analysis"][0])).pin.slice(2)).toEqual([1, "profile-demo@1"]);
  expect((await steps(call, results["latency-canvas"][0])).pin).toEqual(["completed", "target_met", 1, "canvas-fixture@1"]);
  expect((await steps(call, results[COUNT][0])).output).toMatchObject({ count: 6 });
  // one scheduler: all six runs are listed together by the one run list of the server
  const all = ((await call("GET", "/workflows/runs/list")).body.runs as { id: string }[]).map((r) => r.id);
  for (const id of Object.values(results).flat()) expect(all).toContain(id);
  expect(errs).toEqual([]);
});
