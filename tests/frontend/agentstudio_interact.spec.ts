import { expect, test } from "@playwright/test";
import { blankProject, login } from "./agentstudio_helpers";

test.use({ viewport: { width: 1024, height: 768 } });

test("Interact keeps multiline draft text and focus across Library, dock tabs and collapse", async ({ page, request }, info) => {
  await request.post("/e2e/reset-ui-state");
  const { errs } = await login(page);
  const { view } = await blankProject(page, `interact-${Date.now().toString(36)}`, "Order summary");
  const designer = view.getByTestId("as-tab-designer");
  await designer.click();
  const dock = view.getByTestId("as-dock");
  const tab = dock.getByRole("tab", { name: "Interact" });
  await expect(dock.getByRole("tab", { name: "Messages" })).toHaveCount(0);
  await tab.press("Enter");
  await expect(tab).toHaveAttribute("aria-selected", "true");
  const ip = dock.getByRole("region", { name: "Interact" });
  const text = ip.getByRole("textbox", { name: "Message" });
  await text.fill("Summarize the orders.");
  await text.press("End");
  await text.press("Enter");
  await text.pressSequentially("Group by region.");
  await expect(ip.getByRole("button", { name: "Start run" })).toBeDisabled();
  await expect(ip).toContainText("Freeze this workflow");
  await page.screenshot({ path: info.outputPath("interact-draft-1024.png") });
  await view.getByTestId("as-tab-library").click();
  await expect(ip).toBeHidden();
  await designer.click();
  await expect(text).toBeFocused();
  await dock.getByTestId("as-tab-runs").click();
  await expect(ip).toBeHidden();
  await tab.click();
  await dock.getByTestId("as-dock-toggle").click();
  await expect(ip).toBeHidden();
  await tab.press("Space");
  await expect(text).toHaveValue("Summarize the orders.\nGroup by region.");
  expect(errs).toEqual([]);
});
