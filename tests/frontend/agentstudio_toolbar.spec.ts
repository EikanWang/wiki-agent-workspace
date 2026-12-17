import { writeFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";
import { login, newStore, selectNode } from "./agentstudio_helpers";

for (const width of [1366, 1024]) {
  test(`Studio editing space and keyboard controls at ${width}px`, async ({ page, request }, info) => {
    await page.setViewportSize({ width, height: 768 });
    await request.post("/e2e/reset-ui-state");
    const { errs } = await login(page);
    const { panel, view } = await newStore(page, `sample-${Date.now().toString(36)}`);
    await panel.getByTestId("as-project-new").click();
    await panel.getByTestId("as-new-project").fill("Order summary");
    await panel.getByTestId("as-new-project-go").click();
    const wf = view.getByTestId("as-workflow"), dock = wf.getByTestId("as-dock");
    await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
    await expect(dock).toHaveAttribute("data-open", "true");
    await expect(dock).toHaveAttribute("data-tab", "inspector");
    await expect(wf.getByRole("toolbar")).toHaveCount(1);
    for (const id of ["as-d-run", "as-d-debug", "as-more"]) await expect(wf.getByTestId(id)).toBeInViewport();
    const box = wf.getByTestId("ncv-box");
    const size = await box.boundingBox();
    expect(size!.height).toBeGreaterThanOrEqual(360);
    await expect(box).toBeInViewport({ ratio: 0.99 });
    await writeFile(info.outputPath("graph-size.json"), JSON.stringify(size));
    await selectNode(wf, "End");
    await page.screenshot({ path: info.outputPath(`studio-${width}.png`) });
    await wf.getByTestId("as-more").press("Enter");
    await expect(wf.getByTestId("ncv-fold-all")).toBeInViewport();
    const trigger = (await wf.getByTestId("as-more").boundingBox())!;
    const menu = (await wf.locator(".as-more[open] > .as-more-panel").boundingBox())!;
    expect(Math.abs(menu.y - trigger.y - trigger.height)).toBeLessThanOrEqual(5);
    expect(Math.min(Math.abs(menu.x - trigger.x), Math.abs(menu.x + menu.width - trigger.x - trigger.width))).toBeLessThanOrEqual(5);
    await wf.getByTestId("ncv-fold-all").press("Escape");
    await expect(wf.getByTestId("as-more")).toBeFocused();
    await wf.getByTestId("as-d-validate").click();
    await expect(wf.getByRole("region", { name: "Diagnostics" })).toHaveCount(1);
    await expect(dock.getByTestId("as-d-diagnostics")).toBeVisible();
    const status = wf.getByTestId("as-design-bar").getByRole("status").filter({ hasText: /diagnostics/ });
    await expect(status).toBeInViewport();
    expect(await status.evaluate((el) => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath(`validate-${width}.png`) });
    await wf.getByTestId("as-dock-toggle").click();
    await expect(dock).toHaveAttribute("data-open", "false");
    expect(errs).toEqual([]);
  });
}
