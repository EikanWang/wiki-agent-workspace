import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { expect, test, type Page } from "@playwright/test";
import { blankProject, catalog, create, freeze, latest, login, openStudio } from "./agentstudio_helpers";

test.beforeEach(async ({ request }) => { await request.post("/e2e/reset-ui-state"); });

async function setup(page: Page, folder?: string) {
  const { call, errs } = await login(page);
  const store = `resources-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store, "Engineering");
  const base = `/studio/stores/${store}/projects/${project}/task-forces`;
  let source = "";
  if (folder) {
    const editor = await create(view, "source", "Reference");
    await editor.getByTestId("as-source-location").fill(folder);
    await editor.getByTestId("as-source-scope").selectOption("pinned");
    await freeze(editor);
    source = latest(await catalog(call, store, project), "Reference");
  }
  const starter = await call("POST", `${base}/starter`, { requestId: "example", generation: 0 });
  expect(starter.status).toBe(200);
  return { call, errs, view, base, source, store, team: starter.body };
}

test("Team view shows resources at launch, including a role shared by different workflow templates", async ({ page }) => {
  const dir = mkdtempSync(join(tmpdir(), "tf-docs-"));
  try {
    writeFileSync(join(dir, "setup.md"), "Use the stable toolchain.");
    const { view, base, team, call, errs, source, store } = await setup(page, dir);
    expect(team.sources).toContainEqual(expect.objectContaining({ revision: source }));
    const engineer = team.templates.find((t: { id: string }) => t.id === "engineer");
    const roleResources = { [engineer.role]: [
      { id: "docs", kind: "docs", name: "Setup guide", source, path: "setup.md" },
      { id: "spec", kind: "hardware", name: "Lab profile", description: "32 GB RAM" },
    ] };
    engineer.resources = { add: [{ id: "notes", kind: "knowledge", name: "Release notes", reference: "Guide 3" }] };
    const engineers = team.forces[0].pools.find((p: { id: string }) => p.id === "engineers");
    delete engineers.overrides["1"];  // slot 1 uses the engineer template itself, slot 3 its reviewed variant
    engineers.slotResources = {
      "2": { remove: ["docs"], add: [{ id: "device", kind: "machine", name: "Test host" }] },
    };
    const saved = await call("POST", base, { generation: team.generation, templates: team.templates, forces: team.forces,
      roleResources, requestId: "resources" });
    expect(saved.status, JSON.stringify(saved.body?.error)).toBe(200);
    await view.getByTestId("as-tab-forces").click();
    await view.getByTestId("tf-tab-launch").click();
    await view.getByTestId("tf-launch-objective").fill("Check the release");
    await view.getByTestId("tf-launch-go").click();
    const board = view.getByTestId("fb-mission-view");
    await expect(board).toHaveAttribute("data-status", "completed", { timeout: 30000 });
    await board.getByTestId("fb-tab-team").click();
    const slot = (n: number) => board.locator(`[data-testid="fb-resources"][data-worker="engineers:${n}"]`);
    for (const n of [1, 2, 3]) {
      await slot(n).locator("summary").click();
      await expect(slot(n)).toContainText("32 GB RAM");
    }
    await expect(slot(1)).toContainText("setup.md");
    await expect(slot(1)).toContainText("Release notes");
    await expect(slot(2)).not.toContainText("Setup guide");
    await expect(slot(2)).toContainText("Test host");
    await expect(slot(2)).toContainText("Reference only");
    await expect(slot(3)).toContainText("setup.md");
    await expect(slot(3)).not.toContainText("Release notes");
    await expect(board.getByTestId("fb-resources")).toHaveCount(3);
    // Check what each independent run actually received, including the excluded file on slot 2.
    const [summary] = (await call("GET", `${base}/missions`)).body.missions;
    const mission = (await call("GET", `${base}/missions/${summary.id}`)).body;
    const prompt = async (id: string) => {
      const run = (await call("GET", `/studio/stores/${store}/runs/${id}`)).body;
      const version = run.inputs.task ?? Object.values(run.inputs)[0];
      return (await call("GET", `/studio/stores/${store}/inputs/${version}`)).body.value;
    };
    expect(await prompt(mission.manager[0].run)).not.toContain("Use the stable toolchain.");
    for (const task of mission.tasks.filter((t: { pool: string }) => t.pool === "engineers")) {
      const [attempt] = task.attempts;
      const input = await prompt(attempt.run);
      expect(input).toContain("32 GB RAM");
      expect(input.includes("Use the stable toolchain.")).toBe(attempt.worker !== "engineers:2");
      expect(input.includes("Guide 3")).toBe(attempt.worker !== "engineers:3");
    }
    expect(errs).toEqual([]);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test("edit role defaults, template additions and slot exclusions and keep them across reload", async ({ page }) => {
  await page.route("**/api/v1/machines", route => route.fulfill({ json: { machines: [
    { name: "lab", kind: "machine" }, { name: "gateway", kind: "bastion" }, { name: "local", kind: "machine" },
  ] } }));
  const { view, base, call, team, errs } = await setup(page);
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-tab-library").click();
  const template = (id: string) => view.locator(`[data-testid=tf-template-item][data-id="${id}"]`);
  await template("engineer").click();
  const scope = (name: string) => view.locator(`[data-testid=tf-res][data-scope="${name}"]`);
  const role = scope("role"), own = scope("template");
  await role.getByTestId("tf-res-add").click();
  await role.getByTestId("tf-res-kind").selectOption("hardware");
  await role.getByTestId("tf-res-name").fill("Compute profile");
  await role.getByTestId("tf-res-description").fill("16 GB device memory");
  await own.getByTestId("tf-res-add").click();
  await own.getByTestId("tf-res-kind").selectOption("docs");
  await own.getByTestId("tf-res-name").fill("Build wiki");
  await own.getByTestId("tf-res-reference").fill("https://example.invalid/guide");
  await expect(own.getByTestId("tf-res-effective")).toHaveAttribute("data-count", "2");
  await template("engineer-reviewed").click();
  await expect(own.getByTestId("tf-res-effective")).toHaveAttribute("data-count", "1");
  await expect(role.getByTestId("tf-res-name")).toHaveValue("Compute profile");
  await own.getByTestId("tf-res-remove").click();
  await expect(own.getByTestId("tf-res-effective")).toHaveAttribute("data-count", "0");
  await own.getByTestId("tf-res-restore").click();
  const openSlot = async () => {
    await view.getByTestId("tf-tab-forces").click();
    await view.getByTestId("tf-force-item").first().click();
    await view.getByTestId("tf-ftab-org").click();
    await view.locator('[data-testid=tf-pool-node][data-id="engineers"] .tf-node-main').click();
    await view.locator('[data-testid=tf-slot-res][data-slot="2"] > summary').click();
  };
  await openSlot();
  const slot = view.locator('[data-testid=tf-res][data-scope=slot][data-slot="2"]');
  await slot.getByTestId("tf-res-row").filter({ hasText: "Build wiki" }).getByTestId("tf-res-remove").click();
  await slot.getByTestId("tf-res-add").click();
  await slot.getByTestId("tf-res-kind").selectOption("machine");
  await slot.getByTestId("tf-res-name").fill("Lab machine");
  const machine = slot.getByTestId("tf-res-machine");
  await expect(machine).toHaveValue("");
  await expect(machine.locator("option")).toHaveCount(2);
  await machine.selectOption("lab");
  await view.getByTestId("tf-save").click();
  await expect(view.getByTestId("tf-msg")).toHaveText("Saved.");
  const saved = (await call("GET", base)).body;
  const roleId = team.templates.find((t: { id: string }) => t.id === "engineer").role;
  expect(saved.roleResources[roleId][0]).toMatchObject({ kind: "hardware", name: "Compute profile" });
  expect(saved.forces[0].version).toBeGreaterThan(team.forces[0].version);
  expect(saved.forces[0].pools.find((p: { id: string }) => p.id === "engineers").slotResources["2"].add[0].machine).toBe("lab");
  await page.reload();
  await openStudio(page, "projects");
  await view.getByTestId("as-tab-forces").click();
  await openSlot();
  await expect(slot.getByTestId("tf-res-name")).toHaveValue("Lab machine");
  await slot.getByTestId("tf-res-details").click();
  await expect(machine).toHaveValue("lab");
  await expect(slot.getByTestId("tf-res-effective")).toHaveAttribute("data-count", "2");
  await expect(slot.getByTestId("tf-res-restore")).toBeVisible();
  await view.getByTestId("tf-tab-library").click();
  await template("engineer").click();
  await role.getByTestId("tf-res-name").fill("Compute profile ");
  await expect(view.getByTestId("tf-save")).toBeDisabled();
  await view.getByTestId("tf-tab-launch").click();
  await expect(view.getByTestId("tf-launch-stale")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("repair a Source binding after changing the only template using its role", async ({ page }) => {
  const dir = mkdtempSync(join(tmpdir(), "tf-manual-"));
  try {
    const { view, errs, source, team, call, base } = await setup(page, dir);
    await view.getByTestId("as-tab-forces").click();
    await view.getByTestId("tf-tab-library").click();
    await view.locator('[data-testid=tf-template-item][data-id="qa"]').click();
    const role = view.getByTestId("tf-template-role");
    const original = await role.inputValue();
    const defaults = view.locator('[data-testid=tf-res][data-scope=role]');
    await defaults.getByTestId("tf-res-add").click();
    await defaults.getByTestId("tf-res-kind").selectOption("knowledge");
    await defaults.getByTestId("tf-res-name").fill("Release checklist");
    await defaults.getByTestId("tf-res-source").selectOption(source);
    await role.selectOption(team.templates.find((t: { id: string }) => t.id === "engineer").role);
    const unused = view.getByTestId("tf-unused-role");
    await expect(unused).toHaveAttribute("data-revision", original);
    await unused.locator("summary").click();
    await expect(unused.getByTestId("tf-error")).toBeVisible();
    await unused.getByTestId("tf-res-path").fill("checklist.md");
    await view.getByTestId("tf-save").click();
    await expect(view.getByTestId("tf-msg")).toHaveText("Saved.");
    expect((await call("GET", base)).body.roleResources[original][0]).toMatchObject({ source, path: "checklist.md" });
    expect(errs).toEqual([]);
  } finally { rmSync(dir, { recursive: true, force: true }); }
});

test("removing the last resource from a slot lets the pool shrink", async ({ page }) => {
  const { view, errs } = await setup(page);
  await view.getByTestId("as-tab-forces").click();
  await view.getByTestId("tf-tab-forces").click();
  await view.getByTestId("tf-force-item").first().click();
  await view.getByTestId("tf-ftab-org").click();
  await view.locator('[data-testid=tf-pool-node][data-id="qa"] .tf-node-main').click();
  const max = view.getByTestId("tf-pool-max");
  await max.fill("2");
  const slot = view.locator('[data-testid=tf-slot-res][data-slot="2"]');
  await slot.locator("summary").click();
  await slot.getByTestId("tf-res-add").click();
  await slot.getByTestId("tf-res-delete").click();
  await max.fill("1");
  await expect(view.getByTestId("tf-override-prune")).toHaveCount(0);
  await expect(view.getByTestId("tf-dirty")).toHaveCount(0);
  expect(errs).toEqual([]);
});
