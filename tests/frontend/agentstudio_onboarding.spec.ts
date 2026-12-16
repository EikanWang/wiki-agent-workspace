import { expect, test } from "@playwright/test";
import { login, newStore, stencil } from "./agentstudio_helpers";

for (const width of [1366, 1024]) {
  test(`First workflow guidance, palette discovery and deliberate zoom at ${width}px`, async ({ page, request }, info) => {
    await request.post("/e2e/reset-ui-state");
    await page.setViewportSize({ width, height: 768 });
    const { errs } = await login(page);
    const { panel, view } = await newStore(page, `guide-${Date.now().toString(36)}`);
    await panel.getByTestId("as-project-new").click();
    await panel.getByTestId("as-new-project").fill("Order summary");
    await panel.getByTestId("as-new-project-go").click();
    const wf = view.getByTestId("as-workflow");
    const guide = wf.getByRole("region", { name: "First workflow" });
    await expect(guide).toBeInViewport({ ratio: 1 });
    await expect(wf.getByTestId("ncv-diagnostics")).toHaveAttribute("data-state", "ready");
    await page.screenshot({ path: info.outputPath(`onboarding-${width}.png`) });
    await guide.getByRole("button", { name: "Find a node" }).press("Enter");
    const search = wf.getByTestId("ncv-palette-search");
    await expect(search).toBeFocused();
    await search.fill("Value End");
    await expect(stencil(wf.getByRole("group", { name: "Results" }), "core.value-end@1")).toBeVisible();
    await search.clear();
    await guide.getByRole("button", { name: "Create an input" }).click();
    await wf.getByTestId("ncv-data-input").fill("quantity");
    await wf.getByRole("button", { name: "Overview" }).click();
    await guide.getByRole("button", { name: "Dismiss" }).click();
    await expect(guide).toHaveCount(0);
    await expect(wf.getByRole("button", { name: "Configure End" })).toBeVisible();
    await wf.getByTestId("ncv-zoom-out").click();
    const zoom = await wf.getByTestId("ncv-zoom").innerText();
    await view.getByTestId("as-tab-library").click();
    await view.getByTestId("as-tab-designer").click();
    await wf.getByTestId("as-tab-interact").click();
    await expect(wf.getByTestId("ncv-zoom")).toHaveText(zoom);
    expect(errs).toEqual([]);
  });
}
