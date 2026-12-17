/** Agent Studio debugger panes (V13/UIX-04) and the step modes of the run bar. The graph is authored by hand in a
 * blank project through the store API (a Fork: one arm adds the inputs, the other waits for an approval), then
 * opened, launched in debug mode and inspected through the Designer. Each test adds its own store. */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, create, dat, input, login, op, place, selectNode } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const GRAPH = {
  schemaVersion: 4, registry: "studio@1", entry: "Fork", returns: ["completed"],
  data: {
    a: { type: "Integer", input: "a" }, b: { type: "Integer", input: "b" }, subject: { type: "Text", input: "subject" },
    opened: { type: "ArmList" }, arrived: { type: "ArmList" }, value: { type: "Integer" }, reviewer: { type: "Text" },
    r_left: { type: "Integer" }, r_taken: { type: "Integer" },
  },
  nodes: {
    Fork: { kind: "fork", arms: [{ id: "check", node: "Sum" }, { id: "review", node: "Approve" }], out: { openedArms: "opened" }, join: "Join" },
    Sum: { kind: "task", handler: "core.add@1", in: { left: "a", right: "b" }, out: { value: "value" }, next: { done: { node: "Join" } } },
    Approve: { kind: "wait", handler: "core.approval@1", in: { subject: "subject" }, out: { reviewer: "reviewer" },
      next: { approved: { node: "Join" }, refused: { node: "Join" }, timeout: { node: "Join" } } },
    Join: { kind: "join", fork: "Fork", in: { left: "value" }, out: { completedArms: "arrived" }, next: { done: { node: "Done" } } },
    Done: { kind: "end", handler: "core.pair-end@1", in: { left: "value", taken: "b" }, out: { left: "r_left", taken: "r_taken" } },
  },
};

/** A frozen "Review" workflow in a new store's blank project, opened in the Designer. */
async function reviewFlow(page: Page, call: Call, store: string): Promise<Locator> {
  const { view, project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name: "Review", body: GRAPH, requestId: `d-${store}` });
  expect(d.status).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  expect((await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${store}` })).status).toBe(201);
  await page.reload();
  await expect(page.getByTestId("view-document")).toBeVisible({ timeout: 15000 });
  if (!(await page.getByTestId("as-panel").isVisible())) await page.getByTestId("activity-agentstudio").click();
  await page.getByTestId("as-store").selectOption(store);
  await page.getByTestId("as-picker-project").selectOption({ label: "Blank" });
  await components(view);
  await view.locator('[data-testid="as-item"][data-kind="workflow"][data-name="Review"]').click();
  const wf = view.getByTestId("as-workflow");
  await expect(wf).toHaveAttribute("data-saved", "1");
  return wf;
}

/** Launch a debug run from the dock with one rule; the Designer switches to the run. */
async function debugRun(wf: Locator, rule: { kind: "break" | "assert"; site: string; expr?: string }): Promise<string> {
  await wf.getByTestId("as-d-debug").click();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue("debug");
  await wf.getByTestId("as-launch-from").selectOption("blank");
  await wf.getByTestId("as-run-rule-kind").selectOption(rule.kind);
  await wf.getByTestId("as-run-rule-site").selectOption(rule.site);
  if (rule.expr) await wf.getByTestId("as-run-rule-expr").fill(rule.expr);
  await wf.getByTestId("as-run-rule-add").click();
  for (const [k, v] of Object.entries({ a: "2", b: "9", subject: "ship" })) await wf.locator(`[data-testid="as-run-input"][data-port="${k}"]`).fill(v);
  await wf.getByTestId("as-launch-go").click();
  await expect(wf).toHaveAttribute("data-selection", "run");
  const bar = wf.getByTestId("as-run-bar");
  await expect(bar).not.toHaveAttribute("data-run", "");
  return (await bar.getAttribute("data-run"))!;
}

/** What each pane shows (the four agree because they are read from one cut). */
const panes = async (dbg: Locator) => Object.fromEntries(await Promise.all(["data", "computation", "control", "checks"].map(
  async (p) => [p, (await dbg.getByTestId(`as-dbg-${p}`).innerText()).trim()] as const)));

test("Agent Studio debugger: the panes agree at a pinned failed check while the other arm advances; a stale reply moves nothing; Live returns only when asked", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dbp-${Date.now().toString(36)}`;
  const wf = await reviewFlow(page, call, store);
  const rid = await debugRun(wf, { kind: "assert", site: "Sum", expr: "value >= 20" });
  const api = `/studio/stores/${store}/runs/${rid}`;
  await expect(wf.getByTestId("as-r-state")).toHaveText("waiting", { timeout: 20000 });
  await wf.getByTestId("as-tab-debugger").click();
  const dbg = wf.getByTestId("as-dbg");
  await expect(dbg).toHaveAttribute("data-live", "true");
  await expect(dbg.locator('[data-testid="as-dbg-event"][data-kind="wait"]')).toHaveAttribute("data-node", "Approve");
  // pin the failed check's event: every pane is cut there
  const failed = dbg.locator('[data-testid="as-dbg-verdict"][data-verdict="fail"]');
  await expect(failed).toHaveCount(1);
  const at = (await failed.getAttribute("data-cursor"))!;
  await failed.click();
  await expect(dbg).toHaveAttribute("data-live", "false");
  await expect(dbg).toHaveAttribute("data-commit", at);
  await expect(dbg.getByTestId("as-dbg-state")).toHaveText(`pinned at event ${at}`);
  const server = (await call("GET", `${api}/cut?at=${at}`)).body;
  const shownEvents = await dbg.getByTestId("as-dbg-event").evaluateAll((els) => els.map((e) => Number(e.getAttribute("data-cursor"))));
  expect(shownEvents).toEqual(server.events.filter((e: any) => e.kind !== "start").map((e: any) => e.cursor));
  expect(shownEvents.every((c) => c <= Number(at))).toBe(true);
  await expect(dbg.locator('[data-testid="as-dbg-version"][data-data="reviewer"]')).toHaveCount(0);
  // focus the checked value: the cut stays, the focus is part of it
  const value = dbg.locator('[data-testid="as-dbg-version"][data-data="value"]');
  await value.click();
  await expect(value).toHaveAttribute("data-focused", "true");
  const focus = (await value.getAttribute("data-version"))!;
  await expect(dbg).toHaveAttribute("data-focus", focus);
  await expect(dbg).toHaveAttribute("data-commit", at);
  const p0 = await panes(dbg);
  const cut0 = (await dbg.getAttribute("data-cut"))!;
  await wf.getByTestId("as-tab-runs").click();
  await wf.getByTestId("as-event-log").click();
  await expect(wf.getByTestId("as-events").locator("summary")).toBeFocused();
  await wf.getByTestId("as-tab-debugger").click();
  await expect(dbg).toHaveAttribute("data-cut", cut0);
  await expect(dbg).toHaveAttribute("data-focus", focus);
  // a slow reply to an older click lands after a newer one: it moves neither the cut nor the focus
  let held = 0;
  await page.route("**/pin", async (route) => {
    if (held++ === 0) await new Promise((r) => setTimeout(r, 1500));
    await route.continue();
  });
  const slow = page.waitForResponse((r) => r.url().endsWith("/pin") && r.request().postDataJSON().cursor === 2);
  await dbg.locator('[data-testid="as-dbg-event"][data-cursor="2"]').click();
  await value.click();
  await expect(dbg).toHaveAttribute("data-focus", focus);
  await slow;
  await page.waitForTimeout(300);
  await expect(dbg).toHaveAttribute("data-commit", at);
  await expect(dbg).toHaveAttribute("data-focus", focus);
  await page.unroute("**/pin");
  // the review arm advances (the approval arrives and the run completes); the same reply delivered again is replayed
  const w = (await call("GET", `${api}/waits`)).body.waits[0];
  const first = await call("POST", `${api}/replies`, { wait: w.wait, value: true, requestId: "ok-1" });
  expect(first.status).toBe(200);
  const late = await call("POST", `${api}/replies`, { wait: w.wait, value: true, requestId: "ok-1" });
  expect(late.body.replayed).toBe(true);
  await expect(wf.getByTestId("as-r-state")).toHaveText("completed", { timeout: 20000 });
  // only the new-activity indication changed
  await expect(dbg.getByTestId("as-dbg-newer")).toBeVisible({ timeout: 10000 });
  expect(Number(await dbg.getByTestId("as-dbg-newer").getAttribute("data-newer"))).toBeGreaterThan(0);
  expect(await panes(dbg)).toEqual(p0);
  await expect(dbg).toHaveAttribute("data-cut", cut0);
  await expect(dbg).toHaveAttribute("data-focus", focus);
  await expect(dbg).toHaveAttribute("data-live", "false");
  // the focused value's producer: the Sum step that computed it from the inputs
  await dbg.getByTestId("as-dbg-producer").click();
  await expect(dbg.getByTestId("as-dbg-link").first()).toHaveAttribute("data-how", "computed");
  await expect(dbg.getByTestId("as-dbg-link").first()).toHaveAttribute("data-data", "value");
  await expect(dbg).toHaveAttribute("data-commit", at);
  // Live is explicit: the panes now show the whole run, the indication is gone
  await dbg.getByTestId("as-dbg-live").click();
  await expect(dbg).toHaveAttribute("data-live", "true");
  await expect(dbg.getByTestId("as-dbg-newer")).toHaveCount(0);
  await expect(dbg).toHaveAttribute("data-focus", "");
  await expect(dbg.locator('[data-testid="as-dbg-event"][data-kind="end"]')).toHaveAttribute("data-node", "Done");
  await expect(dbg.locator('[data-testid="as-dbg-version"][data-data="reviewer"]')).toHaveCount(1);
  expect(await panes(dbg)).not.toEqual(p0);
  expect(errs).toEqual([]);
});

test("Agent Studio debugger: Into / Over / Out are enabled from the server's step modes and post a step command with its mode", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `dbs-${Date.now().toString(36)}`;
  const health = (await call("GET", "/studio/health")).body;
  expect(health.debugger).toEqual({ stepModes: ["into", "over", "out"] });
  const wf = await reviewFlow(page, call, store);
  const bar = wf.getByTestId("as-run-bar");
  for (const mode of ["over", "into"] as const) {
    if (mode === "into") { await bar.getByTestId("as-r-design").click(); }
    const rid = await debugRun(wf, { kind: "break", site: "Sum" });
    await expect(bar.getByTestId("as-r-state")).toHaveText(/held at Sum/, { timeout: 20000 });
    const gate = (await call("GET", `/studio/stores/${store}/runs/${rid}`)).body.gate;
    expect(gate).toMatchObject({ site: "Sum", modes: { into: true, over: true, out: false } });
    await expect(bar.getByTestId("as-r-into")).toBeEnabled();
    await expect(bar.getByTestId("as-r-over")).toBeEnabled();
    // a root activation has no caller to step out to: the server says so and the button stays off
    await expect(bar.getByTestId("as-r-out")).toBeDisabled();
    await expect(bar.getByTestId("as-r-out")).toHaveAttribute("title", /step_out_at_root/);
    const sent = page.waitForRequest((r) => r.method() === "POST" && r.url().endsWith(`/runs/${rid}/commands`));
    await bar.getByTestId(`as-r-${mode}`).click();
    expect((await sent).postDataJSON()).toEqual({ command: "step", gate: gate.gate, mode });
    await expect(bar.getByTestId("as-msg")).toHaveText(`step ${mode}`);
    // Sum ran once and its arm reached the Join; the run waits for the approval in the other arm
    await expect(bar.getByTestId("as-r-state")).toHaveText("waiting", { timeout: 20000 });
    const run = (await call("GET", `/studio/stores/${store}/runs/${rid}`)).body;
    expect(run.gate ?? null).toBeNull();
    const cut = (await call("GET", `/studio/stores/${store}/runs/${rid}/cut`)).body;
    expect(cut.events.filter((e: any) => e.kind === "node" && e.node === "Sum").length).toBe(1);
    expect(cut.versions.find((v: any) => v.data === "value").value).toBe(11);
  }
  expect(errs).toEqual([]);
});

test("Agent Studio debugger: with Follow live the canvas holds its pointer at the breakpoint, then shows the completed run, its values and outputs without a reload", async ({ page }) => {
  test.setTimeout(120_000);
  const { errs } = await login(page);
  const { view } = await blankProject(page, `dbf-${Date.now().toString(36)}`);
  // drawn on the canvas from the blank project: a + b → Sum → End
  const wf = await create(view, "workflow", "Flow");
  await input(wf, "a");
  await input(wf, "b");
  await place(page, wf, "core.add@1", "Sum");
  await wf.getByTestId("ncv-in-left").selectOption("a");
  await wf.getByTestId("ncv-in-right").selectOption("b");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-in-value").selectOption("value");
  await selectNode(wf, "Sum");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await expect(wf.getByTestId("as-d-freeze")).toBeEnabled({ timeout: 15000 });
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await wf.getByTestId("as-d-debug").click();
  await wf.getByTestId("as-run-rule-site").selectOption("Sum");
  await wf.getByTestId("as-run-rule-add").click();
  await wf.locator('[data-testid="as-run-input"][data-port="a"]').fill("2");
  await wf.locator('[data-testid="as-run-input"][data-port="b"]').fill("9");
  await wf.getByTestId("as-launch-go").click();
  const bar = wf.getByTestId("as-run-bar");
  await expect(bar.getByTestId("as-r-state")).toHaveText(/held at Sum/, { timeout: 20000 });
  await expect(bar.getByTestId("as-r-follow")).toBeChecked();

  // held: the execution pointer is on Sum, which has not run; its inputs are committed and not read yet
  await expect(op(wf, "Sum")).toHaveAttribute("data-pointer", "before");
  await expect(wf.getByTestId("ncv-pointer")).toHaveAttribute("data-node", "Sum");
  await expect(op(wf, "Sum")).toHaveAttribute("data-state", "pending");
  // The live gate itself selects the node, without a click or keyboard action.
  const insp = wf.getByTestId("ncv-replay-inspector");
  await expect(insp).toHaveAttribute("data-node", "Sum");
  const left = insp.locator('[data-testid="ncv-rp-input"][data-port="left"]'), right = insp.locator('[data-testid="ncv-rp-input"][data-port="right"]');
  await expect(left).toHaveAttribute("data-state", "available");
  await expect(left).toContainText("left ← a: 2");
  await expect(right).toContainText("right ← b: 9");
  await expect(insp.getByTestId("ncv-rp-missing")).toHaveText("Missing inputs: none");
  // the inspector says what the pointer says, and Sum is reached from the workflow entry as it will be once it ran
  await expect(insp.getByTestId("ncv-rp-state")).toHaveAttribute("data-pointer", "before");
  await expect(insp.getByTestId("ncv-rp-state")).toContainText("▶ held before");
  await expect(insp.getByTestId("ncv-rp-state")).not.toContainText("pending");
  await expect(insp.getByTestId("ncv-rp-pred")).toHaveText("Control predecessor: the workflow entry");
  await expect(insp).not.toContainText("[object Object]");
  await expect(insp).not.toContainText("iteration 0");

  // Continue, followed live: the replay, its selector, the inspector and the launch line reach the committed end
  await bar.getByTestId("as-r-continue").click();
  await expect(bar.getByTestId("as-r-state")).toHaveText("completed", { timeout: 20000 });
  await expect(wf.getByTestId("as-run-pick").locator("option:checked")).toContainText("completed");
  await expect(wf.getByTestId("ncv-replay-banner")).toContainText("completed");
  await expect(op(wf, "Sum")).toHaveAttribute("data-state", "ran");
  await expect(op(wf, "End")).toHaveAttribute("data-state", "ran");
  await expect(op(wf, "Sum")).not.toHaveAttribute("data-pointer", /./);
  await expect(wf.getByTestId("ncv-pointer")).toHaveCount(0);
  for (const d of ["value", "value_2"]) {
    await expect(dat(wf, d)).toHaveAttribute("data-state", "committed");
    await expect(dat(wf, d).getByTestId("ncv-value")).toHaveText("= 11");
  }
  await expect(insp).toHaveAttribute("data-state", "ran");
  await expect(insp.locator('[data-testid="ncv-rp-output"][data-port="value"]')).toContainText("value → value: 11");
  await expect(insp.locator('[data-testid="ncv-rp-input"][data-port="left"]')).toHaveAttribute("data-state", "read");
  await expect(insp).not.toContainText("none in this iteration");
  await expect(insp).not.toContainText("[object Object]");
  await expect(insp).not.toContainText("iteration 0");
  await expect(insp.getByTestId("ncv-rp-state")).toHaveText("State: ✓ ran");
  await expect(insp.getByTestId("ncv-rp-pred")).toHaveText("Control predecessor: the workflow entry");
  // a terminal run has no live control, and none looks live under the pointer
  for (const c of ["into", "over", "out", "continue", "stop"]) await expect(bar.getByTestId(`as-r-${c}`)).toBeDisabled();
  await bar.getByTestId("as-r-stop").hover({ force: true });
  const border = (l: Locator) => l.evaluate((el) => getComputedStyle(el).borderColor);
  expect(await border(bar.getByTestId("as-r-stop"))).toBe(await border(bar.getByTestId("as-r-into")));
  // End's run state and its subtitle share a line without overlapping; the node's title keeps the cut subtitle whole
  for (const n of ["Sum", "End"]) {
    const badge = await op(wf, n).getByTestId("ncv-node-state").boundingBox(), meta = await op(wf, n).getByTestId("ncv-node-meta").boundingBox();
    expect(badge && meta).toBeTruthy();
    expect(meta!.x + meta!.width, `${n}: the subtitle runs into "${await op(wf, n).getByTestId("ncv-node-state").textContent()}"`).toBeLessThanOrEqual(badge!.x);
  }
  await expect(op(wf, "End").getByTestId("ncv-node-state")).toHaveText("✓ ran → completed");
  await expect(op(wf, "End").getByTestId("ncv-node-meta")).toHaveAttribute("data-cut", "true");
  await expect(op(wf, "End").getByTestId("ncv-node-meta")).toContainText("…");
  await expect(op(wf, "End").locator(":scope > title")).toContainText("end · Value End");
  const launched = wf.getByTestId("as-launch-panel").getByTestId("as-msg");
  await expect(launched).toContainText("completed");
  await expect(launched).not.toContainText("running");
  expect(errs).toEqual([]);
});
