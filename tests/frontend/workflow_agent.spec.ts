/* The Agent stencil of the shared workflow canvas (Agent Studio → Workflows): an Agent is placed and configured in
   the workflow itself (+ New Agent, Existing Agent, Agent from Library), validated by the backend, published, run live
   through the isolated fake opencode CLI and pinned in the run's history. Each test makes its own workflows. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { openStudio } from "./agentstudio_helpers";

const TOKEN = "test-access-token-0123456789abcdef";
const LAB = "canvas-lab@1";
type Call = (method: string, url: string, body?: unknown) => Promise<{ status: number; body: any }>;

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });
// the fake opencode's queued answers a test did not use would answer the next spec's turns on this server
test.afterEach(async ({ request }) => { await request.post("/e2e/agent-replies", { data: [], maxRetries: 2 }); });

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
async function openFromList(page: Page, id: string): Promise<Locator> {
  await openStudio(page, "workflows");
  await page.locator(`[data-testid="wf-item"][data-wf="${id}"]`).click();
  const view = page.locator('[data-testid="wf-view"][data-native="true"]');
  await expect(view.getByTestId("dat-graph")).toBeVisible();
  return view;
}
const op = (view: Locator, node: string) => view.locator(`[data-testid="dat-op"][data-node="${node}"]`);
const stencil = (view: Locator, id: string) => view.locator(`[data-testid="ncv-stencil"][data-stencil="${id}"]`);
async function selectNode(view: Locator, node: string) {
  await op(view, node).focus();
  await op(view, node).press("Enter");
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", node);
}
const valid = async (view: Locator) => {
  await expect(view.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
  await expect(view.getByTestId("ncv-diagnostics")).toHaveAttribute("data-count", "0");
};
const reply = (result: number) => "```json\n" + JSON.stringify({ outcome: "done", data: { result } }) + "\n```";

/** A schema-4 draft on the lab release: one run input and the End, nothing between. */
const blank = (id: string) => ({ schemaVersion: 4, id, registry: LAB, entry: "", returns: ["completed"],
  data: { start: { type: "LatencyUs", input: "startUs" }, final: { type: "LatencyUs" } },
  nodes: { done: { kind: "end", handler: "lab.done", in: {}, out: { final: "final" } } } });
const halver = { title: "Halver", role: "a careful latency analyst", instructions: "Halve the latency you are given.",
  model: { adapter: "agent-cli", settings: { provider: "opencode", model: "fake/alpha" } }, skill: "workflow.agent@1", tools: [],
  inputs: { latency: { type: "LatencyUs" } }, outputs: { result: { type: "LatencyUs" } }, outcomes: { done: ["result"] } };
/** start → (the Agent halver) → lab.done, complete and valid. */
const placed = (id: string) => ({ ...blank(id), entry: "first", agents: { halver },
  data: { start: { type: "LatencyUs", input: "startUs" }, half: { type: "LatencyUs" }, final: { type: "LatencyUs" } },
  nodes: { first: { kind: "agent", handler: "agent:halver", role: "agent.halver", skill: "workflow.agent@1", in: { latency: "start" }, out: { result: "half" }, next: { done: { node: "done" } } },
    done: { kind: "end", handler: "lab.done", in: { result: "half" }, out: { final: "final" } } } });
async function draft(call: Call, d: { id: string }) {
  await call("DELETE", `/workflows/${d.id}`);
  expect((await call("PUT", `/workflows/${d.id}/draft`, { definition: d, layout: {}, baseRevision: 0, token: null })).status).toBe(200);
}
async function imported(call: Call, d: { id: string }) {
  await call("DELETE", `/workflows/${d.id}`);
  expect((await call("POST", "/workflows/import", { bundle: d })).status).toBe(201);
}

test("+ New Agent: placed, configured in the inspector, wired, published and run live; the run pins the Agent", async ({ page, request }) => {
  const id = "agent-stencil-built";
  const { call, errs } = await login(page);
  await draft(call, blank(id));
  const view = await openFromList(page, id);
  const node = view.getByTestId("ncv-node-inspector");

  // the Agents category is always there, with its three ways in
  const agents = view.getByTestId("ncv-agents");
  await expect(agents).toContainText("Agents");
  await expect(agents.getByTestId("ncv-existing-agents")).toContainText("Existing Agent: none yet");
  await expect(agents.getByTestId("ncv-library-agent")).toBeEnabled();
  await agents.getByTestId("ncv-new-agent").click();
  await expect(node).toHaveAttribute("data-node", "agent");
  await expect(node).toHaveAttribute("data-kind", "agent");
  const form = view.getByTestId("ncv-agent-form");
  await expect(form).toHaveAttribute("data-agent", "agent");

  // name, role, instructions, model, typed ports
  await view.getByTestId("ncv-agent-title").fill("Halver");
  await view.getByTestId("ncv-agent-title").press("Enter");
  await view.getByTestId("ncv-agent-role").fill("a careful latency analyst");
  await view.getByTestId("ncv-agent-role").press("Enter");
  await view.getByTestId("ncv-agent-instructions").fill("Halve the latency you are given.");
  await view.getByTestId("ncv-agent-instructions").blur();
  await expect(view.getByTestId("ncv-agent-adapter")).toHaveValue("agent-cli");
  await expect(view.getByTestId("ncv-agent-setting-provider")).toHaveValue("opencode");
  await view.getByTestId("ncv-agent-setting-model").fill("fake/alpha");
  await view.getByTestId("ncv-agent-setting-model").press("Enter");
  await expect(view.getByTestId("ncv-agent-skill")).toHaveValue("workflow.agent@1");
  await expect(view.getByTestId("ncv-agent-permissions")).toContainText("Tools: none");
  await view.getByTestId("ncv-agent-out-type-result").selectOption("LatencyUs");
  await view.getByTestId("ncv-agent-in-new-type").selectOption("LatencyUs");
  await view.getByTestId("ncv-agent-in-new").fill("latency");
  await view.getByTestId("ncv-agent-in-add").click();
  await expect(view.locator('[data-testid="ncv-agent-input"][data-port="latency"]')).toBeVisible();
  await expect(view.getByTestId("ncv-agent-writes-done-result")).toBeChecked();

  // wiring and routing are the canvas's own
  await view.getByTestId("ncv-in-latency").selectOption("start");
  await view.getByTestId("ncv-route-kind-done").selectOption("node");
  await view.getByTestId("ncv-route-target-done").selectOption("done");
  await selectNode(view, "done");
  await view.getByTestId("ncv-in-result").selectOption("result");
  await valid(view);
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 1.");
  const s = (await call("GET", `/workflows/${id}`)).body;
  expect(s.errors).toEqual([]);
  const spec = s.definition.agents.agent;
  expect([spec.title, spec.role, spec.instructions, spec.model.adapter, spec.model.settings.model, spec.tools]).toEqual(
    ["Halver", "a careful latency analyst", "Halve the latency you are given.", "agent-cli", "fake/alpha", []]);
  expect(spec.inputs).toEqual({ latency: { type: "LatencyUs" } });
  expect(s.definition.nodes.agent).toMatchObject({ kind: "agent", handler: "agent:agent", role: "agent.agent", skill: "workflow.agent@1" });

  // a live run with a typed input: the fake opencode answers, the run is labelled LIVE and pins the Agent
  await view.getByTestId("wf-tab-runs").click();
  await view.getByTestId("wf-live").check();
  await view.locator('[data-testid="dat-run-source"][data-input="startUs"]').selectOption("typed");
  await view.getByTestId("dat-edit-run_startUs").fill("100");
  await request.post("/e2e/agent-replies", { data: [reply(50)] });
  await view.getByTestId("wf-start").click();
  let rid = "";
  await expect.poll(async () => { rid = ((await call("GET", `/workflows/runs/list?workflow=${id}`)).body.runs[0]?.id) ?? ""; return rid; }, { timeout: 30000 }).not.toBe("");
  await expect.poll(async () => (await call("GET", `/workflows/runs/${rid}`)).body.status, { timeout: 30000 }).toBe("completed");
  const run = (await call("GET", `/workflows/runs/${rid}`)).body;
  expect([run.mode, run.label, run.output.outputs.final]).toEqual(["live", "live", 50]);
  expect(run.resolved._nodes.agent).toMatchObject({ handler: "agent:agent", role: "agent.agent", skill: "workflow.agent@1", modelAdapter: "agent-cli" });
  expect(run.invocations[0].loader.model.observed.model).toBe("fake/alpha");
  await expect(view.locator(`[data-testid="wf-run-item"][data-run="${rid}"]`)).toContainText("LIVE");
  expect(errs).toEqual([]);
});

// e2e shard split
test("Existing Agent reuses one Agent on a second node; a separate copy is made for one node only", async ({ page }) => {
  const id = "agent-stencil-reuse";
  const { call, errs } = await login(page);
  await draft(call, placed(id));
  const view = await openFromList(page, id);
  const form = view.getByTestId("ncv-agent-form");
  await expect(view.getByTestId("ncv-existing-agents")).toHaveText("Existing Agent");
  await stencil(view, "agent:halver").click();
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "halver");
  await expect(form).toHaveAttribute("data-agent", "halver");
  await expect(form).toHaveAttribute("data-users", "2");
  await expect(view.getByTestId("ncv-agent-usage")).toContainText("used by 2 nodes (first, halver)");
  // one spec: a change shows on the other node too
  await view.getByTestId("ncv-agent-role").fill("a terse analyst");
  await view.getByTestId("ncv-agent-role").press("Enter");
  await selectNode(view, "first");
  await expect(view.getByTestId("ncv-agent-role")).toHaveValue("a terse analyst");
  // a separate Agent for this node only
  await view.getByTestId("ncv-agent-split").click();
  await expect(form).toHaveAttribute("data-agent", "halver_2");
  await expect(form).toHaveAttribute("data-users", "1");
  await view.getByTestId("ncv-agent-role").fill("a second opinion");
  await view.getByTestId("ncv-agent-role").press("Enter");
  await selectNode(view, "halver");
  await expect(view.getByTestId("ncv-agent-role")).toHaveValue("a terse analyst");
  await expect(view.getByTestId("ncv-existing-agents")).toHaveText("Existing Agent");
  await expect(stencil(view, "agent:halver_2")).toBeVisible();
  await view.getByTestId("wf-save-draft").click();
  await expect.poll(async () => Object.keys((await call("GET", `/workflows/${id}`)).body.draft?.definition?.agents ?? {}).sort()).toEqual(["halver", "halver_2"]);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Agent from Library copies an Agent placed in another workflow, spec and all", async ({ page }) => {
  const { call, errs } = await login(page);
  await imported(call, placed("agent-stencil-source"));
  const id = "agent-stencil-copy";
  await draft(call, blank(id));
  const view = await openFromList(page, id);
  await view.getByTestId("ncv-library-agent").click();
  const item = view.locator('[data-testid="ncv-library-agent-item"][data-id="agent-stencil-source/halver"]');
  await expect(item).toContainText("Halver");
  await expect(item).toContainText("in agent-stencil-source r1");
  await item.getByTestId("ncv-library-agent-place").click();
  await expect(view.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "halver");
  await expect(view.getByTestId("ncv-agent-title")).toHaveValue("Halver");
  await expect(view.getByTestId("ncv-agent-instructions")).toHaveValue("Halve the latency you are given.");
  await expect(view.getByTestId("ncv-agent-setting-model")).toHaveValue("fake/alpha");
  await view.getByTestId("wf-save-draft").click();
  await expect.poll(async () => (await call("GET", `/workflows/${id}`)).body.draft?.definition?.agents?.halver).toEqual(halver);
  expect(errs).toEqual([]);
});

// e2e shard split
test("The inspector shows the backend's diagnostics of an Agent; a placed Agent never runs on a fixture", async ({ page }) => {
  const id = "agent-stencil-checks";
  const { call, errs } = await login(page);
  await imported(call, placed(id));
  // a fixture run never fakes a placed Agent
  const r = await call("POST", `/workflows/${id}/runs`, { mode: "fixture", inputs: { startUs: 100 } });
  expect([r.status, r.body.error.code]).toEqual([400, "AGENTS_LIVE_ONLY"]);
  const view = await openFromList(page, id);
  await selectNode(view, "first");
  await view.getByTestId("ncv-agent-instructions").fill("");
  await view.getByTestId("ncv-agent-instructions").blur();
  await expect(view.locator('[data-testid="ncv-agent-problem"][data-path="agents.halver.instructions"]')).toBeVisible();
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  await view.getByTestId("ncv-agent-instructions").fill("Halve it.");
  await view.getByTestId("ncv-agent-instructions").blur();
  await valid(view);
  // only the live profile is offered: a placed Agent never runs on a scripted one
  await expect(view.getByTestId("ncv-agent-adapter").locator("option:not([disabled])")).toHaveText(["Host agent CLI (live)"]);
  await expect(view.getByTestId("ncv-agent-scripted")).toHaveCount(0);
  await expect(view.getByTestId("ncv-agent-setting-toolCalls")).toBeAttached();
  expect(errs).toEqual([]);
});

// e2e shard split
test("A schema 3 graph keeps its release Agents under Existing Agent; placing one in the workflow needs schema 4", async ({ page }) => {
  const id = "agent-stencil-schema3";
  const { call, errs } = await login(page);
  await draft(call, { schemaVersion: 3, id, registry: "skill-probe@1", entry: "", data: {}, nodes: {} } as never);
  const view = await openFromList(page, id);
  await expect(view.getByTestId("ncv-new-agent")).toBeDisabled();
  await expect(view.getByTestId("ncv-new-agent")).toHaveAttribute("title", /needs a schema 4 graph/);
  await stencil(view, "fixture.measure_agent").click();
  const node = view.getByTestId("ncv-node-inspector");
  await expect(node).toHaveAttribute("data-kind", "agent");
  await expect(node).toContainText("role fixture.analyst");
  await expect(view.getByTestId("ncv-agent-form")).toHaveCount(0);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Tools and permissions: opt into a read-only source tool on a host collection; the host runs and records each call", async ({ page, request }) => {
  const id = "agent-stencil-tools";
  const { call, errs } = await login(page);
  await draft(call, placed(id));
  const view = await openFromList(page, id);
  await selectNode(view, "first");
  const perms = view.getByTestId("ncv-agent-permissions");
  // least privilege: nothing is ticked, and what is never offered says why
  const summary = view.getByTestId("ncv-agent-access-summary");
  await expect(summary).toContainText("Tools: none");
  await expect(summary).toContainText("depends on the provider");
  await expect(summary).toContainText("opencode applies its own permission rules");
  await expect(summary).not.toContainText("read-only session");
  await expect(view.getByTestId("ncv-agent-tool-sources_search")).not.toBeChecked();
  await expect(view.getByTestId("ncv-agent-not-offered")).toContainText("running commands");
  // a tool without a collection is refused by the backend, under its field
  await view.getByTestId("ncv-agent-tool-sources_read").check();
  await expect(view.locator('[data-testid="ncv-agent-problem"][data-path="agents.halver.access.sources"]')).toBeVisible();
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  await view.getByTestId("ncv-agent-source-team_notes").check();
  await valid(view);
  await expect(perms).toHaveAttribute("data-tools", "sources.read");
  await expect(perms).toHaveAttribute("data-sources", "team-notes");
  await expect(view.getByTestId("ncv-agent-access-summary")).toContainText("run by the host");
  await view.getByTestId("wf-save").click();
  await expect(view.getByTestId("wf-msg")).toHaveText("Published as revision 1.");
  const spec = (await call("GET", `/workflows/${id}`)).body.definition.agents.halver;
  expect([spec.tools, spec.access]).toEqual([["sources.read"], { sources: ["team-notes"] }]);

  // a live run: one permitted read, one refused tool, then the answer
  const answer = "```json\n" + JSON.stringify({ outcome: "done", data: { result: 40 } }) + "\n```";
  await request.post("/e2e/agent-replies", { data: [JSON.stringify({ tool: "sources.read", args: { sourceRef: "team-notes/goal" } }),
    JSON.stringify({ tool: "fs.read", args: { path: "/etc/hosts" } }), answer, answer] });
  const r = await call("POST", `/workflows/${id}/runs?wait=true`, { mode: "live", inputs: { startUs: 100 } });
  expect(r.body.status).toBe("completed");
  const run = (await call("GET", `/workflows/runs/${r.body.id}`)).body;
  expect(run.output.outputs.final).toBe(40);
  expect(run.resolved._nodes.first).toMatchObject({ tools: ["sources.read"], access: { sources: ["team-notes"] } });
  const inv = run.invocations.find((i: any) => i.node === "first");
  expect(inv.tools).toEqual(["sources.read"]);
  expect(inv.authz.map((d: any) => [d.tool, d.allowed])).toEqual([["sources.read", true], ["fs.read", false]]);

  // unticking the last tool removes the access too (nothing is left granted)
  await view.getByTestId("ncv-agent-tool-sources_read").uncheck();
  await expect(view.getByTestId("ncv-agent-access-summary")).toContainText("Tools: none");
  await view.getByTestId("wf-save-draft").click();
  await expect.poll(async () => (await call("GET", `/workflows/${id}`)).body.draft?.definition?.agents?.halver?.access ?? null).toBeNull();
  expect(errs).toEqual([]);
});

// e2e shard split
test("Tools and permissions: a collection this host does not configure is flagged, and a live run of it is refused", async ({ page }) => {
  const id = "agent-stencil-tools-missing";
  const { call, errs } = await login(page);
  const d = placed(id);
  await imported(call, { ...d, agents: { halver: { ...halver, tools: ["sources.search"], access: { sources: ["elsewhere"] } } } });
  const r = await call("POST", `/workflows/${id}/runs`, { mode: "live", inputs: { startUs: 100 } });
  expect([r.status, r.body.error.code]).toEqual([400, "FIXTURE_ONLY"]);
  expect(r.body.error.details.problems.map((p: any) => p.code)).toContain("source_unavailable");
  const view = await openFromList(page, id);
  await selectNode(view, "first");
  await expect(view.getByTestId("ncv-agent-source-elsewhere")).toBeChecked();
  await expect(view.getByTestId("ncv-agent-source-missing")).toContainText("not configured on this host");
  await expect(view.getByTestId("ncv-agent-source-team_notes")).not.toBeChecked();
  expect(errs).toEqual([]);
});

// e2e shard split
test("An Agent no node uses, in any scope, is kept for reuse and removed only when asked; Undo restores it", async ({ page }) => {
  const id = "agent-stencil-unused";
  const { call, errs } = await login(page);
  const d = placed(id) as any;
  d.agents = { halver, deep: { ...halver, title: "Deep" }, spare: "not an Agent spec" };
  // the Agent `deep` is used only inside a Loop body: it counts as used
  d.nodes.again = { kind: "loop", entry: "inner", maxIterations: 1, data: {}, nodes: { inner: { kind: "agent", handler: "agent:deep", role: "agent.deep", skill: "workflow.agent@1", in: {}, out: {}, next: {} } }, next: {} };
  await draft(call, d);
  const view = await openFromList(page, id);
  const unused = view.locator('[data-testid="ncv-unused-agent"]');
  await expect(unused).toHaveCount(1);
  const spare = view.locator('[data-testid="ncv-unused-agent"][data-agent="spare"]');
  await expect(spare).toBeVisible();
  // it is invalid (and blocks publishing), yet still removable
  await expect(spare).toContainText("problem");
  await expect(view.getByTestId("wf-save")).toBeDisabled();
  // asked first: cancelling keeps it
  await spare.getByTestId("ncv-agent-remove").click();
  await expect(view.getByTestId("ncv-agent-remove-panel")).toContainText("Remove the Agent spare?");
  await view.getByTestId("ncv-agent-remove-cancel").click();
  await expect(spare).toBeVisible();
  await spare.getByTestId("ncv-agent-remove").click();
  await view.getByTestId("ncv-agent-remove-confirm").click();
  await expect(spare).toHaveCount(0);
  await view.getByTestId("wf-save-draft").click();
  await expect.poll(async () => Object.keys((await call("GET", `/workflows/${id}`)).body.draft?.definition?.agents ?? {}).sort()).toEqual(["deep", "halver"]);
  // Undo restores it
  await op(view, "first").focus();
  await page.keyboard.press("Control+z");
  await expect(spare).toBeVisible();
  await page.keyboard.press("Control+Shift+z");
  await expect(spare).toHaveCount(0);

  // deleting the last node of an Agent keeps its definition for reuse: it is listed as unused, never dropped silently
  await selectNode(view, "first");
  await view.getByTestId("ncv-more").click();
  await view.getByTestId("ncv-delete").click();
  await view.getByTestId("ncv-delete-confirm").click();
  await expect(view.locator('[data-testid="ncv-unused-agent"][data-agent="halver"]')).toBeVisible();
  await expect(stencil(view, "agent:halver")).toBeVisible();
  await expect(view.locator('[data-testid="ncv-unused-agent"][data-agent="deep"]')).toHaveCount(0);
  // placing it again reuses it, and it is no longer offered for removal
  await stencil(view, "agent:halver").click();
  await expect(view.getByTestId("ncv-agent-form")).toHaveAttribute("data-agent", "halver");
  await expect(unused).toHaveCount(0);
  expect(errs).toEqual([]);
});

// e2e shard split
test("A placed Agent is offered live profiles only; an existing scripted profile and malformed values are shown and correctable", async ({ page }) => {
  const id = "agent-stencil-profile";
  const { call, errs } = await login(page);
  const d = placed(id) as any;
  d.agents.halver = { ...halver, model: { adapter: "scripted", settings: { bogus: 1 } }, outcomes: { done: "result" } };
  await draft(call, d);
  const e = placed(`${id}-extra`) as any;
  e.agents.halver = { ...halver, model: { adapter: "agent-cli", settings: { provider: "opencode", model: "fake/alpha", bogus: 1 } } };
  await draft(call, e);
  const view = await openFromList(page, id);
  await selectNode(view, "first");
  const pick = view.getByTestId("ncv-agent-adapter");
  // the existing choice is shown as it is, can't be chosen again, and says how to fix it
  await expect(pick).toHaveValue("scripted");
  await expect(pick.locator("option:checked")).toHaveText(/can't run a placed Agent/);
  await expect(pick.locator('option[value="scripted"]')).toHaveAttribute("disabled", "");
  await expect(view.getByTestId("ncv-agent-scripted")).toContainText("Choose Host agent CLI (live)");
  await expect(view.getByTestId("ncv-agent-outcome-malformed")).toBeVisible();
  // corrected in place
  await pick.selectOption("agent-cli");
  await expect(view.getByTestId("ncv-agent-scripted")).toHaveCount(0);
  await expect(pick.locator('option[value="scripted"]')).toHaveCount(0);
  await view.getByTestId("ncv-agent-setting-model").fill("fake/alpha");
  await view.getByTestId("ncv-agent-setting-model").press("Enter");
  await view.getByTestId("ncv-agent-writes-done-result").check();
  await expect(view.getByTestId("ncv-agent-outcome-malformed")).toHaveCount(0);
  await view.getByTestId("wf-save-draft").click();
  await expect.poll(async () => (await call("GET", `/workflows/${id}`)).body.draft?.definition?.agents?.halver?.outcomes).toEqual({ done: ["result"] });
  // a setting the profile has not: shown and removable
  const again = await openFromList(page, e.id);
  await selectNode(again, "first");
  await expect(again.locator('[data-testid="ncv-agent-extra-setting"][data-setting="bogus"]')).toContainText("not a setting of this profile");
  await again.getByTestId("ncv-agent-extra-remove-bogus").click();
  await expect(again.getByTestId("ncv-agent-extra-setting")).toHaveCount(0);
  await valid(again);
  // a new Agent starts on the live profile
  await again.getByTestId("ncv-new-agent").click();
  await expect(again.getByTestId("ncv-agent-adapter")).toHaveValue("agent-cli");
  expect(errs).toEqual([]);
});

// e2e shard split
test("When the host's Agent options can't be read the inspector says so and Retry reads them again", async ({ page }) => {
  const id = "agent-stencil-options-down";
  let down = true;
  await page.route("**/api/v1/workflows/agents/options", (r) => (down
    ? r.fulfill({ status: 503, contentType: "application/json", body: JSON.stringify({ error: { code: "UNAVAILABLE", message: "options are down", details: {} } }) })
    : r.continue()));
  const { call, errs } = await login(page);
  await draft(call, placed(id));
  const view = await openFromList(page, id);
  await selectNode(view, "first");
  await expect(view.getByTestId("ncv-agent-options-error")).toContainText("could not be read");
  await expect(view.getByTestId("ncv-agent-tools-error")).toBeVisible();
  await expect(view.getByTestId("ncv-agent-tool-sources_search")).toHaveCount(0);
  down = false;
  await view.getByTestId("ncv-agent-tools-error-retry").click();
  await expect(view.getByTestId("ncv-agent-options-error")).toHaveCount(0);
  await expect(view.getByTestId("ncv-agent-tool-sources_search")).toBeVisible();
  await expect(view.getByTestId("ncv-agent-adapter").locator("option:not([disabled])")).toHaveText(["Host agent CLI (live)"]);
  expect(errs).toEqual([]);
});

// e2e shard split
test("The new input and output type pickers are separate and start on a type the release has", async ({ page }) => {
  const id = "agent-stencil-types";
  const { call, errs } = await login(page);
  await draft(call, blank(id));
  const view = await openFromList(page, id);
  await view.getByTestId("ncv-new-agent").click();
  // canvas-lab@1 has no Text type: its first text scalar is used, never a missing one
  await expect(view.getByTestId("ncv-agent-out-type-result")).toHaveValue("Case");
  await expect(view.getByTestId("ncv-agent-out-type-result").locator("option", { hasText: "(missing)" })).toHaveCount(0);
  const inPick = view.getByTestId("ncv-agent-in-new-type"), outPick = view.getByTestId("ncv-agent-out-new-type");
  await expect(inPick).toHaveValue("Case");
  await expect(outPick).toHaveValue("Case");
  await inPick.selectOption("LatencyUs");
  await expect(outPick).toHaveValue("Case");
  await outPick.selectOption("Boolean");
  await expect(inPick).toHaveValue("LatencyUs");
  await view.getByTestId("ncv-agent-in-new").fill("latency");
  await view.getByTestId("ncv-agent-in-add").click();
  await view.getByTestId("ncv-agent-out-new").fill("ok");
  await view.getByTestId("ncv-agent-out-add").click();
  await expect(view.getByTestId("ncv-agent-in-type-latency")).toHaveValue("LatencyUs");
  await expect(view.getByTestId("ncv-agent-out-type-ok")).toHaveValue("Boolean");
  await view.getByTestId("wf-save-draft").click();
  const spec = (await call("GET", `/workflows/${id}`)).body.draft.definition.agents.agent;
  expect([spec.inputs, spec.outputs]).toEqual([{ latency: { type: "LatencyUs" } }, { result: { type: "Case" }, ok: { type: "Boolean" } }]);
  expect(errs).toEqual([]);
});

test("AGENTS.md files of a placed Agent: a library revision and a written file, in order, with the shared files inherited first", async ({ page }) => {
  const id = "agent-stencil-agentsmd";
  const { call, errs } = await login(page);
  const name = `rules-${Date.now().toString(36)}`;
  const lib = (await call("POST", "/library/agents-md", { name, text: "Report microseconds." })).body;
  expect(lib.ref).toBe(`${name}@1`);
  await draft(call, placed(id));
  const view = await openFromList(page, id);
  await selectNode(view, "first");
  const box = view.getByTestId("ncv-agent-agentsmd");
  await expect(box).toHaveAttribute("data-on", "false");
  await box.getByTestId("ncv-agent-agentsmd-on").check();
  await expect(box).toHaveAttribute("data-on", "true");
  await box.getByTestId("ncv-agent-agentsmd-own-pick").selectOption(lib.ref);
  await box.getByTestId("ncv-agent-agentsmd-own-add").click();
  await box.getByTestId("ncv-agent-agentsmd-own-write").click();
  await box.getByTestId("ncv-agent-agentsmd-own-text").fill("Round up.");
  await box.getByTestId("ncv-agentsmd-shared").locator("summary").click();
  await box.getByTestId("ncv-agentsmd-shared-list-write").click();
  await box.getByTestId("ncv-agentsmd-shared-list-text").fill("Shared first.");
  await view.getByTestId("wf-save-draft").click();
  await expect.poll(async () => {
    const d = (await call("GET", `/workflows/${id}`)).body.draft?.definition;
    return [d?.agentsMd?.map((f: { text: string }) => f.text), d?.agents?.halver?.agentsMd];
  }).toEqual([["Shared first."], { inherit: true, files: [{ ref: lib.ref, title: `${name} r1`, text: "Report microseconds." }, { title: "AGENTS.md 2", text: "Round up." }] }]);
  await valid(view);
  await box.getByTestId("ncv-agent-agentsmd-preview").locator("summary").click();
  // the backend's text, exactly as the Agent's calls get it: the header, each file's label, in order
  const pre = box.getByTestId("ncv-agent-agentsmd-preview-text");
  await expect(pre).toContainText("Project instructions (AGENTS.md)");
  await expect(pre).toContainText(`----- ${name} r1 -----`);
  const text = await pre.textContent();
  expect(text!.indexOf("Shared first.")).toBeLessThan(text!.indexOf("Report microseconds."));
  expect(text!.indexOf("Report microseconds.")).toBeLessThan(text!.indexOf("Round up."));
  await expect(box.getByTestId("ncv-agent-agentsmd-preview-file")).toHaveCount(3);
  // the same library revision in both lists is given once, where the Agent lists it
  await box.getByTestId("ncv-agentsmd-shared-list-pick").selectOption(lib.ref);
  await box.getByTestId("ncv-agentsmd-shared-list-add").click();
  await expect(box.getByTestId("ncv-agent-agentsmd-preview-file")).toHaveCount(3);
  await expect(box.getByTestId("ncv-agent-agentsmd-preview-file").first()).toContainText("AGENTS.md 1");
  expect(errs).toEqual([]);
});

test("AGENTS.md files in the Library: create, revise and see who gives them; an import is named, never revising another file by accident", async ({ page }) => {
  const id = "agent-stencil-agentsmd-lib";
  const { call, errs } = await login(page);
  const name = `lib-${Date.now().toString(36)}`;
  await draft(call, placed(id));
  // the canvas reads the library first (its list is then shared by every picker)
  let view = await openFromList(page, id);
  await selectNode(view, "first");
  await view.getByTestId("ncv-agent-agentsmd-on").check();
  await expect(view.getByTestId("ncv-agent-agentsmd-own-pick")).toBeVisible();

  await openStudio(page, "components");
  const lib = page.getByTestId("lib");
  await lib.getByTestId("lib-agentsmd-create").click();
  const form = lib.getByTestId("lib-agentsmd-new-file");
  await form.getByTestId("lib-agentsmd-name").fill(name);
  await form.getByTestId("lib-agentsmd-description").fill("house rules");
  await form.getByTestId("lib-agentsmd-text").fill("Rule one.");
  await form.getByTestId("lib-agentsmd-save").click();
  const detail = lib.getByTestId("lib-agentsmd");
  await expect(detail).toHaveAttribute("data-name", name);
  await detail.getByTestId("lib-agentsmd-revise").click();
  await detail.getByTestId("lib-agentsmd-text").fill("Rule one.\nRule two.");
  await detail.getByTestId("lib-agentsmd-save").click();
  await expect(detail.locator(`[data-testid="lib-revision"][data-ref="${name}@2"]`)).toBeVisible();
  await expect(lib.getByTestId("lib-message")).toContainText(`Added ${name}@2`);

  // back on the canvas, the picker offers the new revision without a reload
  view = await openFromList(page, id);
  await selectNode(view, "first");
  const box = view.getByTestId("ncv-agent-agentsmd");
  await expect(box.getByTestId("ncv-agent-agentsmd-own-pick").locator(`option[value="${name}@2"]`)).toHaveCount(1);
  // a host file in a folder named like that file is not added to it unless asked
  const dir = path.join(os.tmpdir(), `waw-e2e-${Date.now()}`, name);
  fs.mkdirSync(dir, { recursive: true });
  fs.writeFileSync(path.join(dir, "AGENTS.md"), "Another project's rules.\n");
  await box.getByTestId("ncv-agent-agentsmd-own-path").fill(path.join(dir, "AGENTS.md"));
  await box.getByTestId("ncv-agent-agentsmd-own-import").click();
  await expect(box.getByTestId("ncv-agent-agentsmd-own-import-name")).toHaveValue(name);
  await expect(box.getByTestId("ncv-agent-agentsmd-own-import-taken")).toBeVisible();
  await expect(box.getByTestId("ncv-agent-agentsmd-own-import-save")).toBeDisabled();
  await box.getByTestId("ncv-agent-agentsmd-own-import-name").fill(`${name}-other`);
  await box.getByTestId("ncv-agent-agentsmd-own-import-save").click();
  await expect(box.getByTestId("ncv-agent-agentsmd-own-msg")).toHaveText(`imported as ${name}-other@1`);
  await expect(box.getByTestId("ncv-agent-agentsmd-own-file")).toHaveCount(1);
  const files = (await call("GET", "/library/agents-md")).body.files as { name: string; revisions: unknown[] }[];
  expect(files.find((f) => f.name === name)!.revisions).toHaveLength(2);
  expect(errs).toEqual([]);
});
