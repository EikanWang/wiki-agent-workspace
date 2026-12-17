import { expect, test } from "@playwright/test";
import { blankProject, create, input, login, op, place, selectNode } from "./agentstudio_helpers";

test("A live stop explains its inputs once; pinned history and design selection survive navigation", async ({ page, request }, info) => {
  test.setTimeout(90000);
  await request.post("/e2e/reset-ui-state");
  await page.setViewportSize({ width: 1366, height: 768 });
  const { errs } = await login(page);
  const { view } = await blankProject(page, `history-${Date.now().toString(36)}`, "Orders");
  const wf = await create(view, "workflow", "Order total");
  for (const name of ["subtotal", "shipping"]) await input(wf, name);
  await place(page, wf, "core.add@1", "Total");
  await wf.getByTestId("ncv-in-left").selectOption("subtotal");
  await wf.getByTestId("ncv-in-right").selectOption("shipping");
  await place(page, wf, "core.value-end@1", "End");
  await wf.getByTestId("ncv-in-value").selectOption("value");
  await selectNode(wf, "Total");
  await wf.getByTestId("ncv-route-kind-done").selectOption("node");
  await wf.getByTestId("ncv-route-target-done").selectOption("End");
  await wf.getByTestId("as-d-freeze").click();
  await expect(wf).toHaveAttribute("data-saved", "1");
  await selectNode(wf, "End");
  await wf.getByTestId("as-d-debug").click();
  for (const site of ["Total", "End"]) {
    await wf.getByTestId("as-run-rule-site").selectOption(site);
    await wf.getByTestId("as-run-rule-add").click();
  }
  for (const [port, value] of [["subtotal", "42"], ["shipping", "8"]]) await wf.locator(`[data-testid=as-run-input][data-port=${port}]`).fill(value);
  await wf.getByTestId("as-launch-go").click();
  const inspector = wf.getByTestId("ncv-replay-inspector");
  await expect(inspector).toHaveAttribute("data-node", "Total");
  await expect(inspector).toContainText("subtotal: 42");
  await expect(inspector).toContainText("shipping: 8");
  await expect(wf.getByTestId("as-stop")).toContainText("Rule b1");
  await expect(wf.getByLabel("Run history")).toHaveValue(/.+/);
  await wf.getByTestId("as-tab-debugger").click();
  const dbg = wf.getByTestId("as-dbg");
  await dbg.getByTestId("as-dbg-pin").click();
  await expect(dbg).toHaveAttribute("data-live", "false");
  const cut = (await dbg.getAttribute("data-cut"))!;
  await wf.getByTestId("as-dock-toggle").click();
  await expect(dbg).toBeHidden();
  await wf.getByTestId("as-r-continue").click();
  await expect(wf.getByTestId("as-r-state")).toContainText("held at End");
  await wf.getByTestId("as-tab-debugger").click();
  await expect(dbg).toHaveAttribute("data-cut", cut);
  await expect(inspector).toHaveAttribute("data-node", "Total");
  await dbg.getByTestId("as-dbg-live").click();
  await expect(inspector).toHaveAttribute("data-node", "End");
  await expect(inspector).toContainText("value: 50");
  for (const width of [1366, 1024]) {
    await page.setViewportSize({ width, height: 768 });
    await expect(wf.getByTestId("as-r-continue")).toBeInViewport();
    await expect(op(wf, "End")).toBeInViewport({ ratio: 0.95 });
    await page.screenshot({ path: info.outputPath(`debug-${width}.png`) });
  }
  await op(wf, "Total").press("Enter");
  await wf.getByTestId("as-tab-runs").click();
  await wf.getByTestId("as-event-log").click();
  await expect(wf.getByTestId("as-events").locator("summary")).toBeInViewport();
  await expect(inspector).toHaveAttribute("data-node", "Total");
  for (const width of [1024, 1366]) {
    await page.setViewportSize({ width, height: 768 });
    await page.screenshot({ path: info.outputPath(`events-${width}.png`) });
  }
  await wf.getByTestId("as-r-continue").click();
  await expect(wf.getByTestId("as-r-state")).toHaveText("completed");
  await wf.getByRole("button", { name: /Back to design/ }).click();
  await expect(wf.getByTestId("ncv-node-inspector")).toHaveAttribute("data-node", "End");
  const history = wf.getByLabel("Run history");
  const first = await history.inputValue();
  // Debug and Run open the launch dialog in their mode; it starts from the last launch's inputs
  await wf.getByTestId("as-d-debug").click();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue("debug");
  await wf.getByTestId("as-launch-cancel").click();
  await expect(wf.getByTestId("as-launch-dialog")).toHaveCount(0);
  await wf.getByTestId("as-d-run").click();
  await expect(wf.getByTestId("as-run-mode")).toHaveValue("normal");
  await expect(wf.locator("[data-testid=as-launch-field][data-field=subtotal] [data-testid=as-launch-frozen]")).toHaveText("42");
  await wf.getByTestId("as-launch-go").click();
  await expect(history).not.toHaveValue(first);
  await expect(wf.getByTestId("as-r-state")).toHaveText("completed");
  await history.selectOption(first);
  await expect(wf.getByTestId("as-run-bar")).toHaveAttribute("data-run", first);
  await wf.getByRole("button", { name: "Current run" }).click();
  await expect(wf.getByTestId("as-run")).toBeFocused();
  await expect(wf.getByTestId("as-run")).toContainText("mode debug");
  expect(errs).toEqual([]);
});
