/** Agent Studio machine assignment from the Designer: the run bar's machine chip opens Runs & history → Machine,
 * an assignment made there shows on the chip and survives a reload, and a launch follows it (or the launch's own
 * pick). The Machines list, the assignment routes and the launch's machine are mocked: no machine is reached, the
 * run itself runs here. A store whose server has no assignment route keeps the Launch usable. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const GRAPH = {
  schemaVersion: 4, registry: "studio@1", entry: "Sum", returns: ["completed"],
  data: { a: { type: "Integer", input: "a" }, b: { type: "Integer", input: "b" }, value: { type: "Integer" }, r_left: { type: "Integer" }, r_taken: { type: "Integer" } },
  nodes: {
    Sum: { kind: "task", handler: "core.add@1", in: { left: "a", right: "b" }, out: { value: "value" }, next: { done: { node: "Done" } } },
    Done: { kind: "end", handler: "core.pair-end@1", in: { left: "value", taken: "b" }, out: { left: "r_left", taken: "r_taken" } },
  },
};

const MACHINES = { machines: ["arcs", "arcs-2"].map((name) => ({ name, kind: "machine", source: "config", editable: false, ssh: `me@${name}`, via: [] })) };

/** The mocked machine side: the Machines list, the workflow's assignment (kept across reloads) and every launch body. */
async function mockMachines(page: Page, store: string, opts: { routes?: boolean } = {}) {
  const state: { assignment: Record<string, unknown> | null; launches: Record<string, unknown>[] } = { assignment: null, launches: [] };
  await page.route("**/api/v1/machines", (route) => route.fulfill({ json: MACHINES }));
  await page.route(`**/studio/stores/${store}/definitions/*/machine`, async (route) => {
    const req = route.request();
    if (opts.routes === false) return route.fulfill({ status: 404, json: { error: { code: "not_found", message: "no machine routes on this server" } } });
    if (req.method() === "PUT") state.assignment = { ...req.postDataJSON(), setBy: "me" };
    if (req.method() === "DELETE") state.assignment = null;
    return route.fulfill({ json: { assignment: state.assignment } });
  });
  await page.route(`**/studio/stores/${store}/runs`, async (route) => {
    const req = route.request();
    if (req.method() !== "POST") return route.continue();
    const body = req.postDataJSON();
    state.launches.push({ ...body });
    delete body.machine;  // the run itself runs here: this server knows no such machine
    return route.continue({ postData: JSON.stringify(body) });
  });
  await page.route(`**/studio/stores/${store}/runs/*/machine`, (route) => route.fulfill({ json: { run: "", machine: null, calls: [] } }));
  return state;
}

async function sumFlow(page: Page, call: Call, store: string): Promise<Locator> {
  const { project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name: "Sum", body: GRAPH, requestId: `d-${store}` });
  expect(d.status).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  expect((await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${store}` })).status).toBe(201);
  return openSum(page, store);
}

async function openSum(page: Page, store: string): Promise<Locator> {
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  const v = page.getByTestId("as-view");
  await components(v);
  await v.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Sum"]').click();
  const wf = v.getByTestId("as-workflow");
  await expect(wf).toHaveAttribute("data-saved", "1");
  return wf;
}

/** Runs & history → Run… opens the launch dialog: the inputs, this launch's machine pick (if any), launch. */
async function launch(wf: Locator, machine?: string, open = true) {
  const dialog = wf.getByTestId("as-launch-dialog");
  if (open) await wf.getByTestId("as-launch-run").click();
  await expect(dialog).toHaveAttribute("data-ready", "true");
  await dialog.getByTestId("as-launch-from").selectOption("blank");
  if (machine !== undefined) await dialog.getByTestId("as-run-machine").selectOption(machine);
  for (const [k, v] of Object.entries({ a: "2", b: "3" })) await dialog.locator(`[data-testid="as-run-input"][data-port="${k}"]`).fill(v);
  await dialog.getByTestId("as-launch-go").click();
  await expect(dialog).toHaveCount(0);
}

test("Agent Studio machine: the Designer's chip opens the assignment, which persists and the launch follows", async ({ page }) => {
  const { call } = await login(page);
  const store = `mach-${Date.now().toString(36)}`;
  const state = await mockMachines(page, store);
  let wf = await sumFlow(page, call, store);
  const chip = wf.getByTestId("as-d-machine");
  await expect(chip).toHaveText("Machine…");
  await chip.click();
  const box = wf.getByTestId("as-machine");
  await expect(box).toBeVisible();
  await expect(box).toHaveAttribute("open", "");
  await box.getByTestId("as-machine-pick").selectOption("arcs");
  await box.getByTestId("as-machine-env").fill("/work/env.sh");
  await box.getByTestId("as-machine-workdir").fill("/work/runs");
  await box.getByTestId("as-machine-save").click();
  await expect(box.getByTestId("as-machine-msg")).toContainText("later runs run on arcs");
  await expect(chip).toHaveText("Machine: arcs");
  expect(state.assignment).toMatchObject({ machine: "arcs", envScript: "/work/env.sh", workDir: "/work/runs" });

  // it persists: a reload shows it on the chip and in the form
  wf = await openSum(page, store);
  await expect(wf.getByTestId("as-d-machine")).toHaveText("Machine: arcs");
  await wf.getByTestId("as-d-machine").click();
  await expect(wf.getByTestId("as-machine-env")).toHaveValue("/work/env.sh");
  // the launch dialog shows the assignment and does not change it
  await wf.getByTestId("as-launch-run").click();
  const dialog = wf.getByTestId("as-launch-dialog");
  await expect(dialog.getByTestId("as-launch-assignment")).toContainText("Assigned to arcs");
  await expect(dialog.getByTestId("as-run-machine")).toHaveValue("");
  await expect(dialog.getByTestId("as-run-machine").locator("option").first()).toHaveText("arcs (assigned)");

  // the launch follows the assignment (no machine of its own), or carries its pick (for that launch only)
  await launch(wf, undefined, false);
  await expect.poll(() => state.launches.length).toBe(1);
  expect(state.launches[0]).not.toHaveProperty("machine");
  await launch(wf, "arcs-2");
  await expect.poll(() => state.launches.length).toBe(2);
  expect(state.launches[1].machine).toMatchObject({ name: "arcs-2", envScript: "/work/env.sh", workDir: "/work/runs" });
  await wf.getByTestId("as-launch-run").click();
  await expect(dialog.getByTestId("as-run-machine")).toHaveValue("");
  await launch(wf, "-", false);
  await expect.poll(() => state.launches.length).toBe(3);
  expect(state.launches[2].machine).toBeNull();

  // run here again: the chip follows
  await wf.getByTestId("as-machine-clear").click();
  await expect(wf.getByTestId("as-machine-current")).toHaveCount(0);
  wf = await openSum(page, store);
  await expect(wf.getByTestId("as-d-machine")).toHaveText("Machine…");
  expect(state.assignment).toBeNull();
});

test("Agent Studio machine: a server without machine assignments keeps the Designer and the Launch usable", async ({ page }) => {
  const { call } = await login(page);
  const store = `mach0-${Date.now().toString(36)}`;
  const state = await mockMachines(page, store, { routes: false });
  const wf = await sumFlow(page, call, store);
  await expect(wf.getByTestId("as-d-run")).toBeEnabled();
  await expect(wf.getByTestId("as-d-machine")).toHaveCount(0);
  await wf.getByTestId("as-tab-runs").click();
  await expect(wf.getByTestId("as-machine-unavailable")).toBeVisible();
  await wf.getByTestId("as-d-run").click();
  await expect(wf.getByTestId("as-launch-assignment")).toContainText("not available here");
  await launch(wf, undefined, false);
  await expect.poll(() => state.launches.length).toBe(1);
  await expect(wf.getByTestId("as-r-state")).toHaveText("completed", { timeout: 20000 });
});
