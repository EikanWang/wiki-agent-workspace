/** Workflow composition in the editor (requirements V7, contracts/Composition.md; docs/WORKFLOWS.md "Composition"),
 * against the real backend (backend/app/workflows/agents.py, native/calls.py). Nothing is mocked.
 *
 * The three-level reference project (optimize@1 → round-cycle@1 → candidate@1) comes from its template; the small
 * graphs (`leafy`, `copy-child`, `fan`) are the ones tests/backend/test_workflows_composition.py builds, imported
 * through the API. Every change is made in the UI (call node, open child, switch, repair, draft, extract, the
 * invocation tree) and confirmed through the API. The database outlives a test: each test deletes what it changes. */
import { expect, test, type Locator, type Page } from "@playwright/test";

const TOKEN = "test-access-token-0123456789abcdef";
const REG = "composition-fixture@1";

test.use({ viewport: { width: 1680, height: 1000 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
// the template's leaves are callers of the shipped Skills and model (library.spec.ts counts them): callers go first
const MADE = ["leafy", "leafy-c", "leafy-x", "leafy-step", "half", "fan", "copy-child", "optimize", "round-cycle", "candidate"];
test.afterEach(async ({ page }) => {
  await page.evaluate(async (ids) => {
    const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
    for (const id of ids) await fetch(`/api/v1/workflows/${id}`, { method: "DELETE", headers: { "X-CSRF-Token": csrf } });
  }, MADE).catch(() => undefined);
});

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
const nativeView = (page: Page) => page.locator('[data-testid="wf-view"][data-native="true"]');
async function openFromList(page: Page, id: string): Promise<Locator> {
  const activity = page.getByTestId("activity-agentsys");
  if ((await activity.getAttribute("aria-pressed")) !== "true") await activity.click();
  await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
  const view = nativeView(page);
  await expect(view.getByTestId("wf-title")).toHaveText(id);
  await expect(view.getByTestId("dat-graph").first()).toBeVisible();
  return view;
}
/** A fresh optimize@1 from its template (installed in the UI); its children round-cycle@1 and candidate@1 come with it. */
async function installOptimize(page: Page): Promise<{ view: Locator; call: Call; errs: string[] }> {
  const { call, errs } = await login(page);
  await call("DELETE", "/workflows/optimize");
  await page.getByTestId("activity-agentsys").click();
  await page.getByTestId("wf-template").selectOption("optimize");
  await page.getByTestId("wf-install").click();
  const view = nativeView(page);
  await expect(view.getByTestId("wf-title")).toHaveText("optimize");
  await expect(view).toHaveAttribute("data-saved", "1");
  return { view, call, errs };
}
/** Import a definition under a fresh id (whatever an earlier run left under it is deleted first). */
async function importFresh(call: Call, def: Record<string, unknown>) {
  await call("DELETE", `/workflows/${def.id}`);
  const r = await call("POST", "/workflows/import", { text: JSON.stringify(def) });
  expect(r.status, JSON.stringify(r.body)).toBe(201);
}

const op = (scope: Locator, node: string) => scope.locator(`[data-testid="dat-op"][data-node="${node}"]`);
const inspector = (view: Locator) => view.getByTestId("ncv-node-inspector");
async function selectNode(view: Locator, node: string) {
  await op(view, node).first().focus();
  await op(view, node).first().press("Enter");
  await expect(inspector(view)).toHaveAttribute("data-node", node);
}
const ports = async (view: Locator, node: string, dir: string) => (await op(view, node).locator(`[data-testid="dat-port"][data-dir="${dir}"]`).allTextContents()).map((t) => t.trim());

// the small graphs of tests/backend/test_workflows_composition.py
const leafy = (id = "leafy") => ({
  schemaVersion: 4, id, revision: 1, registry: REG, entry: "step", returns: ["completed"],
  data: { base: { type: "LatencyUs", input: "baseUs" }, outer: { type: "Iteration", literal: 1 }, got: { type: "LatencyUs" }, final: { type: "LatencyUs" } },
  nodes: {
    step: { kind: "task", handler: "demo.copy", in: { latency: "base" }, out: { latency: "got" }, next: { done: { node: "done" } } },
    done: { kind: "end", handler: "demo.done", in: { latency: "got" }, out: { final: "final" } },
  },
});
const copyChild = {
  schemaVersion: 4, id: "copy-child", revision: 1, registry: REG, entry: "copy", returns: ["completed"],
  data: { latency: { type: "LatencyUs", input: "latencyUs" }, final: { type: "LatencyUs" }, copied: { type: "LatencyUs" } },
  nodes: {
    copy: { kind: "task", handler: "demo.copy", in: { latency: "latency" }, out: { latency: "copied" }, next: { done: { node: "done" } } },
    done: { kind: "end", handler: "demo.done", in: { latency: "copied" }, out: { final: "final" } },
  },
};
const copyCall = (out: string) => ({ kind: "workflowAgent", workflow: { id: "copy-child", revision: 1 }, in: { latencyUs: "latency" }, out: { final: out }, next: { completed: { node: "join" } } });
const fan = {
  schemaVersion: 4, id: "fan", revision: 1, registry: REG, entry: "fork", returns: ["completed"],
  data: {
    latency: { type: "LatencyUs", input: "latencyUs" }, final: { type: "LatencyUs" }, ticket: { type: "Ticket", input: "ticket" },
    opened: { type: "ArmList" }, arms: { type: "ArmList" }, aFinal: { type: "LatencyUs" }, bFinal: { type: "LatencyUs" },
  },
  nodes: {
    fork: { kind: "fork", arms: [{ id: "a", node: "callA" }, { id: "b", node: "callB" }], out: { openedArms: "opened" }, join: "join" },
    callA: copyCall("aFinal"), callB: copyCall("bFinal"),
    join: { kind: "join", fork: "fork", in: { a: "aFinal", b: "bFinal" }, out: { completedArms: "arms" }, next: { done: { node: "done" } } },
    done: { kind: "end", handler: "demo.done", in: { latency: "bFinal" }, out: { final: "final" } },
  },
};

// --------------------------------------------------------------------------- CMP-01 / CMP-12: the call node and its child
test("a call node shows its child's interface and hierarchy, opens the child read-only and leads back up", async ({ page }) => {
  const { view, call, errs } = await installOptimize(page);
  const node = op(view, "tune/roundAgent");
  await expect(node).toHaveAttribute("data-kind", "workflowAgent");
  await expect(node.getByTestId("ncv-node-meta")).toHaveText("Workflow Agent · round-cycle@1");
  // its ports are the child's interface: run inputs, End outputs and returns
  await expect.poll(() => ports(view, "tune/roundAgent", "in")).toEqual(["baseUs", "outerRound"]);
  expect(await ports(view, "tune/roundAgent", "out")).toEqual(["verifiedUs", "savedUs"]);
  expect(await ports(view, "tune/roundAgent", "outcome")).toEqual(["completed", "partial"]);

  await selectNode(view, "tune/roundAgent");
  const ins = inspector(view);
  await expect(ins).toHaveAttribute("data-kind", "workflowAgent");
  await expect(ins.getByTestId("cmp-call-ref")).toHaveText("round-cycle@1");
  await expect(ins.getByTestId("cmp-call-interface")).toContainText("baseUs (LatencyUs)");
  // a call has workflow actions, no bound Skill and no Skill / Workflow choice (CMP-12)
  await expect(ins.getByTestId("ncv-open-skill")).toHaveCount(0);
  await expect(ins.getByTestId("cmp-impl")).toHaveCount(0);
  const bound = await call("GET", "/skill-packages/bound?host=local&workflow=optimize&revision=1&path=tune/roundAgent");
  expect([bound.status, bound.body.error.code]).toEqual([400, "not_agent"]);
  // the hierarchy: round-cycle@1 calls candidate@1 at attempts/build
  const hier = ins.getByTestId("cmp-hierarchy");
  await expect(hier).toHaveAttribute("data-depth", "2");
  await expect(hier.locator('[data-testid="cmp-hier-node"][data-workflow="candidate"]')).toHaveAttribute("data-site", "attempts/build");
  await hier.locator("summary").first().click();
  await expect(hier).not.toHaveAttribute("open");
  await hier.locator("summary").first().click();

  // open the child: its pinned revision, read-only, with the call path
  await ins.getByTestId("cmp-open-child").click();
  const child = page.getByTestId("cmp-child-view");
  await expect(child).toHaveAttribute("data-workflow", "round-cycle");
  await expect(child).toHaveAttribute("data-level", "1");
  await expect(child.getByTestId("cmp-breadcrumb")).toHaveText("optimize › tune/roundAgent › round-cycle@1");
  await expect(child.getByTestId("cmp-graph")).toHaveAttribute("data-readonly", "true");
  await expect(op(child, "attempts/build")).toHaveAttribute("data-kind", "workflowAgent");
  await expect(op(child, "attempts/check")).toBeVisible();
  await expect(child.getByTestId("ncv-palette")).toHaveCount(0);
  // a level further down, then the breadcrumb leads back up
  await child.locator('[data-testid="cmp-child-call"][data-node="attempts/build"]').click();
  await expect(child).toHaveAttribute("data-workflow", "candidate");
  await expect(child).toHaveAttribute("data-level", "2");
  await expect(child.getByTestId("cmp-breadcrumb")).toHaveText("optimize › tune/roundAgent › round-cycle@1 › attempts/build › candidate@1");
  await expect(op(child, "analyze")).toBeVisible();
  await op(child, "analyze").click();
  await expect(child.getByTestId("cmp-child-node")).toContainText("demo.analyze");
  await child.getByTestId("cmp-crumb-workflow").click();
  await expect(child).toHaveAttribute("data-workflow", "round-cycle");
  await expect(child.getByTestId("cmp-crumb-current")).toHaveText("round-cycle@1");
  await child.getByTestId("cmp-crumb-root").click();
  await expect(page.getByTestId("cmp-child-view")).toHaveCount(0);
  await expect(inspector(view)).toHaveAttribute("data-node", "tune/roundAgent");

  // change revision: the preview compares the pinned child with the chosen one (here the same: nothing to commit)
  await ins.getByTestId("cmp-change-revision").click();
  const sw = ins.getByTestId("cmp-switch");
  await expect(sw.getByTestId("cmp-switch-workflow")).toHaveValue("round-cycle");
  await expect(sw.getByTestId("cmp-switch-revision")).toHaveValue("1");
  await sw.getByTestId("cmp-switch-preview").click();
  const res = sw.getByTestId("cmp-switch-result");
  await expect(res).toHaveAttribute("data-unchanged", "true");
  await expect(res.getByTestId("cmp-versions")).toContainText("round-cycle@1 → round-cycle@1");
  await expect(res.getByTestId("cmp-versions")).toContainText("candidate@1");
  await expect(res.getByTestId("cmp-grants")).toContainText("demo.analyst");
  await expect(sw.getByTestId("cmp-switch-commit")).toBeDisabled();
  expect((await call("GET", "/workflows/optimize")).body.definition.revision).toBe(1);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- OBS-01: the invocation tree
test("a run shows its invocation tree; a child invocation opens its own data, then the root again", async ({ page }) => {
  const { view, call, errs } = await installOptimize(page);
  await view.getByTestId("wf-tab-runs").click();
  const before = ((await call("GET", "/workflows/runs/list?workflow=optimize")).body.runs as { id: string }[]).map((r) => r.id);
  await view.getByTestId("wf-fixture").selectOption("optimize-default");
  await view.getByTestId("wf-start").click();
  let rid = "";
  await expect.poll(async () => { rid = ((await call("GET", "/workflows/runs/list?workflow=optimize")).body.runs as { id: string }[]).map((r) => r.id).find((x) => !before.includes(x)) ?? ""; return rid; }, { timeout: 30000 }).not.toBe("");
  const run = view.getByTestId("dat-run");
  await expect(run).toHaveAttribute("data-run", rid);
  const tree = run.getByTestId("cmp-invocations");
  await expect(tree).toHaveAttribute("data-root", rid);
  await expect(tree).toHaveAttribute("data-depth", "3");
  const nodes = tree.getByTestId("cmp-inv-node");
  await expect(nodes).toHaveCount(6); // the root, two Round invocations, three Candidate invocations
  const rounds = tree.locator('[data-testid="cmp-inv-node"][data-workflow="round-cycle"]');
  await expect(rounds).toHaveCount(2);
  await expect(rounds.first()).toContainText("optimize/tune[1]/roundAgent");
  await expect(rounds.first()).toContainText("returned completed");
  await expect(rounds.first()).toContainText("no duplicate");
  const leaf = tree.locator('[data-testid="cmp-inv-node"][data-workflow="candidate"][data-depth="3"]').first();
  await expect(leaf).toContainText("candidate@1");
  const leafRun = (await leaf.getAttribute("data-run"))!;
  // drill into the child: the run view shows that invocation's data
  await leaf.click();
  await expect(run).toHaveAttribute("data-shown", leafRun);
  await expect(run.getByTestId("cmp-inv-showing")).toHaveText(`child run ${leafRun.slice(0, 8)}`);
  await expect(run.locator(".wf-run-head")).toContainText("workflow candidate r1");
  await expect(run.getByTestId("dat-invocation").first()).toBeVisible();
  await expect(run.locator('[data-testid="dat-invocation"][data-node="analyze"]').first()).toBeVisible();
  const data = (await call("GET", `/workflows/runs/${leafRun}/data`)).body;
  expect(data.identity.workflow).toBe("candidate");
  // and back to the root
  await run.getByTestId("cmp-inv-root").click();
  await expect(run).toHaveAttribute("data-shown", rid);
  await expect(run.locator(".wf-run-head")).toContainText("workflow optimize r1");
  await expect(run.getByTestId("cmp-inv-root")).toHaveCount(0);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- AGT-02 / AGT-03: switch a Task to a workflow
test("a Task switches to round-cycle@1: route repair, keep as draft; a full repair commits a revision", async ({ page }) => {
  const { call, errs } = await login(page);
  expect((await call("POST", "/workflows/templates/optimize")).status).toBe(201);
  await importFresh(call, leafy());
  await importFresh(call, leafy("leafy-c"));
  let view = await openFromList(page, "leafy");
  await selectNode(view, "step");
  let ins = inspector(view);
  const impl = ins.getByTestId("cmp-impl");
  await expect(impl.getByTestId("cmp-impl-skill")).toBeChecked();
  await impl.getByTestId("cmp-impl-workflow").check();
  let sw = impl.getByTestId("cmp-switch");
  await sw.getByTestId("cmp-switch-workflow").selectOption("round-cycle");
  await expect(sw.getByTestId("cmp-switch-revision")).toHaveValue("1");
  await sw.getByTestId("cmp-switch-preview").click();
  let res = sw.getByTestId("cmp-switch-result");
  await expect(res).toHaveAttribute("data-runnable", "false");
  await expect(res.getByTestId("cmp-before")).toHaveText("handler demo.copy");
  await expect(res.getByTestId("cmp-after")).toHaveText("workflow round-cycle@1");
  await expect(res.getByTestId("cmp-kept")).toContainText("routes none");
  const rr = res.locator('[data-testid="cmp-diag"][data-code="route_repair"]');
  await expect(rr).toContainText("lost outcomes: done");
  await expect(rr).toContainText("completed, partial");
  await expect(sw.getByTestId("cmp-switch-commit")).toBeDisabled();
  // one destination per return, then preview again: the route repair is gone, the unbound ports remain
  await res.getByTestId("cmp-repair-next-completed").selectOption("node:done");
  await res.getByTestId("cmp-repair-next-partial").selectOption("node:done");
  await res.getByTestId("cmp-switch-repair").click();
  await expect(res.getByTestId("cmp-repair-sent")).toContainText('"next"');
  await expect(res.locator('[data-testid="cmp-diag"][data-code="route_repair"]')).toHaveCount(0);
  await expect(res.locator('[data-testid="cmp-diag"][data-code="missing_input"]').first()).toBeVisible();
  await expect(sw.getByTestId("cmp-switch-commit")).toBeDisabled();
  // keep it as the draft: the head stays revision 1
  await sw.getByTestId("cmp-switch-draft").click();
  await expect(view.getByTestId("wf-msg")).toContainText("kept as the draft of leafy");
  await expect(view).toHaveAttribute("data-draft", "true");
  await expect(view).toHaveAttribute("data-saved", "1");
  await expect(op(view, "step")).toHaveAttribute("data-kind", "workflowAgent");
  const stored = (await call("GET", "/workflows/leafy")).body;
  expect(stored.definition.revision).toBe(1);
  expect(stored.definition.nodes.step.kind).toBe("task");
  expect(stored.draft.definition.nodes.step).toMatchObject({ kind: "workflowAgent", workflow: { id: "round-cycle", revision: 1 }, next: { completed: { node: "done" }, partial: { node: "done" } } });
  // a draft blocks a second switch until it is published or discarded
  await selectNode(view, "done");
  await selectNode(view, "step");
  await inspector(view).getByTestId("cmp-change-revision").click();
  await expect(inspector(view).getByTestId("cmp-switch-blocked")).toContainText("draft");

  // a complete repair (routes, inputs and outputs, one new data record) is runnable and commits revision 2
  view = await openFromList(page, "leafy-c");
  await selectNode(view, "step");
  ins = inspector(view);
  await ins.getByTestId("cmp-impl-workflow").check();
  sw = ins.getByTestId("cmp-switch");
  await sw.getByTestId("cmp-switch-workflow").selectOption("round-cycle");
  await sw.getByTestId("cmp-switch-preview").click();
  res = sw.getByTestId("cmp-switch-result");
  await res.getByTestId("cmp-repair-next-completed").selectOption("node:done");
  await res.getByTestId("cmp-repair-next-partial").selectOption("node:done");
  await res.getByTestId("cmp-repair-in-baseUs").selectOption("base");
  await res.getByTestId("cmp-repair-in-outerRound").selectOption("outer");
  await res.getByTestId("cmp-repair-out-verifiedUs").selectOption("got");
  await res.getByTestId("cmp-repair-out-savedUs").selectOption("+new");
  await res.getByTestId("cmp-switch-repair").click();
  await expect(res).toHaveAttribute("data-runnable", "true");
  await expect(res.getByTestId("cmp-diag-none")).toBeVisible();
  await sw.getByTestId("cmp-switch-commit").click();
  await expect(view).toHaveAttribute("data-saved", "2");
  await expect(view.getByTestId("wf-msg")).toContainText("now calls round-cycle@1");
  await expect(op(view, "step").getByTestId("ncv-node-meta")).toHaveText("Workflow Agent · round-cycle@1");
  const c = (await call("GET", "/workflows/leafy-c")).body.definition;
  expect(c.revision).toBe(2);
  expect(c.nodes.step).toMatchObject({ kind: "workflowAgent", in: { baseUs: "base", outerRound: "outer" }, out: { verifiedUs: "got", savedUs: "savedUs" } });
  expect(c.data.savedUs).toEqual({ type: "DeltaUs" });
  expect((await call("GET", "/workflows/leafy-c?revision=1")).body.definition.nodes.step.kind).toBe("task");
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- VIS-02: Extract as Agent
test("Extract as Agent refuses half a fork with the missing boundary, and extracts a whole step", async ({ page }) => {
  const { call, errs } = await login(page);
  await importFresh(call, copyChild);
  await importFresh(call, fan);
  await importFresh(call, leafy("leafy-x"));
  await call("DELETE", "/workflows/leafy-step");
  let view = await openFromList(page, "fan");
  await expect(op(view, "callA").getByTestId("ncv-node-meta")).toHaveText("Workflow Agent · copy-child@1");
  await op(view, "fork").locator("rect").first().click({ modifiers: ["Shift"] });
  await op(view, "callA").locator("rect").first().click({ modifiers: ["Shift"] });
  await expect(op(view, "callA")).toHaveAttribute("data-marked", "true");
  await view.getByTestId("ncv-extract").click();
  let ex = view.getByTestId("cmp-extract");
  await expect(ex).toHaveAttribute("data-nodes", "fork,callA");
  await ex.getByTestId("cmp-extract-id").fill("half");
  await ex.getByTestId("cmp-extract-preview").click();
  const res = ex.getByTestId("cmp-extract-result");
  await expect(res).toHaveAttribute("data-runnable", "false");
  const cut = res.locator('[data-testid="cmp-diag"][data-code="incomplete_boundary"]');
  await expect(cut).toHaveAttribute("data-missing", "callB,join");
  await expect(cut.getByTestId("cmp-missing")).toContainText("callB");
  await expect(res.getByTestId("cmp-extract-boundary")).toContainText("fork");
  await expect(ex.getByTestId("cmp-extract-commit")).toBeDisabled();
  expect((await call("GET", "/workflows/half")).status).toBe(404);
  expect((await call("GET", "/workflows/fan")).body.definition.revision).toBe(1);
  // marking the missing nodes changes the selection (the preview is then asked again)
  await res.getByTestId("cmp-extract-add-missing").click();
  await expect(ex).toHaveAttribute("data-nodes", "fork,callA,callB,join");
  await expect(ex.getByTestId("cmp-extract-result")).toHaveCount(0);

  // a whole step: one entry, one exit; the child and the caller's next revision are stored together
  view = await openFromList(page, "leafy-x");
  await selectNode(view, "step");
  await view.getByTestId("ncv-extract").click();
  ex = view.getByTestId("cmp-extract");
  await expect(ex).toHaveAttribute("data-nodes", "step");
  await ex.getByTestId("cmp-extract-id").fill("leafy-step");
  await ex.getByTestId("cmp-extract-preview").click();
  await expect(ex.getByTestId("cmp-extract-result")).toHaveAttribute("data-runnable", "true");
  await expect(ex.getByTestId("cmp-extract-interface")).toContainText("inputs base (LatencyUs)");
  await expect(ex.getByTestId("cmp-extract-interface")).toContainText("returns completed");
  await ex.getByTestId("cmp-extract-commit").click();
  await expect(view).toHaveAttribute("data-saved", "2");
  await expect(view.getByTestId("wf-msg")).toContainText("leafy-step@1");
  const calls = view.locator('[data-testid="dat-op"][data-kind="workflowAgent"]');
  await expect(calls).toHaveCount(1);
  await expect(calls.getByTestId("ncv-node-meta")).toHaveText("Workflow Agent · leafy-step@1");
  expect((await call("GET", "/workflows/leafy-step")).body.definition.revision).toBe(1);
  expect(errs).toEqual([]);
});
