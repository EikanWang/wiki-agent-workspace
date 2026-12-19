/* The Task Forces designer (ForceDesigner): a draft saves without a false conflict, a catalog changed elsewhere is
   resolved before saving, an unsaved force is saved before it launches, and a JSON task graph must be used or
   cancelled (and be well formed) before a hand-planned mission launches. The library comes from the project's
   deterministic starter (no model calls). */
import { expect, test, type Locator, type Page } from "@playwright/test";
import { blankProject, login, type Call } from "./agentstudio_helpers";

async function setup(page: Page, name: string): Promise<{ call: Call; errs: string[]; designer: Locator; forces: Locator; base: string; panel: Locator }> {
  await page.request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `${name}-${Date.now().toString(36)}`;
  const { view, panel, project } = await blankProject(page, store, "Forces");
  const base = `/studio/stores/${store}/projects/${project}/task-forces`;
  const made = await call("POST", `${base}/starter`, { generation: 0, requestId: `starter-${store}` });
  expect(made.status).toBe(200);
  await view.getByTestId("as-tab-forces").click();
  const forces = view.getByTestId("as-forces");
  const designer = forces.getByTestId("tf-designer");
  await expect(designer).toBeVisible();
  return { call, errs, designer, forces, base, panel };
}

test("a saved draft is taken back without a conflict, even when the server reorders or drops redundant overrides", async ({ page }) => {
  const { call, errs, designer, base } = await setup(page, "fd-save");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-force-name").fill("Platform team");
  await designer.getByTestId("tf-ftab-org").click();
  await designer.locator('[data-testid="tf-pool-node"][data-id="engineers"] .tf-node-main').click();
  // slot 1 set to the pool's own template (redundant: dropped when saved), slot 2 to the QA template
  const overrides = designer.getByTestId("tf-override");
  const poolTemplate = await designer.getByTestId("tf-pool-template").inputValue();
  await overrides.nth(0).selectOption(poolTemplate);
  const qa = (await call("GET", base)).body.templates.find((t: { name: string }) => /QA/i.test(t.name)).id;
  await overrides.nth(1).selectOption(qa);
  await expect(designer.getByTestId("tf-dirty")).toBeVisible();
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  await expect(designer.getByTestId("tf-dirty")).toHaveCount(0);
  await expect(designer.getByTestId("tf-conflict")).toHaveCount(0);
  const saved = (await call("GET", base)).body;
  const force = saved.forces.find((f: { name: string }) => f.name === "Platform team");
  expect(force.version).toBeGreaterThan(0);
  const pool = force.pools.find((p: { id: string }) => p.id === "engineers");
  expect(pool.overrides["1"]).toBeUndefined();
  expect(pool.overrides["2"]).toBe(qa);
  expect(errs).toEqual([]);
});

test("a pool id is applied on leaving the field, and a taken id is refused without losing focus mid-typing", async ({ page }) => {
  const { errs, designer } = await setup(page, "fd-poolid");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-ftab-org").click();
  await designer.locator('[data-testid="tf-pool-node"][data-id="engineers"] .tf-node-main').click();
  const under = designer.getByTestId("tf-copy-under");
  await under.selectOption("engineers");
  const id = designer.getByTestId("tf-pool-id");
  await id.fill("q");
  await expect(id).toBeFocused();
  await id.pressSequentially("a");
  await id.press("Enter");
  await expect(designer.getByTestId("tf-pool-id-error")).toContainText("Another pool");
  await expect(id).toHaveValue("engineers");
  await id.fill("builders");
  await id.press("Tab");
  await expect(designer.locator('[data-testid="tf-pool-node"][data-id="builders"]')).toBeVisible();
  await expect(designer.locator('[data-testid="tf-slot"][data-slot="builders:1"]')).toBeVisible();
  await expect(under).toHaveValue("builders");
  await designer.getByTestId("tf-pool-remove").click();
  await expect(under).toHaveValue("");
  expect(errs).toEqual([]);
});

test("a catalog changed elsewhere must be resolved before saving over it", async ({ page }) => {
  const { call, errs, designer, forces, base } = await setup(page, "fd-conflict");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-force-name").fill("Mine");
  // another writer renames it meanwhile
  const cat = (await call("GET", base)).body;
  const theirs = { generation: cat.generation, templates: cat.templates, forces: cat.forces.map((f: object) => ({ ...f, name: "Theirs" })), requestId: "other-writer" };
  expect((await call("POST", base, theirs)).status).toBe(200);
  await designer.getByTestId("tf-save").click();
  await expect(forces.getByTestId("as-force-error")).toBeVisible();
  await forces.getByTestId("as-force-retry").click();
  await expect(designer.getByTestId("tf-conflict")).toBeVisible();
  await expect(designer.getByTestId("tf-save")).toBeDisabled();
  await expect(designer.getByTestId("tf-force-name")).toHaveValue("Mine");
  await designer.getByTestId("tf-tab-launch").click();
  await expect(designer.getByTestId("tf-launch-stale")).toBeVisible();
  await expect(designer.getByTestId("tf-launch-save")).toBeDisabled();
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-conflict-keep").click();
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  expect((await call("GET", base)).body.forces.map((f: { name: string }) => f.name)).toEqual(["Mine"]);

  // and discarding takes the saved one
  await designer.getByTestId("tf-force-name").fill("Draft only");
  await designer.getByTestId("tf-discard").click();
  await expect(designer.getByTestId("tf-force-name")).toHaveValue("Mine");
  await expect(designer.getByTestId("tf-dirty")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("an unsaved copy stays chosen in Launch and is saved before it can launch", async ({ page }) => {
  const { call, errs, designer, base } = await setup(page, "fd-launchsel");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-force-duplicate").click();
  await expect(designer.getByTestId("tf-force-name")).toHaveValue(/\(copy\)$/);
  await designer.getByTestId("tf-force-budget").fill("48");
  await designer.getByTestId("tf-tab-launch").click();
  const pick = designer.getByTestId("tf-launch-force");
  await expect(pick.locator("option:checked")).toHaveText(/\(not saved yet\)/);
  await designer.getByTestId("tf-launch-objective").fill("Add an export button");
  await expect(designer.getByTestId("tf-launch-stale")).toBeVisible();
  await expect(designer.getByTestId("tf-launch-go")).toBeDisabled();
  await designer.getByTestId("tf-launch-save").click();
  await expect(designer.getByTestId("tf-launch-stale")).toHaveCount(0);
  await expect(pick.locator("option:checked")).toHaveText(/\(copy\) \(v1\)/);
  await expect(designer.getByTestId("tf-launch")).toContainText("48 steps per run");
  await expect(designer.getByTestId("tf-launch-go")).toBeEnabled();
  expect((await call("GET", base)).body.forces).toHaveLength(2);
  expect(errs).toEqual([]);
});

test("a new or duplicated task force opens on its name and limits, whichever part of the last one was open", async ({ page }) => {
  const { errs, designer } = await setup(page, "fd-opens");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-ftab-flow").click();
  await expect(designer.getByTestId("tf-fpanel-flow")).toBeVisible();
  await designer.getByTestId("tf-force-duplicate").click();
  await expect(designer.getByTestId("tf-ftab-general")).toHaveAttribute("aria-selected", "true");
  await expect(designer.getByTestId("tf-force-name")).toHaveValue(/\(copy\)$/);
  await designer.getByTestId("tf-ftab-org").click();
  await expect(designer.getByTestId("tf-fpanel-org")).toBeVisible();
  await designer.getByTestId("tf-force-add").click();
  await expect(designer.getByTestId("tf-ftab-general")).toHaveAttribute("aria-selected", "true");
  await expect(designer.getByTestId("tf-force-name")).toHaveValue("New task force");
  // choosing another force keeps the part that is open
  await designer.getByTestId("tf-ftab-org").click();
  await designer.getByTestId("tf-force-item").first().click();
  await expect(designer.getByTestId("tf-fpanel-org")).toBeVisible();
  await expect(designer.getByTestId("tf-pool-node").first()).toBeVisible();
  expect(errs).toEqual([]);
});

test("a hand-written JSON task graph is used or cancelled, and a malformed one is refused, before launching", async ({ page }) => {
  const { call, errs, designer, forces, base } = await setup(page, "fd-json");
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-objective").fill("Ship the export feature");
  await designer.getByTestId("tf-launch-mode-manual").click();
  const go = designer.getByTestId("tf-launch-go"), text = designer.getByTestId("tf-plan-json-text");
  await designer.getByTestId("tf-plan-json").click();
  await text.fill(JSON.stringify({ tasks: [{ id: "build", title: "Build it", pool: "engineers", dependsOn: "qa" }] }));
  await designer.getByTestId("tf-plan-json-apply").click();
  await expect(designer.getByRole("alert").filter({ hasText: "dependsOn" })).toBeVisible();
  await expect(go).toBeDisabled();
  const plan = { tasks: [
    { id: "build", title: "Build it", pool: "engineers", dependsOn: [], criteria: "Works" },
    { id: "check", title: "Check it", pool: "qa", worker: "qa:1", dependsOn: ["build"], criteria: "A report" },
  ] };
  await text.fill(JSON.stringify(plan));
  await designer.getByTestId("tf-plan-json-apply").click();
  await expect(designer.getByTestId("tf-plan-task")).toHaveCount(2);
  await expect(go).toBeEnabled();
  // an edit not used yet blocks the launch (the shown graph is not what would launch)
  await designer.getByTestId("tf-plan-json").click();
  await text.fill(JSON.stringify({ tasks: [plan.tasks[0]] }));
  await expect(go).toBeDisabled();
  await expect(designer.getByTestId("tf-launch-json-pending")).toBeVisible();
  await designer.getByTestId("tf-plan-json-cancel").click();
  await expect(designer.getByTestId("tf-plan-task")).toHaveCount(2);
  await expect(go).toBeEnabled();
  await go.click();
  await expect(forces).toHaveAttribute("data-tab", "board");
  await forces.getByTestId("as-force-tab-design").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("");
  await expect(designer.getByTestId("tf-launch-mode-plan")).toBeChecked();
  const list = (await call("GET", `${base}/missions`)).body.missions;
  expect(list).toHaveLength(1);
  const mission = (await call("GET", `${base}/missions/${list[0].id}`)).body;
  expect(mission.tasks.map((t: { id: string }) => t.id)).toEqual(["build", "check"]);
  expect(mission.tasks[1].worker).toBe("qa:1");
  expect(errs).toEqual([]);
});

test("a new template and pool save, and edits made while the save is on its way stay as unsaved edits (no conflict)", async ({ page }) => {
  const { call, errs, designer, base } = await setup(page, "fd-new");
  await designer.getByTestId("tf-tab-library").click();
  await designer.getByTestId("tf-template-add").click();
  await designer.getByTestId("tf-template-name").fill("Technical writer");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-ftab-org").click();
  await designer.getByTestId("tf-pool-add").click();
  await designer.getByTestId("tf-pool-template").selectOption({ label: "Technical writer" });
  await designer.getByTestId("tf-pool-name").fill("Writers");
  // hold the save's answer while the name is edited again
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route(/\/task-forces$/, async (route) => {
    if (route.request().method() === "POST") await held;
    await route.continue();
  });
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saving…");
  await designer.getByTestId("tf-ftab-general").click();
  await designer.getByTestId("tf-force-name").fill("Docs team");
  release();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  await expect(designer.getByTestId("tf-conflict")).toHaveCount(0);
  await expect(designer.getByTestId("tf-dirty")).toBeVisible();
  await expect(designer.getByTestId("tf-force-name")).toHaveValue("Docs team");
  await page.unroute(/\/task-forces$/);
  const saved = (await call("GET", base)).body;
  const writer = saved.templates.find((t: { name: string }) => t.name === "Technical writer");
  expect(writer).toBeTruthy();
  const pool = saved.forces[0].pools.find((p: { name: string }) => p.name === "Writers");
  expect(pool.template).toBe(writer.id);
  expect(saved.forces[0].name).not.toBe("Docs team");
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  await expect(designer.getByTestId("tf-dirty")).toHaveCount(0);
  expect((await call("GET", base)).body.forces[0].name).toBe("Docs team");
  expect(errs).toEqual([]);
});

test("a launch being written survives the other tabs, and task ids rename only on leaving the field", async ({ page }) => {
  const { errs, designer } = await setup(page, "fd-draft");
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-objective").fill("Write the release notes");
  await designer.getByTestId("tf-launch-mode-manual").click();
  await designer.getByTestId("tf-plan-add").click();
  const ids = designer.getByTestId("tf-plan-id");
  await expect(ids).toHaveCount(2);
  await ids.nth(0).fill("draft");
  await ids.nth(0).press("Enter");
  await ids.nth(1).fill("review");
  await ids.nth(1).press("Enter");
  await designer.getByTestId("tf-plan-task").nth(1).locator('[data-testid="tf-plan-dep"][data-dep="draft"]').check();
  // a taken id is refused (the dependency is not rewritten); typing through a taken id is harmless
  await ids.nth(1).fill("draft");
  await ids.nth(1).press("Enter");
  await expect(designer.getByTestId("tf-plan-id-error")).toContainText("Another task");
  await expect(ids.nth(1)).toHaveValue("review");
  await ids.nth(0).fill("revie");
  await ids.nth(0).pressSequentially("ws");
  await ids.nth(0).press("Tab");
  await expect(designer.getByTestId("tf-plan-task").nth(1).locator('[data-testid="tf-plan-dep"][data-dep="reviews"]')).toBeChecked();
  await designer.getByTestId("tf-plan-json").click();
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-tab-launch").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("Write the release notes");
  await expect(designer.getByTestId("tf-plan-json-text")).toBeVisible();
  await expect(ids).toHaveCount(2);
  // a launch being written does not count as a catalog edit
  await expect(designer.getByTestId("tf-dirty")).toHaveCount(0);
  await expect(designer.getByTestId("tf-save")).toBeDisabled();
  expect(errs).toEqual([]);
});

/** Start creating another project: the leave guard asks (and is cancelled) when the Designer has unsaved work. */
async function guardAsks(page: Page, panel: Locator): Promise<boolean> {
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Elsewhere");
  await panel.getByTestId("as-new-project-go").click();
  const dialog = page.getByTestId("confirm-dialog");
  const asked = await dialog.waitFor({ timeout: 1500 }).then(() => true, () => false);
  if (asked) await dialog.getByTestId("confirm-cancel").click();
  return asked;
}

test("hand-made task graph edits count as unsaved work in either mode, even ids and pools only", async ({ page }) => {
  const { errs, designer, panel } = await setup(page, "fd-pending");
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-mode-manual").click();
  const id = designer.getByTestId("tf-plan-id").first();
  await id.fill("only-the-id");
  await id.press("Enter");
  await designer.getByTestId("tf-launch-mode-plan").click();
  expect(await guardAsks(page, panel)).toBe(true);
  await expect(designer.getByTestId("tf-dirty")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("edits made while a launch is on its way are kept, not cleared by its success", async ({ page }) => {
  const { call, errs, designer, forces, base, panel } = await setup(page, "fd-inflight");
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-objective").fill("First mission");
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route(/\/task-forces\/.*missions$/, async (route) => {
    if (route.request().method() === "POST") await held;
    await route.continue();
  });
  await designer.getByTestId("tf-launch-go").click();
  await designer.getByTestId("tf-launch-objective").fill("Second mission");
  release();
  await expect(forces).toHaveAttribute("data-tab", "board");
  await page.unroute(/\/task-forces\/.*missions$/);
  await forces.getByTestId("as-force-tab-design").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("Second mission");
  await expect(designer.getByTestId("tf-launch-kept")).toBeVisible();
  expect(await guardAsks(page, panel)).toBe(true);
  const list = (await call("GET", `${base}/missions`)).body.missions;
  expect(list).toHaveLength(1);
  expect(list[0].objective).toBe("First mission");
  expect(errs).toEqual([]);
});

test("a manager-planned launch keeps the hand-written task graph it did not send", async ({ page }) => {
  const { call, errs, designer, forces, base } = await setup(page, "fd-unsent");
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-mode-manual").click();
  await designer.getByTestId("tf-plan-title").first().fill("Hand-written task");
  await designer.getByTestId("tf-plan-json").click();
  await designer.getByTestId("tf-launch-mode-plan").click();
  await expect(designer.getByTestId("tf-launch-manual-unused")).toContainText("JSON not used yet");
  await designer.getByTestId("tf-launch-objective").fill("Let the manager plan");
  await designer.getByTestId("tf-launch-go").click();
  await expect(forces).toHaveAttribute("data-tab", "board");
  await forces.getByTestId("as-force-tab-design").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("");
  await expect(designer.getByTestId("tf-launch-kept")).toContainText("not sent");
  await designer.getByTestId("tf-launch-mode-manual").click();
  await expect(designer.getByTestId("tf-plan-title").first()).toHaveValue("Hand-written task");
  await expect(designer.getByTestId("tf-plan-json-text")).toBeVisible();
  const list = (await call("GET", `${base}/missions`)).body.missions;
  expect(list).toHaveLength(1);
  expect(list[0].objective).toBe("Let the manager plan");
  expect(errs).toEqual([]);
});

test("a task graph put back as it was is not pending work, and Discard clears a launch after asking", async ({ page }) => {
  const { errs, designer } = await setup(page, "fd-discard");
  await designer.getByTestId("tf-tab-launch").click();
  const discard = designer.getByTestId("tf-launch-discard");
  await designer.getByTestId("tf-launch-mode-manual").click();
  await expect(discard).toHaveCount(0);
  const id = designer.getByTestId("tf-plan-id").first();
  const first = await id.inputValue();
  await id.fill("renamed");
  await id.press("Enter");
  await expect(discard).toBeVisible();
  await id.fill(first);
  await id.press("Enter");
  await expect(discard).toHaveCount(0);
  await designer.getByTestId("tf-plan-add").click();
  await designer.getByTestId("tf-plan-remove").nth(1).click();
  await expect(discard).toHaveCount(0);
  await designer.getByTestId("tf-launch-objective").fill("Something");
  await designer.getByTestId("tf-plan-title").first().fill("A task");
  await discard.click();
  await page.getByTestId("confirm-dialog").getByTestId("confirm-cancel").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("Something");
  await discard.click();
  await page.getByTestId("confirm-dialog").getByTestId("confirm-ok").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("");
  await expect(designer.getByTestId("tf-launch-mode-plan")).toBeChecked();
  await expect(discard).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("choosing another force while a launch is on its way keeps the form", async ({ page }) => {
  const { call, errs, designer, forces, base } = await setup(page, "fd-otherforce");
  const first = (await call("GET", base)).body.forces[0].id;
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-force-duplicate").click();
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  const second = (await call("GET", base)).body.forces.find((f: { id: string }) => f.id !== first).id;
  await designer.getByTestId("tf-tab-launch").click();
  const pick = designer.getByTestId("tf-launch-force");
  await expect(pick.locator("option")).toHaveCount(2);
  await pick.selectOption(first);
  await designer.getByTestId("tf-launch-objective").fill("Same objective");
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route(/\/task-forces\/.*missions$/, async (route) => {
    if (route.request().method() === "POST") await held;
    await route.continue();
  });
  await designer.getByTestId("tf-launch-go").click();
  await pick.selectOption(second);
  release();
  await expect(forces).toHaveAttribute("data-tab", "board");
  await page.unroute(/\/task-forces\/.*missions$/);
  await forces.getByTestId("as-force-tab-design").click();
  await expect(designer.getByTestId("tf-launch-objective")).toHaveValue("Same objective");
  await expect(pick).toHaveValue(second);
  await expect(designer.getByTestId("tf-launch-kept")).toContainText("later edits");
  expect(errs).toEqual([]);
});

test("a launch being written stays discardable after the last task force is removed and saved", async ({ page }) => {
  const { call, errs, designer, base, panel } = await setup(page, "fd-lastforce");
  await designer.getByTestId("tf-tab-launch").click();
  await designer.getByTestId("tf-launch-mode-manual").click();
  await designer.getByTestId("tf-plan-title").first().fill("Hand-written task");
  await designer.getByTestId("tf-launch-objective").fill("Never launched");
  await designer.getByTestId("tf-tab-forces").click();
  await designer.getByTestId("tf-force-item").first().click();
  await designer.getByTestId("tf-force-remove").click();
  await designer.getByTestId("tf-save").click();
  await expect(designer.getByTestId("tf-msg")).toHaveText("Saved.");
  expect((await call("GET", base)).body.forces).toEqual([]);
  await designer.getByTestId("tf-tab-launch").click();
  await expect(designer.getByTestId("tf-launch-orphan")).toBeVisible();
  expect(await guardAsks(page, panel)).toBe(true);
  await designer.getByTestId("tf-launch-discard").click();
  await page.getByTestId("confirm-dialog").getByTestId("confirm-ok").click();
  await expect(designer.getByTestId("tf-launch-discard")).toHaveCount(0);
  await expect(designer.getByTestId("tf-launch-orphan")).toHaveCount(0);
  expect(errs).toEqual([]);
});
