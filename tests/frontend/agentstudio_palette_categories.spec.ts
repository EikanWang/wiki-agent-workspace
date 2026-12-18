import { expect, type Locator, test } from "@playwright/test";
import { blankProject, components, create, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1366, height: 768 } });

async function fileUnder(view: Locator, name: string, category: string, kept = category) {
  await view.getByRole("button", { name: `Category of ${name}`, exact: true }).click();
  const form = view.getByTestId("as-category-form");
  await form.getByTestId("as-category-input").fill(category);
  await form.getByTestId("as-category-input").press("Enter");
  await expect(form).toHaveCount(0);
  await expect(view.getByTestId("as-components").locator(`[data-testid="as-item"][data-name="${name}"]`)).toHaveAttribute("data-category", kept);
}

test("The Designer's palette groups the project's definitions by category, the uncategorized ones last, and finds them by category", async ({ page, request }, info) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const { view } = await blankProject(page, `palette-cats-${Date.now().toString(36)}`, "Sorting");
  await create(view, "policy", "Budget");
  await create(view, "role", "Reviewer");
  await create(view, "type", "Order");
  const wf = view.getByTestId("as-workflow");
  const pal = wf.getByTestId("ncv-palette");
  const defs = pal.getByTestId("ncv-defs");
  const groups = defs.getByTestId("ncv-def-group");
  const names = (g: Locator) => g.getByTestId("ncv-def").evaluateAll((els) => els.map((e) => e.getAttribute("data-name")));

  // no category yet: one flat list without headings
  await view.getByTestId("as-tab-designer").click();
  await expect(defs).toHaveAttribute("data-grouped", "false");
  await expect(groups).toHaveCount(1);
  await expect(defs.locator(".ncv-def-cat")).toHaveCount(0);
  expect((await names(groups.first())).sort()).toEqual(["Budget", "Order", "Reviewer", "Sorting"]);

  await components(view);
  await fileUnder(view, "Sorting", "Research");
  await fileUnder(view, "Reviewer", "research", "Research");  // the project's spelling is kept: one group
  await fileUnder(view, "Budget", "Ops");
  await view.getByTestId("as-tab-designer").click();
  await expect(defs).toHaveAttribute("data-grouped", "true");
  await expect(groups).toHaveCount(3);
  expect(await groups.evaluateAll((els) => els.map((e) => e.getAttribute("data-category")))).toEqual(["Ops", "Research", ""]);
  await expect(groups.nth(0).locator(".ncv-def-cat")).toHaveText("Ops");
  expect(await names(groups.nth(0))).toEqual(["Budget"]);
  expect((await names(groups.nth(1))).sort()).toEqual(["Reviewer", "Sorting"]);
  const unfiled = groups.nth(2);
  await expect(unfiled).toHaveAttribute("data-unfiled", "true");
  await expect(unfiled.locator(".ncv-def-cat")).toHaveText("— Uncategorized —");
  await expect(unfiled.locator(".ncv-def-cat")).toHaveCSS("font-style", "italic");
  expect(await names(unfiled)).toEqual(["Order"]);
  await expect(pal.getByRole("group", { name: "Category Research" })).toBeVisible();
  await page.screenshot({ path: info.outputPath("palette-categories.png") });

  // the search matches a category name; a group without a match is hidden
  const search = pal.getByTestId("ncv-palette-search");
  await search.fill("research");
  await expect(groups).toHaveCount(1);
  await expect(groups.first()).toHaveAttribute("data-category", "Research");
  await search.fill("order");
  await expect(groups).toHaveCount(1);
  await expect(groups.first()).toHaveAttribute("data-unfiled", "true");
  await search.fill("nothing like this");
  await expect(groups).toHaveCount(0);
  await expect(defs).toContainText("No definition matches.");
  await search.fill("");

  // a definition opens from its row inside a category, as before
  await groups.nth(0).locator('[data-testid="ncv-def"][data-name="Budget"]').getByTestId("ncv-def-open").click();
  await expect(wf.getByTestId("as-tab-component")).toHaveText("Budget");
  expect(errs).toEqual([]);
});
