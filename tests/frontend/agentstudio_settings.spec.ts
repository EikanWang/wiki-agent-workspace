import { type APIResponse, expect, type Page, test } from "@playwright/test";
import { blankProject, login, openStudio } from "./agentstudio_helpers";

test("Settings removes the selected project, then deletes its empty workspace and returns to the default", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `remove-${Date.now().toString(36)}`;
  const { panel, view, project } = await blankProject(page, store, "Scratch");
  await panel.getByTestId("as-settings").click();
  const remove = panel.getByTestId("as-remove-store");
  await panel.getByTestId("as-remove-project").click();
  await page.getByTestId("confirm-cancel").click();
  await expect(view).toHaveAttribute("data-project", project);
  await panel.getByTestId("as-remove-project").click();
  await expect(page.getByTestId("confirm-type")).toHaveCount(0);
  await page.getByTestId("confirm-ok").click();
  await expect(view).toHaveAttribute("data-project", "");
  await expect(remove).toBeEnabled();
  await remove.click();
  await page.getByTestId("confirm-type").fill(store);
  await page.getByTestId("confirm-ok").click();
  await expect(view).toHaveAttribute("data-store", "default");
  await expect(panel.getByTestId("as-msg")).toHaveText(`Workspace ${store} deleted`);
  await expect(panel.getByTestId("as-store").locator(`option[value="${store}"]`)).toHaveCount(0);
  expect((await call("GET", `/studio/stores/${store}`)).body.exists).toBe(false);
  await panel.getByTestId("as-settings").click();
  await expect(remove).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("Delete workspace removes a workspace with its open project once its name is typed, and leaves other workspaces", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `delete-${Date.now().toString(36)}`, kept = `${store}-kept`;
  expect((await call("POST", `/studio/stores/${kept}/init`)).status).toBe(200);
  expect((await call("POST", `/studio/stores/${kept}/projects`, { name: "Kept", requestId: `${kept}-1` })).status).toBe(201);
  const { panel, view, project } = await blankProject(page, store, "Full");
  expect((await call("POST", `/studio/stores/${store}/projects`, { name: "Second", requestId: `${store}-2` })).status).toBe(201);
  await panel.getByTestId("as-settings").click();
  const remove = panel.getByTestId("as-remove-store");
  await expect(remove).toBeEnabled();
  await expect(remove).toHaveText("Delete workspace…");
  // cancel keeps everything
  await remove.click();
  const dialog = page.getByTestId("confirm-dialog"), typed = page.getByTestId("confirm-type"), ok = page.getByTestId("confirm-ok");
  await expect(dialog).toContainText(`Delete workspace “${store}”?`);
  await expect(dialog).toContainText("with all its projects");
  await expect(ok).toBeDisabled();
  await typed.fill(`${store}x`);
  await expect(ok).toBeDisabled();
  await page.getByTestId("confirm-cancel").click();
  await expect(view).toHaveAttribute("data-project", project);
  expect((await call("GET", `/studio/stores/${store}`)).body.exists).toBe(true);
  // the typed name enables the deletion
  await remove.click();
  await expect(typed).toHaveValue("");
  await typed.fill(store);
  await expect(ok).toBeEnabled();
  await typed.press("Enter");
  await expect(view).toHaveAttribute("data-store", "default");
  await expect(view).toHaveAttribute("data-project", "");
  await expect(panel.getByTestId("as-store").locator(`option[value="${store}"]`)).toHaveCount(0);
  expect((await call("GET", `/studio/stores/${store}`)).body.exists).toBe(false);
  const left = (await call("GET", `/studio/stores/${kept}/projects`)).body.projects as { name: string }[];
  expect(left.map((p) => p.name)).toEqual(["Kept"]);
  expect(errs).toEqual([]);
});

/** Give this browser context a default workspace of its own without touching the server's shared default: the
 * store list shows only the stores whose names start with `name` (all writes use the real routes). */
async function isolate(page: Page, name: string, hidden: Set<string> = new Set()) {
  await page.context().route("**/studio/stores", async (route) => {
    let response: APIResponse, stores: { name: string }[];
    try {
      response = await route.fetch();
      ({ stores } = await response.json());
    } catch {
      return; // the test ended while the page was still loading the list: nothing to answer
    }
    const mine = stores.filter((s) => s.name.startsWith(name) && s.name !== name && !hidden.has(s.name));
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

test("New workspace refuses taken, reserved and malformed names before anything is set up", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const name = `taken-${Date.now().toString(36)}`, listed = `${name}-listed`, late = `${name}-late`;
  expect((await call("POST", `/studio/stores/${name}/init`)).status).toBe(200);
  expect((await call("POST", `/studio/stores/${listed}/init`)).status).toBe(200);
  expect((await call("POST", `/studio/stores/${listed}/projects`, { name: "Kept", requestId: "kept-1" })).status).toBe(201);
  await isolate(page, name);
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
  await expect(panel.getByTestId("as-project-new")).toBeEnabled();
  // made by someone else after this page read the list: the server refuses to create it again
  const theirs = (await call("POST", `/studio/stores/${late}/init`)).body.store;
  expect((await call("POST", `/studio/stores/${late}/projects`, { name: "Theirs", requestId: "theirs-1" })).status).toBe(201);
  // from here on (the test's own calls above also go through the page)
  const inits: { url: string; body: unknown }[] = [];
  page.on("request", (r) => { if (r.method() === "POST" && r.url().endsWith("/init")) inits.push({ url: r.url(), body: r.postDataJSON() }); });
  await panel.getByTestId("as-settings").click();
  const field = panel.getByTestId("as-new-store"), go = panel.getByTestId("as-new-store-go"), out = panel.getByTestId("as-settings-msg");
  for (const [typed, says] of [
    [listed, `A workspace named ${listed} already exists`],
    ["personal", "reserved for your Personal workspace"],
    ["Personal", "reserved for your Personal workspace"],
    ["default", "reserved for your Personal workspace"],
    ["Team Notes", "lowercase letters, digits, - and _"],
    ["x".repeat(49), "at most 48 characters"],
  ]) {
    await field.fill(typed);
    await go.click();
    await expect(out).toHaveAttribute("data-error", "true");
    await expect(out).toContainText(says);
    await expect(out).not.toContainText("bad store name");
    await expect(panel.getByTestId("as-settings-panel")).toBeVisible();
  }
  await field.fill(late);
  await go.click();
  await expect(out).toContainText(`A workspace named ${late} already exists`);
  await expect(view).toHaveAttribute("data-store", name);
  // only the unlisted name reached the server, as a create-only request
  expect(inits).toEqual([{ url: expect.stringMatching(new RegExp(`/stores/${late}/init$`)), body: { create: true } }]);
  // the refused names were not opened: the existing workspaces are offered in the picker as they are
  await expect(panel.getByTestId("as-store").locator("option")).toHaveText([`${name} (default)`, late, listed]);
  await panel.getByTestId("as-settings-close").click();
  await expect(view).toHaveAttribute("data-store", name);
  const names = async (store: string) => ((await call("GET", `/studio/stores/${store}/projects`)).body.projects as { name: string }[]).map((p) => p.name);
  expect(await names(listed)).toEqual(["Kept"]);
  expect(await names(late)).toEqual(["Theirs"]);
  expect((await call("GET", `/studio/stores/${late}`)).body.store).toBe(theirs);
  expect(errs).toEqual([]);
});

test("A store named personal is told apart from the Personal workspace in the picker, Settings and reset", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const writes: string[] = [];
  page.on("request", (r) => { if (r.url().includes("/api/v1/studio/") && r.method() !== "GET") writes.push(r.url()); });
  // the shared server's stores stay untouched: both workspaces are answered here
  const ready = { exists: true, ready: true, schema: 1, store: "s-0123456789ab" };
  await page.route("**/studio/stores", (route) => route.fulfill({ json: { default: "default", stores: [
    { name: "default", default: true, ...ready }, { name: "personal", default: false, ...ready }] } }));
  await page.route(/\/studio\/stores\/(default|personal)\/(projects|whoami)$/, (route) =>
    route.fulfill({ json: route.request().url().endsWith("whoami") ? { principal: "local-owner", viewer: "local-owner" } : { projects: [] } }));
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel");
  const picker = panel.getByTestId("as-store");
  await expect(picker.locator("option")).toHaveText(["Personal", "personal (separate workspace)"]);
  await picker.selectOption("personal");
  await panel.getByTestId("as-settings").click();
  await expect(panel).toContainText("Workspace · personal (separate workspace)");
  await panel.getByTestId("as-reset").click();
  const dialog = page.getByTestId("confirm-dialog");
  await expect(dialog).toContainText("Reset the workspace personal (separate workspace)?");
  await expect(dialog).toContainText("Your Personal workspace is not touched.");
  await page.getByTestId("confirm-cancel").click();
  await panel.getByTestId("as-settings-close").click();
  await picker.selectOption("default");
  await panel.getByTestId("as-settings").click();
  await expect(panel).toContainText("Workspace · Personal");
  expect(writes).toEqual([]);
  expect(errs).toEqual([]);
});

test("Failed reads of the workspaces and of the projects offer Try again and leave no stale error; a removed workspace falls back to the default", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const name = `read-${Date.now().toString(36)}`, gone = `${name}-gone`;
  for (const [store, project] of [[name, "Home"], [gone, "Gone"]]) {
    expect((await call("POST", `/studio/stores/${store}/init`)).status).toBe(200);
    expect((await call("POST", `/studio/stores/${store}/projects`, { name: project, withRoot: true, requestId: `${store}-1` })).status).toBe(201);
  }
  const hidden = new Set<string>();
  await isolate(page, name, hidden);
  let listFails = 1, projectFails = 1;
  await page.route("**/studio/stores", (route) => (listFails-- > 0 ? route.abort() : route.fallback()));
  await page.route(`**/studio/stores/${name}/projects`, (route) =>
    route.request().method() === "GET" && projectFails-- > 0 ? route.abort() : route.fallback());
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view"), status = panel.getByTestId("as-msg");
  await expect(view.getByTestId("as-load-error")).toContainText("cannot reach the server");
  await view.getByTestId("as-load-retry").click();
  await expect(view.getByTestId("as-projects-error")).toContainText("cannot reach the server");
  await expect(view.getByTestId("as-opening")).toHaveCount(0);
  await view.getByTestId("as-projects-retry").click();
  await expect(panel.getByTestId("as-picker-project").locator("option")).toHaveText(["Open project…", "Home"]);
  await expect(view.getByTestId("as-projects-error")).toHaveCount(0);
  await expect(status).toHaveAttribute("data-error", "false");
  await expect(status).toHaveText("");
  // open the other workspace, then it disappears: a reload opens the default with its own projects only
  await panel.getByTestId("as-store").selectOption(gone);
  await panel.getByTestId("as-picker-project").selectOption({ label: "Gone" });
  await expect(view.getByTestId("as-workflow").getByTestId("as-title")).toHaveText("Gone");
  hidden.add(gone);
  await page.reload();
  await expect(view).toHaveAttribute("data-store", name);
  await expect(panel.getByTestId("as-picker-project").locator("option")).toHaveText(["Open project…", "Home"]);
  await expect(view.getByTestId("as-workflow")).toHaveCount(0);
  await expect(panel.getByTestId("as-store")).toHaveCount(0);
  expect(errs).toEqual([]);
});

test("New workspace: a competing create in another tab wins without being opened here, and a create finished after Settings closed is listed without a switch", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const name = `race-${Date.now().toString(36)}`, contested = `${name}-contested`, later = `${name}-later`;
  expect((await call("POST", `/studio/stores/${name}/init`)).status).toBe(200);
  await isolate(page, name);
  const other = await page.context().newPage();
  try {
    await other.goto("/");
    // the other tab creates the same name (and starts a project) between this tab's click and its request
    const otherCall = (url: string, body: unknown) => other.evaluate(async ([url, body]) => {
      const csrf = (await (await fetch("/api/v1/bootstrap")).json()).csrf_token;
      const r = await fetch(`/api/v1${url}`, { method: "POST", headers: { "X-CSRF-Token": csrf, "Content-Type": "application/json" }, body: JSON.stringify(body) });
      return { status: r.status, body: await r.json() };
    }, [url, body] as const);
    let theirs = "";
    await page.route(`**/studio/stores/${contested}/init`, async (route) => {
      const made = await otherCall(`/studio/stores/${contested}/init`, { create: true });
      expect(made.status).toBe(200);
      theirs = made.body.store;
      expect((await otherCall(`/studio/stores/${contested}/projects`, { name: "Theirs", requestId: "theirs-1" })).status).toBe(201);
      await route.continue();
    });
    await page.getByTestId("activity-agentstudio").click();
    const panel = page.getByTestId("as-panel"), view = page.getByTestId("as-view");
    await expect(panel.getByTestId("as-project-new")).toBeEnabled();
    await panel.getByTestId("as-settings").click();
    await panel.getByTestId("as-new-store").fill(contested);
    await panel.getByTestId("as-new-store-go").click();
    await expect(panel.getByTestId("as-settings-msg")).toContainText(`A workspace named ${contested} already exists`);
    await expect(view).toHaveAttribute("data-store", name);
    await expect(panel.getByTestId("as-store").locator("option")).toHaveText([`${name} (default)`, contested]);
    expect((await call("GET", `/studio/stores/${contested}`)).body.store).toBe(theirs);
    expect(((await call("GET", `/studio/stores/${contested}/projects`)).body.projects as { name: string }[]).map((p) => p.name)).toEqual(["Theirs"]);

    // Settings is closed while a create is in flight: it is listed when done, and this tab stays where it is
    let release!: () => void;
    const held = new Promise<void>((resolve) => { release = resolve; });
    await page.route(`**/studio/stores/${later}/init`, async (route) => { await held; await route.continue(); });
    await panel.getByTestId("as-new-store").fill(later);
    const done = page.waitForResponse((r) => r.url().endsWith(`/stores/${later}/init`));
    await panel.getByTestId("as-new-store-go").click();
    await panel.getByTestId("as-settings-close").click();
    release();
    expect((await done).status()).toBe(200);
    await expect(panel.getByTestId("as-store").locator("option")).toHaveText([`${name} (default)`, contested, later]);
    await expect(view).toHaveAttribute("data-store", name);
    await expect(panel.getByTestId("as-store")).toHaveValue(name);
    await expect(panel.getByTestId("as-settings-panel")).toHaveCount(0);
  } finally { await other.close(); }
  expect(errs).toEqual([]);
});
