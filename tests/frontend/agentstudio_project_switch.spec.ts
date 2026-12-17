import { expect, test } from "@playwright/test";
import { login, newStore } from "./agentstudio_helpers";

test("With the sidebar hidden a late New project result updates the picker but cannot take over the canvas", async ({ page, request }) => {
  await request.post("/e2e/reset-ui-state");
  const { call, errs } = await login(page);
  const store = `switch-${Date.now().toString(36)}`;
  const { panel, view } = await newStore(page, store);
  await page.getByTestId("toggle-sidebar").click();
  const create = async (name: string) => {
    await panel.getByTestId("as-project-new").click();
    await panel.getByTestId("as-new-project").fill(name);
    await panel.getByTestId("as-new-project-go").click();
  };
  const picker = panel.getByTestId("as-picker-project"), title = view.getByTestId("as-workflow").getByTestId("as-title");
  await create("First");
  await expect(title).toHaveText("First");
  await create("Second");
  await expect(title).toHaveText("Second");
  let release!: () => void;
  const pending = new Promise<void>((resolve) => { release = resolve; });
  await page.route(`**/studio/stores/${store}/projects*`, async (route) => {
    if (route.request().method() !== "POST") return route.continue();
    const response = await route.fetch();
    await pending;
    await route.fulfill({ response });
  });
  await create("Delayed");
  await expect.poll(async () => (await call("GET", `/studio/stores/${store}/projects`)).body.projects.length).toBe(3);
  await picker.selectOption({ label: "First" });
  await expect(title).toHaveText("First");
  await view.getByRole("button", { name: "Add input" }).click();
  release();
  await expect(picker.locator("option")).toHaveCount(4);
  await expect(title).toHaveText("First");
  await expect(view.getByTestId("ncv-data-input")).toBeVisible();
  await picker.selectOption({ label: "Delayed" });
  const dialog = page.getByTestId("confirm-dialog");
  await expect(dialog).toContainText("First has unsaved changes");
  await expect(title).toHaveText("First");
  await dialog.getByRole("button", { name: "Discard changes" }).click();
  await expect(title).toHaveText("Delayed");
  expect(errs).toEqual([]);
});
