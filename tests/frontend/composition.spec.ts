/** Workflow composition in the editor (requirements V7, contracts/Composition.md; docs/WORKFLOWS.md "Composition"),
 * against the real backend (backend/app/workflows/agents.py, native/calls.py). Nothing is mocked.
 *
 * The three-level reference project (optimize@1 → round-cycle@1 → candidate@1) comes from its template; the small
 * graphs (`leafy`, `copy-child`, `fan`) are the ones tests/backend/test_workflows_composition.py builds, imported
 * through the API. Every change is made in the UI (call node, open child, switch, repair, draft, extract, the
 * invocation tree) and confirmed through the API. The database outlives a test: each test deletes what it changes. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { openStudio } from "./agentstudio_helpers";
import fs from "fs";
import path from "path";

const TOKEN = "test-access-token-0123456789abcdef";
const REG = "composition-fixture@1";
const PART_K = path.join(__dirname, "..", "..", "backend", "app", "workflows", "native", "composition");
const partK = (name: string) => JSON.parse(fs.readFileSync(path.join(PART_K, `${name}.json`), "utf-8"));

test.use({ viewport: { width: 1680, height: 1000 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
// the template's leaves are callers of the shipped Skills and model (library.spec.ts counts them): callers go first
const MADE = ["round-fork", "cand-x", "cand-part", "k-optimize", "k-round", "k-candidate", "leafy", "leafy-c", "leafy-x", "leafy-step", "leafy-w", "leafy-wstep", "half", "fan", "copy-child", "optimize", "round-cycle", "candidate"];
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
  await openStudio(page, "workflows");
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
  await openStudio(page, "workflows");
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
/** Select a node with the keyboard (Enter on an already selected call would open its child: it is left as it is). */
async function selectNode(view: Locator, node: string) {
  if ((await inspector(view).count()) && (await inspector(view).getAttribute("data-node")) === node) return;
  await op(view, node).first().focus();
  await op(view, node).first().press("Enter");
  await expect(inspector(view)).toHaveAttribute("data-node", node);
}
const ports = async (view: Locator, node: string, dir: string) => (await op(view, node).locator(`[data-testid="dat-port"][data-dir="${dir}"]`).allTextContents()).map((t) => t.replace("⚠", "").trim());
const dat = (view: Locator, key: string) => view.locator(`[data-testid="dat-node"][data-data="${key}"]`);
const stencil = (view: Locator, id: string) => view.locator(`[data-testid="ncv-stencil"][data-stencil="${id}"]`);
async function selectData(view: Locator, key: string) {
  await dat(view, key).focus();
  await dat(view, key).press("Enter");
  await expect(view.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", key);
}
async function rename(view: Locator, field: string, to: string) {
  await view.getByTestId(field).fill(to);
  await view.getByTestId(`${field}-apply`).click();
}
/** Build on the canvas: a run input (a Data stencil, named, typed, an input of the run). */
async function runInput(view: Locator, name: string, type: string, input: string) {
  await stencil(view, "data").click();
  await expect(view.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", "data");
  await rename(view, "ncv-data-name", name);
  await view.getByTestId("ncv-data-type").selectOption(type);
  await view.getByTestId("ncv-data-origin").selectOption("input");
  await view.getByTestId("ncv-data-input").fill(input);
}
/** Place a handler stencil (at the top level: the selection is moved there first) and give the node its id. */
async function placeHandler(view: Locator, handler: string, id: string) {
  await stencil(view, handler).click();
  const placed = handler.slice(handler.lastIndexOf(".") + 1);
  await expect(inspector(view)).toHaveAttribute("data-node", placed);
  if (placed !== id) {
    await rename(view, "ncv-name", id);
    await expect(inspector(view)).toHaveAttribute("data-node", id);
  }
}
async function renameData(view: Locator, key: string, to: string) {
  await selectData(view, key);
  await rename(view, "ncv-data-name", to);
  await expect(view.getByTestId("ncv-data-inspector")).toHaveAttribute("data-data", key.replace(/[^/]+$/, to));
}
async function bind(view: Locator, node: string, inputs: Record<string, string>) {
  await selectNode(view, node);
  for (const [p, d] of Object.entries(inputs)) await view.getByTestId(`ncv-in-${p}`).selectOption(d);
}
async function routeTo(view: Locator, node: string, outcome: string, kind: "node" | "repeat" | "exit", target: string) {
  await selectNode(view, node);
  await view.getByTestId(`ncv-route-kind-${outcome}`).selectOption(kind);
  await view.getByTestId(`ncv-route-target-${outcome}`).selectOption(target);
  if (kind !== "node") await expect(view.locator(`[data-testid="dat-route"][data-from="${node}"][data-outcome="${outcome}"]`)).toHaveAttribute("data-kind", kind);
}
/** Mark nodes (Shift+click) and group them into a Loop with the given id. */
async function group(view: Locator, nodes: string[], id: string) {
  for (const n of nodes) await op(view, n).locator("rect").first().click({ modifiers: ["Shift"] });
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-group").click();
  await expect(inspector(view)).toHaveAttribute("data-kind", "loop");
  await rename(view, "ncv-name", id);
  await expect(inspector(view)).toHaveAttribute("data-node", id);
}
/** In an unsaved graph, switch the selected Agent to a child workflow: it is built from the child's interface. */
async function useWorkflowHere(view: Locator, node: string, child: string, revision = 1) {
  await selectNode(view, node);
  await inspector(view).getByTestId("cmp-impl-workflow").check();
  const sw = inspector(view).getByTestId("cmp-switch");
  await expect(sw).toHaveAttribute("data-local", "true");
  await sw.getByTestId("cmp-switch-workflow").selectOption(child);
  await expect(sw.getByTestId("cmp-switch-revision")).toHaveValue(String(revision));
  await sw.getByTestId("cmp-switch-apply").click();
  await expect(op(view, node)).toHaveAttribute("data-kind", "workflowAgent");
  await expect(op(view, node).getByTestId("ncv-node-meta")).toHaveText(`Workflow Agent · ${child}@${revision}`);
}
const blankDraft = async (call: Call, id: string) => {
  await call("DELETE", `/workflows/${id}`);
  const r = await call("PUT", `/workflows/${id}/draft`, { definition: { schemaVersion: 4, id, registry: REG, entry: "", data: {}, nodes: {} }, layout: {}, baseRevision: 0, token: null });
  expect(r.status, JSON.stringify(r.body)).toBe(200);
};
async function publish(view: Locator) {
  await expect(view.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
  await expect(view.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 1.");
  await expect(view).toHaveAttribute("data-saved", "1");
}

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
  // a call has workflow actions and no bound Skill; its Skill / Workflow choice stands on Workflow (CMP-12)
  await expect(ins.getByTestId("ncv-open-skill")).toHaveCount(0);
  await expect(ins.getByTestId("cmp-impl")).toHaveAttribute("data-mode", "workflow");
  await expect(ins.getByTestId("cmp-impl-workflow")).toBeChecked();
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
  // the nested leaf's bound Skill, resolved through the whole call path of the saved caller
  const leafPath = "optimize/tune/roundAgent → round-cycle/attempts/build → candidate/analyze";
  await expect(child.getByTestId("cmp-child-skill-path")).toHaveText(leafPath);
  const b = (await call("GET", "/skill-packages/bound?host=local&workflow=optimize&revision=1&path=tune/roundAgent/attempts/build/analyze")).body.binding;
  expect([b.path, b.workflow, b.skillRef]).toEqual([leafPath, "candidate", "demo.analyst@1"]);
  await child.getByTestId("cmp-child-skill").click();
  const skp = page.getByTestId("skp-view");
  await expect(skp).toHaveAttribute("data-mode", "bound");
  await expect(skp.getByTestId("skp-binding-skill")).toContainText("demo.analyst");
  await expect(skp.getByTestId("skp-source-access")).toHaveAttribute("data-state", "readable");
  // back to the caller: the child view is open where it was left
  await skp.getByTestId("skp-return").click();
  await expect(child).toHaveAttribute("data-workflow", "candidate");
  await expect(child).toHaveAttribute("data-level", "2");
  await child.getByTestId("cmp-crumb-workflow").click();
  await expect(child).toHaveAttribute("data-workflow", "round-cycle");
  await expect(child.getByTestId("cmp-crumb-current")).toHaveText("round-cycle@1");
  // a nested return selects and focuses the call site it came through (crumb, Back, and the call's own crumb)
  await expect(child.getByTestId("cmp-child-node")).toHaveAttribute("data-node", "attempts/build");
  await expect(op(child, "attempts/build")).toBeFocused();
  for (const way of ["cmp-child-up", "cmp-crumb-site"]) {
    await op(child, "attempts/build").dblclick();
    await expect(child).toHaveAttribute("data-workflow", "candidate");
    await (way === "cmp-crumb-site" ? child.locator('[data-testid="cmp-crumb-site"][data-level="1"]') : child.getByTestId(way)).click();
    await expect(child).toHaveAttribute("data-workflow", "round-cycle");
    await expect(child.getByTestId("cmp-child-node")).toHaveAttribute("data-node", "attempts/build");
    await expect(op(child, "attempts/build")).toBeFocused();
  }
  // the child's own actions: its callers (each site adoptable), Edit as draft and Fork
  const callers = child.getByTestId("cmp-child-callers");
  await expect(callers.locator('[data-testid="cmp-child-callers-item"][data-workflow="optimize"]')).toHaveAttribute("data-site", "tune/roundAgent");
  await callers.getByTestId("cmp-child-callers-open").first().click();
  const adopt = child.getByTestId("cmp-adopt");
  await expect(adopt).toHaveAttribute("data-site", "tune/roundAgent");
  await expect(adopt.getByTestId("cmp-adopt-revision")).toHaveValue("1");
  await adopt.getByTestId("cmp-adopt-preview").click();
  await expect(adopt.getByTestId("cmp-adopt-result")).toHaveAttribute("data-unchanged", "true");
  await adopt.getByTestId("cmp-adopt-close").click();
  await expect(child.getByTestId("cmp-child-edit")).toHaveText("Edit round-cycle as draft");
  await expect(child.getByTestId("cmp-child-fork")).toBeDisabled();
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

  // Fork the pinned child: a new workflow opens as a draft copy; the caller still pins round-cycle@1
  await call("DELETE", "/workflows/round-fork");
  await ins.getByTestId("cmp-open-child").click();
  await child.getByTestId("cmp-child-fork-id").fill("round-fork");
  await child.getByTestId("cmp-child-fork").click();
  await expect(nativeView(page).getByTestId("wf-title")).toHaveText("round-fork");
  const fork = (await call("GET", "/workflows/round-fork")).body;
  expect(fork.draft.definition.nodes.attempts.nodes.build.workflow).toEqual({ id: "candidate", revision: 1 });
  expect((await call("GET", "/workflows/optimize")).body.definition.nodes.tune.nodes.roundAgent.workflow).toEqual({ id: "round-cycle", revision: 1 });
  // optimize reopens on the child it was left on; Edit as draft opens round-cycle itself
  await openFromList(page, "optimize");
  await expect(page.getByTestId("cmp-child-view")).toHaveAttribute("data-workflow", "round-cycle");
  await page.getByTestId("cmp-child-edit").click();
  await expect(nativeView(page).getByTestId("wf-title")).toHaveText("round-cycle");
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- CMP-01: part K built on the canvas
test("CMP-01: candidate, round-cycle and optimize are built on the canvas, match part K, and export / reopen with the call layout", async ({ page }) => {
  test.setTimeout(360000);
  const { call, errs } = await login(page);
  // three blank, never-published drafts (the list is read when it opens)
  for (const id of ["k-optimize", "k-round", "k-candidate"]) await call("DELETE", `/workflows/${id}`);
  for (const id of ["k-candidate", "k-round", "k-optimize"]) await blankDraft(call, id);

  // candidate: two leaf Agents and the End
  let view = await openFromList(page, "k-candidate");
  await runInput(view, "base", "LatencyUs", "baseUs");
  await runInput(view, "outer", "Iteration", "outerRound");
  await runInput(view, "attemptNo", "Iteration", "attempt");
  await placeHandler(view, "demo.analyze", "analyze");
  await placeHandler(view, "demo.implement", "implement");
  await placeHandler(view, "demo.returnCandidate", "return");
  // the End's statuses are the graph's returns
  await expect(inspector(view).getByTestId("ncv-returns")).toHaveAttribute("data-returns", "completed");
  await renameData(view, "plan_2", "publicPlan");
  await renameData(view, "patch_2", "publicPatch");
  await bind(view, "analyze", { base: "base", outerRound: "outer", attempt: "attemptNo" });
  await bind(view, "implement", { base: "base", plan: "plan" });
  await bind(view, "return", { plan: "plan", patch: "patch" });
  await routeTo(view, "analyze", "done", "node", "implement");
  await routeTo(view, "implement", "done", "node", "return");
  await publish(view);
  expect((await call("GET", "/workflows/k-candidate")).body.definition).toEqual({ ...partK("candidate"), id: "k-candidate" });

  // round-cycle: an Agent grouped into a Loop, then switched to k-candidate@1 in the unsaved draft
  view = await openFromList(page, "k-round");
  await runInput(view, "base", "LatencyUs", "baseUs");
  await runInput(view, "outer", "Iteration", "outerRound");
  await placeHandler(view, "demo.analyze", "build");
  await placeHandler(view, "demo.check", "check");
  await placeHandler(view, "demo.returnRound", "return");
  await expect(inspector(view).getByTestId("ncv-returns")).toHaveAttribute("data-returns", "completed,partial");
  await group(view, ["build", "check"], "attempts");
  await useWorkflowHere(view, "attempts/build", "k-candidate");
  await expect.poll(async () => (await ports(view, "attempts/build", "in")).sort()).toEqual(["attempt", "baseUs", "outerRound"]);
  expect(await ports(view, "attempts/build", "out")).toEqual(["plan", "patch"]);
  expect(await ports(view, "attempts/build", "outcome")).toEqual(["completed"]);
  await selectNode(view, "attempts");
  await view.getByTestId("ncv-loop-max").fill("2");
  await expect(view.getByTestId("ncv-loop-entry")).toHaveValue("build");
  for (const [port, type] of [["latency", "LatencyUs"], ["saving", "DeltaUs"]]) {
    await view.getByTestId("ncv-results").getByTestId("ncv-new-type").selectOption(type);
    await view.getByTestId("ncv-result-new").fill(port);
    await view.getByTestId("ncv-result-add").click();
  }
  await view.getByTestId("ncv-exit-new").fill("accepted");
  await view.getByTestId("ncv-exit-add").click();
  for (const [key, to] of [["attempts/iteration", "attempt"], ["attempts/verified", "measured"], ["attempts/saved", "gain"], ["latency", "latest"], ["saving", "delta"], ["reason", "why"], ["verifiedUs", "verified"], ["savedUs", "saved"]]) await renameData(view, key, to);
  await selectNode(view, "attempts");
  for (const r of ["accepted", "budget_exhausted"]) {
    await view.getByTestId(`ncv-publish-${r}-latency`).selectOption("measured");
    await view.getByTestId(`ncv-publish-${r}-saving`).selectOption("gain");
    await view.getByTestId(`ncv-exit-next-${r}`).selectOption("return");
  }
  await bind(view, "attempts/build", { baseUs: "base", outerRound: "outer", attempt: "attempt" });
  await bind(view, "attempts/check", { base: "base", plan: "plan", patch: "patch" });
  await bind(view, "return", { latency: "latest", saving: "delta", reason: "why" });
  await routeTo(view, "attempts/build", "completed", "node", "check");
  await routeTo(view, "attempts/check", "accepted", "exit", "accepted");
  await routeTo(view, "attempts/check", "rejected", "repeat", "build");
  await publish(view);
  const rc = partK("round-cycle");
  rc.id = "k-round";
  rc.nodes.attempts.nodes.build.workflow = { id: "k-candidate", revision: 1 };
  expect((await call("GET", "/workflows/k-round")).body.definition).toEqual(rc);

  // optimize: the Round Agent at the top level switched to k-round@1, then grouped with the comparison into the Loop
  view = await openFromList(page, "k-optimize");
  await runInput(view, "start", "LatencyUs", "startUs");
  await runInput(view, "goal", "LatencyUs", "goalUs");
  await placeHandler(view, "demo.analyze", "roundAgent");
  await useWorkflowHere(view, "roundAgent", "k-round");
  await expect.poll(() => ports(view, "roundAgent", "outcome")).toEqual(["completed", "partial"]);
  await placeHandler(view, "decision", "compare");
  await view.getByTestId("ncv-op").selectOption("lte");
  await placeHandler(view, "branch", "route");
  await placeHandler(view, "demo.finish", "finish");
  await group(view, ["roundAgent", "compare", "route"], "tune");
  await view.getByTestId("ncv-loop-max").fill("2");
  await view.getByTestId("ncv-slots").getByTestId("ncv-new-type").selectOption("LatencyUs");
  await view.getByTestId("ncv-slot-new").fill("baseline");
  await view.getByTestId("ncv-slot-add").click();
  await view.getByTestId("ncv-slot-initial-baseline").selectOption("start");
  await view.getByTestId("ncv-results").getByTestId("ncv-new-type").selectOption("LatencyUs");
  await view.getByTestId("ncv-result-new").fill("latency");
  await view.getByTestId("ncv-result-add").click();
  for (const r of ["target_met", "round_exhausted"]) {
    await view.getByTestId("ncv-exit-new").fill(r);
    await view.getByTestId("ncv-exit-add").click();
  }
  for (const [key, to] of [["tune/iteration", "round"], ["tune/verifiedUs", "verified"], ["tune/savedUs", "saved"], ["tune/value", "met"], ["latency", "last"], ["reason", "why"]]) await renameData(view, key, to);
  await bind(view, "tune/roundAgent", { baseUs: "current", outerRound: "round" });
  await bind(view, "tune/compare", { left: "verified", right: "goal" });
  await bind(view, "tune/route", { selector: "met" });
  await bind(view, "finish", { latency: "last", reason: "why" });
  await routeTo(view, "tune/roundAgent", "completed", "node", "compare");
  await routeTo(view, "tune/roundAgent", "partial", "exit", "round_exhausted");
  await routeTo(view, "tune/compare", "done", "node", "route");
  await routeTo(view, "tune/route", "true", "exit", "target_met");
  await routeTo(view, "tune/route", "false", "repeat", "roundAgent");
  await selectNode(view, "tune");
  await expect(view.getByTestId("ncv-loop-entry")).toHaveValue("roundAgent");
  await view.getByTestId("ncv-slot-feedback-baseline-roundAgent").selectOption("verified");
  for (const r of ["target_met", "round_exhausted", "budget_exhausted"]) {
    await view.getByTestId(`ncv-publish-${r}-latency`).selectOption("verified");
    await view.getByTestId(`ncv-exit-next-${r}`).selectOption("finish");
  }
  await publish(view);
  const opt = partK("optimize");
  opt.id = "k-optimize";
  opt.nodes.tune.nodes.roundAgent.workflow = { id: "k-round", revision: 1 };
  const built = (await call("GET", "/workflows/k-optimize")).body.definition;
  expect(built).toEqual(opt);
  // it runs in the release's own world (the fixture optimize-default is bound to the workflow optimize itself)
  const run = await call("POST", "/workflows/k-optimize/runs?wait=true", { inputs: { startUs: 100, goalUs: 70 } });
  expect(run.status, JSON.stringify(run.body)).toBe(201);
  expect([run.body.status, run.body.exitReason]).toEqual(["completed", "target_met"]);
  expect((await call("GET", `/workflows/runs/${run.body.id}`)).body.output.outputs.final).toBe(69);

  // the call's layout: expanded inline, collapsed, expanded again (on the canvas and in the inspector), kept in the layout
  const toggle = view.locator('[data-testid="ncv-call-toggle"][data-node="tune/roundAgent"]');
  const layoutOf = async () => (await call("GET", "/workflows/k-optimize")).body.layout;
  await toggle.click();
  await expect(toggle).toHaveAttribute("data-expanded", "true");
  await expect(op(view, "tune/roundAgent").getByTestId("ncv-call-child")).toHaveCount(4);
  await expect(op(view, "tune/roundAgent").locator('[data-testid="ncv-call-child"][data-node="attempts/build"]')).toContainText("k-candidate@1");
  // its ports stay the interface on the boundary
  expect(await ports(view, "tune/roundAgent", "out")).toEqual(["verifiedUs", "savedUs"]);
  await toggle.click();
  await expect(toggle).toHaveAttribute("data-expanded", "false");
  await expect(op(view, "tune/roundAgent").getByTestId("ncv-call-child")).toHaveCount(0);
  await expect.poll(async () => (await layoutOf()).calls?.["tune/roundAgent"]?.expanded).toBe(false);
  await selectNode(view, "tune/roundAgent");
  const expand = inspector(view).getByTestId("cmp-call-expand");
  await expand.click();
  await expect(expand).toHaveAttribute("aria-pressed", "true");
  await expand.click();
  await expect(toggle).toHaveAttribute("data-expanded", "false");
  await expand.click();
  await expect(toggle).toHaveAttribute("data-expanded", "true");
  await expect.poll(async () => (await layoutOf()).calls?.["tune/roundAgent"]?.expanded).toBe(true);

  // the opened child is kept too (view.open): a double-click opens it, a reload shows it again, closing returns to the call
  await op(view, "tune/roundAgent").locator("rect").first().dblclick();
  const child = page.getByTestId("cmp-child-view");
  await expect(child).toHaveAttribute("data-workflow", "k-round");
  await expect.poll(async () => (await layoutOf()).view?.open).toEqual(["tune/roundAgent"]);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  view = await openFromList(page, "k-optimize");
  await expect(page.getByTestId("cmp-child-view")).toHaveAttribute("data-workflow", "k-round");
  await page.getByTestId("cmp-child-close").click();
  await expect(page.getByTestId("cmp-child-view")).toHaveCount(0);
  await expect(inspector(view)).toHaveAttribute("data-node", "tune/roundAgent");
  await expect(op(view, "tune/roundAgent")).toBeFocused();
  await expect.poll(async () => (await layoutOf()).view?.open ?? null).toBeNull();
  // Enter on the selected call opens it as well
  await op(view, "tune/roundAgent").press("Enter");
  await expect(page.getByTestId("cmp-child-view")).toHaveAttribute("data-workflow", "k-round");
  await page.getByTestId("cmp-crumb-root").click();
  await expect(page.getByTestId("cmp-child-view")).toHaveCount(0);

  // export, delete, import: the same graph, and the call is still expanded
  await view.getByTestId("wf-more").click();
  const [download] = await Promise.all([page.waitForEvent("download"), view.getByTestId("wf-export").click()]);
  const text = fs.readFileSync((await download.path())!, "utf-8");
  const project = JSON.parse(text);
  expect(project["workflow.json"]).toEqual(built);
  expect(project["layout.json"].calls["tune/roundAgent"]).toEqual({ expanded: true });
  await view.getByTestId("wf-more").click();
  await view.getByTestId("wf-delete").click();
  await page.getByTestId("confirm-ok").click();
  await expect(page.locator('[data-testid="wf-item"][data-wf="k-optimize"]')).toHaveCount(0);
  const [chooser] = await Promise.all([page.waitForEvent("filechooser"), page.getByTestId("wf-import").click()]);
  await chooser.setFiles({ name: "k-optimize.project.json", mimeType: "application/json", buffer: Buffer.from(text) });
  view = nativeView(page);
  await expect(view).toHaveAttribute("data-saved", "1");
  await expect(view.locator('[data-testid="ncv-call-toggle"][data-node="tune/roundAgent"]')).toHaveAttribute("data-expanded", "true");
  expect((await call("GET", "/workflows/k-optimize")).body.definition).toEqual(built);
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

  // the run met its goal at 69 µs: 2 Round invocations, 3 Candidate invocations
  const got = (await call("GET", `/workflows/runs/${rid}`)).body;
  expect([got.status, got.exitReason, got.output.outputs.final]).toEqual(["completed", "target_met", 69]);
  await expect(run.getByTestId("dat-run-status")).toHaveText("completed");
  await expect(tree.locator('[data-testid="cmp-inv-node"][data-workflow="candidate"]')).toHaveCount(3);
  await expect(tree.getByTestId("cmp-inv-details")).toHaveAttribute("data-run", rid);
  await expect(tree.getByTestId("cmp-inv-path")).toHaveText("the root run");
  // the two calls of the same child are selected one by one: their own inputs and returned versions
  const details = tree.getByTestId("cmp-inv-details");
  const seen: string[] = [];
  for (const [i, base, verified] of [[0, "100", "76"], [1, "76", "69"]] as const) {
    const r = rounds.nth(i);
    const rr = (await r.getAttribute("data-run"))!;
    await r.click();
    await expect(r).toHaveAttribute("aria-pressed", "true");
    await expect(rounds.nth(1 - i)).toHaveAttribute("aria-pressed", "false");
    await expect(details).toHaveAttribute("data-run", rr);
    await expect(details.getByTestId("cmp-inv-path")).toHaveText(`optimize/tune[${i + 1}]/roundAgent`);
    await expect(details.getByTestId("cmp-inv-iteration")).toContainText(`parent iteration ${i + 1}`);
    await expect(details.locator('[data-testid="cmp-inv-inputs-item"]').filter({ hasText: "baseUs" })).toHaveAttribute("data-value", base);
    await expect(details.locator('[data-testid="cmp-inv-returned-item"]').filter({ hasText: "verifiedUs" })).toHaveAttribute("data-value", verified);
    await expect(details.getByTestId("cmp-inv-returned")).toContainText(`= ${verified}`);
    await expect(tree.getByTestId("cmp-inv-canvas")).toHaveAttribute("data-workflow", "round-cycle");
    seen.push(`${await details.getByTestId("cmp-inv-inputs").getAttribute("data-versions")}|${await details.getByTestId("cmp-inv-returned").getAttribute("data-versions")}`);
  }
  expect(seen[0]).not.toEqual(seen[1]);

  // a child the viewer may not see is a placeholder (the tree is read per viewer); a reviewer sees it again
  expect((await call("POST", "/library/visibility", { workflow: "candidate", visibility: "reviewer" })).status).toBe(200);
  try {
    await page.reload();
    await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
    const again = await openFromList(page, "optimize");
    await again.getByTestId("wf-tab-runs").click();
    await again.locator(`[data-testid="wf-run-item"][data-run="${rid}"]`).click();
    const t2 = again.getByTestId("cmp-invocations");
    await expect(t2.locator('[data-testid="cmp-inv-node"][data-restricted="true"]')).toHaveCount(3);
    await expect(t2.locator('[data-testid="cmp-inv-node"][data-workflow="candidate"]')).toHaveCount(0);
    await expect(t2.locator('[data-testid="cmp-inv-node"][data-workflow="round-cycle"]')).toHaveCount(2);
    await expect(t2).not.toContainText("candidate");
    await again.getByTestId("dat-viewer").selectOption("reviewer");
    await expect(t2.locator('[data-testid="cmp-inv-node"][data-workflow="candidate"]')).toHaveCount(3);
    await expect(t2.locator('[data-testid="cmp-inv-node"][data-restricted="true"]')).toHaveCount(0);
    await again.getByTestId("dat-viewer").selectOption("author");
    await expect(t2.locator('[data-testid="cmp-inv-node"][data-restricted="true"]')).toHaveCount(3);
  } finally {
    expect((await call("POST", "/library/visibility", { workflow: "candidate", visibility: "public" })).status).toBe(200);
  }
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- AGT-02 / AGT-03: switch a Task to a workflow
test("a Task switches to round-cycle@1: route repair, keep as draft; a full repair commits a revision", async ({ page }) => {
  const { call, errs } = await login(page);
  expect((await call("POST", "/workflows/templates/optimize")).status).toBe(201);
  await importFresh(call, leafy());
  await importFresh(call, leafy("leafy-c"));
  await importFresh(call, copyChild);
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
  // with a draft, a second switch is built in the working copy (checked and stored when it is saved), not previewed on the head
  await selectNode(view, "done");
  await selectNode(view, "step");
  await inspector(view).getByTestId("cmp-change-revision").click();
  await expect(inspector(view).getByTestId("cmp-switch")).toHaveAttribute("data-local", "true");
  await expect(inspector(view).getByTestId("cmp-switch-apply")).toBeVisible();
  await expect(inspector(view).getByTestId("cmp-switch-preview")).toHaveCount(0);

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
  // the old revision still runs as it was (a Task, no child); the new one calls round-cycle@1
  const old = await call("POST", "/workflows/leafy-c/runs?wait=true", { revision: 1, inputs: { baseUs: 100 } });
  expect(old.status, JSON.stringify(old.body)).toBe(201);
  expect([old.body.status, old.body.revision]).toEqual(["completed", 1]);
  expect((await call("GET", `/workflows/runs/${old.body.id}/invocations`)).body.tree.children ?? []).toEqual([]);
  const now = await call("POST", "/workflows/leafy-c/runs?wait=true", { revision: 2, inputs: { baseUs: 100 } });
  expect([now.status, now.body.revision]).toEqual([201, 2]);
  const kids = (await call("GET", `/workflows/runs/${now.body.id}/invocations`)).body.tree.children;
  expect(kids.map((k: { path: string; workflow: { id: string } }) => [k.path, k.workflow.id])).toEqual([["leafy-c/step", "round-cycle"]]);

  // in a Loop body a return may continue at a node, repeat the body or leave the Loop; the preview shows the new hierarchy
  view = await openFromList(page, "round-cycle");
  await selectNode(view, "attempts/check");
  await inspector(view).getByTestId("cmp-impl-workflow").check();
  sw = inspector(view).getByTestId("cmp-switch");
  await sw.getByTestId("cmp-switch-workflow").selectOption("copy-child");
  await sw.getByTestId("cmp-switch-preview").click();
  res = sw.getByTestId("cmp-switch-result");
  const next = res.getByTestId("cmp-repair-next-completed");
  await expect.poll(() => next.locator("option").evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).value))).toEqual(["", "node:build", "repeat:build", "repeat:check", "exit:accepted", "exit:budget_exhausted"]);
  await expect(res.getByTestId("cmp-dependencies")).toHaveAttribute("data-to", "copy-child@1");
  await expect(res.getByTestId("cmp-preview-hierarchy")).toContainText("copy-child@1");
  await next.selectOption("exit:accepted");
  await sw.getByTestId("cmp-switch-repair").click();
  await expect(res.getByTestId("cmp-repair-sent")).toContainText('"next":{"completed":{"exit":"accepted"}}');
  await expect(res.locator('[data-testid="cmp-diag"][data-code="route_repair"]')).toHaveCount(0);
  await sw.getByTestId("cmp-switch-close").click();
  expect((await call("GET", "/workflows/round-cycle")).body.definition.revision).toBe(1);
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
  await view.getByTestId("ncv-more").click();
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

  // a whole step, from its implementation choice (a child made of its current ports): the child and the caller's next revision are stored together
  view = await openFromList(page, "leafy-x");
  await selectNode(view, "step");
  await inspector(view).getByTestId("cmp-impl-workflow").check();
  await inspector(view).getByTestId("cmp-impl-extract").click();
  ex = inspector(view).getByTestId("cmp-extract");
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

test("a never-published draft creates a child from a node's ports; the working copy calls it and publishes", async ({ page }) => {
  const { call, errs } = await login(page);
  for (const id of ["leafy-w", "leafy-wstep"]) await call("DELETE", `/workflows/${id}`);
  const { revision: _r, ...work } = leafy("leafy-w");
  const r = await call("PUT", "/workflows/leafy-w/draft", { definition: work, layout: {}, baseRevision: 0, token: null });
  expect(r.status, JSON.stringify(r.body)).toBe(200);
  const view = await openFromList(page, "leafy-w");
  await expect(view).not.toHaveAttribute("data-saved", /\d/);
  await selectNode(view, "step");
  await inspector(view).getByTestId("cmp-impl-workflow").check();
  await inspector(view).getByTestId("cmp-impl-extract").click();
  const ex = inspector(view).getByTestId("cmp-extract");
  await expect(ex.getByTestId("cmp-extract-mode")).toHaveAttribute("data-working", "true");
  await expect(ex.getByTestId("cmp-extract-blocked")).toHaveCount(0);
  await ex.getByTestId("cmp-extract-id").fill("leafy-wstep");
  await ex.getByTestId("cmp-extract-preview").click();
  await expect(ex.getByTestId("cmp-extract-result")).toHaveAttribute("data-runnable", "true");
  await expect(ex.getByTestId("cmp-extract-interface")).toContainText("inputs base (LatencyUs)");
  await ex.getByTestId("cmp-extract-commit").click();
  await expect(op(view, "leafy_wstepAgent")).toHaveAttribute("data-kind", "workflowAgent");
  expect((await call("GET", "/workflows/leafy-wstep")).body.definition.revision).toBe(1);
  await publish(view);
  const pub = (await call("GET", "/workflows/leafy-w")).body.definition;
  expect(pub.entry).toBe("leafy_wstepAgent");
  expect(pub.nodes.leafy_wstepAgent.workflow).toEqual({ id: "leafy-wstep", revision: 1 });
  const run = await call("POST", "/workflows/leafy-w/runs?wait=true", { inputs: { baseUs: 9 } });
  expect(run.body.status).toBe("completed");
  expect(errs).toEqual([]);
});

test("Extract as Agent moves two Agent leaves with their grants; the caller's next revision binds the call and runs it", async ({ page }) => {
  const { call, errs } = await login(page);
  await call("DELETE", "/workflows/cand-x");
  await call("DELETE", "/workflows/cand-part");
  await importFresh(call, { ...partK("candidate"), id: "cand-x" });
  const view = await openFromList(page, "cand-x");
  for (const n of ["analyze", "implement"]) await op(view, n).locator("rect").first().click({ modifiers: ["Shift"] });
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-extract").click();
  const ex = view.getByTestId("cmp-extract");
  await expect(ex).toHaveAttribute("data-nodes", "analyze,implement");
  await ex.getByTestId("cmp-extract-id").fill("cand-part");
  await ex.getByTestId("cmp-extract-node").fill("work");
  await ex.getByTestId("cmp-extract-preview").click();
  await expect(ex.getByTestId("cmp-extract-result")).toHaveAttribute("data-runnable", "true");
  const grants = ex.getByTestId("cmp-extract-grants");
  await expect(grants).toContainText("analyze (role demo.analyst, Skill demo.analyst@1");
  await expect(grants).toContainText("implement (role demo.engineer, Skill demo.engineer@1");
  await expect(ex.getByTestId("cmp-extract-child")).toHaveText("cand-part@1 · nodes analyze, implement, return");
  await expect(ex.getByTestId("cmp-extract-scope")).toHaveText("the top level");
  await expect(ex.getByTestId("cmp-extract-call")).toHaveText("work");
  await expect(ex.getByTestId("cmp-extract-callers")).toHaveAttribute("data-count", "0");
  await ex.getByTestId("cmp-extract-commit").click();
  await expect(view).toHaveAttribute("data-saved", "2");
  await expect(op(view, "work").getByTestId("ncv-node-meta")).toHaveText("Workflow Agent · cand-part@1");
  // the child holds both leaves; the caller binds the call to its own records
  const child = (await call("GET", "/workflows/cand-part")).body.definition;
  expect([child.nodes.analyze.skill, child.nodes.implement.skill]).toEqual(["demo.analyst@1", "demo.engineer@1"]);
  const caller = (await call("GET", "/workflows/cand-x")).body.definition;
  const w = caller.nodes.work;
  expect([w.kind, w.workflow, w.next]).toEqual(["workflowAgent", { id: "cand-part", revision: 1 }, { completed: { node: "return" } }]);
  expect(Object.values(w.in).sort()).toEqual(["attemptNo", "base", "outer"]);
  expect(Object.values(w.out).sort()).toEqual(["patch", "plan"]);
  expect(caller.entry).toBe("work");
  expect(Object.keys(caller.nodes).sort()).toEqual(["return", "work"]);
  // revision 2 runs: the leaves now run in the child invocation
  const r = await call("POST", "/workflows/cand-x/runs?wait=true", { revision: 2, inputs: { baseUs: 100, outerRound: 1, attempt: 1 } });
  expect(r.status, JSON.stringify(r.body)).toBe(201);
  expect([r.body.status, r.body.revision]).toEqual(["completed", 2]);
  const kids = (await call("GET", `/workflows/runs/${r.body.id}/invocations`)).body.tree.children;
  expect(kids.map((k: { path: string; workflow: { id: string }; status: string }) => [k.path, k.workflow.id, k.status])).toEqual([["cand-x/work", "cand-part", "completed"]]);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- AGT-04: adopt a new child revision at one site
test("copy-child@2 is adopted at one of two sites from the child's callers; Use as Agent offers the other one", async ({ page }) => {
  const { call, errs } = await login(page);
  await call("DELETE", "/workflows/fan");
  await importFresh(call, copyChild);
  await importFresh(call, fan);
  const v2 = { ...copyChild, revision: 2, nodes: { ...copyChild.nodes, done: { ...copyChild.nodes.done, in: { latency: "latency" } } } };
  expect((await call("POST", "/workflows/import", { text: JSON.stringify(v2) })).status).toBe(201);
  let view = await openFromList(page, "fan");
  // double-click opens the call's child in place; its callers name both sites of fan
  await op(view, "callB").locator("rect").first().dblclick();
  const child = page.getByTestId("cmp-child-view");
  await expect(child).toHaveAttribute("data-workflow", "copy-child");
  await expect(child).toHaveAttribute("data-revision", "1");
  const callers = child.getByTestId("cmp-child-callers");
  await expect(callers.getByTestId("cmp-child-callers-item")).toHaveCount(2);
  await callers.locator('[data-testid="cmp-child-callers-item"][data-site="callB"]').getByTestId("cmp-child-callers-open").click();
  const adopt = child.getByTestId("cmp-adopt");
  await expect(adopt).toHaveAttribute("data-site", "callB");
  await expect(adopt.getByTestId("cmp-adopt-revision")).toHaveValue("2");
  await adopt.getByTestId("cmp-adopt-preview").click();
  const res = adopt.getByTestId("cmp-adopt-result");
  await expect(res).toHaveAttribute("data-runnable", "true");
  await expect(res.getByTestId("cmp-other-sites")).toHaveText("Other calls of copy-child in fan stay as they are: callA");
  await expect(res.getByTestId("cmp-versions")).toContainText("copy-child@1 → copy-child@2");
  await adopt.getByTestId("cmp-adopt-commit").click();
  await expect(view).toHaveAttribute("data-saved", "2");
  await expect(view.getByTestId("wf-msg")).toContainText("callB of fan now calls copy-child@2");
  const d = (await call("GET", "/workflows/fan")).body.definition;
  expect([d.nodes.callA.workflow, d.nodes.callB.workflow]).toEqual([{ id: "copy-child", revision: 1 }, { id: "copy-child", revision: 2 }]);
  for (const [rev, want] of [[1, [1, 1]], [2, [1, 2]]] as const) {
    const run = await call("POST", "/workflows/fan/runs?wait=true", { revision: rev, inputs: { latencyUs: 5, ticket: "T-1" } });
    expect(run.body.status, JSON.stringify(run.body)).toBe("completed");
    const kids = (await call("GET", `/workflows/runs/${run.body.id}/invocations`)).body.tree.children;
    expect(kids.map((k: { path: string; workflow: { revision: number } }) => [k.path, k.workflow.revision])).toEqual([["fan/callA", want[0]], ["fan/callB", want[1]]]);
  }

  // from the child itself: Use as Agent → fan, callA → the preview names callB as the other site; kept as fan's draft
  view = await openFromList(page, "copy-child");
  await view.getByTestId("cmp-use-agent").click();
  const use = view.getByTestId("cmp-use-panel");
  await expect(use.getByTestId("cmp-use-eligible")).toHaveAttribute("data-eligible", "true");
  await expect(use.getByTestId("cmp-use-eligible")).toContainText("inputs latencyUs (LatencyUs) · outputs final (LatencyUs) · returns completed");
  await use.getByTestId("cmp-use-caller").selectOption("fan");
  await use.getByTestId("cmp-use-site").selectOption("callA");
  const ua = use.getByTestId("cmp-adopt");
  await expect(ua).toHaveAttribute("data-caller", "fan");
  await ua.getByTestId("cmp-adopt-preview").click();
  await expect(ua.getByTestId("cmp-other-sites")).toHaveText("Other calls of copy-child in fan stay as they are: callB");
  await ua.getByTestId("cmp-adopt-draft").click();
  await expect(view.getByTestId("ncv-notice")).toHaveText("callA → copy-child@2 is kept as the draft of fan.");
  const f = (await call("GET", "/workflows/fan")).body;
  expect([f.definition.revision, f.draft.definition.nodes.callA.workflow]).toEqual([2, { id: "copy-child", revision: 2 }]);
  expect(errs).toEqual([]);
});

// --------------------------------------------------------------------------- AGT-02: a call back to a Skill-less handler
test("a call site switches back to a handler: route repair, ports bound, committed; the old revision still calls the child", async ({ page }) => {
  const { call, errs } = await login(page);
  await call("DELETE", "/workflows/fan");
  await importFresh(call, copyChild);
  await importFresh(call, fan);
  const view = await openFromList(page, "fan");
  await selectNode(view, "callB");
  const impl = inspector(view).getByTestId("cmp-impl");
  await expect(impl).toHaveAttribute("data-mode", "workflow");
  await impl.getByTestId("cmp-impl-skill").check();
  const sw = impl.getByTestId("cmp-switch");
  await expect(sw).toHaveAttribute("data-target", "handler");
  await expect(sw).toHaveAttribute("data-local", "false");
  await sw.getByTestId("cmp-switch-handler").selectOption("demo.copy");
  await sw.getByTestId("cmp-switch-preview").click();
  const res = sw.getByTestId("cmp-switch-result");
  await expect(res).toHaveAttribute("data-runnable", "false");
  await expect(res.getByTestId("cmp-before")).toHaveText("workflow copy-child@1");
  await expect(res.getByTestId("cmp-after")).toHaveText("handler demo.copy");
  await expect(res.getByTestId("cmp-dependencies")).toHaveAttribute("data-from", "copy-child@1");
  await expect(res.locator('[data-testid="cmp-diag"][data-code="route_repair"]')).toContainText("lost outcomes: completed");
  await res.getByTestId("cmp-repair-next-done").selectOption("node:join");
  await res.getByTestId("cmp-repair-in-latency").selectOption("latency");
  await res.getByTestId("cmp-repair-out-latency").selectOption("bFinal");
  await res.getByTestId("cmp-switch-repair").click();
  await expect(res).toHaveAttribute("data-runnable", "true");
  await sw.getByTestId("cmp-switch-commit").click();
  await expect(view).toHaveAttribute("data-saved", "2");
  await expect(view.getByTestId("wf-msg")).toContainText("callB now runs the handler demo.copy");
  await expect(op(view, "callB")).toHaveAttribute("data-kind", "task");
  await selectNode(view, "callB");
  await expect(inspector(view).getByTestId("cmp-impl")).toHaveAttribute("data-mode", "skill");
  const d = (await call("GET", "/workflows/fan")).body.definition;
  expect(d.nodes.callB).toEqual({ kind: "task", handler: "demo.copy", in: { latency: "latency" }, out: { latency: "bFinal" }, next: { done: { node: "join" } } });
  for (const [rev, paths] of [[1, ["fan/callA", "fan/callB"]], [2, ["fan/callA"]]] as const) {
    const run = await call("POST", "/workflows/fan/runs?wait=true", { revision: rev, inputs: { latencyUs: 5, ticket: "T-1" } });
    expect(run.body.status, JSON.stringify(run.body)).toBe("completed");
    const kids = (await call("GET", `/workflows/runs/${run.body.id}/invocations`)).body.tree.children;
    expect(kids.map((k: { path: string }) => k.path)).toEqual(paths);
  }
  expect(errs).toEqual([]);
});
