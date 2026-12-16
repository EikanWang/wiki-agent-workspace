import { expect, test } from "@playwright/test";
import { blankProject, login, openStudio } from "./agentstudio_helpers";

test("a reload shows what this tab showed, even after another tab of the account went elsewhere", async ({ page, context, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const { view } = await blankProject(page, `reload-${Date.now().toString(36)}`);
  await expect(view.getByTestId("as-components")).toBeVisible(); // the project Library, not the Designer
  await view.getByTestId("as-library-catalog").click();

  const other = await context.newPage();
  await other.goto("/");
  await expect(other.getByTestId("as-view")).toBeVisible(); // a new tab opens where the account was last
  await other.getByTestId("activity-insights").click();
  await expect(other.getByTestId("activity-insights")).toHaveAttribute("aria-pressed", "true");
  await openStudio(other, "teams");
  await other.getByTestId("activity-files").click();
  await other.waitForTimeout(1000); // the layout is saved for the account (debounced)

  await page.reload();
  await expect(page.getByTestId("activity-agentstudio")).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("as-workspace")).toHaveValue("projects");
  await expect(view.getByTestId("as-library-space")).toBeVisible();
  await expect(view.getByTestId("as-library-catalog")).toHaveAttribute("aria-pressed", "true");

  await other.reload();
  await expect(other.getByTestId("activity-files")).toHaveAttribute("aria-pressed", "true");
  await expect(other.getByTestId("view-document")).toHaveClass(/active/);
  expect(errs).toEqual([]);
});
