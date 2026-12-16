import { expect, test } from "@playwright/test";
import { login } from "./agentstudio_helpers";

test("First-use Settings initializes an isolated store and keeps administration out of the workspace", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const name = `setup-${Date.now().toString(36)}`;
  // Give this page a fresh default without touching the server's shared default. All writes use real routes.
  await page.route("**/studio/stores", async (route) => {
    const response = await route.fetch();
    const { stores } = await response.json();
    const isolated = stores.find((s: { name: string }) => s.name === name) ?? { name, exists: false, ready: false };
    await route.fulfill({ response, json: { default: name, stores: [{ ...isolated, default: true }] } });
  });
  await page.getByTestId("activity-agentstudio").click();
  const panel = page.getByTestId("as-panel");
  await expect(panel.getByTestId("as-project-new")).toBeDisabled();
  await page.getByTestId("as-setup").click();
  await expect(panel.getByTestId("as-store-status")).toHaveAttribute("data-ready", "false");
  await panel.getByTestId("as-init").click();
  await expect(panel.getByTestId("as-project-new")).toBeEnabled();
  expect((await call("GET", `/studio/stores/${name}`)).body.ready).toBe(true);
  await panel.getByTestId("as-settings").click();
  await expect(panel.getByTestId("as-store-status")).toContainText("schema");
  await expect(panel.getByTestId("as-whoami")).toContainText("local-owner");
  await expect(panel.getByTestId("as-token")).toHaveAttribute("type", "password");
  await expect(panel.getByTestId("as-reset")).toBeVisible();
  await panel.getByTestId("as-new-store").fill("invalid name");
  await panel.getByTestId("as-new-store-go").click();
  await expect(panel.getByTestId("as-settings-msg")).toHaveAttribute("data-error", "true");
  await expect(panel.getByTestId("as-store")).toHaveValue(name);
  await panel.getByTestId("as-settings-close").click();
  for (const id of ["as-store-status", "as-whoami", "as-token", "as-reset", "as-new-store"]) await expect(panel.getByTestId(id)).toHaveCount(0);
  expect(errs).toEqual([]);
});
