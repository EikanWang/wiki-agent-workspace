import { expect, test } from "@playwright/test";
import { create, login } from "./agentstudio_helpers";

test("A project without workflows opens in Library and can author components before its first workflow", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `collection-${Date.now().toString(36)}`;
  await call("POST", `/studio/stores/${store}/init`);
  await call("POST", `/studio/stores/${store}/projects`, { name: "Collection" });
  await page.getByTestId("activity-agentstudio").click();
  const view = page.getByTestId("as-view");
  await view.getByTestId("as-store").selectOption(store);
  await view.getByTestId("as-picker-project").selectOption({ label: "Collection" });
  await expect(view.getByTestId("as-components")).toBeVisible();
  await expect(view.getByTestId("as-tab-designer")).toBeDisabled();
  await create(view, "role", "Reviewer");
  await view.getByTestId("as-library-catalog").click();
  await expect(view.getByTestId("lib-list")).toBeVisible();
  const wf = await create(view, "workflow", "Review orders");
  await expect(wf).toBeVisible();
  await expect(view.getByTestId("as-tab-designer")).toHaveAttribute("aria-pressed", "true");
  await expect(wf.getByTestId("ncv-defs")).toContainText("Reviewer");
  expect(errs).toEqual([]);
});
