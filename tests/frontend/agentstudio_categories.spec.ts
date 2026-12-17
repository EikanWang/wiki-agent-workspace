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
