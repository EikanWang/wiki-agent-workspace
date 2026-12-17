/** Agent Studio (MS1): a store is added and initialized, a blank project gets its components from the per-kind editors (no JSON),
 * a workflow is drawn from an empty graph on the shared native canvas, published as a frozen revision, run, and
 * stepped in a debug run; Design Time is shown and disabled; a reset asks for confirmation and empties the store.
 *
 * Each test adds its own store (a new name per test), so nothing depends on an earlier test. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { components, newStore } from "./agentstudio_helpers";

const TOKEN = "test-access-token-0123456789abcdef";
const TAKE_SKILL = `---
name: take-width
description: Take up to width from remaining.
parameters: [remaining, width]
requires:
  nonnegative: "remaining >= 0"
  positive: "width > 0"
outputs:
  taken: "min(remaining, width)"
  left: "remaining - min(remaining, width)"
---
# Take width

Return \`taken = min(remaining, width)\` and \`left = remaining - taken\`.
`;
const TAKE_IFACE = { inputs: { remaining: "Integer", width: "Integer" }, outputs: { left: "Integer", taken: "Integer" }, outcomes: { done: ["left", "taken"] } };

test.use({ viewport: { width: 1680, height: 1000 } });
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

/** Open Agent Studio, add a new store and a blank project in it. */
async function blankProject(page: Page, store: string): Promise<{ panel: Locator; view: Locator; project: string }> {
  const { panel, view } = await newStore(page, store);
  await expect(panel.getByTestId("as-projects")).toContainText("No project yet.");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Blank");
  await panel.getByTestId("as-new-project-go").click();
  await expect(view).toHaveAttribute("data-store", store);
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Blank");
  return { panel, view, project: (await view.getAttribute("data-project"))! };
}

/** Create a component: its editor opens on a new draft. */
async function create(view: Locator, kind: string, name: string): Promise<Locator> {
  await components(view);
  await view.getByTestId("as-new-kind").selectOption(kind);
  await view.getByTestId("as-new-name").fill(name);
  await view.getByTestId("as-new-go").click();
  const ed = view.getByTestId("as-editor");
  await expect(ed).toHaveAttribute("data-kind", kind);
  await expect(ed.getByTestId("as-title")).toHaveText(name);
  return ed;
}
/** Validate and freeze revision 1 of the open component. */
async function freeze(ed: Locator) {
  await ed.getByTestId("as-validate").click();
  await expect(ed.getByTestId("as-msg").first()).toHaveText("valid");
  await ed.getByTestId("as-freeze").click();
  await expect(ed.getByTestId("as-msg").first()).toHaveText("revision 1 frozen");
  await expect(ed).toHaveAttribute("data-draft", "false");
}
/** A Skill written in the embedded package editor: rename the root, type SKILL.md, save, check, adopt, freeze. */
async function skill(view: Locator, name: string, root: string, text: string) {
  const ed = await create(view, "skill", name);
  const skp = ed.getByTestId("skp-view");
  await expect(skp.getByTestId("skp-source")).toHaveAttribute("data-path", "SKILL.md");
  await skp.getByTestId("skp-root").click();
  await skp.getByTestId("skp-root-name").fill(root);
  await skp.getByTestId("skp-root-apply").click();
  await expect(skp.getByTestId("skp-title")).toHaveText(root);
  await skp.getByTestId("skp-source").fill(text);
  await skp.getByTestId("skp-save").click();
  await expect(skp.getByTestId("skp-msg")).toContainText("Saved as snapshot");
  await skp.getByTestId("skp-check").click();
  await expect(skp.getByTestId("skp-check-state")).toHaveAttribute("data-state", "passed");
  await expect(ed.getByTestId("as-skill-adopt")).toBeEnabled();
  await ed.getByTestId("as-skill-adopt").click();
  await expect(ed.getByTestId("as-msg").first()).toContainText("package snapshot adopted");
  await freeze(ed);
}

const op = (v: Locator, node: string) => v.locator(`[data-testid="dat-op"][data-node="${node}"]`);
const stencilOf = (v: Locator, id: string) => v.locator(`[data-testid="ncv-stencil"][data-stencil="${id}"]`);
async function rename(v: Locator, field: string, to: string) {
  await v.getByTestId(field).fill(to);
  await v.getByTestId(`${field}-apply`).click();
}
async function selectNode(v: Locator, node: string) {
  await op(v, node).focus();
  await op(v, node).press("Enter");
  await expect(v.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", node);
}

/** The take-width Agent (its Skill, its model, the Agent), each written in its own editor: revision ids from the store. */
async function takeAgent(view: Locator, call: Call, store: string, project: string): Promise<string> {
  await skill(view, "Take skill", "take-width", TAKE_SKILL);
  let ed = await create(view, "model", "Take model");
  await ed.getByTestId("as-model-provider").selectOption("provider.expr@1");
  await expect(ed.getByTestId("as-model-declared")).toHaveAttribute("data-capabilities", /structured/);
  await freeze(ed);
  ed = await create(view, "agent", "Take");
  for (const [side, ports] of [["inputs", TAKE_IFACE.inputs], ["outputs", TAKE_IFACE.outputs]] as const) {
    for (const [port, type] of Object.entries(ports)) {
      await ed.getByTestId(`as-agent-${side}-name`).fill(port);
      await ed.getByTestId(`as-agent-${side}-type`).selectOption(type);
      await ed.getByTestId(`as-agent-${side}-add`).click();
      await expect(ed.locator(`[data-testid="as-agent-port"][data-side="${side}"][data-name="${port}"]`)).toBeVisible();
    }
  }
  await ed.getByTestId("as-agent-outcome-name").fill("done");
  await ed.getByTestId("as-agent-outcome-add").click();
  await expect(ed.locator('[data-testid="as-agent-outcome"][data-name="done"] [data-testid="as-agent-outcome-port"]:checked')).toHaveCount(2);
  await ed.getByTestId("as-agent-instructions").fill("Take.");
  await ed.getByTestId("as-agent-model").selectOption({ label: "Take model · r1" });
  await ed.getByTestId("as-agent-skill").selectOption({ label: "Take skill · r1" });
  await freeze(ed);
  const items = (await call("GET", `/studio/stores/${store}/projects/${project}/catalog`)).body.definitions as { kind: string; revisions: { revision: string }[] }[];
  const rev = (k: string) => items.find((i) => i.kind === k)!.revisions[0].revision;
  const agent = (await call("GET", `/studio/stores/${store}/revisions/${rev("agent")}`)).body;
  expect(agent.body).toMatchObject({ interface: TAKE_IFACE, instructions: "Take.", model: rev("model"), skill: rev("skill"), tools: [] });
  return rev("agent");
}

/** Draw A (the Agent) -> End from an empty workflow: two run inputs, wiring in the inspector, publish. */
async function drawTake(page: Page, view: Locator, agentRev: string): Promise<Locator> {
  await components(view);
  await view.getByTestId("as-new-kind").selectOption("workflow");
  await view.getByTestId("as-new-name").fill("Take once");
  await view.getByTestId("as-new-go").click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf).toHaveAttribute("data-draft", "true");
  await expect(wf.getByTestId("ncv-empty")).toBeVisible();
  // the palette is the store's: core capabilities, the project's Agents, the Data and control stencils
  await expect(wf.getByTestId("ncv-palette")).toContainText("studio@1");
  await expect(stencilOf(wf, "core.pair-end@1")).toBeVisible();
  await expect(stencilOf(wf, `agent.${agentRev}`)).toBeVisible();
  const data = wf.getByTestId("ncv-data-inspector"), node = wf.getByTestId("ncv-node-inspector");
  for (const name of ["count", "small"]) {
    await stencilOf(wf, "data").click();
    await expect(data).toHaveAttribute("data-data", "data");
    await rename(wf, "ncv-data-name", name);
    await expect(data).toHaveAttribute("data-data", name);
    await wf.getByTestId("ncv-data-type").selectOption("Integer");
    await wf.getByTestId("ncv-data-origin").selectOption("input");
    await wf.getByTestId("ncv-data-input").fill(name);
  }
  await stencilOf(wf, `agent.${agentRev}`).focus();
  await page.keyboard.press("Enter");
  await rename(wf, "ncv-name", "A");
  await expect(node).toHaveAttribute("data-node", "A");
  await wf.getByTestId("ncv-in-remaining").selectOption("count");
  await wf.getByTestId("ncv-in-width").selectOption("small");
  await stencilOf(wf, "core.pair-end@1").click();
  await rename(wf, "ncv-name", "End");
  await expect(node).toHaveAttribute("data-node", "End");
  await wf.getByTestId("ncv-in-left").selectOption("left");
  await wf.getByTestId("ncv-in-taken").selectOption("taken");
  await selectNode(wf, "A");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  // the store checks the working copy: no diagnostics, it may be frozen
  await wf.getByTestId("as-d-validate").click();
  await expect(wf.getByTestId("as-d-diagnostics")).toContainText("none: the graph is valid");
  await expect(wf.getByTestId("as-d-freeze")).toBeEnabled();
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await expect(wf).toHaveAttribute("data-draft", "false");
  return wf;
}

test("Agent Studio: a workflow drawn from a blank project is frozen, run and stepped in a debug run", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ui-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store);
  // Run Time only: Design Time is shown and disabled
  await view.getByTestId("as-tab-interact").click();
  await expect(view.getByTestId("as-ip-runtime")).toHaveAttribute("aria-pressed", "true");
  await expect(view.getByTestId("as-ip-design")).toBeDisabled();
  await view.getByTestId("as-settings").click();
  await expect(view.getByTestId("as-whoami")).toContainText("local-owner");
  await view.getByTestId("as-settings-close").click();
  // The starter draft is the only definition. Draw a separate workflow below.
  expect((await call("GET", `/studio/stores/${store}/projects/${project}/catalog`)).body.definitions)
    .toMatchObject([{ kind: "workflow", name: "Blank", revisions: [] }]);

  const agentRev = await takeAgent(view, call, store, project);
  const wf = await drawTake(page, view, agentRev);
  const def = (await call("GET", `/studio/stores/${store}/definitions/${await wf.getAttribute("data-definition")}`)).body;
  expect(def.revisions).toHaveLength(1);
  expect(def.draft ?? null).toBeNull();
  expect(Object.keys(def.body.nodes).sort()).toEqual(["A", "End"]);
  expect(def.body.nodes.A).toMatchObject({ kind: "agent", handler: `agent.${agentRev}`, in: { remaining: "count", width: "small" }, next: { done: { node: "End" } } });
  expect(def.body.returns).toEqual(["completed"]);

  // a normal run on the frozen revision
  await wf.getByTestId("as-tab-runs").click();
  await wf.getByTestId("as-launch-run").click();
  await wf.locator('[data-testid="as-run-input"][data-port="count"]').fill("7");
  await wf.locator('[data-testid="as-run-input"][data-port="small"]').fill("2");
  await wf.getByTestId("as-launch-go").click();
  const run = wf.getByTestId("as-run");
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(run.getByTestId("as-run-outputs")).toContainText('"left": 5');
  await expect(run.getByTestId("as-run-outputs")).toContainText('"taken": 2');
  await expect(run.locator('[data-testid="as-event"][data-kind="end"]').or(run.getByTestId("as-event").last())).toBeVisible();
  const first = await run.getAttribute("data-run");
  const server = (await call("GET", `/studio/stores/${store}/runs/${first}`)).body;
  expect(server).toMatchObject({ status: "completed", mode: "normal", outputs: { status: "completed", outputs: { left: 5, taken: 2 } } });

  // a debug run held at A by a breakpoint: step, then continue
  // Runs & history → Debug… opens the launch dialog in debug mode, with the last inputs and Live model calls
  await wf.getByTestId("as-launch-debug").click();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue("debug");
  await expect(wf.locator('[data-testid="as-launch-field"][data-field="count"] [data-testid="as-launch-frozen"]')).toHaveText("7");
  const live = wf.getByTestId("as-launch-live");
  await expect(live).toBeChecked();
  try {
    await live.click(); // checked state follows the server response
    await expect(live).not.toBeChecked();
    await expect(wf.getByTestId("as-launch-go")).toBeEnabled();
    expect((await call("GET", `/studio/stores/${store}/live`)).body.live).toBe(false);
    const diagnostics = ["Reviewer", "Writer"].map(name => ({ code: "live_off", path: `agents.${name}.model.provider`, message: `${name}: calls off` }));
    await page.route(`**/studio/stores/${store}/runs`, route => route.fulfill({ status: 422, json: {
      error: { ...diagnostics[0], details: { diagnostics } },
    } }), { times: 1 });
    await wf.getByTestId("as-launch-go").click();
    await expect(wf.getByTestId("as-launch").getByTestId("as-msg")).toHaveText(
      "The run was not launched — Live model calls are off. The host owner can enable them in Runs & history → Launch.");
    await live.click();
    await expect(live).toBeChecked();
  } finally {
    await call("POST", "/studio/live", { live: true });
  }
  await wf.getByTestId("as-run-rule-site").selectOption("A");
  await wf.getByTestId("as-run-rule-add").click();
  await expect(wf.locator('[data-testid="as-run-rule"][data-site="A"]')).toHaveAttribute("data-kind", "break");
  await wf.getByTestId("as-launch-go").click();
  await expect(run).not.toHaveAttribute("data-run", first!);
  await expect(wf.getByTestId("as-stop")).toContainText("Paused before A", { timeout: 20000 });
  await expect(run).toHaveAttribute("data-status", /held|waiting|running/);
  await wf.getByTestId("as-r-continue").click();
  await expect(run).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(run.getByTestId("as-run-outputs")).toContainText('"left": 5');
  const debug = (await call("GET", `/studio/stores/${store}/runs/${await run.getAttribute("data-run")}`)).body;
  expect(debug).toMatchObject({ status: "completed", mode: "debug" });
  expect(errs).toEqual([]);
});

test("Agent Studio: a reset asks for the store, empties only that store; a bad principal token is refused", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `ui-${Date.now().toString(36)}`, other = `${store}-b`;
  expect((await call("POST", `/studio/stores/${other}/init`)).status).toBe(200);
  expect((await call("POST", `/studio/stores/${other}/projects`, { name: "Kept", requestId: "k1" })).status).toBe(201);
  const { panel, view } = await blankProject(page, store);
  await expect(panel.getByTestId("as-project")).toHaveCount(1);
  const before = (await call("GET", `/studio/stores/${store}`)).body.store;

  await panel.getByTestId("as-settings").click();
  // cancelled: nothing changes
  await panel.getByTestId("as-reset").click();
  await expect(page.getByTestId("confirm-dialog")).toContainText(`Reset the workspace ${store}?`);
  await page.getByTestId("confirm-cancel").click();
  await expect(panel.getByTestId("as-project")).toHaveCount(1);
  // confirmed: a new empty store under the same name; the other store keeps its project
  await panel.getByTestId("as-reset").click();
  await page.getByTestId("confirm-ok").click();
  await expect(panel.getByTestId("as-msg")).toHaveText(`${store} was reset`);
  await expect(panel.getByTestId("as-projects")).toContainText("No project yet.");
  await expect(view.getByTestId("as-empty")).toBeVisible();
  expect((await call("GET", `/studio/stores/${store}`)).body.store).not.toBe(before);
  expect(((await call("GET", `/studio/stores/${other}/projects`)).body.projects as { name: string }[]).map((p) => p.name)).toEqual(["Kept"]);

  // a principal token the store does not know: every Studio call is refused, nothing is shown as the owner
  await view.getByTestId("as-settings").click();
  await view.getByTestId("as-token").fill("not-a-token");
  await view.getByTestId("as-token-apply").click();
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Refused");
  await panel.getByTestId("as-new-project-go").click();
  await expect(panel.getByTestId("as-msg")).toHaveAttribute("data-error", "true");
  await expect(panel.getByTestId("as-picker-project")).toBeDisabled();
  await view.getByTestId("as-settings").click();
  await view.getByTestId("as-token").fill("");
  await view.getByTestId("as-token-apply").click();
  expect(errs).toEqual([]);
});
