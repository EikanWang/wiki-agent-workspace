import { expect, type Locator, test } from "@playwright/test";
import { blankProject, catalog, components, create, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1366, height: 768 } });

const item = (view: Locator, name: string) => view.getByTestId("as-components").locator(`[data-testid="as-item"][data-name="${name}"]`);

async function fileUnder(view: Locator, name: string, category: string) {
  await view.getByRole("button", { name: `Category of ${name}`, exact: true }).click();
  const form = view.getByTestId("as-category-form");
  await form.getByTestId("as-category-input").fill(category);
  await form.getByTestId("as-category-input").press("Enter");
  await expect(form).toHaveCount(0);
}

test("Project definitions of every kind are filed under categories, regrouped, filtered, moved and cleared", async ({ page, request }, info) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `categories-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store, "Sorting");
  await create(view, "policy", "Budget");
  const agent = await create(view, "agent", "Reader");
  await agent.getByTestId("as-agent-instructions").fill("Read the sources.");
  const list = view.getByTestId("as-components");
  await expect(list.getByTestId("as-def-filter")).toHaveValue("all");

  await fileUnder(view, "Sorting", "Research");
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "Research");
  await fileUnder(view, "Reader", "  research ");  // the project's spelling is kept
  await expect(item(view, "Reader")).toHaveAttribute("data-category", "Research");
  await fileUnder(view, "Budget", "Ops");
  // filing changed nothing in the open Agent's unsaved edit
  await expect(agent.getByTestId("as-agent-instructions")).toHaveValue("Read the sources.");

  await list.getByTestId("as-def-group").selectOption("category");
  const groups = list.getByTestId("as-def-group-list");
  await expect(groups).toHaveCount(2);
  expect(await groups.evaluateAll((els) => els.map((e) => e.getAttribute("data-category")))).toEqual(["Ops", "Research"]);
  await expect(groups.nth(1).getByTestId("as-item")).toHaveText([/Sorting/, /Reader/]);
  await view.getByRole("button", { name: "Category of Reader", exact: true }).click();
  await page.screenshot({ path: info.outputPath("categories.png") });
  await page.keyboard.press("Escape");
  await expect(view.getByTestId("as-category-form")).toHaveCount(0);

  await list.getByTestId("as-def-filter").selectOption("c:Research");
  await expect(list.getByTestId("as-item")).toHaveCount(2);
  await fileUnder(view, "Reader", "Ops");  // moved: it leaves the filtered view
  await expect(list.getByTestId("as-item")).toHaveCount(1);
  await expect(item(view, "Sorting")).toBeVisible();

  await view.getByRole("button", { name: "Category of Sorting", exact: true }).click();
  await view.getByTestId("as-category-clear").click();
  // Research has no definition left: the list shows everything, with Sorting under Uncategorized
  await expect(list.getByTestId("as-def-filter")).toHaveValue("all");
  await expect(groups.last()).toHaveAttribute("data-category", "");
  await expect(groups.last().getByTestId("as-item")).toHaveText([/Sorting/]);
  // the vanished filter is forgotten: Research made again does not narrow the list by surprise
  await fileUnder(view, "Sorting", "Research");
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "Research");
  await expect(list.getByTestId("as-def-filter")).toHaveValue("all");
  await expect(list.getByTestId("as-item")).toHaveCount(3);
  await view.getByRole("button", { name: "Category of Sorting", exact: true }).click();
  await view.getByTestId("as-category-clear").click();
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "");
  await list.getByTestId("as-def-filter").selectOption("none");
  await expect(list.getByTestId("as-item")).toHaveCount(1);

  const items = await catalog(call, store, project);
  expect(Object.fromEntries(items.map((i) => [i.name, i.category]))).toEqual({ Sorting: null, Reader: "Ops", Budget: "Ops" });
  expect(items.every((i) => i.revisions.length === 0)).toBe(true);

  await page.reload();
  await components(view);
  await expect(list.getByTestId("as-def-group")).toHaveValue("category");
  await expect(item(view, "Reader")).toHaveAttribute("data-category", "Ops");
  await list.getByTestId("as-def-group").selectOption("kind");
  await expect(list.locator('.as-kind[data-kind="agent"]').locator(".as-cat-tag")).toHaveText("Ops");
  expect(errs).toEqual([]);
});

test("A save answered after switching to another definition's form keeps that form; a category named Uncategorized is not the built-in group", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const { view } = await blankProject(page, `categories-late-${Date.now().toString(36)}`, "Sorting");
  await create(view, "policy", "Budget");
  const list = view.getByTestId("as-components");
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  let first = true;
  await page.route("**/api/v1/studio/stores/*/definitions/*/category", async (route) => {
    if (first) { first = false; await held; }
    await route.continue();
  });
  await view.getByRole("button", { name: "Category of Sorting", exact: true }).click();
  await view.getByTestId("as-category-input").fill("Alpha");
  await view.getByTestId("as-category-input").press("Enter");
  await expect(view.getByTestId("as-category-input")).toBeDisabled();  // the save is pending
  await view.getByRole("button", { name: "Category of Budget", exact: true }).click();
  const form = view.getByTestId("as-category-form");
  await expect(form).toHaveAttribute("aria-label", "Category of Budget");
  await form.getByTestId("as-category-input").fill("Half typed");
  release();
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "Alpha");
  await expect(page.getByTestId("as-panel").getByTestId("as-msg")).toHaveText("Sorting filed under Alpha");
  await expect(form).toHaveCount(1);
  await expect(form).toHaveAttribute("aria-label", "Category of Budget");
  await expect(form.getByTestId("as-category-input")).toHaveValue("Half typed");
  await expect(form.getByTestId("as-category-input")).toBeEnabled();
  await page.unroute("**/api/v1/studio/stores/*/definitions/*/category");

  // a literal category "Uncategorized" sits with the categories; the built-in group and choice look different
  await form.getByTestId("as-category-input").fill("Uncategorized");
  await form.getByTestId("as-category-input").press("Enter");
  await expect(item(view, "Budget")).toHaveAttribute("data-category", "Uncategorized");
  await view.getByRole("button", { name: "Category of Sorting", exact: true }).click();
  await view.getByTestId("as-category-clear").click();
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "");
  await list.getByTestId("as-def-group").selectOption("category");
  const literal = list.locator('[data-testid="as-def-group-list"][data-category="Uncategorized"]');
  const builtin = list.locator('[data-testid="as-def-group-list"][data-unfiled="true"]');
  await expect(literal).not.toHaveAttribute("data-unfiled", /.*/);
  await expect(literal.locator(".as-def-unfiled")).toHaveCount(0);
  await expect(literal.getByTestId("as-item")).toHaveText([/Budget/]);
  await expect(builtin.locator(".as-def-unfiled")).toHaveText("— Uncategorized —");
  await expect(builtin.locator(".as-def-unfiled")).toHaveCSS("font-style", "italic");
  await expect(builtin.getByTestId("as-item")).toHaveText([/Sorting/]);
  const filter = list.getByTestId("as-def-filter");
  await expect(filter.getByTestId("as-def-filter-categories").locator("option")).toHaveText(["Uncategorized (1)"]);
  await expect(filter.getByTestId("as-def-filter-builtin").locator('option[value="none"]')).toHaveText("Uncategorized (1)");
  await filter.selectOption("c:Uncategorized");
  await expect(list.getByTestId("as-item")).toHaveText([/Budget/]);
  await filter.selectOption("none");
  await expect(list.getByTestId("as-item")).toHaveText([/Sorting/]);
  expect(errs).toEqual([]);
});

test("While a definition's category write is pending, a reopened form of it cannot send another, also after folding the list; other definitions stay open to edit", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `categories-once-${Date.now().toString(36)}`;
  const { view, project } = await blankProject(page, store, "Sorting");
  await create(view, "policy", "Budget");
  const sent: string[] = [];
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  await page.route("**/api/v1/studio/stores/*/definitions/*/category", async (route) => {
    sent.push(route.request().postData() ?? "");
    if (sent.length === 1) await held;
    await route.continue();
  });
  const toggle = (name: string) => view.getByRole("button", { name: `Category of ${name}`, exact: true }).click();
  const form = view.getByTestId("as-category-form");
  await toggle("Sorting");
  await form.getByTestId("as-category-input").fill("Alpha");
  await form.getByTestId("as-category-input").press("Enter");
  await expect(form.getByTestId("as-category-input")).toBeDisabled();
  await toggle("Sorting");  // closed while the write is pending
  await expect(form).toHaveCount(0);
  await toggle("Sorting");  // and reopened: still pending, so nothing can be sent
  await expect(form).toHaveAttribute("aria-label", "Category of Sorting");
  await expect(form.getByTestId("as-category-input")).toBeDisabled();
  await expect(form.getByTestId("as-category-save")).toBeDisabled();
  await form.evaluate((f: HTMLFormElement) => f.requestSubmit());
  await toggle("Budget");  // another definition is free to edit meanwhile
  await expect(form).toHaveAttribute("aria-label", "Category of Budget");
  await expect(form.getByTestId("as-category-input")).toBeEnabled();
  // folding the component list unmounts it; unfolded, the pending write still holds
  const fold = view.getByTestId("as-components-splitter-fold");
  await fold.click();
  await expect(view.getByTestId("as-components")).toHaveCount(0);
  await fold.click();
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "");
  await expect(form).toHaveCount(0);
  await toggle("Sorting");
  await expect(form).toHaveAttribute("aria-label", "Category of Sorting");
  await expect(form.getByTestId("as-category-input")).toBeDisabled();
  await expect(form.getByTestId("as-category-save")).toBeDisabled();
  await form.evaluate((f: HTMLFormElement) => f.requestSubmit());
  expect(sent).toHaveLength(1);
  release();
  await expect(item(view, "Sorting")).toHaveAttribute("data-category", "Alpha");
  await expect(form).toHaveCount(0);  // the reopened form showed the old value: it closes with the write
  expect(sent).toHaveLength(1);
  await toggle("Sorting");
  await expect(form.getByTestId("as-category-input")).toBeEnabled();
  await expect(form.getByTestId("as-category-input")).toHaveValue("Alpha");
  await page.unroute("**/api/v1/studio/stores/*/definitions/*/category");
  const items = await catalog(call, store, project);
  expect(Object.fromEntries(items.map((i) => [i.name, i.category]))).toEqual({ Sorting: "Alpha", Budget: null });
  expect(errs).toEqual([]);
});

test("A category write answered after leaving the project and opening it again shows in the project as opened now", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `categories-away-${Date.now().toString(36)}`;
  const { panel, view, project } = await blankProject(page, store, "Alpha");
  const picker = panel.getByTestId("as-picker-project"), title = view.getByTestId("as-workflow").getByTestId("as-title");
  await panel.getByTestId("as-project-new").click();
  await panel.getByTestId("as-new-project").fill("Beta");
  await panel.getByTestId("as-new-project-go").click();
  await expect(title).toHaveText("Beta");
  await picker.selectOption({ label: "Alpha" });
  await expect(title).toHaveText("Alpha");
  await components(view);
  let release!: () => void;
  const held = new Promise<void>((r) => { release = r; });
  const answered = page.waitForResponse((r) => r.url().endsWith("/category") && r.request().method() === "PUT");
  await page.route("**/api/v1/studio/stores/*/definitions/*/category", async (route) => {
    await held;  // sent to the server only when released
    await route.continue();
  });
  await view.getByRole("button", { name: "Category of Alpha", exact: true }).click();
  await view.getByTestId("as-category-input").fill("Kept");
  await view.getByTestId("as-category-input").press("Enter");
  await expect(view.getByTestId("as-category-input")).toBeDisabled();

  await picker.selectOption({ label: "Beta" });
  await expect(title).toHaveText("Beta");
  // back in Alpha: its catalog is read again while the write is still unanswered, so it shows no category yet
  const reread = page.waitForResponse((r) => r.url().includes(`/projects/${project}/catalog`) && r.request().method() === "GET");
  await picker.selectOption({ label: "Alpha" });
  await expect(title).toHaveText("Alpha");
  await reread;
  await components(view);
  await expect(item(view, "Alpha")).toHaveAttribute("data-category", "");
  release();
  await answered;
  expect((await catalog(call, store, project))[0].category).toBe("Kept");
  await expect(item(view, "Alpha")).toHaveAttribute("data-category", "Kept");
  await expect(page.getByTestId("as-panel").getByTestId("as-msg")).toHaveText("Alpha filed under Kept");
  await page.unroute("**/api/v1/studio/stores/*/definitions/*/category");
  expect(errs).toEqual([]);
});
