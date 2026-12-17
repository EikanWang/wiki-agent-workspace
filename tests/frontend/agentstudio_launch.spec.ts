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
    value: { type: "Integer" }, r_left: { type: "Integer" }, r_task: { type: "Text" }, r_repo: { type: "Text" }, r_folders: { type: "ArmList" },
  },
  nodes: {
    Sum: { kind: "task", handler: "core.add@1", in: { left: "a", right: "b" }, out: { value: "value" }, next: { done: { node: "Done" } } },
    Done: { kind: "end", handler: "core.project@1", in: { left: "value", task: "task", repo: "repo", folders: "folders" },
      out: { left: "r_left", task: "r_task", repo: "r_repo", folders: "r_folders" } },
  },
};

async function openFlow(page: Page, call: Call, store: string): Promise<Locator> {
  const { project } = await blankProject(page, store);
  const api = `/studio/stores/${store}`;
  const d = await call("POST", `${api}/drafts`, { project, kind: "workflow", name: "Sum", body: GRAPH, requestId: `d-${store}` });
  expect(d.status).toBe(201);
  const cur = (await call("GET", `${api}/drafts/${d.body.draft}`)).body;
  const f = await call("POST", `${api}/drafts/${d.body.draft}/freeze`, { generation: cur.generation, requestId: `f-${store}` });
  expect(f.status, JSON.stringify(f.body)).toBe(201);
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
  await expect(field(dlg, "folders").getByTestId("as-launch-error")).toHaveText("Add at least one folder.");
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
  await expect(input(dlg, "a")).toHaveValue("2");
  await expect(input(dlg, "task")).toHaveValue("Summarise the changes.\nKeep it short.");
  await expect(input(dlg, "repo")).toHaveValue(chosen);
  await expect(field(dlg, "folders").getByTestId("as-run-item")).toHaveCount(2);
  await expect(dlg.getByTestId("as-run-budget")).toHaveValue("40");
  await input(dlg, "a").fill("4");
  await dlg.getByTestId("as-run-rule-site").selectOption("Sum");
  await dlg.getByTestId("as-run-rule-add").click();
  await expect(dlg.locator('[data-testid="as-run-rule"][data-site="Sum"]')).toHaveAttribute("data-kind", "break");
  await expect(dlg.getByTestId("as-run-machine")).toHaveValue("");
  await input(dlg, "b").press("Control+Enter");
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
  for (const [k, v] of Object.entries({ a: "1", b: "1", task: "go", repo: "/tmp" })) await input(dlg, k).fill(v);
  await field(dlg, "folders").getByTestId("as-run-item-add").click();
  await field(dlg, "folders").getByTestId("as-run-item").fill("/tmp");
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg.getByRole("alert")).toContainText("The run was not launched");
  await expect(dlg).toBeVisible();
  await expect(dlg.getByTestId("as-launch-go")).toBeEnabled();
  await dlg.getByTestId("as-launch-go").click();
  await expect(dlg).toHaveCount(0);
  await expect(wf.getByTestId("as-run")).toHaveAttribute("data-status", "completed", { timeout: 20000 });
  expect(errs).toEqual([]);
});
