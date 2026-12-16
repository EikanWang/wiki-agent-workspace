import { expect, type Page, test } from "@playwright/test";
import { login, openStudio } from "./agentstudio_helpers";

/** Give this browser context a default workspace of its own without touching the server's shared default: the
 * store list shows only the stores whose names start with `name` (all writes use the real routes). */
async function isolate(page: Page, name: string) {
  await page.context().route("**/studio/stores", async (route) => {
    const response = await route.fetch();
    const { stores } = await response.json();
    const mine = (stores as { name: string }[]).filter((s) => s.name.startsWith(name) && s.name !== name);
    const isolated = stores.find((s: { name: string }) => s.name === name) ?? { name, exists: false, ready: false };
    await route.fulfill({ response, json: { default: name, stores: [{ ...isolated, default: true }, ...mine] } });
  });
}

test("First use of Projects sets up the workspace by itself, retries a failed setup, and shows the picker only with two workspaces", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const name = `setup-${Date.now().toString(36)}`;
  await isolate(page, name);
  const inits: string[] = [];
  let fail = true;
  await page.route(`**/studio/stores/${name}/init`, async (route) => {
    inits.push(route.request().method());
    if (fail) { fail = false; return route.abort(); }
    return route.continue();
  });
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
  // the first attempt is lost: the reason and Try again, nothing set up behind the user's back
  await expect(view.getByTestId("as-setup-error")).toContainText("cannot reach the server");
  await expect(panel.getByTestId("as-project-new")).toBeDisabled();
  expect(inits).toEqual(["POST"]);
  await view.getByTestId("as-setup-retry").click();
  await expect(panel.getByTestId("as-project-new")).toBeEnabled();
  expect((await call("GET", `/studio/stores/${name}`)).body.ready).toBe(true);
  expect(inits).toEqual(["POST", "POST"]);
  // one workspace: no picker, and the project starts from the welcome screen
  await expect(panel.getByTestId("as-store")).toHaveCount(0);
  await expect(view).toHaveAttribute("data-store", name);
  await view.getByTestId("as-start-project").click();
  await panel.getByTestId("as-new-project").fill("First");
  await panel.getByTestId("as-new-project-go").click();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("First");
  // a reload opens the same workspace and project and sets nothing up again
  await page.reload();
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("First");
  expect(inits).toHaveLength(2);

  await panel.getByTestId("as-settings").click();
  await expect(panel).toContainText(`Workspace · ${name}`);
  await expect(panel.getByTestId("as-workspace-state")).toHaveText("Ready");
  // database details stay under Advanced
  await expect(panel.getByTestId("as-store-status")).toBeHidden();
  await panel.getByTestId("as-advanced").locator("summary").click();
  await expect(panel.getByTestId("as-store-status")).toContainText(`agent-studio/${name}.sqlite3`);
  await expect(panel.getByTestId("as-store-status")).toContainText("schema");
  await expect(panel.getByTestId("as-whoami")).toContainText("local-owner");
  await expect(panel.getByTestId("as-token")).toHaveAttribute("type", "password");
  await expect(panel.getByTestId("as-reset")).toHaveText("Reset workspace…");
  await panel.getByTestId("as-new-store").fill("invalid name");
  await panel.getByTestId("as-new-store-go").click();
  await expect(panel.getByTestId("as-settings-msg")).toHaveAttribute("data-error", "true");
  await expect(view).toHaveAttribute("data-store", name);
  // a second workspace: it opens empty and the picker switches between the two
  await panel.getByTestId("as-new-store").fill(`${name}-two`);
  await panel.getByTestId("as-new-store-go").click();
  await expect(view).toHaveAttribute("data-store", `${name}-two`);
  await expect(panel.getByTestId("as-msg")).toHaveText(`Workspace ${name}-two created`);
  await expect(panel.getByTestId("as-settings-panel")).toHaveCount(0);
  const picker = panel.getByTestId("as-store");
  await expect(picker).toHaveValue(`${name}-two`);
  await expect(picker.locator("option")).toHaveText([`${name} (default)`, `${name}-two`]);
  await expect(panel.getByTestId("as-projects")).toContainText("No project yet.");
  await picker.selectOption(name);
  await panel.getByTestId("as-picker-project").selectOption({ label: "First" });
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("First");
  await panel.getByTestId("as-settings").click();
  await panel.getByTestId("as-settings-close").click();
  for (const id of ["as-store-status", "as-whoami", "as-token", "as-reset", "as-new-store"]) await expect(panel.getByTestId(id)).toHaveCount(0);
  expect(inits).toHaveLength(2);
  expect(errs).toEqual([]);
});

test("Two tabs opening Projects at once set up the same new workspace once and both can start a project", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const name = `twin-${Date.now().toString(36)}`;
  await isolate(page, name);
  const other = await page.context().newPage();
  try {
    await other.goto("/");
    // hold both setups until both tabs have asked
    let release!: () => void;
    const both = new Promise<void>((resolve) => { release = resolve; });
    let asked = 0;
    await page.context().route(`**/studio/stores/${name}/init`, async (route) => {
      if (++asked === 2) release();
      await both;
      await route.continue();
    });
    await Promise.all([openStudio(page, "projects"), openStudio(other, "projects")]);
    for (const [tab, project] of [[page, "Left"], [other, "Right"]] as const) {
      const panel = tab.getByTestId("as-panel");
      await expect(panel.getByTestId("as-project-new")).toBeEnabled();
      await tab.getByTestId("as-view").getByTestId("as-start-project").click();
      await panel.getByTestId("as-new-project").fill(project);
      await panel.getByTestId("as-new-project-go").click();
      await expect(tab.getByTestId("as-view").getByTestId("as-workflow").getByTestId("as-title")).toHaveText(project);
    }
    expect(asked).toBe(2);
    const projects = (await call("GET", `/studio/stores/${name}/projects`)).body.projects as { name: string }[];
    expect(projects.map((p) => p.name).sort()).toEqual(["Left", "Right"]);
  } finally { await other.close(); }
  expect(errs).toEqual([]);
});

test("An existing workspace that needs an update is never changed by itself; the default is the Personal workspace", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const writes: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/api/v1/studio/") && r.method() !== "GET") writes.push(r.url()); });
  await page.route("**/studio/stores", (route) => route.fulfill({ json: {
    default: "default", stores: [{ name: "default", default: true, exists: true, ready: false, problem: "migration required" }] } }));
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
  await expect(view.getByTestId("as-empty")).toContainText("Personal needs an update");
  await expect(panel.getByTestId("as-store")).toHaveCount(0);
  await view.getByTestId("as-setup").click();
  await expect(panel).toContainText("Workspace · Personal");
  await expect(panel.getByTestId("as-workspace-state")).toHaveText("Needs an update before it can open");
  await expect(panel.getByTestId("as-init")).toHaveText("Update Personal");
  await panel.getByTestId("as-advanced").locator("summary").click();
  await expect(panel.getByTestId("as-store-status")).toContainText("migration required");
  expect(writes).toEqual([]);
  expect(errs).toEqual([]);
});
