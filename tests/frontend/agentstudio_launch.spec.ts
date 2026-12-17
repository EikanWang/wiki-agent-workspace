/** Agent Studio launch dialog (like VS Code's Run and Debug): Run, Debug, F5 and Ctrl+F5 open a modal dialog that asks
 * for the revision's typed run inputs — a prompt as a text area, a folder with Browse…, a list of folders as rows —
 * checks them before anything is stored, launches normally or in debug mode and returns the focus when cancelled.
 * The last launch's settings prefill the next one, a run of the history can be the start, and the machine pick is
 * the existing per-launch override (the assignment is not changed). */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, type Call, components, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1680, height: 1100 } });
test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

const GRAPH = {
  schemaVersion: 4, registry: "studio@1", entry: "Sum", returns: ["completed"],
  data: {
    a: { type: "Integer", input: "a" }, b: { type: "Integer", input: "b" },
    task: { type: "Text", input: "task" }, repo: { type: "Text", input: "repo" }, folders: { type: "ArmList", input: "folders" },
    notes: { type: "Text", input: "notes", required: false }, tags: { type: "ArmList", input: "tags", required: false },
    receipt: { type: "AttemptReceipt", input: "receipt", required: false },
    value: { type: "Integer" }, r_left: { type: "Integer" }, r_task: { type: "Text" }, r_repo: { type: "Text" }, r_folders: { type: "ArmList" },
  },
  nodes: {
    Sum: { kind: "task", handler: "core.add@1", in: { left: "a", right: "b" }, out: { value: "value" }, next: { done: { node: "Done" } } },
    Done: { kind: "end", handler: "core.project@1", in: { left: "value", task: "task", repo: "repo", folders: "folders" },
      out: { left: "r_left", task: "r_task", repo: "r_repo", folders: "r_folders" } },
  },
};

/** Draft and freeze the workflow Sum in a new Blank project: { project, revision }. */
async function makeFlow(page: Page, call: Call, store: string, graph: unknown = GRAPH, before?: (project: string) => Promise<void>) {
  const { project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  await before?.(project);
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name: "Sum", body: graph, requestId: `d-${store}` });
  expect(d.status).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${store}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
  return { project, revision: f.body.revision as string };
}
/** The next revision of Sum, with its task node Sum renamed Add. */
async function renameSum(call: Call, store: string, project: string, rev: string) {
  const api = `/studio/stores/${store}`;
  const d = (await call("POST", `${api}/drafts`, { project, fromRevision: rev, requestId: `d2-${store}` })).body;
  const g = d.body;
  g.nodes.Add = g.nodes.Sum; delete g.nodes.Sum; g.entry = "Add";
  const u = (await call("PUT", `${api}/drafts/${d.draft}`, { generation: d.generation, body: g, layout: d.layout })).body;
  const f = await call("POST", `${api}/drafts/${d.draft}/freeze`, { generation: u.generation, requestId: `f2-${store}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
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
  await expect(wf).toHaveAttribute("data-saved", /^[1-9]/);
  return wf;
}
async function openFlow(page: Page, call: Call, store: string): Promise<Locator> {
  await makeFlow(page, call, store);
  return openSum(page, store);
}
/** Record the POST bodies of the store's runs, input versions and plans. */
async function record(page: Page, store: string) {
  const posts: Record<"runs" | "inputs" | "plans", Record<string, any>[]> = { runs: [], inputs: [], plans: [] };
  for (const k of ["runs", "inputs", "plans"] as const) {
    await page.route(`**/studio/stores/${store}/${k}`, (route) => {
      if (route.request().method() === "POST") posts[k].push(route.request().postDataJSON());
      return route.continue();
    });
  }
  return posts;
}
/** Fill the required inputs of Sum (the folder list gets one row). */
async function fill(dlg: Locator, a = "1", b = "1") {
  for (const [k, v] of Object.entries({ a, b, task: "go", repo: "/tmp" })) await input(dlg, k).fill(v);
  const list = field(dlg, "folders");
  if (!(await list.getByTestId("as-run-item").count())) await list.getByTestId("as-run-item-add").click();
  await list.getByTestId("as-run-item").first().fill("/tmp");
}

const field = (dlg: Locator, port: string) => dlg.locator(`[data-testid="as-launch-field"][data-field="${port}"]`);
const input = (dlg: Locator, port: string) => dlg.locator(`[data-testid="as-run-input"][data-port="${port}"]`);

test("Agent Studio launch: the dialog asks for typed inputs, checks them, cancels back and launches", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launch-${Date.now().toString(36)}`;
  const launches: Record<string, any>[] = [];
  await page.route(`**/studio/stores/${store}/runs`, (route) => {
    if (route.request().method() === "POST") launches.push(route.request().postDataJSON());
    return route.continue();
  });
  const wf = await openFlow(page, call, store);
  const dlg = page.getByTestId("as-launch-dialog");

  // Run opens a labelled modal dialog; Escape cancels and the focus returns to Run
  const run = wf.getByTestId("as-d-run");
  await run.click();
  await expect(dlg).toBeVisible();
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await expect(page.getByRole("dialog", { name: "Run Sum" })).toBeVisible();
  await expect(dlg.getByTestId("as-run-mode")).toHaveValue("normal");
  await expect(field(dlg, "a")).toHaveAttribute("data-kind", "integer");
  await expect(field(dlg, "task")).toHaveAttribute("data-kind", "prompt");
  await expect(input(dlg, "task")).toHaveJSProperty("tagName", "TEXTAREA");
  await expect(field(dlg, "repo")).toHaveAttribute("data-kind", "folder");
  await expect(field(dlg, "folders")).toHaveAttribute("data-kind", "folders");
  await expect(input(dlg, "a")).toBeFocused();  // the first input to fill in
  await page.keyboard.press("Escape");
  await expect(dlg).toHaveCount(0);
  await expect(run).toBeFocused();
  expect(launches).toHaveLength(0);

  // F5 opens it in debug mode, Ctrl+F5 for a normal run; Cancel closes it
  await page.keyboard.press("F5");
  await expect(dlg).toHaveAttribute("data-mode", "debug");
  await expect(page.getByRole("dialog", { name: "Debug Sum" })).toBeVisible();
  await expect(dlg.getByTestId("as-run-rules")).toBeVisible();
  await dlg.getByTestId("as-launch-cancel").click();
  await expect(dlg).toHaveCount(0);
  await page.keyboard.press("Control+F5");
  await expect(dlg).toHaveAttribute("data-mode", "normal");

  // nothing is stored while an input is missing or wrong: the errors are inline and the first gets the focus
  await input(dlg, "a").fill("2.5");
  await dlg.getByTestId("as-launch-go").click();
  await expect(field(dlg, "a")).toHaveAttribute("data-invalid", "true");
  await expect(field(dlg, "a").getByTestId("as-launch-error")).toHaveText("Enter a whole number.");
  await expect(input(dlg, "a")).toHaveAttribute("aria-invalid", "true");
  await expect(input(dlg, "a")).toBeFocused();
  await expect(field(dlg, "b").getByTestId("as-launch-error")).toHaveText("Enter a value.");
  await expect(field(dlg, "repo").getByTestId("as-launch-error")).toHaveText("Choose or type a folder.");
  await expect(field(dlg, "folders").getByTestId("as-launch-error")).toHaveText("Add a folder, or choose an empty list.");
  await expect(dlg.getByTestId("as-msg")).toHaveAttribute("data-error", "true");
  await expect(dlg.getByRole("alert")).toContainText("5 inputs need your attention");
  expect(launches).toHaveLength(0);

  // the fields: a prompt, a folder through Browse…, rows of folders added, browsed and removed
  await input(dlg, "a").fill("2");
  await input(dlg, "b").fill("3");
  await input(dlg, "task").fill("Summarise the changes.\nKeep it short.");
  await field(dlg, "repo").getByTestId("as-launch-browse").click();
  const picker = page.getByTestId("folder-picker");
  await expect(picker).toBeVisible();
  await expect(picker.getByTestId("folder-picker-selected")).toContainText("/");
  const chosen = (await picker.getByTestId("folder-picker-selected").locator("code").textContent())!;
  await page.keyboard.press("Escape");  // closes the picker only
  await expect(picker).toHaveCount(0);
  await expect(dlg).toBeVisible();
  await field(dlg, "repo").getByTestId("as-launch-browse").click();
  await picker.getByTestId("folder-picker-choose").click();
  await expect(input(dlg, "repo")).toHaveValue(chosen);
  const list = field(dlg, "folders");
  await list.getByTestId("as-run-item-add").click();
  await expect(list.getByTestId("as-run-item").nth(0)).toBeFocused();
  await list.getByTestId("as-run-item").nth(0).fill("/data/one");
  await list.getByTestId("as-run-item").nth(0).press("Enter");  // a new row
  await list.getByTestId("as-run-item").nth(1).fill("/data/two");
  await list.getByTestId("as-run-item-add").click();
  await list.getByTestId("as-run-item").nth(2).fill("/data/three");
  await list.getByTestId("as-run-item-remove").nth(1).click();
  await expect(list.getByTestId("as-run-item")).toHaveCount(2);
  await dlg.getByTestId("as-run-budget").fill("40");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => launches.length).toBe(1);
  expect(launches[0]).toMatchObject({ mode: "normal", budget: 40 });
  expect(launches[0]).not.toHaveProperty("machine");
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  await expect(wf.getByTestId("as-dock")).toHaveAttribute("data-tab", "runs");
  await expect(wf.getByTestId("as-run").getByTestId("as-run-outputs")).toContainText('"left": 5');

  // the next launch starts from the last settings; Debug adds a breakpoint and the machine pick is this launch's
  await wf.getByTestId("as-r-design").click();
  await wf.getByTestId("as-d-debug").click();
  await expect(dlg).toHaveAttribute("data-mode", "debug");
  await expect(dlg.getByTestId("as-launch-from")).toHaveValue("last");
  // (as the input versions it ran with, never as typed values kept in the browser)
  await expect(field(dlg, "a").getByTestId("as-launch-frozen")).toHaveText("2");
  await expect(field(dlg, "task").getByTestId("as-launch-frozen")).toHaveText("Summarise the changes.\nKeep it short.");
  await expect(field(dlg, "repo").getByTestId("as-launch-frozen")).toHaveText(chosen);
  await expect(field(dlg, "folders").getByTestId("as-launch-frozen")).toContainText("/data/three");
  await expect(dlg.getByTestId("as-run-budget")).toHaveValue("40");
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain("Summarise");
  await dlg.locator('[data-testid="as-run-version"][data-port="a"]').selectOption("");
  await expect(input(dlg, "a")).toHaveValue("2");
  await input(dlg, "a").fill("4");
  await dlg.getByTestId("as-run-rule-site").selectOption("Sum");
  await dlg.getByTestId("as-run-rule-add").click();
  await expect(dlg.locator('[data-testid="as-run-rule"][data-site="Sum"]')).toHaveAttribute("data-kind", "break");
  await expect(dlg.getByTestId("as-run-machine")).toHaveValue("");
  await input(dlg, "a").press("Control+Enter");
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => launches.length).toBe(2);
  expect(launches[1]).toMatchObject({ mode: "debug" });
  expect(launches[1].plan).toBeTruthy();
  await expect(wf.getByTestId("as-stop")).toContainText("Paused before Sum", { timeout: 20000 });

  // Runs & history: Run again… starts from that run's exact input versions
  const dock = wf.getByTestId("as-dock");
  const panel = dock.getByTestId("as-runs").filter({ visible: true });
  await panel.getByTestId("as-run-pick").selectOption({ index: 2 });  // the first run (newest first)
  await panel.getByTestId("as-run-again").click();
  await expect(dlg).toBeVisible();
  await expect(dlg.locator('[data-testid="as-run-version"][data-port="a"]')).not.toHaveValue("");
  await expect(field(dlg, "a").getByTestId("as-launch-frozen")).toHaveText("2");
  await expect(field(dlg, "task").getByTestId("as-launch-frozen")).toContainText("Summarise the changes.");
  // a new value starts from the version's
  await dlg.locator('[data-testid="as-run-version"][data-port="a"]').selectOption("");
  await expect(input(dlg, "a")).toHaveValue("2");
  await dlg.getByTestId("as-run-mode").selectOption("normal");
  await dlg.getByTestId("as-launch-go").click();
  await expect.poll(() => launches.length).toBe(3);
  expect(launches[2]).toMatchObject({ mode: "normal", inputs: { task: launches[0].inputs.task, repo: launches[0].inputs.repo } });
  expect(launches[2].inputs.a).not.toBe(launches[0].inputs.a);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});

test("Agent Studio launch: a failed launch keeps the dialog open with its error", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchf-${Date.now().toString(36)}`;
  const wf = await openFlow(page, call, store);
  await page.route(`**/studio/stores/${store}/runs`, (route) => route.request().method() === "POST"
    ? route.fulfill({ status: 422, json: { error: { code: "budget_too_large", message: "the budget is too large" } } }) : route.continue(), { times: 1 });
  await wf.getByTestId("as-d-run").click();
  const dlg = page.getByTestId("as-launch-dialog");
  await fill(dlg);
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg.getByRole("alert")).toContainText("The run was not launched");
  await expect(dlg).toBeVisible();
  await expect(dlg.getByTestId("as-launch-go")).toBeEnabled();
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});

test("Agent Studio launch: Run again waits for the run's inputs, a later choice wins and a failed read can be retried", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchr-${Date.now().toString(36)}`;
  const { project, revision } = await makeFlow(page, call, store);
  let wf = await openSum(page, store);
  const posts = await record(page, store);
  const dlg = page.getByTestId("as-launch-dialog");
  await wf.getByTestId("as-d-run").click();
  await fill(dlg, "6", "7");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(1);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  const rid = (await wf.getByTestId("as-run").getAttribute("data-run"))!;
  await renameSum(call, store, project, revision);
  wf = await openSum(page, store);

  // the run's inputs are slow: nothing can be edited or launched (not by keyboard either) until they are in
  let release = () => {};
  const held = new Promise<void>((r) => { release = r; });
  await page.route(`**/studio/stores/${store}/runs/${rid}`, async (route) => {
    if (route.request().method() === "GET") await held;
    return route.continue();
  });
  await wf.getByTestId("as-tab-runs").click();
  const panel = wf.getByTestId("as-dock").getByTestId("as-runs").filter({ visible: true });
  await panel.getByTestId("as-run-pick").selectOption(rid);
  await panel.getByTestId("as-run-again").click();
  await expect(dlg).toHaveAttribute("data-prefill", "loading");
  await expect(dlg).toHaveAttribute("data-ready", "false");
  await expect(dlg.getByTestId("as-launch-prefill")).toContainText("Reading the inputs of");
  await expect(dlg.getByTestId("as-launch-go")).toBeDisabled();
  await expect(dlg.getByTestId("as-run-revision")).toBeDisabled();
  await expect(input(dlg, "a")).toBeDisabled();
  await dlg.getByTestId("as-launch-from").focus();
  await page.keyboard.press("Control+Enter");
  await page.keyboard.press("F5");
  // a later choice wins over the answer still on its way
  await dlg.getByTestId("as-launch-from").selectOption("blank");
  await expect(dlg).toHaveAttribute("data-ready", "true");
  release();
  await page.waitForTimeout(300);
  await expect(dlg.getByTestId("as-launch-from")).toHaveValue("blank");
  await expect(dlg.getByTestId("as-run-revision")).toHaveValue("2");
  await expect(dlg.getByTestId("as-launch-frozen")).toHaveCount(0);
  await expect(input(dlg, "a")).toHaveValue("");
  expect(posts.runs).toHaveLength(1);
  await page.unroute(`**/studio/stores/${store}/runs/${rid}`);

  // a failed read says so and blocks the launch; Retry reads it again and the run's revision and versions come in
  await page.route(`**/studio/stores/${store}/runs/${rid}`, (route) => route.request().method() === "GET"
    ? route.fulfill({ status: 500, json: { error: { code: "internal", message: "store busy" } } }) : route.continue(), { times: 1 });
  await dlg.getByTestId("as-launch-from").selectOption(rid);
  await expect(dlg).toHaveAttribute("data-prefill", "failed");
  await expect(dlg.getByRole("alert")).toContainText("could not be read");
  await expect(dlg.getByTestId("as-launch-go")).toBeDisabled();
  await dlg.getByTestId("as-launch-prefill-retry").click();
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await expect(dlg.getByTestId("as-run-revision")).toHaveValue("1");
  await expect(field(dlg, "a").getByTestId("as-launch-frozen")).toHaveText("6");
  await expect(field(dlg, "notes").getByTestId("as-launch-frozen")).toHaveCount(0);  // it was left out
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(2);
  expect(posts.runs[1].revision).toBe(posts.runs[0].revision);
  expect(posts.runs[1].inputs).toEqual(posts.runs[0].inputs);
  expect(posts.inputs).toHaveLength(5);  // only the first launch stored values
  expect(errs).toEqual([]);
});

test("Agent Studio launch: Last used restores only what the last launch used; Empty clears the rules and budget", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchl-${Date.now().toString(36)}`;
  const wf = await openFlow(page, call, store);
  const posts = await record(page, store);
  const dlg = page.getByTestId("as-launch-dialog");

  // a first debug launch with an optional note, a rule and a budget
  await wf.getByTestId("as-d-debug").click();
  await fill(dlg);
  await input(dlg, "notes").fill("private note");
  await dlg.getByTestId("as-run-rule-site").selectOption("Done");
  await dlg.getByTestId("as-run-rule-add").click();
  await dlg.getByTestId("as-run-budget").fill("30");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(1);
  expect(posts.runs[0].inputs).toHaveProperty("notes");
  await wf.getByTestId("as-r-design").click();

  // the second leaves the note out: Last used does not bring it back
  await wf.getByTestId("as-d-run").click();
  await expect(dlg.getByTestId("as-launch-from")).toHaveValue("last");
  await expect(field(dlg, "notes").getByTestId("as-launch-frozen")).toHaveCount(1);
  await dlg.locator('[data-testid="as-run-version"][data-port="notes"]').selectOption("");
  await input(dlg, "notes").fill("");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(2);
  expect(posts.runs[1].inputs).not.toHaveProperty("notes");
  expect(await page.evaluate(() => JSON.stringify({ ...localStorage }))).not.toContain("private note");

  await wf.getByTestId("as-r-design").click();
  await wf.getByTestId("as-d-debug").click();
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await expect(input(dlg, "notes")).toHaveValue("");
  await expect(field(dlg, "notes").getByTestId("as-launch-frozen")).toHaveCount(0);
  await expect(dlg.locator('[data-testid="as-run-rule"]')).toHaveCount(1);
  await expect(dlg.getByTestId("as-run-budget")).toHaveValue("30");
  // Empty clears the inputs, rules and budget; Last used brings them back
  await dlg.getByTestId("as-launch-from").selectOption("blank");
  await expect(dlg.getByTestId("as-launch-frozen")).toHaveCount(0);
  await expect(dlg.locator('[data-testid="as-run-rule"]')).toHaveCount(0);
  await expect(dlg.getByTestId("as-run-budget")).toHaveValue("");
  await dlg.getByTestId("as-launch-from").selectOption("last");
  await expect(field(dlg, "a").getByTestId("as-launch-frozen")).toHaveText("1");
  await expect(dlg.locator('[data-testid="as-run-rule"][data-site="Done"]')).toHaveCount(1);
  await expect(dlg.getByTestId("as-run-budget")).toHaveValue("30");
  await dlg.getByTestId("as-launch-cancel").click();
  expect(errs).toEqual([]);
});

test("Agent Studio launch: folders, lists, budget, Rounds and rules are checked before anything is stored", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchv-${Date.now().toString(36)}`;
  const { project, revision } = await makeFlow(page, call, store);
  let wf = await openSum(page, store);
  const posts = await record(page, store);
  const dlg = page.getByTestId("as-launch-dialog");
  await wf.getByTestId("as-d-debug").click();
  await expect(dlg).toHaveAttribute("data-ready", "true");

  // a structured value is checked against its type: a record without its required fields is not launched
  const receipt = field(dlg, "receipt");
  await expect(receipt).toHaveAttribute("data-kind", "structured");
  await receipt.getByTestId("dat-edit-launch_receipt_set").click();
  await dlg.getByTestId("as-launch-go").click();
  await expect(receipt.getByTestId("as-launch-error")).toContainText("is required");
  expect(posts.inputs).toHaveLength(0);
  // a new start forgets the value and its error
  await dlg.getByTestId("as-launch-from").selectOption("blank");
  await expect(receipt).toHaveAttribute("data-invalid", "false");
  await expect(receipt.getByTestId("as-launch-error")).toHaveCount(0);
  await expect(receipt.getByTestId("dat-edit-launch_receipt_set")).toBeVisible();
  await fill(dlg);

  // a folder of spaces is no folder; an empty folder row is not dropped silently
  await input(dlg, "repo").fill("   ");
  await field(dlg, "folders").getByTestId("as-run-item-add").click();
  await dlg.getByTestId("as-run-budget").fill("513");
  await dlg.getByTestId("as-launch-go").click();
  await expect(field(dlg, "repo").getByTestId("as-launch-error")).toHaveText("Choose or type a folder.");
  await expect(field(dlg, "folders").getByTestId("as-launch-error")).toHaveText("Folder 2 is empty: type or browse a folder, or remove the row.");
  await expect(dlg.getByTestId("as-launch-budget-error")).toHaveText("A whole number from 1 to 512.");
  await expect(dlg.getByRole("alert")).toContainText("2 inputs need your attention. The budget is a whole number from 1 to 512.");
  await expect(field(dlg, "folders").getByTestId("as-run-item").nth(1)).toBeFocused();  // the inputs in their order: the empty row
  expect(posts.inputs).toHaveLength(0);
  await input(dlg, "repo").fill(" /tmp ");
  await field(dlg, "folders").getByTestId("as-run-item-remove").nth(1).click();
  await dlg.getByTestId("as-run-budget").fill("512");

  // a list given as no rows is an empty list (a value); not given is left out; other lists keep their spaces
  const tags = field(dlg, "tags");
  await expect(tags.getByTestId("as-run-list")).toHaveAttribute("data-state", "absent");
  await tags.getByTestId("as-run-item-add").click();
  await tags.getByTestId("as-run-item").fill("  two words ");

  // a Round is a whole number from 1; rule ids stay distinct after a rule is removed
  await dlg.getByTestId("as-run-rule-site").selectOption("Sum");
  await dlg.getByTestId("as-run-rule-round").fill("0");
  await expect(dlg.getByTestId("as-launch-round-error")).toBeVisible();
  await expect(dlg.getByTestId("as-run-rule-add")).toBeDisabled();
  await dlg.getByTestId("as-run-rule-round").fill("");
  await dlg.getByTestId("as-run-rule-add").click();
  await dlg.getByTestId("as-run-rule-site").selectOption("Done");
  await dlg.getByTestId("as-run-rule-add").click();
  await dlg.locator('[data-testid="as-run-rule"][data-id="b1"]').getByRole("button").click();
  await dlg.getByTestId("as-run-rule-site").selectOption("Sum");
  await dlg.getByTestId("as-run-rule-add").click();
  await expect(dlg.getByTestId("as-run-rule")).toHaveCount(2);
  expect(await dlg.getByTestId("as-run-rule").evaluateAll((xs) => xs.map((x) => x.getAttribute("data-id")))).toEqual(["b2", "b3"]);
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(1);
  expect(posts.runs[0].budget).toBe(512);
  expect(posts.plans[0].rules.map((r: any) => r.id)).toEqual(["b2", "b3"]);
  expect(posts.inputs.find((x) => x.port === "repo").value).toBe("/tmp");
  expect(posts.inputs.find((x) => x.port === "tags").value).toEqual(["  two words "]);
  expect(posts.inputs.find((x) => x.port === "notes")).toBeUndefined();

  // the next revision has no node Sum: its rule is marked and blocks the launch before any value is stored
  await renameSum(call, store, project, revision);
  wf = await openSum(page, store);
  await wf.getByTestId("as-d-debug").click();
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await expect(dlg.getByTestId("as-run-revision")).toHaveValue("2");
  await expect(dlg.locator('[data-testid="as-run-rule"][data-id="b3"]')).toHaveAttribute("data-stale", "true");
  await expect(dlg.locator('[data-testid="as-run-rule"][data-id="b2"]')).toHaveAttribute("data-stale", "false");
  // and a rule being written forgets a node the chosen revision does not have
  await dlg.getByTestId("as-run-revision").selectOption("1");
  await dlg.getByTestId("as-run-rule-site").selectOption("Sum");
  await dlg.getByTestId("as-run-revision").selectOption("2");
  await expect(dlg.getByTestId("as-run-rule-site")).toHaveValue("");
  // a new value starts from the version shown (two words); removing its row leaves an empty list, which is sent
  await field(dlg, "tags").locator('[data-testid="as-run-version"]').selectOption("");
  await expect(field(dlg, "tags").getByTestId("as-run-item")).toHaveValue("  two words ");
  await field(dlg, "tags").getByTestId("as-run-item-remove").click();
  await expect(field(dlg, "tags").getByTestId("as-run-list")).toHaveAttribute("data-state", "empty");
  const before = posts.inputs.length;
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg.getByRole("alert")).toContainText("Remove the rule at Sum: not a node of revision 2.");
  await expect(dlg.locator('[data-testid="as-run-rule"][data-id="b3"]').getByRole("button")).toBeFocused();
  expect(posts.inputs).toHaveLength(before);
  await page.keyboard.press("Enter");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(2);
  expect(posts.inputs.slice(before).map((x) => [x.port, x.value])).toEqual([["tags", []]]);
  expect(errs).toEqual([]);
});

test("Agent Studio launch: the shortcuts leave other parts of the page alone and never launch twice or while something is pending", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchk-${Date.now().toString(36)}`;
  const wf = await openFlow(page, call, store);
  const posts = await record(page, store);
  const dlg = page.getByTestId("as-launch-dialog");

  // with the focus outside the Designer, F5 is the browser's
  await page.evaluate(() => {
    (window as any).__f5 = [];
    window.addEventListener("keydown", (e) => { if (e.key === "F5") { (window as any).__f5.push(e.defaultPrevented); e.preventDefault(); } });
  });
  await page.getByTestId("as-store").focus();
  await page.keyboard.press("F5");
  expect(await page.evaluate(() => (window as any).__f5)).toEqual([false]);
  await expect(dlg).toHaveCount(0);
  await wf.getByTestId("as-d-run").focus();
  await page.keyboard.press("F5");
  await expect(dlg).toHaveAttribute("data-mode", "debug");
  await dlg.getByTestId("as-launch-cancel").click();

  // while the machine assignment is read, neither Browse… nor the launch is offered
  let release = () => {};
  const held = new Promise<void>((r) => { release = r; });
  await page.route(`**/studio/stores/${store}/definitions/*/machine`, async (route) => { await held; return route.continue(); });
  await wf.getByTestId("as-d-run").click();
  await expect(dlg.getByTestId("as-launch-assignment")).toContainText("Reading the machine assignment");
  await fill(dlg);
  await expect(field(dlg, "repo").getByTestId("as-launch-browse")).toBeDisabled();
  await input(dlg, "a").press("Enter");
  await input(dlg, "a").press("Control+Enter");
  await expect(dlg.getByTestId("as-launch-go")).toBeDisabled();
  release();
  await expect(dlg.getByTestId("as-launch-go")).toBeEnabled();
  expect(posts.runs).toHaveLength(0);

  // with the folder picker open, its keys stay in the picker, which keeps the focus; Escape returns to Browse…
  const browse = field(dlg, "repo").getByTestId("as-launch-browse");
  await browse.click();
  const picker = page.getByTestId("folder-picker");
  await expect(picker.getByTestId("folder-picker-path")).toBeFocused();
  await page.keyboard.press("Control+Enter");
  await page.keyboard.press("Tab");
  expect(await page.evaluate(() => !!document.activeElement?.closest('[data-testid="folder-picker"]'))).toBe(true);
  await page.keyboard.press("Escape");
  await expect(picker).toHaveCount(0);
  await expect(dlg).toBeVisible();
  await expect(browse).toBeFocused();
  expect(posts.runs).toHaveLength(0);

  // one launch at a time: while it is under way the form is locked and the keys do not launch again
  let go = () => {};
  const slow = new Promise<void>((r) => { go = r; });
  await page.route(`**/studio/stores/${store}/runs`, async (route) => { if (route.request().method() === "POST") await slow; return route.fallback(); });
  await input(dlg, "a").press("Control+Enter");
  await expect(dlg.getByTestId("as-launch-go")).toHaveText("Launching…");
  await expect(input(dlg, "b")).toBeDisabled();
  await expect(dlg.getByTestId("as-launch-assign")).toBeDisabled();
  await page.keyboard.press("Control+Enter");
  await page.keyboard.press("F5");
  go();
  await expect(dlg).toHaveCount(0);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(posts.runs).toHaveLength(1);
  expect(errs).toEqual([]);
});

test("Agent Studio launch: an assignment that cannot be read is not taken for this server; nothing launches or browses until a target is known", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchm-${Date.now().toString(36)}`;
  const wf = await openFlow(page, call, store);
  const posts = await record(page, store);
  const dlg = page.getByTestId("as-launch-dialog");
  let fail = true;
  await page.route(`**/studio/stores/${store}/definitions/*/machine`, (route) => fail && route.request().method() === "GET"
    ? route.fulfill({ status: 503, json: { error: { code: "unavailable", message: "store locked" } } }) : route.fallback());
  await wf.getByTestId("as-d-run").click();
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await fill(dlg);
  const alert = dlg.getByTestId("as-launch-assignment-error");
  await expect(alert).toContainText("could not be read (unavailable: store locked)");
  await expect(dlg.getByTestId("as-launch-assignment")).not.toContainText("runs run on this server");
  await expect(dlg.getByTestId("as-launch-assign")).toHaveCount(0);
  await expect(dlg.getByTestId("as-launch-go")).toBeDisabled();
  await expect(field(dlg, "repo").getByTestId("as-launch-browse")).toBeDisabled();
  await input(dlg, "a").press("Control+Enter");
  await input(dlg, "a").press("Enter");
  // a retry that fails again keeps it unknown
  await dlg.getByTestId("as-launch-assignment-retry").click();
  await expect(alert).toBeVisible();
  await expect(dlg.getByTestId("as-launch-go")).toBeDisabled();
  expect(posts.runs).toHaveLength(0);
  // an explicit target: this server is sent as no machine, not left to the assignment
  await expect(dlg.getByTestId("as-run-machine")).toHaveValue("");
  await dlg.getByTestId("as-run-machine").selectOption("-");
  await expect(field(dlg, "repo").getByTestId("as-launch-browse")).toBeEnabled();
  await expect(dlg.getByTestId("as-launch-go")).toBeEnabled();
  await dlg.getByTestId("as-run-machine").selectOption("");
  await expect(dlg.getByTestId("as-launch-go")).toBeDisabled();
  await dlg.getByTestId("as-run-machine").selectOption("-");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(1);
  expect(posts.runs[0]).toHaveProperty("machine", null);

  // read again (the server answers now): the dialog follows the assignment as before
  fail = false;
  await wf.getByTestId("as-r-design").click();
  await wf.getByTestId("as-d-run").click();
  await expect(dlg.getByTestId("as-launch-assignment")).toContainText("No machine assigned");
  await expect(dlg.getByTestId("as-run-machine")).toHaveValue("");
  await expect(dlg.getByTestId("as-launch-go")).toBeEnabled();
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect.poll(() => posts.runs.length).toBe(2);
  expect(posts.runs[1]).not.toHaveProperty("machine");
  expect(errs).toEqual([]);
});

test("Agent Studio launch: a version's value is shown and copied only when its type is read, matches and is public; a new value starts from the chosen version", async ({ page }) => {
  const { call, errs } = await login(page);
  const store = `launchp-${Date.now().toString(36)}`;
  const api = `/studio/stores/${store}`;
  const graph = structuredClone(GRAPH) as any;
  graph.data.sealed = { type: "Sealed", input: "sealed", required: false };
  const { project } = await makeFlow(page, call, store, graph, async (project) => {
    const body = { type: { kind: "record", fields: [{ id: "code", type: { kind: "scalar", base: "string" }, required: true, nullable: false, visibility: "reviewer" }] } };
    const d = await call("POST", `${api}/drafts`, { project, kind: "type", name: "Sealed", body, layout: {}, requestId: `t-${store}` });
    expect(d.status, JSON.stringify(d.body)).toBe(201);
    const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
    const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `tf-${store}` });
    expect(f.status, JSON.stringify(f.body)).toBe(201);
  });
  const version = async (port: string, type: string, value: unknown) => {
    const r = await call("POST", `${api}/inputs`, { project, port, type, value, requestId: `v-${port}-${type}-${Date.now()}` });
    expect(r.status, JSON.stringify(r.body)).toBe(201);
  };
  await version("b", "Integer", 41);
  await version("a", "Text", "OTHERTYPE");  // a version of the port a, of another type than its Integer
  await version("sealed", "Sealed", { code: "TOPSECRET" });
  await version("receipt", "AttemptReceipt", { op: "build", role: "maker", attempt: 2, records: [] });
  const wf = await openSum(page, store);
  const dlg = page.getByTestId("as-launch-dialog");
  const ver = (port: string) => dlg.locator(`[data-testid="as-run-version"][data-port="${port}"]`);
  const frozen = (port: string) => field(dlg, port).getByTestId("as-launch-frozen");

  // while the store's types are read, no version's value is shown or copied
  let release = () => {};
  const held = new Promise<void>((r) => { release = r; });
  await page.route(`**/studio/stores/${store}/types`, async (route) => { await held; return route.continue(); });
  await wf.getByTestId("as-d-run").click();
  await expect(dlg).toHaveAttribute("data-ready", "true");
  await ver("b").selectOption({ label: "v1" });
  await expect(frozen("b")).toHaveText("🔒 not shown until the types are read");
  await ver("b").selectOption("");
  await expect(input(dlg, "b")).toHaveValue("");
  release();

  // a matching public version is shown, and a new value starts from it, not from what was typed before
  await expect(field(dlg, "b")).toHaveAttribute("data-kind", "integer");
  await input(dlg, "b").fill("5");
  await ver("b").selectOption({ label: "v1" });
  await expect(frozen("b")).toHaveText("41");
  await ver("b").selectOption("");
  await expect(input(dlg, "b")).toHaveValue("41");

  // a version of another type, or of a type with restricted fields: still selectable, never shown nor copied
  await input(dlg, "a").fill("3");
  await ver("a").selectOption({ label: "v1" });
  await expect(frozen("a")).toHaveText("🔒 a value of another type: not shown here");
  await ver("a").selectOption("");
  await expect(input(dlg, "a")).toHaveValue("");
  await ver("sealed").selectOption({ label: "v1" });
  await expect(frozen("sealed")).toHaveText("🔒 restricted value: not shown here");
  await ver("sealed").selectOption("");
  await expect(field(dlg, "sealed").getByTestId("dat-edit-launch_sealed_set")).toBeVisible();
  expect(await dlg.innerText()).not.toMatch(/TOPSECRET|OTHERTYPE/);
  await ver("sealed").selectOption({ label: "v1" });

  // a structured value with errors, then a version and back: the new value is the version's, without the old errors
  const receipt = field(dlg, "receipt");
  await receipt.getByTestId("dat-edit-launch_receipt_set").click();
  await dlg.getByTestId("as-launch-go").click();
  await expect(receipt).toHaveAttribute("data-invalid", "true");
  await ver("receipt").selectOption({ label: "v1" });
  await expect(receipt).toHaveAttribute("data-invalid", "false");
  await ver("receipt").selectOption("");
  await expect(receipt).toHaveAttribute("data-invalid", "false");
  expect(await receipt.locator("input").evaluateAll((xs) => xs.map((x) => (x as HTMLInputElement).value))).toEqual(expect.arrayContaining(["build", "maker"]));
  expect(errs).toEqual([]);
});
