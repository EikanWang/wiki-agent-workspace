import { expect, test } from "@playwright/test";
import { blankProject, login } from "./agentstudio_helpers";

for (const switchStore of [false, true]) {
  test(`Delayed reset after closing Settings ${switchStore ? "leaves another store open" : "clears the active project"}`, async ({ page, request }) => {
    await request.post("/e2e/reset-ui-state");
    const { call, errs } = await login(page);
    const store = `reset-${Date.now().toString(36)}`, other = `${store}-other`;
    if (switchStore) {
      await call("POST", `/studio/stores/${other}/init`);
      await call("POST", `/studio/stores/${other}/projects`, { name: "Retained", withRoot: true });
    }
    const { panel, view } = await blankProject(page, store);
    let release!: () => void;
    const pending = new Promise<void>((resolve) => { release = resolve; });
    await page.route(`**/studio/stores/${store}/reset`, async (route) => {
      const response = await route.fetch();
      await pending;
      await route.fulfill({ response });
    });
    await panel.getByTestId("as-settings").click();
    await panel.getByTestId("as-reset").click();
    const done = page.waitForResponse((r) => r.url().endsWith(`/stores/${store}/reset`));
    await page.getByTestId("confirm-ok").click();
    await expect(panel.getByTestId("as-reset")).toBeDisabled();
    await panel.getByTestId("as-settings-close").click();
    if (switchStore) {
      await panel.getByTestId("as-store").selectOption(other);
      await panel.getByTestId("as-picker-project").selectOption({ label: "Retained" });
      await expect(view.getByTestId("as-title")).toHaveText("Retained");
    }
    release();
    await (await done).finished();
    if (switchStore) {
      await view.getByRole("button", { name: "Add input" }).click();
      await expect(view.getByTestId("ncv-data-input")).toBeVisible();
      await expect(view).toHaveAttribute("data-store", other);
    } else {
      await expect(view.getByTestId("as-workflow")).toHaveCount(0);
      await expect(panel.getByTestId("as-projects")).toContainText("No project yet.");
      await expect(view).toHaveAttribute("data-project", "");
    }
    expect(errs).toEqual([]);
  });
}
