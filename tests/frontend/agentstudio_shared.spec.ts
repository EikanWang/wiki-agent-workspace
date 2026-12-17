/** Studio's host resources. Each case owns its data and can run on its own server. */
import { randomUUID } from "node:crypto";
import { expect, test as base, type Page, type TestInfo } from "@playwright/test";
import { blankProject, create, login, openStudio as studio, personalReady, reopenStudio, selectNode, stencil, type Call } from "./agentstudio_helpers";

// A shard's server outlives each case. Remove our own callers and drafts before
// other specs inspect the host library, including when an assertion fails.
const test = base.extend<{ host: Awaited<ReturnType<typeof login>> & { workflow: () => string; draft: (id: string | null) => void } }>({
  host: async ({ page }, use) => {
    const session = await login(page);
    const paths: string[] = [];
    const workflow = () => {
      const id = unique();
      paths.push(`/workflows/${id}`);
      return id;
    };
    const draft = (id: string | null) => { if (id) paths.push(`/skill-packages/drafts/${id}`); };
    await use({ ...session, workflow, draft });
    for (const path of paths.reverse()) expect((await session.call("DELETE", path)).status).toBeLessThan(300);
  },
});
test.use({ viewport: { width: 1366, height: 768 } });
test.skip(!!process.env.WAW_REAL_AGENT, "Shared workspace fixtures require the isolated fake-provider server");
test.beforeEach(async ({ request }) => {
  const reset = await request.post("/e2e/reset-ui-state");
  expect(reset.status()).toBe(200);
  expect(await reset.json()).toHaveProperty("removed");
});

const unique = () => `notes-${randomUUID().slice(0, 8)}`;
const row = (page: Page, id: string) => page.locator(`[data-testid="wf-item"][data-wf="${id}"]`);
const item = (page: Page, id: string) => page.locator(`[data-testid="lib-item"][data-id="${id}"]`);
const workspace = (page: Page) => page.getByTestId("as-section");
async function probe(call: Call, id: string) {
  const template = await call("POST", "/workflows/templates/skill-editor-probe");
  const made = await call("POST", "/workflows/import", { text: JSON.stringify({ ...template.body.definition, id }) });
  expect(made.status).toBeLessThan(300);
  return id;
}
async function capture(page: Page, info: TestInfo, name: string) {
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await expect(page.getByTestId("as-section")).toBeInViewport({ ratio: 1 });
    expect(await page.getByTestId("as-view").evaluate((e) => e.scrollWidth - e.clientWidth)).toBeLessThanOrEqual(1);
    await page.screenshot({ path: info.outputPath(`${name}-${width}.png`) });
  }
}

test("Shared: workflow survives workspace changes, a guarded workflow switch and reopening Studio", async ({ page, host }, info) => {
  const { call, errs } = host;
  const other = await probe(call, host.workflow());
  const id = host.workflow(), writes: string[] = [];
  await personalReady(call);
  page.on("request", (r) => { if (r.url().includes("/api/v1/studio/") && r.method() !== "GET") writes.push(r.url()); });
  await studio(page, "workflows");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "");
  await page.getByTestId("wf-new").click();
  await page.getByTestId("wf-new-id").fill(id);
  await page.getByTestId("wf-new-release").selectOption("test@1");
  await page.getByTestId("wf-new-create").click();
  const wf = page.getByTestId("wf-view"), title = wf.getByTestId("wf-title-input");
  await wf.getByTestId("wf-add-node").selectOption("test.result");
  await expect(wf.getByTestId("wf-node-form")).toBeVisible();
  await wf.getByTestId("wf-canvas").click({ position: { x: 5, y: 5 } });
  await wf.getByTestId("wf-entry").selectOption("result");
  await title.fill("Review draft");
  await studio(page, "teams");
  await expect(wf).toBeHidden();
  await studio(page, "workflows");
  await expect(title).toHaveValue("Review draft");
  await capture(page, info, "workflow");
  await row(page, other).click();
  await page.getByTestId("confirm-cancel").click();
  await expect(row(page, id)).toHaveClass(/selected/);
  await expect(title).toHaveValue("Review draft");
  await row(page, other).click();
  await page.getByTestId("confirm-save").click();
  await expect(row(page, other)).toHaveClass(/selected/);
  await expect(wf).toHaveAttribute("data-native", "true");
  await row(page, id).click();
  await expect(wf.getByTestId("wf-draft-banner")).toContainText("not published yet");
  await expect(title).toHaveValue("Review draft");
  await title.fill("Published notes");
  await wf.getByTestId("wf-save").click();
  await expect(wf.getByTestId("wf-msg")).toContainText("saved as revision 1");
  await reopenStudio(page, "workflows");
  await expect(row(page, id)).toHaveClass(/selected/);
  await expect(title).toHaveValue("Published notes");
  const saved = (await call("GET", `/workflows/${id}`)).body;
  expect(saved.definition).toMatchObject({ id, title: "Published notes", entry: "result", registry: "test@1", nodes: { result: { handler: "test.result" } } });
  expect(saved.draft).toBeNull();
  expect(writes).toEqual([]);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Shared: package edits survive save, cancel, workspace switches, reopening Studio and reload", async ({ page, host }, info) => {
  const { call, errs } = host;
  const name = unique();
  await studio(page, "packages");
  await page.getByTestId("skp-new").click();
  await page.getByTestId("skp-new-name").fill(name);
  await page.getByTestId("skp-new-description").fill("Review evidence from the synthetic guide");
  await page.getByTestId("skp-new-create").click();
  const source = page.getByTestId("skp-source");
  await expect(source).toHaveValue(new RegExp(name));
  const id = await page.getByTestId("skp-view").getAttribute("data-id");
  host.draft(id);
  const text = `${await source.inputValue()}\nCite the guide.\n`;
  await source.fill(text);
  await page.getByTestId("skp-save").click();
  await expect(page.getByTestId("skp-dirty")).toHaveAttribute("data-count", "0");
  await page.getByTestId("skp-close").click();
  await expect(source).toHaveCount(0);
  await page.locator(`[data-testid="skp-item"][data-id="${id}"]`).click();
  await expect(source).toHaveValue(text);
  const edited = `${text}Include the section heading.\n`;
  await source.fill(edited);
  await workspace(page).selectOption("components");
  await page.getByTestId("skp-unsaved-cancel").click();
  await expect(workspace(page)).toHaveValue("packages");
  await expect(source).toHaveValue(edited);
  await capture(page, info, "package");
  await expect(page.getByTestId("skp-item-unsaved")).toBeInViewport({ ratio: 1 });
  await page.getByTestId("as-resource-list").click();
  await expect(source).toBeInViewport();
  await workspace(page).selectOption("components");
  await page.getByTestId("skp-unsaved-save").click();
  await expect(page.getByTestId("as-shared-library")).toBeVisible();
  expect((await call("GET", `/skill-packages/drafts/${id}/file?path=SKILL.md`)).body.text).toBe(edited);
  await studio(page, "packages");
  await expect(source).toHaveValue(edited);
  await reopenStudio(page, "packages");
  await expect(source).toHaveValue(edited);
  await page.reload();
  await expect(workspace(page)).toHaveValue("packages");
  await expect(source).toHaveValue(edited);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Shared: library caller, bound Skill, derived package and return stay inside Studio", async ({ page, host }, info) => {
  const { call, errs } = host;
  const id = await probe(call, host.workflow());
  await studio(page, "components");
  const lib = page.getByTestId("as-shared-library");
  await lib.getByTestId("lib-kind").selectOption("skill");
  await item(page, "fixture.measure_agent").click();
  const caller = lib.locator(`[data-testid="lib-caller"][data-workflow="${id}"]`).first();
  await expect(caller).toContainText("tune/measure");
  await caller.scrollIntoViewIfNeeded();
  await capture(page, info, "callers");
  await caller.getByRole("button", { name: "Open bound Skill" }).click();
  const pkg = page.getByTestId("as-packages");
  await expect(pkg.getByTestId("skp-binding-workflow")).toContainText(id);
  await expect(pkg.getByTestId("skp-source")).toHaveJSProperty("readOnly", true);
  const original = await pkg.getByTestId("skp-source").inputValue();
  await pkg.getByTestId("skp-return").click();
  await expect(workspace(page)).toHaveValue("workflows");
  const wf = page.getByTestId("as-workflows");
  await expect(row(page, id)).toHaveClass(/selected/);
  await studio(page, "components");
  await item(page, "fixture.measure_agent").click();
  await caller.getByTestId("lib-open-caller").click();
  await expect(workspace(page)).toHaveValue("workflows");
  await page.getByTestId("as-resource-list").click();
  await selectNode(wf, "tune/measure");
  await capture(page, info, "native");
  await wf.getByTestId("ncv-open-skill").click();
  await expect(pkg.getByTestId("skp-binding-node")).toContainText("tune / measure");
  await capture(page, info, "bound");
  await pkg.getByTestId("skp-create-draft").click();
  await expect(pkg.getByTestId("skp-source")).toHaveJSProperty("readOnly", false);
  const draft = await pkg.getByTestId("skp-view").getAttribute("data-id");
  host.draft(draft);
  const copy = `${await pkg.getByTestId("skp-source").inputValue()}\nKeep the evidence.\n`;
  await pkg.getByTestId("skp-source").fill(copy);
  await pkg.getByTestId("skp-return").click();
  await pkg.getByTestId("skp-unsaved-save").click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "tune/measure");
  await wf.getByTestId("ncv-open-skill").click();
  await expect(pkg.getByTestId("skp-source")).toHaveValue(original);
  await studio(page, "components");
  await item(page, "fixture.measure_agent").click();
  await lib.locator(`[data-testid="lib-draft"][data-draft="${draft}"]`).getByRole("button", { name: "Open draft" }).click();
  await expect(pkg.getByTestId("skp-source")).toHaveValue(copy);
  await expect(workspace(page)).toHaveValue("packages");
  expect((await call("GET", `/workflows/${id}`)).body.revisions).toHaveLength(1);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Shared: library forks reopen the same native draft and preserve its origin across activity switches", async ({ page, host }, info) => {
  const { call, errs } = host;
  const origin = await probe(call, host.workflow()), a = host.workflow(), b = host.workflow();
  const fork = async (id: string) => {
    await page.getByTestId("lib-kind").selectOption("workflow");
    await item(page, origin).click();
    await page.getByTestId("lib-fork-id").fill(id);
    await page.getByTestId("lib-fork-go").click();
    await expect(page.getByTestId("wf-view")).toHaveAttribute("data-draft", "true");
    await expect(row(page, id)).toHaveClass(/selected/);
  };
  await studio(page, "components");
  await fork(a);
  await studio(page, "components");
  await item(page, a).click();
  await expect(page.getByTestId("lib-origin")).toContainText(`Forked from ${origin} revision 1`);
  await capture(page, info, "library");
  await page.getByTestId("lib-open-workflow").click();
  const wf = page.getByTestId("as-workflows");
  await selectNode(wf, "tune");
  await wf.getByTestId("ncv-loop-max").fill("3");
  await studio(page, "components");
  await studio(page, "workflows");
  await expect(wf.getByTestId("ncv-loop-max")).toHaveValue("3");
  await row(page, origin).click();
  await page.getByTestId("confirm-save").click();
  await expect(row(page, origin)).toHaveClass(/selected/);
  await studio(page, "components");
  await fork(b);
  await expect(workspace(page)).toHaveValue("workflows");
  await reopenStudio(page, "workflows");
  await expect(row(page, b)).toHaveClass(/selected/);
  // The second fork starts from the original, not the edits saved in the first fork.
  await selectNode(page.getByTestId("wf-view"), "tune");
  await expect(page.getByTestId("ncv-loop-max")).toHaveValue("2");
  await row(page, a).click();
  await expect(row(page, a)).toHaveClass(/selected/);
  await selectNode(page.getByTestId("wf-view"), "tune");
  await expect(page.getByTestId("ncv-loop-max")).toHaveValue("3");
  await studio(page, "components");
  await page.getByTestId("lib-kind").selectOption("workflow");
  await item(page, b).click();
  await expect(page.getByTestId("lib-origin")).toContainText(`Forked from ${origin} revision 1`);
  expect((await call("GET", `/workflows/${origin}`)).body.revisions).toHaveLength(1);
  expect(errs).toEqual([]);
});

// e2e shard split
test("Shared: project Library and canvas drafts are independent of shared packages and components", async ({ page, host }) => {
  const { call, errs } = host;
  const { view } = await blankProject(page, unique());
  await view.getByTestId("as-tab-designer").click();
  const designer = view.getByTestId("as-workflow");
  await stencil(designer, "core.add@1").click();
  await designer.getByTestId("ncv-zoom-out").click();
  const zoom = await designer.getByTestId("ncv-zoom").innerText();
  const ed = await create(view, "skill", "Notes");
  const src = ed.getByTestId("skp-source");
  await expect(src).toHaveValue(/name: notes/);
  const projectDraft = await ed.getByTestId("skp-view").getAttribute("data-id");
  expect(projectDraft).toBeTruthy();
  const pending = `${await src.inputValue()}\nUnpublished project notes.\n`;
  await src.fill(pending);
  await studio(page, "packages");
  const pkg = page.getByTestId("as-packages"), name = unique();
  await pkg.getByTestId("skp-new").click();
  await pkg.getByTestId("skp-new-name").fill(name);
  await pkg.getByTestId("skp-new-description").fill("Shared notes");
  await pkg.getByTestId("skp-new-create").click();
  await expect(pkg.getByTestId("skp-source")).toHaveValue(new RegExp(name));
  const sharedDraft = await pkg.getByTestId("skp-view").getAttribute("data-id");
  host.draft(sharedDraft);
  await studio(page, "components");
  await expect(view.getByTestId("as-shared-library").getByTestId("lib-kind")).toBeVisible();
  await studio(page, "projects");
  await expect(src).toHaveValue(pending);
  await expect(ed.getByTestId("skp-dirty")).toHaveAttribute("data-count", "1");
  await expect(view.getByTestId("as-library-space")).toContainText("Project Library");
  await view.getByTestId("as-tab-designer").click();
  await expect(designer).toHaveAttribute("data-unsaved", "true");
  await expect(designer.getByTestId("ncv-zoom")).toHaveText(zoom);
  const shared = (await call("GET", "/skill-packages/drafts")).body.drafts;
  const ids = shared.map((d: { id: string }) => d.id);
  expect(ids).toContain(sharedDraft);
  expect(ids).not.toContain(projectDraft);
  expect(errs).toEqual([]);
});

async function legacyLaunch(page: Page, call: Call, resource: string, area: string) {
  // The account owns the sidebar preference, while the selected record was browser-local.
  await expect.poll(() => page.evaluate(() => localStorage.getItem("waw.uiState.unsent"))).toBeNull();
  const prefs = JSON.stringify({ sidebarView: "agentsys", listOpen: true });
  const saved = await call("PUT", "/ui-state", { state: { "waw.prefs": prefs } });
  expect(saved.body.state["waw.prefs"]).toBe(prefs);
  await page.evaluate((id) => localStorage.setItem("waw.agentSystem", id), resource);
  await page.reload();
  await expect(page.getByTestId("activity-agentstudio")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("activity-agentsys")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Agent systems", exact: true })).toHaveCount(0);
  await expect(workspace(page)).toHaveValue(area);
  await expect(page.getByTestId("as-panel")).not.toContainText(/Agent systems/i);
  await expect(workspace(page).locator('optgroup[label*="Agent systems" i]')).toHaveCount(0);
}

// e2e shard split
test("Retirement: a saved team opens directly in Studio and a later workspace choice supersedes it", async ({ page, host }) => {
  const name = unique();
  const made = await host.call("POST", "/agent-systems", { template: "critic", name });
  expect(made.status).toBe(201);
  try {
    await legacyLaunch(page, host.call, made.body.id, "teams");
    const title = page.getByTestId("as-teams").getByTestId("agentsys-name");
    await expect(title).toHaveValue(name);
    await reopenStudio(page, "teams");
    await expect(title).toHaveValue(name);
    await studio(page, "projects");
    await page.reload();
    await expect(workspace(page)).toHaveValue("projects");
    await expect(page.getByTestId("as-picker")).toBeVisible();
    expect(host.errs).toEqual([]);
  } finally { expect((await host.call("DELETE", `/agent-systems/${made.body.id}`)).status).toBeLessThan(300); }
});

// e2e shard split
test("Retirement: a saved workflow opens its native editor in Studio", async ({ page, host }) => {
  const id = await probe(host.call, host.workflow());
  await legacyLaunch(page, host.call, `wf:${id}`, "workflows");
  await expect(row(page, id)).toHaveClass(/selected/);
  await expect(page.getByTestId("wf-keep")).toHaveAttribute("data-shown", "true");
  await expect(page.getByTestId("as-workflows").getByTestId("wf-view")).toHaveAttribute("data-native", "true");
  expect(host.errs).toEqual([]);
});

// e2e shard split
test("Retirement: a saved Skill package opens its exact draft in Studio", async ({ page, host }) => {
  const name = unique();
  const made = await host.call("POST", "/skill-packages/drafts", { kind: "new", name, description: "Guide notes" });
  expect(made.status).toBeLessThan(300);
  host.draft(made.body.id);
  await legacyLaunch(page, host.call, `skp:${made.body.id}`, "packages");
  const editor = page.getByTestId("as-packages").getByTestId("skp-view");
  await expect(editor).toHaveAttribute("data-id", made.body.id);
  await expect(editor.getByTestId("skp-source")).toHaveValue(new RegExp(name));
  expect(host.errs).toEqual([]);
});

// e2e shard split
test("Retirement: the saved component library opens in Studio without a project", async ({ page, host }) => {
  await legacyLaunch(page, host.call, "lib:", "components");
  await expect(page.getByTestId("as-view")).toHaveAttribute("data-project", "");
  await expect(page.getByTestId("as-shared-library").getByTestId("lib-kind")).toBeVisible();
  await reopenStudio(page, "components");
  await expect(page.getByTestId("lib")).toBeVisible();
  expect(host.errs).toEqual([]);
});
